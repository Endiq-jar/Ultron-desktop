"""Comprehensive tests for ULTRON v2.1.0 features:
- Creator identity (Endiq) and automatic prompt migration
- Markdown (.md) and plain-text file access + secret redaction + blocking
- Permission-gated folder/copy/move/write/append operations
- AI-proposed ``ultron-action`` block extraction & validation
- Command router ``read <file>`` handling
- Tk UI smoke check for Endiq branding, attachment staging, Markdown rendering, and proposal cards
"""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path

import pytest

from ultron import (
    APP_CREATOR,
    APP_VERSION,
    DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTION_V21,
)
from ultron.action_proposals import extract_proposals
from ultron.actions import (
    append_text_file,
    copy_file_safe,
    create_folder_safe,
    move_file_safe,
    read_text_file,
    write_text_file,
)
from ultron.app import UltronApp
from ultron.command_router import parse_command
from ultron.config import ConfigManager
from ultron.exceptions import ActionSecurityError
from ultron.gemini_client import GeminiClient
from ultron.markdown_renderer import clean_display_text
from ultron.ollama_client import OllamaClient
from ultron.security import PermissionLevel


def test_creator_identity_and_version() -> None:
    assert APP_CREATOR == "Endiq"
    assert APP_VERSION == "2.6.1"
    assert "Endiq" in DEFAULT_SYSTEM_INSTRUCTION
    assert "ultron-action" in DEFAULT_SYSTEM_INSTRUCTION


def test_config_migrates_previous_default_prompt_but_preserves_custom(tmp_path: Path) -> None:
    # 1. Previous exact v2.0 default prompt upgrades automatically -> v2.2.0
    d1 = tmp_path / "default_old"
    d1.mkdir()
    (d1 / "config.json").write_text(
        json.dumps({"system_instruction": PREVIOUS_DEFAULT_SYSTEM_INSTRUCTION, "require_permission_always": True}),
        encoding="utf-8",
    )
    mgr1 = ConfigManager(data_dir=d1)
    assert "Endiq" in mgr1.config.system_instruction
    assert "INSTANTLY" in mgr1.config.system_instruction
    assert mgr1.config.config_version == 2
    assert mgr1.config.require_permission_always is False
    saved = json.loads((d1 / "config.json").read_text(encoding="utf-8"))
    assert "Endiq" in saved["system_instruction"]
    assert saved["require_permission_always"] is False

    # 2. Previous exact v2.1 default prompt also upgrades cleanly
    d1b = tmp_path / "default_v21"
    d1b.mkdir()
    (d1b / "config.json").write_text(
        json.dumps({"system_instruction": PREVIOUS_DEFAULT_SYSTEM_INSTRUCTION_V21, "require_permission_always": True}),
        encoding="utf-8",
    )
    mgr1b = ConfigManager(data_dir=d1b)
    assert "INSTANTLY" in mgr1b.config.system_instruction
    assert mgr1b.config.require_permission_always is False

    # 3. Custom user prompt must NOT be overwritten; v2 flag stays remembered
    d2 = tmp_path / "custom"
    d2.mkdir()
    custom_prompt = "You are my concise Python coding tutor."
    (d2 / "config.json").write_text(
        json.dumps({"config_version": 2, "system_instruction": custom_prompt, "require_permission_always": True}),
        encoding="utf-8",
    )
    mgr2 = ConfigManager(data_dir=d2)
    assert mgr2.config.system_instruction == custom_prompt
    assert mgr2.config.require_permission_always is True


def test_read_text_file_redacts_secrets_and_blocks_sensitive_and_binary(tmp_path: Path) -> None:
    md_file = tmp_path / "notes.md"
    md_file.write_text("# My Notes\nkey = AIzaSyDUMMYKEY123456789012345678901234\n", encoding="utf-8")
    res = read_text_file(md_file)
    assert res.ok
    assert "# My Notes" in res.data["content"]
    assert "AIzaSyDUMMYKEY" not in res.data["content"]
    assert "[REDACTED" in res.data["content"]

    # Sensitive files blocked unconditionally
    for name in (".env", ".env.local", "private.pem", "cert.pfx", "vault.kdbx", "id_rsa"):
        f = tmp_path / name
        f.write_text("SECRET=123", encoding="utf-8")
        with pytest.raises(ActionSecurityError):
            read_text_file(f)

    # Unsupported binary extension blocked
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(ActionSecurityError):
        read_text_file(exe)


