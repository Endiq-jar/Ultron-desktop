"""Sensitive desktop capabilities remain approval-gated."""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ultron import desktop_control
from ultron.action_proposals import MAX_PROPOSALS_PER_REPLY, extract_proposals
from ultron.actions import open_file
from ultron.consent_actions import write_any_text_file
from ultron.desktop_control import (
    capture_screen_attachment,
    click_screen,
    press_key_in_window,
    type_into_window,
)
from ultron.exceptions import ActionSecurityError
from ultron.pc_power import (
    clipboard_copy,
    clipboard_read,
    play_video,
    read_screen_text,
    take_screenshot,
)
from ultron.security import PermissionLevel


def test_open_file_only_auto_opens_passive_document_and_media_types(tmp_path) -> None:
    safe_path = tmp_path / "notes.txt"
    safe_json = json.dumps({"action": "open_file", "path": str(safe_path)})
    _, safe_proposals = extract_proposals(f"```ultron-action\n{safe_json}\n```")
    assert len(safe_proposals) == 1
    assert safe_proposals[0].permission == PermissionLevel.SAFE

    executable_path = tmp_path / "installer.exe"
    active_json = json.dumps({"action": "open_file", "path": str(executable_path)})
    _, active_proposals = extract_proposals(f"```ultron-action\n{active_json}\n```")
    assert len(active_proposals) == 1
    assert active_proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "active content" in active_proposals[0].reason.lower()
    assert active_proposals[0].executor is not None
    assert not active_proposals[0].executor(False).ok


def test_open_file_handler_enforces_active_content_approval(tmp_path, monkeypatch) -> None:
    executable_path = tmp_path / "installer.exe"
    executable_path.write_bytes(b"not a real executable")
    startfile = MagicMock()
    monkeypatch.setattr("ultron.actions.sys.platform", "win32")
    monkeypatch.setattr("ultron.actions.os.startfile", startfile, raising=False)

    unconfirmed = open_file(executable_path)
    assert not unconfirmed.ok
    assert "approval" in unconfirmed.message.lower()

    confirmed = open_file(executable_path, confirmed=True)
    assert confirmed.ok
    startfile.assert_called_once_with(str(executable_path.resolve()))


def test_downloaded_executables_remain_blocked_for_open_file(tmp_path, monkeypatch) -> None:
    downloads = tmp_path / "Downloads"
    executable_path = downloads / "installer.exe"
    downloads.mkdir()
    executable_path.write_bytes(b"not a real executable")
    monkeypatch.setattr("ultron.action_proposals.get_downloads_directory", lambda: downloads)
    monkeypatch.setattr("ultron.file_io.get_downloads_directory", lambda: downloads)

    payload = json.dumps({"action": "open_file", "path": str(executable_path)})
    _, proposals = extract_proposals(f"```ultron-action\n{payload}\n```")
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.DENIED
    with pytest.raises(ActionSecurityError, match="will not launch"):
        open_file(executable_path, confirmed=True)


def test_play_video_cannot_open_non_video_files(tmp_path, monkeypatch) -> None:
    executable_path = tmp_path / "installer.exe"
    executable_path.write_bytes(b"not a real executable")
    open_mock = MagicMock()
    monkeypatch.setattr("ultron.pc_power.open_file", open_mock)

    result = play_video(path=str(executable_path))
    assert not result.ok
    open_mock.assert_not_called()

    video_json = json.dumps({"action": "play_video", "path": str(executable_path)})
    _, proposals = extract_proposals(f"```ultron-action\n{video_json}\n```")
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.DENIED


def test_clipboard_read_proposal_requires_confirmation() -> None:
    prose, proposals = extract_proposals(
        '''Read my clipboard.

```ultron-action
{"action":"clipboard_read","reason":"Use selected text"}
```'''
    )
    assert prose == "Read my clipboard."
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "private" in proposals[0].reason.lower()


def test_clipboard_reader_refuses_without_explicit_approval() -> None:
    result = clipboard_read(confirmed=False)
    assert not result.ok
    assert "approval" in result.message.lower()


