"""Sensitive desktop capabilities remain approval-gated."""
from __future__ import annotations

from ultron.action_proposals import extract_proposals
from ultron.pc_power import clipboard_read, read_screen_text, take_screenshot
from ultron.security import PermissionLevel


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
