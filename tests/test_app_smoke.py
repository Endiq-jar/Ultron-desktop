"""Headless/Xvfb UI smoke tests verifying startup, navigation, settings save, responsiveness, and shutdown."""

from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ultron.app import NAV_ITEMS, UltronApp
from ultron.brain import UltronBrain
from ultron.config import ConfigManager
from ultron.credentials import CredentialStore
from ultron.gemini_client import GeminiResponse


def _has_display() -> bool:
    if os.name == "nt":
        return True
    return bool(os.environ.get("DISPLAY"))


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