@pytest.mark.parametrize("payload", [
    {"action": "clipboard_copy"},
    {"action": "clipboard_copy", "text": ""},
    {"action": "clipboard_copy", "text": "   "},
])
def test_clipboard_copy_rejects_missing_or_empty_text(payload: dict[str, str]) -> None:
    _, proposals = extract_proposals(f"```ultron-action\n{json.dumps(payload)}\n```")
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.DENIED
    assert proposals[0].executor is None
    assert "non-empty" in proposals[0].reason.lower()


def test_clipboard_copy_requires_explicit_text_and_enforces_size_limit() -> None:
    result = clipboard_copy("")
    assert not result.ok
    assert "non-empty" in result.message.lower()
    too_long = clipboard_copy("x" * 32_769)
    assert not too_long.ok
    assert "32,768" in too_long.message

    _, valid = extract_proposals(
        '```ultron-action\n{"action":"clipboard_copy","text":"Paste this"}\n```'
    )
    assert len(valid) == 1
    assert valid[0].permission == PermissionLevel.SAFE
    assert valid[0].preview == "Paste this"


def test_save_file_proposal_writes_to_downloads_only_after_approval(tmp_path: Path, monkeypatch) -> None:
    downloads = tmp_path / "Downloads"
    monkeypatch.setattr("ultron.consent_actions.get_downloads_directory", lambda: downloads)
    payload = {
        "action": "save_file",
        "filename": "TurtleLauncher_Info.txt",
        "content": "TurtleLauncher notes, created through ULTRON's save action.",
        "folder": "downloads",
    }
    _, proposals = extract_proposals(f"```ultron-action\n{json.dumps(payload)}\n```")

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal.executor is not None
    assert not downloads.exists()
    assert not proposal.executor(False).ok
    assert not downloads.exists()

    result = proposal.executor(True)
    saved = downloads / "TurtleLauncher_Info.txt"
    assert result.ok
    assert saved.read_text(encoding="utf-8") == payload["content"]
    assert result.data["path"] == str(saved)


def test_write_any_file_permission_error_suggests_writable_user_location(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "protected" / "notes.txt"

    def denied_write(_self, _data, *args, **kwargs):
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "write_text", denied_write)
    result = write_any_text_file(target, "notes", confirmed=True)

    assert not result.ok
    assert "Permission denied" in result.message
    assert "Downloads or Documents" in result.message
    assert "Save As" in result.message


def test_screen_ocr_is_confirmation_gated() -> None:
    prose, proposals = extract_proposals(
        'Read my screen.\n\n```ultron-action\n{"action":"read_screen_text"}\n```'
    )
    assert "Read my screen" in prose
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    result = read_screen_text(confirmed=False)
    assert not result.ok
    assert "approval" in result.message.lower()


def test_screenshot_capture_requires_confirmation() -> None:
    _, proposals = extract_proposals(
        '```ultron-action\n{"action":"take_screenshot"}\n```'
    )
    assert len(proposals) == 1
    assert proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    result = take_screenshot(confirmed=False)
    assert not result.ok
    assert "approval" in result.message.lower()


def test_shared_screen_frame_is_in_memory_only(monkeypatch) -> None:
    class FakeImage:
        def thumbnail(self, _size) -> None:
            pass

        def save(self, output, *, format, optimize) -> None:
            assert format == "PNG"
            assert optimize is True
            output.write(b"fake PNG image")

        def close(self) -> None:
            pass

    fake_pil = ModuleType("PIL")
    fake_pil.ImageGrab = SimpleNamespace(grab=FakeImage)
    monkeypatch.setitem(sys.modules, "PIL", fake_pil)

    frame = capture_screen_attachment()
    assert frame.name == "current-screen.png"
    assert frame.kind == "image"
    assert frame.path == ""
    assert base64.b64decode(frame.base64_data) == b"fake PNG image"


