"""Sensitive desktop capabilities remain approval-gated."""
from __future__ import annotations

import base64
import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ultron.action_proposals import MAX_PROPOSALS_PER_REPLY, extract_proposals
from ultron.actions import open_file
from ultron.desktop_control import (
    capture_screen_attachment,
    click_screen,
    press_key_in_window,
    type_into_window,
)
from ultron.exceptions import ActionSecurityError
from ultron.pc_power import (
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


def test_mouse_click_and_keyboard_typing_require_fresh_action_approval() -> None:
    _, click = extract_proposals(
        '```ultron-action\n{"action":"click_screen","x":125,"y":240}\n```'
    )
    assert len(click) == 1
    assert click[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert click[0].preview == "Single left click at x=125, y=240"
    assert "approval" in click_screen(125, 240, confirmed=False).message.lower()

    _, typing = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"Notepad","text":"Hello"}\n```'
    )
    assert len(typing) == 1
    assert typing[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert "Hello" in typing[0].preview
    assert "approval" in type_into_window("Hello", "Notepad", confirmed=False).message.lower()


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

    _, shell_target = extract_proposals(
        '```ultron-action\n{"action":"type_text","window_title":"Windows Terminal","text":"whoami"}\n```'
    )
    assert shell_target[0].permission == PermissionLevel.DENIED

    _, terminal_enter = extract_proposals(
        '```ultron-action\n{"action":"press_key","window_title":"Command Prompt","key":"enter"}\n```'
    )
    assert terminal_enter[0].permission == PermissionLevel.DENIED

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
