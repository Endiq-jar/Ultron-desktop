"""Headless/Xvfb UI smoke tests verifying startup, navigation, settings save, responsiveness, and shutdown."""

from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ultron.action_proposals import ActionProposal
from ultron.app import (
    LIVE_SCREEN_MAX_FRAMES_PER_MINUTE,
    LIVE_SCREEN_OBSERVATION_INTERVAL_SECONDS,
    NAV_ITEMS,
    UltronApp,
)
from ultron.brain import UltronBrain
from ultron.config import ConfigManager
from ultron.credentials import CredentialStore
from ultron.gemini_client import GeminiResponse
from ultron.security import PermissionLevel


def _has_display() -> bool:
    if os.name == "nt":
        return True
    return bool(os.environ.get("DISPLAY"))


def test_continue_gui_task_sends_action_result_for_a_fresh_screen_frame() -> None:
    app = UltronApp.__new__(UltronApp)
    app._screen_share_active = True
    app._chat_busy = False
    app._chat_input = MagicMock()
    app._send_chat_message = MagicMock()
    proposal = ActionProposal(
        action="click_screen",
        title="Click Screen Position",
        permission=PermissionLevel.CONFIRMATION_REQUIRED,
        reason="Explicitly approved click",
        preview="Single left click at x=120, y=80",
    )

    app._continue_gui_task(proposal, "Clicked screen position (120, 80).")

    app._chat_input.delete.assert_called_once_with("1.0", tk.END)
    prompt = app._chat_input.insert.call_args.args[1]
    assert "click_screen" in prompt
    assert "120, y=80" in prompt
    assert "Clicked screen position" in prompt
    app._send_chat_message.assert_called_once_with()


def test_live_screen_worker_sends_a_read_only_frame_every_two_seconds(monkeypatch) -> None:
    class StopAfterWait:
        stopped = False
        waited_for = None

        def is_set(self) -> bool:
            return self.stopped

        def wait(self, timeout: float) -> bool:
            self.waited_for = timeout
            self.stopped = True
            return True

    app = UltronApp.__new__(UltronApp)
    app._closing = False
    app._chat_busy = False
    app._live_screen_frame_count = 0
    app._emit = MagicMock()
    app.brain = MagicMock()
    app.brain.ask.return_value = MagicMock(
        text="A browser window is open.",
        provider_badge="GEMINI",
    )
    frame = MagicMock(extension=".png")
    monkeypatch.setattr("ultron.app.capture_screen_attachment", lambda: frame)
    stop_event = StopAfterWait()

    app._live_screen_worker(stop_event)  # type: ignore[arg-type]

    app.brain.ask.assert_called_once()
    args, kwargs = app.brain.ask.call_args
    assert "read-only" in args[0][0]["content"]
    assert kwargs["attachments"] == [frame]
    assert kwargs["attached_extension"] == ".png"
    assert kwargs["cancel_event"] is stop_event
    assert app._emit.call_args.args[0] == "live_screen_frame"
    assert app._emit.call_args.args[1][1:] == (1, "GEMINI", "A browser window is open.")
    assert stop_event.waited_for == pytest.approx(
        LIVE_SCREEN_OBSERVATION_INTERVAL_SECONDS,
        abs=0.1,
    )


def test_screen_share_is_session_opt_in_and_can_be_stopped(monkeypatch) -> None:
    app = UltronApp.__new__(UltronApp)
    app._screen_share_active = False
    app._live_screen_stop_event = None
    app._btn_screen_share = MagicMock()
    app._chat_status_lbl = MagicMock()
    app._spawn = MagicMock()
    app.root = MagicMock()
    ask = MagicMock(return_value=False)
    monkeypatch.setattr("ultron.app.messagebox.askyesno", ask)

    app._toggle_screen_share()
    assert not app._screen_share_active
    assert f"up to {LIVE_SCREEN_MAX_FRAMES_PER_MINUTE} screenshots per minute" in ask.call_args.args[1]
    assert "fallback providers may" in ask.call_args.args[1]
    app._btn_screen_share.configure.assert_not_called()

    ask.return_value = True
    app._toggle_screen_share()
    assert app._screen_share_active
    app._btn_screen_share.configure.assert_called_once_with(text="Live Screen: ON · Stop")
    stop_event = app._live_screen_stop_event
    app._spawn.assert_called_once_with(app._live_screen_worker, stop_event)

    app._toggle_screen_share()
    assert not app._screen_share_active
    assert stop_event.is_set()
    app._btn_screen_share.configure.assert_called_with(text="Share Screen: Off")