def test_write_and_append_text_file_require_confirmation_and_restrict_extensions(tmp_path: Path) -> None:
    md = tmp_path / "sub" / "plan.md"

    # Unconfirmed MUST NOT write
    r_no = write_text_file(md, "# Hello\n", confirmed=False)
    assert not r_no.ok
    assert not md.exists()

    # Confirmed writes .md cleanly
    r_ok = write_text_file(md, "# Hello\n", confirmed=True)
    assert r_ok.ok
    assert md.read_text(encoding="utf-8") == "# Hello\n"

    # Unconfirmed append MUST NOT modify
    a_no = append_text_file(md, "- Item 1\n", confirmed=False)
    assert not a_no.ok
    assert md.read_text(encoding="utf-8") == "# Hello\n"

    # Confirmed append works cleanly
    a_ok = append_text_file(md, "- Item 1\n", confirmed=True)
    assert a_ok.ok
    assert md.read_text(encoding="utf-8") == "# Hello\n- Item 1\n"

    # Code / executable / env writes blocked unconditionally
    for bad in ("script.py", "run.bat", "tool.exe", ".env"):
        with pytest.raises(ActionSecurityError):
            write_text_file(tmp_path / bad, "x", confirmed=True)


def test_folder_copy_move_require_confirmation_and_prevent_overwrite(tmp_path: Path) -> None:
    new_dir = tmp_path / "reports"
    assert not create_folder_safe(new_dir, confirmed=False).ok
    assert not new_dir.exists()
    assert create_folder_safe(new_dir, confirmed=True).ok
    assert new_dir.is_dir()

    src = tmp_path / "alpha.txt"
    src.write_text("hello", encoding="utf-8")
    dst = new_dir / "alpha.txt"

    assert not copy_file_safe(src, dst, confirmed=False).ok
    assert copy_file_safe(src, dst, confirmed=True).ok
    assert dst.read_text(encoding="utf-8") == "hello"

    # Silent overwrite refused
    assert not copy_file_safe(src, dst, confirmed=True).ok

    moved = tmp_path / "beta.txt"
    assert not move_file_safe(dst, moved, confirmed=False).ok
    assert move_file_safe(dst, moved, confirmed=True).ok
    assert moved.exists() and not dst.exists()

    # Sensitive file transfer blocked
    env_file = tmp_path / ".env"
    env_file.write_text("TOKEN=abc", encoding="utf-8")
    with pytest.raises(ActionSecurityError):
        copy_file_safe(env_file, tmp_path / "copy.txt", confirmed=True)


def test_extract_proposals_validates_tiers_and_handles_malformed_json(tmp_path: Path) -> None:
    target_md = tmp_path / "notes.md"
    reply = (
        "Here is my plan.\n\n"
        "```ultron-action\n"
        + json.dumps({
            "action": "write_md_file",
            "path": str(target_md),
            "content": "# Checklist\n- Test shutdown procedure documentation\n- Format notes nicely\n",
            "reason": "Save checklist markdown note.",
        })
        + "\n```\n\n"
        "```ultron-action\n"
        + json.dumps({"action": "read_text_file", "path": str(tmp_path / ".env")})
        + "\n```\n\n"
        "```ultron-action\n"
        + json.dumps({"action": "run_command", "command": "powershell -Command Get-Process"})
        + "\n```\n\n"
        "```ultron-action\n"
        + json.dumps({"action": "unknown_danger_op"})
        + "\n```\n\n"
        "```ultron-action\n{not valid json\n```\n"
    )

    clean, props = extract_proposals(reply)
    assert "Here is my plan." in clean
    assert "{not valid json" in clean  # malformed block preserved safely as prose
    assert len(props) == 4

    # Must NEVER auto-execute
    assert not target_md.exists()

    assert props[0].action == "write_md_file"
    assert props[0].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert props[0].executor is not None
    # Refuses unconfirmed even if called with False
    assert not props[0].executor(False).ok
    assert not target_md.exists()
    # Runs once explicitly confirmed
    assert props[0].executor(True).ok
    assert target_md.exists()

    assert props[1].permission == PermissionLevel.DENIED
    assert props[1].executor is None

    assert props[2].permission == PermissionLevel.DENIED
    assert props[2].executor is None

    assert props[3].permission == PermissionLevel.DENIED
    assert props[3].executor is None


def test_command_router_read_text_command() -> None:
    plan_ok = parse_command("read README.md")
    assert plan_ok.intent == "read_text_file"
    assert plan_ok.permission == PermissionLevel.SAFE

    plan_denied = parse_command("read .env")
    assert plan_denied.permission == PermissionLevel.DENIED
    assert plan_denied.executor is None


