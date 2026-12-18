"""Regression tests for ULTRON v2.6.1: XML <ultron-action> bugfix & cross-module hardening."""

from __future__ import annotations

import json
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ultron import APP_VERSION
from ultron.action_proposals import extract_proposals, strip_action_blocks_for_stream
from ultron.brain import BADGE_GEMINI, BrainResponse
from ultron.coding_agent import run_claude_code
from ultron.exceptions import ProviderError
from ultron.file_io import detect_downloadable_artifacts
from ultron.markdown_renderer import render_markdown_into_text
from ultron.openrouter_client import OpenRouterClient
from ultron.security import PermissionLevel


def test_xml_and_variant_ultron_action_formats() -> None:
    assert APP_VERSION == "2.6.1"

    cases = [
        '<ultron-action>\n{"action": "pc_status"}\n</ultron-action>',
        '<ultron-action>{"action": "pc_status"}</ultron-action>',
        '~~~ultron-action\n{"action": "pc_status"}\n~~~',
        '<ultron_action>\n{"action": "pc_status",}\n</ultron_action>',
        '```\n<ultron-action>\n{"action": "pc_status"}\n</ultron-action>\n```',
        'Here you go:\n<ultron-action>\n{"action": "pc_status"}',
    ]
    for raw in cases:
        clean, props = extract_proposals(raw)
        assert len(props) == 1, f"Failed to parse: {raw!r}"
        assert props[0].action == "pc_status"
        assert props[0].permission == PermissionLevel.SAFE
        assert "ultron-action" not in clean.lower()
        assert "ultron_action" not in clean.lower()
        assert "```" not in clean


def test_stream_hiding_and_artifact_exclusion() -> None:
    assert strip_action_blocks_for_stream('Checking...\n<ultron-action>\n{"action": "pc') == "Checking...\n\nPreparing action..."
    assert strip_action_blocks_for_stream('<ultron-action>\n{"action": "pc_status"}\n</ultron-action>') == "Preparing action..."
    assert strip_action_blocks_for_stream("Hello world!") == "Hello world!"

    wrapped = '```xml\n<ultron-action>\n{"action": "pc_status"}\n</ultron-action>\n```'
    assert detect_downloadable_artifacts(wrapped) == []
    assert detect_downloadable_artifacts('```ultron_action\n{"action": "pc_status"}\n```') == []


def test_openrouter_list_content_and_claude_guards() -> None:
    client = OpenRouterClient()
    fake_resp = MagicMock()
    fake_resp.ok = True
    fake_resp.status_code = 200
    fake_resp.encoding = "utf-8"
    fake_resp.json.return_value = {
        "model": "openrouter/free",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": [{"type": "text", "text": "Part A"}, {"type": "text", "text": "Part B"}]},
            }
        ],
    }
    with patch.object(client._session, "post", return_value=fake_resp):
        res = client.generate_chat(
            api_key="sk-or-dummy-123456",
            model="openrouter/free",
            messages=[{"role": "user", "content": "hi"}],
            stream=False,
        )
    assert res.text == "Part A\nPart B"

    # Claude streaming/empty/non-JSON guards
    with pytest.raises(ProviderError, match="empty"):
        with patch("ultron.coding_agent.shutil.which", return_value=None):
            run_claude_code(openrouter_api_key="sk-or-dummy-123456", messages=[{"role": "system", "content": "sys only"}])

    bad_json = MagicMock(ok=True, status_code=200, encoding="utf-8")
    bad_json.json.side_effect = ValueError("not json")
    with patch("ultron.coding_agent.shutil.which", return_value=None), patch("ultron.coding_agent.requests.post", return_value=bad_json):
        with pytest.raises(ProviderError, match="invalid JSON"):
            run_claude_code(openrouter_api_key="sk-or-dummy-123456", messages=[{"role": "user", "content": "code"}])


def test_ui_tilde_fence_and_xml_pc_status_end_to_end(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        # 1. Markdown tilde fences hide raw ~~~ lines
        t = tk.Text(root)
        render_markdown_into_text(t, "~~~python\nprint(1)\n~~~")
        rendered = t.get("1.0", "end-1c")
        assert "~~~" not in rendered and "print(1)" in rendered

        # 2. Live streaming + done of XML <ultron-action>{"action": "pc_status"}</ultron-action>
        from ultron.app import UltronApp

        app = UltronApp(root, data_dir=tmp_path)
        app.show_page("chat")
        txt_w, meta_w, notice_w, host_w = app._append_message_bubble(role="assistant", content="Thinking...", provider_badge="")
        app._stream_buffer = []
        app._stream_first_chunk = True
        app._stream_max_height = 1
        app._stream_text_widget = txt_w
        app._stream_meta_label = meta_w
        app._stream_notice_label = notice_w
        app._stream_proposals_host = host_w

        app._on_chat_chunk("<ultron-action>\n")
        assert "<ultron-action>" not in txt_w.get("1.0", "end-1c")

        from ultron.actions import ActionResult

        full = '<ultron-action>\n{"action": "pc_status"}\n</ultron-action>'
        app._on_chat_chunk('{"action": "pc_status"}\n</ultron-action>')
        # Keep the integration test deterministic: it checks proposal routing and UI
        # completion, not host-specific hardware metric collection latency.
        with patch(
            "ultron.action_proposals.get_pc_status_report",
            return_value=ActionResult(ok=True, message="Mocked read-only PC status."),
        ):
            app._on_chat_done((
                app.active_conv_id,
                BrainResponse(text=full, provider="gemini", provider_badge=BADGE_GEMINI, model="gemini-4-hydrogen"),
            ))
            final_bubble = txt_w.get("1.0", "end-1c")
            assert "<ultron-action>" not in final_bubble
            assert "Running safe action" in final_bubble

            # Wait for the worker callback and pump the Tk event queue.
            deadline = time.time() + 4.0
            saw_done = False
            while time.time() < deadline:
                while not app._ui_queue.empty():
                    ev, pl = app._ui_queue.get_nowait()
                    app._dispatch_ui_event(ev, pl)
                    if ev == "proposal_done":
                        saw_done = True
                root.update()
                if saw_done:
                    break
                time.sleep(0.05)
        assert saw_done, "pc_status safe action did not auto-execute!"
        assert len(host_w.winfo_children()) >= 1
    finally:
        root.destroy()