def test_shell_console_requires_full_consent_and_exact_command_approval() -> None:
    app = UltronApp.__new__(UltronApp)
    app._var_shell_command = MagicMock()
    app._var_shell_command.get.return_value = "Get-Process"
    app._var_shell_command.set = MagicMock()
    app._var_shell_choice = MagicMock()
    app._var_shell_choice.get.return_value = "PowerShell"
    app.config_manager = MagicMock()
    app.config_manager.config.allow_consented_commands = True
    app._confirm_modal = MagicMock(return_value=False)
    app._append_cmd_log = MagicMock()
    app._run_plan_async = MagicMock()

    app._run_shell_console_command()

    app._confirm_modal.assert_called_once()
    assert app._confirm_modal.call_args.kwargs["exact_command"] == "Get-Process"
    app._run_plan_async.assert_not_called()
    assert "CANCELLED" in app._append_cmd_log.call_args.args[0]


def test_shell_console_refuses_when_full_consent_is_disabled() -> None:
    app = UltronApp.__new__(UltronApp)
    app._var_shell_command = MagicMock()
    app._var_shell_command.get.return_value = "Get-Process"
    app._var_shell_choice = MagicMock()
    app._var_shell_choice.get.return_value = "PowerShell"
    app.config_manager = MagicMock()
    app.config_manager.config.allow_consented_commands = False
    app._confirm_modal = MagicMock()
    app._append_cmd_log = MagicMock()

    app._run_shell_console_command()

    app._confirm_modal.assert_not_called()
    assert "Full Consent Mode" in app._append_cmd_log.call_args.args[0]


def test_failed_action_retry_requires_fresh_approval() -> None:
    app = UltronApp.__new__(UltronApp)
    app._confirm_modal = MagicMock(side_effect=[False, True])
    app._launch_proposal_worker = MagicMock()
    retry_button = MagicMock()
    card = MagicMock()
    card._ultron_retry_button = retry_button
    proposal = ActionProposal(
        action="run_shell",
        title="PowerShell command",
        permission=PermissionLevel.CONFIRMATION_REQUIRED,
        reason="Review command",
        preview="Get-Process",
        executor=MagicMock(),
    )
    status = MagicMock()
    badge = MagicMock()

    app._retry_proposal_action(proposal, status, badge, card, "Exit code 1")
    app._launch_proposal_worker.assert_not_called()
    app._confirm_modal.assert_called_once()
    assert app._confirm_modal.call_args.kwargs["exact_command"] == "Get-Process"

    app._retry_proposal_action(proposal, status, badge, card, "Exit code 1")
    retry_button.configure.assert_called_once_with(state=tk.DISABLED, text="Retrying…")
    app._launch_proposal_worker.assert_called_once_with(
        proposal, status, badge, card, auto_executed=False
    )