def test_mouse_click_requires_approval_but_explicit_target_typing_can_run_live() -> None:
    _, click = extract_proposals(
        '```ultron-action\n{"action":"click_screen","x":125,"y":240}\n```'
    )
    assert len(click) == 1
    assert click[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert click[0].preview == "Single left click at x=125, y=240"
    assert "approval" in click_screen(125, 240, confirmed=False).message.lower()

    _, typing = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"Untitled - Notepad","text":"Hello"}\n```',
        user_request="Open Notepad and write Hello.",
    )
    assert len(typing) == 1
    assert typing[0].permission == PermissionLevel.SAFE
    assert typing[0].title == "Write Text in Notepad"
    assert "genuine Windows Notepad process" in typing[0].reason
    assert "Hello" in typing[0].preview
    assert "approval" in type_into_window("Hello", "Notepad", confirmed=False).message.lower()

    notepad_action = '```ultron-action\n{"action":"type_text","window_title":"Untitled - Notepad","text":"Hello"}\n```'
    _, unrequested_notepad = extract_proposals(notepad_action)
    assert unrequested_notepad[0].permission == PermissionLevel.CONFIRMATION_REQUIRED

    action = '```ultron-action\n{"action":"type_text","window_title":"Visual Studio Code","text":"Hello"}\n```'
    _, other_editor = extract_proposals(
        action,
        user_request="Write Hello in Visual Studio Code.",
    )
    assert len(other_editor) == 1
    assert other_editor[0].permission == PermissionLevel.SAFE
    assert "explicitly names this target" in other_editor[0].reason

    _, unrequested_editor = extract_proposals(action)
    assert len(unrequested_editor) == 1
    assert unrequested_editor[0].permission == PermissionLevel.CONFIRMATION_REQUIRED

    _, mismatched_editor = extract_proposals(
        action,
        user_request="Write Hello in Notepad.",
    )
    assert len(mismatched_editor) == 1
    assert mismatched_editor[0].permission == PermissionLevel.CONFIRMATION_REQUIRED

    _, chrome = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"YouTube - Google Chrome","text":"Hello"}\n```',
        user_request="Write Hello in Chrome.",
    )
    assert chrome[0].permission == PermissionLevel.SAFE

    chrome_action = '```ultron-action\n{"action":"type_text","window_title":"Google Chrome","text":"Hello"}\n```'
    _, mismatched_open_app = extract_proposals(
        chrome_action,
        user_request="Open Chrome and type this in Notepad.",
    )
    assert mismatched_open_app[0].permission == PermissionLevel.CONFIRMATION_REQUIRED

    _, negated_editor = extract_proposals(
        action,
        user_request="Do not type in Visual Studio Code.",
    )
    assert len(negated_editor) == 1
    assert negated_editor[0].permission == PermissionLevel.CONFIRMATION_REQUIRED


def test_type_text_explicit_target_phrasings_and_shell_contexts() -> None:
    def proposal_for(request: str, title: str):
        action = json.dumps({"action": "type_text", "window_title": title, "text": "Hello"})
        _, proposals = extract_proposals(
            f"```ultron-action\n{action}\n```",
            user_request=request,
        )
        return proposals[0]

    assert proposal_for("In Chrome, type Hello.", "YouTube - Google Chrome").permission == PermissionLevel.SAFE
    assert proposal_for("Chrome: type Hello.", "Google Chrome").permission == PermissionLevel.SAFE
    assert proposal_for("Open Chrome and type this in the current window.", "Google Chrome").permission == PermissionLevel.SAFE
    assert proposal_for("Fill this form in Chrome.", "Google Chrome").permission == PermissionLevel.SAFE
    assert proposal_for("Use VS Code to input Hello.", "Visual Studio Code").permission == PermissionLevel.SAFE
    terminal_proposal = proposal_for("Type this in the VS Code terminal.", "Visual Studio Code")
    assert terminal_proposal.permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "always requires fresh approval" in terminal_proposal.reason
    assert proposal_for("In the integrated terminal of VS Code, type this.", "Visual Studio Code").permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert proposal_for('Type the phrase "in terminal" in Notepad.', "Notepad").permission == PermissionLevel.SAFE
    assert proposal_for("Write this in Chrome, not the terminal.", "Google Chrome").permission == PermissionLevel.SAFE