def test_ui_v22_instant_safe_vs_risky_button_and_delta_stream(tmp_path: Path) -> None:
    data_dir = tmp_path / "app_data"
    data_dir.mkdir()
    sample_md = tmp_path / "demo.md"
    sample_md.write_text("# Demo Note\nSome **bold** text — ready.\n", encoding="utf-8")
    risky_md = tmp_path / "created_later.md"

    root = tk.Tk()
    root.withdraw()
    app = UltronApp(root, data_dir=data_dir)
    try:
        # v2.2.0 default: SAFE runs instantly (False), buttons only for risky tasks
        assert app._var_require_permission.get() is False

        # Stage Markdown attachment
        app._stage_attachment_from_path(str(sample_md))
        assert app._attached_file is not None
        assert app._attached_file["name"] == "demo.md"
        app._clear_attachment()
        assert app._attached_file is None

        # Flicker-free streaming delta append preserves earlier text
        stream_w, _m, _n, _h = app._append_message_bubble(role="assistant", content="Thinking...")
        app._stream_text_widget = stream_w
        app._stream_first_chunk = True
        app._stream_max_height = 1
        app._stream_buffer = []
        app._on_chat_chunk("Hello — ")
        app._on_chat_chunk("Endiq!\r\nSecond line.")
        assert stream_w.get("1.0", "end-1c") == "Hello — Endiq!\nSecond line."
        assert "\r" not in stream_w.get("1.0", "end-1c")
        app._stream_text_widget = None

        # Render live proposals: 1 SAFE (auto-runs instantly, no buttons), 1 RISKY (button shown, not run), 1 DENIED
        proposal_reply = (
            "## Summary\nCreated by **Endiq** with `ultron-action` safety — clean UTF-8.\n\n"
            "```ultron-action\n"
            + json.dumps({"action": "read_text_file", "path": str(sample_md), "reason": "Preview demo.md"})
            + "\n```\n\n"
            "```ultron-action\n"
            + json.dumps({"action": "write_md_file", "path": str(risky_md), "content": "# Hi\n", "reason": "Write file"})
            + "\n```\n\n"
            "```ultron-action\n"
            + json.dumps({"action": "read_text_file", "path": str(tmp_path / ".env"), "reason": "Blocked test"})
            + "\n```"
        )
        txt_w, _meta, _notice, host_w = app._append_message_bubble(
            role="assistant",
            content=proposal_reply,
            provider_badge="GEMINI ONLINE",
            model="gemini-4-hydrogen",
        )
        rendered_text = txt_w.get("1.0", "end-1c")
        assert "Summary" in rendered_text
        assert "—" in rendered_text
        assert "read_text_file" not in rendered_text
        assert '"action"' not in rendered_text
        assert "md_h2" in txt_w.tag_names("1.0")
        assert txt_w.tag_ranges("md_bold")
        assert txt_w.tag_ranges("md_inline_code")
        assert len(host_w.winfo_children()) == 3

        # Re-populate live=True: SAFE task triggers worker automatically; RISKY file MUST NOT be created yet
        _, live_props = extract_proposals(proposal_reply)
        live_host = tk.Frame(root)
        app._populate_proposal_cards(live_host, live_props, is_live=True)
        # Wait briefly for background read worker to enqueue completion
        import time
        deadline = time.time() + 2.0
        while time.time() < deadline and app._ui_queue.empty():
            time.sleep(0.02)
        assert not app._ui_queue.empty()
        evt, payload = app._ui_queue.get_nowait()
        assert evt == "proposal_done"
        assert payload[4] is True   # ok == True
        assert payload[6] is True   # auto_executed == True
        assert "Demo Note" in payload[5]
        # Risky file must NOT exist because user has not clicked Approve & Run!
        assert not risky_md.exists()

        app.show_page("about")
        app.show_page("settings")
        root.update_idletasks()
    finally:
        app.shutdown()


def test_streaming_utf8_decoding_prevents_mojibake(monkeypatch: pytest.MonkeyPatch) -> None:
    assert clean_display_text("a\r\nb\x00\ufeff\u200bc") == "a\nbc"

    class FakeResp:
        ok = True
        status_code = 200
        encoding = "ISO-8859-1"  # Simulate missing charset header defaulting to Latin-1

        def __init__(self, raw_lines: list[bytes]) -> None:
            self._lines = raw_lines

        def iter_lines(self, decode_unicode: bool = False):
            assert decode_unicode is False
            return iter(self._lines)

        def close(self) -> None:
            pass

    # Gemini SSE line with UTF-8 em-dash and curly quote
    gem_payload = json.dumps({
        "candidates": [{"content": {"parts": [{"text": "Creator — Endiq’s ULTRON"}]}}]
    }).encode("utf-8")
    gem = GeminiClient()
    monkeypatch.setattr(gem._session, "post", lambda *a, **k: FakeResp([b"data: " + gem_payload]))
    chunks: list[str] = []
    res_g = gem._stream_generate(
        api_key="test-key",
        model_id="gemini-4-hydrogen",
        payload={"contents": []},
        timeout=10,
        on_chunk=chunks.append,
        cancel_event=None,
    )
    assert res_g.text == "Creator — Endiq’s ULTRON"
    assert "â€”" not in res_g.text

    # Ollama NDJSON line with UTF-8 em-dash
    oll_line = json.dumps({"message": {"content": "Local — ready!"}, "done": True}).encode("utf-8")
    oll = OllamaClient()
    monkeypatch.setattr(oll._session, "post", lambda *a, **k: FakeResp([oll_line]))
    res_o = oll._stream_chat(
        endpoint="http://localhost:11434/api/chat",
        model_name="llama3.2",
        payload={},
        timeout=10,
        on_chunk=lambda _c: None,
        cancel_event=None,
    )
    assert res_o.text == "Local — ready!"
    assert "â€”" not in res_o.text