def test_action_failure_is_sent_to_ai_but_does_not_authorize_retry() -> None:
    app = UltronApp.__new__(UltronApp)
    app._chat_busy = False
    app._closing = False
    app.active_conv_id = "conversation"
    app._screen_share_active = False
    app._attached_files = []
    app._chat_input = MagicMock()
    app._chat_input.get.return_value = ""
    app._send_chat_message = MagicMock(return_value=True)
    app.history = MagicMock()
    app.history.get_conversation.return_value = SimpleNamespace(messages=[
        SimpleNamespace(role="user", content="Type hello in Notepad.")
    ])
    proposal = ActionProposal(
        action="type_text",
        title="Type Text into Window",
        permission=PermissionLevel.SAFE,
        reason="Explicit target",
        preview="Target window: Notepad",
        raw_params={"window_title": "Notepad"},
    )
    card = SimpleNamespace(_ultron_conversation_id="conversation", _ultron_recovery_turn=False)

    assert app._send_action_failure_feedback(
        proposal,
        "Windows did not accept the complete paste shortcut; insertion is unconfirmed.",
        card,
        automatic=True,
    )

    prompt = app._send_chat_message.call_args.kwargs["recovery_prompt"]
    assert prompt.startswith("[ULTRON_ACTION_FAILURE_RECOVERY]")
    assert "Type hello in Notepad." in prompt
    assert "insertion is unconfirmed" in prompt
    assert "Do not repeat the paste unless" in prompt
    assert "No fresh screenshot is attached" in prompt
    assert "not authorization to run it" in prompt
    assert app._action_failure_feedback_sent


def test_action_failure_feedback_preserves_draft_and_caps_automatic_followups() -> None:
    app = UltronApp.__new__(UltronApp)
    app._chat_busy = False
    app._closing = False
    app.active_conv_id = "conversation"
    app._screen_share_active = False
    app._attached_files = []
    app._chat_input = MagicMock()
    app._chat_input.get.return_value = "My unsent draft"
    app._send_chat_message = MagicMock(return_value=True)
    app.history = MagicMock()
    app.history.get_conversation.return_value = SimpleNamespace(messages=[
        SimpleNamespace(role="user", content="Open Chrome and type a search.")
    ])
    proposal = ActionProposal(
        action="open_url",
        title="Open URL",
        permission=PermissionLevel.SAFE,
        reason="Open requested page",
        preview="https://example.com",
    )
    card = SimpleNamespace(_ultron_conversation_id="conversation", _ultron_recovery_turn=False)

    assert not app._send_action_failure_feedback(proposal, "Open failed.", card, automatic=True)
    app._send_chat_message.assert_not_called()
    assert app._send_action_failure_feedback(proposal, "Open failed.", card, automatic=False)
    app._send_chat_message.assert_called_once()
    assert app._send_chat_message.call_args.kwargs["recovery_prompt"].startswith(
        "[ULTRON_ACTION_FAILURE_RECOVERY]"
    )
    app._chat_input.delete.assert_not_called()


def test_recovery_proposals_always_require_fresh_approval() -> None:
    from ultron.app import _require_fresh_approval_for_recovery

    safe = ActionProposal(
        action="type_text", title="Type Text", permission=PermissionLevel.SAFE,
        reason="Previously safe", preview="Notepad",
    )
    confirmed = ActionProposal(
        action="run_shell", title="Shell", permission=PermissionLevel.CONFIRMATION_REQUIRED,
        reason="Review", preview="whoami",
    )
    denied = ActionProposal(
        action="write_any_file", title="Blocked", permission=PermissionLevel.DENIED,
        reason="Denied by policy", preview="secret.txt",
    )

    _require_fresh_approval_for_recovery([safe, confirmed, denied])

    assert safe.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "requires fresh approval" in safe.reason
    assert confirmed.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert denied.permission == PermissionLevel.DENIED


def test_chat_queue_pump_survives_ui_callback_failure() -> None:
    app = UltronApp.__new__(UltronApp)
    app._closing = False
    app._chat_busy = True
    app._chat_cancel = threading.Event()
    app._ui_queue = queue.Queue()
    app._ui_queue.put(("chat_done", ("conversation", None)))
    app._ui_queue.put(("chat_chunk", "later event"))
    app._stop_pulse = MagicMock()
    app._btn_send = MagicMock()
    app._btn_stop = MagicMock()
    app._chat_status_lbl = MagicMock()
    app._stream_text_widget = None
    app._stream_meta_label = None
    app._stream_notice_label = None
    app._stream_proposals_host = None
    app._stream_buffer = []
    app._stream_first_chunk = True
    app._stream_max_height = 1
    app._dispatch_ui_event = MagicMock(side_effect=[RuntimeError("stale chat widget"), None])
    app.root = MagicMock()

    app._start_queue_pump()

    assert app._dispatch_ui_event.call_count == 2
    assert app._chat_busy is False
    assert app._chat_cancel is None
    app._btn_send.configure.assert_called_once_with(state=tk.NORMAL)
    app._btn_stop.configure.assert_called_once_with(state=tk.DISABLED)
    assert "Reopen this conversation" in app._chat_status_lbl.configure.call_args.kwargs["text"]
    app.root.after.assert_called_once_with(40, app._start_queue_pump)