def test_explicit_app_type_text_waits_for_target_window(monkeypatch) -> None:
    from ultron import action_proposals

    _, proposals = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"Google Chrome","text":"Hello"}\n```',
        user_request="Open Chrome and type Hello.",
    )
    assert proposals[0].permission == PermissionLevel.SAFE

    calls = []
    monkeypatch.setattr(
        action_proposals,
        "type_into_window",
        lambda *args, **kwargs: calls.append((args, kwargs)) or SimpleNamespace(ok=True, message="Paste sent."),
    )
    assert proposals[0].executor is not None
    proposals[0].executor(True)
    assert calls == [(
        ("Hello", "Google Chrome"),
        {"confirmed": True, "notepad_only": False, "wait_for_window": True, "allow_shell": False},
    )]


def test_terminal_typing_requires_an_explicit_target_and_fresh_approval(monkeypatch) -> None:
    from ultron import action_proposals

    action = '```ultron-action\n{"action":"type_text","window_title":"Windows Terminal","text":"whoami"}\n```'
    _, unrequested = extract_proposals(action)
    assert unrequested[0].permission == PermissionLevel.DENIED

    _, mismatched = extract_proposals(
        action,
        user_request="Type this in PowerShell.",
    )
    assert mismatched[0].permission == PermissionLevel.DENIED

    _, requested = extract_proposals(
        action,
        user_request="Type whoami in the terminal.",
    )
    assert requested[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "will not send Enter/Tab" in requested[0].reason

    calls = []
    monkeypatch.setattr(
        action_proposals,
        "type_into_window",
        lambda *args, **kwargs: calls.append((args, kwargs)) or SimpleNamespace(ok=True, message="Paste sent."),
    )
    assert requested[0].executor is not None
    requested[0].executor(True)
    assert calls == [(
        ("whoami", "Windows Terminal"),
        {"confirmed": True, "notepad_only": False, "wait_for_window": True, "allow_shell": True},
    )]


def test_notepad_open_and_write_action_array_keeps_order_and_verified_target(monkeypatch) -> None:
    from ultron import action_proposals

    exact_text = "Write this exactly — résumé"
    payload = json.dumps([
        {"action": "open_app", "app": "notepad"},
        {"action": "type_text", "window_title": "Notepad", "text": exact_text},
    ], ensure_ascii=False)
    _, proposals = extract_proposals(
        f"```ultron-action\n{payload}\n```",
        user_request="Open Notepad and write this exactly in Notepad.",
    )

    assert [proposal.action for proposal in proposals] == ["open_app", "type_text"]
    assert all(proposal.permission == PermissionLevel.SAFE for proposal in proposals)
    assert proposals[1].title == "Write Text in Notepad"
    assert exact_text in proposals[1].preview

    calls = []
    monkeypatch.setattr(
        action_proposals,
        "type_into_window",
        lambda *args, **kwargs: calls.append((args, kwargs)) or SimpleNamespace(ok=True, message="Paste sent."),
    )
    assert proposals[1].executor is not None
    proposals[1].executor(True)
    assert calls == [
        ((exact_text, "Notepad"), {"confirmed": True, "notepad_only": True, "wait_for_window": False, "allow_shell": False}),
    ]


def test_notepad_path_check_rejects_spoofed_binaries() -> None:
    assert desktop_control._is_trusted_notepad_path(r"C:\Windows\System32\notepad.exe", r"C:\Windows")
    assert desktop_control._is_trusted_notepad_path(
        r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11.0_x64\Notepad\Notepad.exe",
        r"C:\Windows",
    )
    assert not desktop_control._is_trusted_notepad_path(r"C:\Users\Public\notepad.exe", r"C:\Windows")
    assert not desktop_control._is_trusted_notepad_path(
        r"C:\Users\Public\WindowsApps\Microsoft.WindowsNotepad_fake\Notepad\notepad.exe",
        r"C:\Windows",
    )


def test_notepad_store_package_uses_native_program_files_on_32bit_python(monkeypatch) -> None:
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files (x86)")
    monkeypatch.setenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    monkeypatch.setenv("ProgramW6432", r"C:\Program Files")

    assert desktop_control._is_trusted_notepad_path(
        r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11.0_x64\Notepad\Notepad.exe",
        r"C:\Windows",
    )


def test_notepad_window_waits_for_launch_and_verifies_real_process(monkeypatch) -> None:
    focus = MagicMock(side_effect=[ValueError("No visible window matches 'Notepad'."), 123])
    monkeypatch.setattr(desktop_control, "_focus_target_window", focus)
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _seconds: None)
    assert desktop_control._focus_notepad_window(SimpleNamespace(), "Notepad") == 123
    assert focus.call_count == 2

    user32 = SimpleNamespace(GetForegroundWindow=MagicMock(return_value=123))
    monkeypatch.setattr(desktop_control, "_windows_user32", lambda: user32)
    monkeypatch.setattr(desktop_control, "_focus_notepad_window", lambda _user32, _title: 123)
    monkeypatch.setattr(desktop_control, "_is_trusted_notepad_process", lambda _user32, _hwnd: False)
    clipboard = MagicMock(return_value=True)
    monkeypatch.setattr(desktop_control, "_set_clipboard_unicode_text", clipboard)

    result = type_into_window("Hello", "Notepad", confirmed=True, notepad_only=True)
    assert not result.ok
    assert "genuine Windows Notepad" in result.message
    clipboard.assert_not_called()


def test_requested_app_waits_briefly_for_window_after_launch(monkeypatch) -> None:
    focus = MagicMock(side_effect=[ValueError("No visible window matches 'Google Chrome'."), 456])
    monkeypatch.setattr(desktop_control, "_focus_target_window", focus)
    monkeypatch.setattr(desktop_control.time, "sleep", lambda _seconds: None)

    assert desktop_control._focus_window_when_visible(SimpleNamespace(), "Google Chrome") == 456
    assert focus.call_count == 2


def test_terminal_process_path_allowlist_rejects_browser_spoof_titles() -> None:
    assert desktop_control._is_known_terminal_image_path(r"C:\Windows\System32\WindowsTerminal.exe")
    assert desktop_control._is_known_terminal_image_path(r"C:\Program Files\PowerShell\7\pwsh.exe")
    assert desktop_control._is_known_terminal_image_path(r"C:\Tools\WezTerm-gui.exe")
    assert desktop_control._is_known_terminal_image_path(r"C:\Tools\Cmder.exe")
    assert not desktop_control._is_known_terminal_image_path(r"C:\Tools\cmd-helper.exe")
    assert not desktop_control._is_known_terminal_image_path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def test_terminal_paste_requires_approved_shell_flag_and_never_sends_enter(monkeypatch) -> None:
    user32 = SimpleNamespace(GetForegroundWindow=MagicMock(return_value=123))
    focus = MagicMock(return_value=123)
    clipboard = MagicMock(return_value=True)
    send = MagicMock(return_value=True)
    monkeypatch.setattr(desktop_control, "_windows_user32", lambda: user32)
    monkeypatch.setattr(desktop_control, "_focus_target_window", focus)
    monkeypatch.setattr(desktop_control, "_set_clipboard_unicode_text", clipboard)
    monkeypatch.setattr(desktop_control, "_send_keyboard_events", send)
    terminal_process = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(desktop_control, "_is_terminal_process", terminal_process)

    blocked = type_into_window("whoami", "Windows Terminal", confirmed=True)
    assert not blocked.ok
    assert "shell" in blocked.message.lower()
    focus.assert_not_called()
    clipboard.assert_not_called()

    spoofed = type_into_window(
        "whoami",
        "Windows Terminal",
        confirmed=True,
        allow_shell=True,
    )
    assert not spoofed.ok
    assert "not a recognized terminal" in spoofed.message.lower()
    clipboard.assert_not_called()

    pasted = type_into_window(
        "whoami",
        "Windows Terminal",
        confirmed=True,
        allow_shell=True,
    )
    assert pasted.ok
    keys = [event[0] for event in send.call_args.args[1]]
    assert keys == [0x11, 0x56, 0x56, 0x11]
    assert 0x0D not in keys


def test_type_text_pastes_literal_text_through_clipboard_after_approval(monkeypatch) -> None:
    user32 = SimpleNamespace(GetForegroundWindow=MagicMock(return_value=123))
    focus = MagicMock(return_value=123)
    clipboard = MagicMock(return_value=True)
    send = MagicMock(return_value=True)
    monkeypatch.setattr(desktop_control, "_windows_user32", lambda: user32)
    monkeypatch.setattr(desktop_control, "_focus_target_window", focus)
    monkeypatch.setattr(desktop_control, "_set_clipboard_unicode_text", clipboard)
    monkeypatch.setattr(desktop_control, "_send_keyboard_events", send)

    result = type_into_window("TurtleLauncher — résumé", "Notepad", confirmed=True)

    assert result.ok
    assert "Sent Ctrl+V" in result.message
    assert "not read back" in result.message
    focus.assert_called_once_with(user32, "Notepad")
    clipboard.assert_called_once_with("TurtleLauncher — résumé", 123)
    send.assert_called_once_with(user32, [
        (0x11, 0, 0),
        (0x56, 0, 0),
        (0x56, 0, 0x0002),
        (0x11, 0, 0x0002),
    ])


def test_unicode_clipboard_writer_builds_cf_unicode_text(monkeypatch) -> None:
    import ctypes

    text = "TurtleLauncher — résumé"
    payload = (text + "\0").encode("utf-16-le")
    memory = ctypes.create_string_buffer(len(payload))
    handle = ctypes.cast(memory, ctypes.c_void_p)
    user32 = SimpleNamespace(
        OpenClipboard=MagicMock(return_value=1),
        EmptyClipboard=MagicMock(return_value=1),
        SetClipboardData=MagicMock(return_value=handle),
        CloseClipboard=MagicMock(return_value=1),
    )
    kernel32 = SimpleNamespace(
        GlobalAlloc=MagicMock(return_value=handle),
        GlobalLock=MagicMock(return_value=ctypes.addressof(memory)),
        GlobalUnlock=MagicMock(return_value=0),
        GlobalFree=MagicMock(return_value=None),
    )
    monkeypatch.setattr(
        desktop_control.ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )

    assert desktop_control._set_clipboard_unicode_text(text, 456)
    assert ctypes.string_at(ctypes.addressof(memory), len(payload)) == payload
    user32.OpenClipboard.assert_called_once_with(456)
    user32.SetClipboardData.assert_called_once_with(13, handle)
    user32.CloseClipboard.assert_called_once_with()
    kernel32.GlobalFree.assert_not_called()


def test_type_text_reports_partial_paste_and_releases_keys(monkeypatch) -> None:
    user32 = SimpleNamespace(GetForegroundWindow=MagicMock(return_value=123))
    send = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(desktop_control, "_windows_user32", lambda: user32)
    monkeypatch.setattr(desktop_control, "_focus_target_window", lambda _user32, _title: 123)
    monkeypatch.setattr(desktop_control, "_set_clipboard_unicode_text", lambda _text, _owner: True)
    monkeypatch.setattr(desktop_control, "_send_keyboard_events", send)

    result = type_into_window("Hello", "Notepad", confirmed=True)

    assert not result.ok
    assert "insertion is unconfirmed" in result.message
    assert send.call_count == 2
    assert send.call_args_list[1].args[1] == [(0x56, 0, 0x0002), (0x11, 0, 0x0002)]


def test_enter_and_tab_keys_are_individually_confirmation_gated() -> None:
    for key in ("enter", "tab"):
        _, proposals = extract_proposals(
            f'```ultron-action\n{{"action":"press_key","window_title":"Notepad","key":"{key}"}}\n```'
        )
        assert len(proposals) == 1
        assert proposals[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
        assert key.title() in proposals[0].preview
        result = press_key_in_window(key, "Notepad", confirmed=False)
        assert not result.ok
        assert "approval" in result.message.lower()


def test_many_clicks_fit_the_bounded_per_reply_proposal_budget() -> None:
    actions = [{"action": "click_screen", "x": index, "y": index} for index in range(MAX_PROPOSALS_PER_REPLY)]
    _, proposals = extract_proposals(f"```ultron-action\n{json.dumps(actions)}\n```")
    assert len(proposals) == MAX_PROPOSALS_PER_REPLY == 30
    assert all(item.permission == PermissionLevel.CONFIRMATION_REQUIRED for item in proposals)


def test_click_and_type_reject_invalid_or_shell_targets() -> None:
    _, bad_coordinate = extract_proposals(
        '```ultron-action\n{"action":"click_screen","x":true,"y":1}\n```'
    )
    assert bad_coordinate[0].permission == PermissionLevel.DENIED

    _, missing_window = extract_proposals(
        '```ultron-action\n{"action":"type_text","text":"Hello"}\n```'
    )
    assert missing_window[0].permission == PermissionLevel.DENIED

    for shell_title in ("Windows Terminal", "WezTerm", "Ubuntu"):
        _, shell_target = extract_proposals(
            '```ultron-action\n'
            f'{{"action":"type_text","window_title":{json.dumps(shell_title)},"text":"whoami"}}\n'
            '```',
        )
        assert shell_target[0].permission == PermissionLevel.DENIED

    _, browser_title_with_shell_word = extract_proposals(
        '```ultron-action\n'
        '{"action":"type_text","window_title":"Ubuntu - Google Chrome","text":"Hello"}\n'
        '```',
        user_request="Write Hello in Chrome.",
    )
    assert browser_title_with_shell_word[0].permission == PermissionLevel.SAFE

    _, terminal_enter = extract_proposals(
        '```ultron-action\n{"action":"press_key","window_title":"Command Prompt","key":"enter"}\n```'
    )
    assert terminal_enter[0].permission == PermissionLevel.DENIED

    _, integrated_terminal_enter = extract_proposals(
        '```ultron-action\n{"action":"press_key","window_title":"Visual Studio Code","key":"enter"}\n```',
        user_request="Press Enter in the VS Code terminal.",
    )
    assert integrated_terminal_enter[0].permission == PermissionLevel.DENIED

    _, invalid_key = extract_proposals(
        '```ultron-action\n{"action":"press_key","window_title":"Notepad","key":"escape"}\n```'
    )
    assert invalid_key[0].permission == PermissionLevel.DENIED

    _, multiline = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"Notepad","text":"line 1\\nline 2"}\n```'
    )
    assert multiline[0].permission == PermissionLevel.DENIED


def test_web_page_read_proposal_checks_url_and_labels_external_text_untrusted(monkeypatch) -> None:
    _, blocked = extract_proposals(
        '```ultron-action\n{"action":"read_web_page","url":"http://127.0.0.1/admin"}\n```'
    )
    assert blocked[0].permission == PermissionLevel.DENIED
    import ultron.action_proposals as proposals_module

    real_validator = proposals_module._validate_public_http_url
    monkeypatch.setattr(proposals_module, "_validate_public_http_url", lambda _url: None)
    _, allowed = extract_proposals(
        '```ultron-action\n{"action":"read_web_page","url":"https://example.org"}\n```'
    )
    assert allowed[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "untrusted" in allowed[0].reason.lower()

    monkeypatch.setattr(proposals_module, "_validate_public_http_url", real_validator)
    _, denied_browser = extract_proposals(
        '```ultron-action\n{"action":"browser_dom_read","url":"http://127.0.0.1/"}\n```'
    )
    monkeypatch.setattr(proposals_module, "_validate_public_http_url", lambda _url: None)
    assert denied_browser[0].permission == PermissionLevel.DENIED
    _, browser = extract_proposals(
        '```ultron-action\n{"action":"browser_dom_read","url":"https://example.org","follow_link_text":"Documentation"}\n```'
    )
    assert browser[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "Documentation" in browser[0].preview
    _, disclosure = extract_proposals(
        '```ultron-action\n{"action":"browser_dom_read","url":"https://example.org","disclosure_text":"Details"}\n```'
    )
    assert disclosure[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "Details" in disclosure[0].preview