@pytest.mark.skipif(not _has_display(), reason="No GUI display available (run under xvfb-run).")
def test_app_startup_navigation_settings_and_clean_shutdown(tmp_path: Path) -> None:
    root = tk.Tk()
    store = CredentialStore(tmp_path, use_system_store=False)
    cm = ConfigManager(tmp_path, credential_store=store)
    mock_gem = MagicMock()
    mock_oll = MagicMock()

    slow_started = threading.Event()

    def slow_generate(**kwargs):
        slow_started.set()
        time.sleep(0.25)
        return GeminiResponse(text="Delayed reply OK", model="gemini-4-hydrogen")

    mock_gem.generate_chat.side_effect = slow_generate
    brain = UltronBrain(cm, gemini_client=mock_gem, ollama_client=mock_oll)

    app = UltronApp(root, data_dir=tmp_path, config_manager=cm, brain=brain)
    try:
        root.update()
        # Visit every single page in the sidebar without errors
        for key, _label in NAV_ITEMS:
            app.show_page(key)
            root.update()

        # Save Gemini key via Settings UI and verify separate storage
        fake_key = "AIzaSyUISAVETEST1234567890abcdefghijkl"
        app.show_page("settings")
        app._var_ai_mode.set("Gemini Online")
        app._var_gemini_key.set(fake_key)
        app._save_settings_clicked()
        root.update()

        assert cm.get_gemini_api_key() == fake_key
        assert fake_key not in (tmp_path / "config.json").read_text(encoding="utf-8")
        assert app._var_gemini_key.get() == ""  # Cleared from input box after saving
        assert "ONLINE" in app._header_title_lbl.cget("text")

        # Send chat message and verify main thread stays responsive while worker runs
        app.show_page("chat")
        app._chat_input.insert("1.0", "Hello ULTRON")
        app._send_chat_message()
        assert app._chat_busy is True

        deadline = time.monotonic() + 3.0
        while app._chat_busy and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)

        assert slow_started.is_set()
        assert app._chat_busy is False
        conv = app.history.get_conversation(app.active_conv_id)
        assert conv is not None
        assert any("Delayed reply OK" in m.content for m in conv.messages)
        assert any(m.provider_badge == "GEMINI ONLINE" for m in conv.messages)

        # Verify dedicated Save Key button and auto-save after successful connection test
        from ultron.gemini_client import ConnectionTestResult

        app.show_page("settings")
        cm.clear_gemini_api_key()
        assert not cm.credentials.has_gemini_api_key()

        new_key = "AIzaSySAVEKEYBTN1234567890abcdefghijkl"
        app._var_gemini_key.set(f'GEMINI_API_KEY="{new_key}"')
        assert app._save_key_only_clicked() is True
        assert cm.get_gemini_api_key() == new_key
        assert app._var_gemini_key.get() == ""

        # Failed connection test must NOT overwrite/save an invalid key
        cm.clear_gemini_api_key()
        bad_key = "AIzaSyBADKEY1234567890abcdefghijklmnop"
        app._var_gemini_key.set(bad_key)
        app._render_gemini_test((ConnectionTestResult(ok=False, message="HTTP 401 Invalid"), bad_key))
        assert not cm.credentials.has_gemini_api_key()

        # Successful connection test auto-saves the tested key
        good_key = "AIzaSyVERIFIED1234567890abcdefghijklmn"
        app._var_gemini_key.set(good_key)
        app._render_gemini_test((ConnectionTestResult(ok=True, message="Connected OK"), good_key))
        assert cm.get_gemini_api_key() == good_key
        assert app._var_gemini_key.get() == ""
    finally:
        app.shutdown()
