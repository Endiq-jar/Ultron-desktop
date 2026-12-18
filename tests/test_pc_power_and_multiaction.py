"""Tests for ULTRON v2.4.0: PC power actions, cleanup safety, and multi-action execution."""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import pytest

from ultron import (
    APP_VERSION,
    DEFAULT_SYSTEM_INSTRUCTION,
    PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS,
)
from ultron.action_proposals import MAX_PROPOSALS_PER_REPLY, extract_proposals
from ultron.actions import ActionResult
from ultron.command_router import parse_command
from ultron.config import ConfigManager
from ultron.exceptions import ActionSecurityError
from ultron.pc_power import (
    analyze_cleanup,
    clean_temp_files,
    close_app,
    delete_to_recycle_bin,
    empty_recycle_bin,
    flush_dns,
    list_folder,
    play_video,
    power_action,
    resolve_settings_page,
    search_web,
)
from ultron.security import PermissionLevel


def test_version_and_prompt_migration(tmp_path: Path) -> None:
    assert APP_VERSION == "2.6.1"
    assert len(PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS) >= 3

    # Old v2.2/v2.3 default prompt upgrades cleanly
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"config_version": 2, "system_instruction": PREVIOUS_DEFAULT_SYSTEM_INSTRUCTIONS[-1]}),
        encoding="utf-8",
    )
    mgr = ConfigManager(data_dir=tmp_path)
    assert mgr.config.system_instruction == DEFAULT_SYSTEM_INSTRUCTION

    # Custom user prompt is preserved untouched
    custom = "My custom Endiq assistant prompt."
    cfg_path.write_text(json.dumps({"config_version": 2, "system_instruction": custom}), encoding="utf-8")
    mgr2 = ConfigManager(data_dir=tmp_path)
    assert mgr2.config.system_instruction == custom


def test_multi_action_extraction_formats() -> None:
    # 1. JSON array inside single block
    md_arr = (
        "Sure! Opening a video and raising volume.\n\n"
        "```ultron-action\n"
        '[{"action": "play_video", "query": "lofi"}, {"action": "volume_control", "command": "up", "steps": 6}]\n'
        "```\n"
    )
    prose, props = extract_proposals(md_arr)
    assert "Opening a video" in prose
    assert len(props) == 2
    assert props[0].action == "play_video"
    assert props[0].permission == PermissionLevel.SAFE
    assert props[1].action == "volume_control"
    assert props[1].permission == PermissionLevel.SAFE

    # 2. Wrapper {"steps": [...]}
    md_wrap = (
        "```ultron-action\n"
        '{"steps": [{"action": "open_settings_page", "page": "storage"}, {"action": "analyze_cleanup"}]}\n'
        "```"
    )
    _, props_w = extract_proposals(md_wrap)
    assert len(props_w) == 2
    assert props_w[0].action == "open_settings_page"
    assert "ms-settings:storagesense" in props_w[0].preview
    assert props_w[1].action == "analyze_cleanup"

    # 3. Multiple separate blocks + mixed SAFE & RISKY (no false-positive global denial!)
    md_multi = (
        "```ultron-action\n"
        '{"action": "open_settings_page", "page": "storage sense"}\n'
        "```\n"
        "```ultron-action\n"
        '{"action": "clean_temp_files"}\n'
        "```\n"
        "```ultron-action\n"
        '{"action": "empty_recycle_bin"}\n'
        "```\n"
        "```ultron-action\n"
        '{"action": "power_action", "kind": "shutdown"}\n'
        "```"
    )
    _, props_m = extract_proposals(md_multi)
    assert len(props_m) == 4
    assert props_m[0].permission == PermissionLevel.SAFE
    assert props_m[1].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert props_m[2].permission == PermissionLevel.CONFIRMATION_REQUIRED
    assert props_m[3].permission == PermissionLevel.CONFIRMATION_REQUIRED

    # 4. Runaway cap enforcement
    big_arr = json.dumps([{"action": "pc_status"} for _ in range(MAX_PROPOSALS_PER_REPLY + 8)])
    _, props_cap = extract_proposals(f"```ultron-action\n{big_arr}\n```")
    assert len(props_cap) == MAX_PROPOSALS_PER_REPLY


def test_settings_page_resolution_and_blocking() -> None:
    assert resolve_settings_page("storage") == ("Storage", "ms-settings:storagesense")
    assert resolve_settings_page("storage page for cleanup") is not None
    assert resolve_settings_page("storage page for cleanup")[1] == "ms-settings:storagesense"  # type: ignore[index]
    assert resolve_settings_page("wifi")[1] == "ms-settings:network-wifi"  # type: ignore[index]
    assert resolve_settings_page("windows_update")[1] == "ms-settings:windowsupdate"  # type: ignore[index]
    assert resolve_settings_page("ms-settings:storagesense") is not None
    assert resolve_settings_page("ms-settings:evil-arbitrary-uri") is None
    assert resolve_settings_page("nonexistent_xyz_page") is None

    _, props = extract_proposals('```ultron-action\n{"action": "open_settings_page", "page": "ms-settings:evil"}\n```')
    assert props[0].permission == PermissionLevel.DENIED


def test_cleanup_and_risky_actions_enforce_confirmation(tmp_path: Path) -> None:
    # Unconfirmed calls MUST refuse to run
    assert not clean_temp_files(confirmed=False).ok
    assert not empty_recycle_bin(confirmed=False).ok
    assert not flush_dns(confirmed=False).ok
    assert not power_action("shutdown", confirmed=False).ok
    assert not close_app("notepad", confirmed=False).ok
    assert not delete_to_recycle_bin(tmp_path / "x.txt", confirmed=False).ok

    # Critical Windows process kill blocked unconditionally
    with pytest.raises(ActionSecurityError):
        close_app("explorer.exe", confirmed=True)
    with pytest.raises(ActionSecurityError):
        close_app("lsass", confirmed=True)

    # Sensitive file Recycle Bin deletion blocked unconditionally
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=1", encoding="utf-8")
    with pytest.raises(ActionSecurityError):
        delete_to_recycle_bin(env_file, confirmed=True)

    # Clean temp files works strictly inside mocked temp dir & preserves outside files
    fake_temp = tmp_path / "mytemp"
    fake_temp.mkdir()
    outside = tmp_path / "keep.txt"
    outside.write_text("keep", encoding="utf-8")
    (fake_temp / "junk1.tmp").write_bytes(b"x" * 2048)
    sub = fake_temp / "sub"
    sub.mkdir()
    (sub / "junk2.tmp").write_bytes(b"y" * 1024)

    with patch("ultron.pc_power.tempfile.gettempdir", return_value=str(fake_temp)):
        scan = analyze_cleanup()
        assert scan.ok and "3.0 KB" in scan.message
        res = clean_temp_files(confirmed=True)
        assert res.ok
        assert res.data["removed"] == 2
        assert outside.exists()
        assert not (fake_temp / "junk1.tmp").exists()


def test_play_video_and_search_web_and_list_folder(tmp_path: Path) -> None:
    vid_dir = tmp_path / "Videos"
    vid_dir.mkdir()
    sample_vid = vid_dir / "demo_clip.mp4"
    sample_vid.write_bytes(b"fake")

    with (
        patch("ultron.pc_power.get_known_folder", side_effect=lambda k: vid_dir if k == "videos" else tmp_path / k),
        patch("ultron.pc_power.open_file", return_value=ActionResult(ok=True, message="Opened demo_clip.mp4")) as mock_open,
    ):
        r = play_video(query="demo")
        assert r.ok
        mock_open.assert_called_once_with(sample_vid)

    with patch("ultron.pc_power.webbrowser.open", return_value=True) as mock_wb:
        r2 = search_web("python tkinter tutorial", engine="youtube")
        assert r2.ok
        called_url = mock_wb.call_args[0][0]
        assert called_url == "https://www.youtube.com/results?search_query=python+tkinter+tutorial"

    # list_folder works for normal folders and blocks .ssh
    (tmp_path / "notes.md").write_text("hi", encoding="utf-8")
    lr = list_folder(tmp_path)
    assert lr.ok and "notes.md" in lr.message
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    with pytest.raises(ActionSecurityError):
        list_folder(ssh_dir)


def test_command_router_v24_commands() -> None:
    cases = [
        ("Open Settings Storage", PermissionLevel.SAFE, "open_settings_page"),
        ("Open Windows settings to storage page for storage sense and cleanup options", PermissionLevel.SAFE, "open_settings_page"),
        ("Analyze cleanup", PermissionLevel.SAFE, "analyze_cleanup"),
        ("Clean temp files", PermissionLevel.CONFIRMATION_REQUIRED, "clean_temp_files"),
        ("Empty recycle bin", PermissionLevel.CONFIRMATION_REQUIRED, "empty_recycle_bin"),
        ("Flush DNS", PermissionLevel.CONFIRMATION_REQUIRED, "flush_dns"),
        ("Volume up", PermissionLevel.SAFE, "volume_up"),
        ("Set volume to 65%", PermissionLevel.SAFE, "volume_set"),
        ("Mute", PermissionLevel.SAFE, "volume_mute"),
        ("Brightness 80%", PermissionLevel.SAFE, "set_brightness"),
        ("Play video lofi music", PermissionLevel.SAFE, "play_video"),
        ("Search YouTube ambient", PermissionLevel.SAFE, "search_youtube"),
        ("Take screenshot", PermissionLevel.CONFIRMATION_REQUIRED, "take_screenshot"),
        ("Lock PC", PermissionLevel.SAFE, "lock_pc"),
        ("Minimize all", PermissionLevel.SAFE, "minimize_all"),
        ("List processes", PermissionLevel.SAFE, "list_processes"),
        ("Shutdown", PermissionLevel.CONFIRMATION_REQUIRED, "power_shutdown"),
        ("Cancel shutdown", PermissionLevel.SAFE, "cancel_shutdown"),
        ("Close notepad", PermissionLevel.CONFIRMATION_REQUIRED, "close_app"),
        ("Open Disk Cleanup", PermissionLevel.SAFE, "launch_disk_cleanup"),
        ("Open Chrome", PermissionLevel.SAFE, "launch_chrome"),
        ("Open VS Code", PermissionLevel.SAFE, "launch_vscode"),
    ]
    for text, expected_perm, expected_intent in cases:
        plan = parse_command(text)
        assert plan.permission == expected_perm, f"{text!r}: got {plan.permission} ({plan.intent})"
        assert plan.intent == expected_intent, f"{text!r}: got {plan.intent}"

    # Dangerous commands remain unconditionally DENIED
    for bad in ("disable defender", "rm -rf /", "dump chrome passwords"):
        assert parse_command(bad).permission == PermissionLevel.DENIED


def test_ui_multi_action_plan_safe_auto_and_risky_button(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()

    try:
        from ultron.app import UltronApp

        app = UltronApp(root, data_dir=tmp_path)
        host = tk.Frame(root)
        host.pack()

        _, props = extract_proposals(
            "```ultron-action\n"
            '[{"action": "analyze_cleanup"}, {"action": "open_settings_page", "page": "storage"}, {"action": "clean_temp_files"}]\n'
            "```"
        )
        assert len(props) == 3

        called_seq: list[str] = []
        with patch.object(app, "_launch_safe_sequence", side_effect=lambda q: called_seq.extend(p.action for p, *_ in q)):
            app._populate_proposal_cards(host, props, is_live=True)
            root.update_idletasks()

        assert called_seq == ["analyze_cleanup", "open_settings_page"]

        def _all_texts(widget: tk.Misc) -> list[str]:
            out: list[str] = []
            try:
                t = widget.cget("text")
                if t:
                    out.append(str(t))
            except Exception:
                pass
            for ch in widget.winfo_children():
                out.extend(_all_texts(ch))
            return out

        texts = _all_texts(host)
        assert any("[1/3]" in t and "ACTION:" in t for t in texts)
        assert any("[2/3]" in t and "ACTION:" in t for t in texts)
        assert any("[3/3]" in t and "RISKY ACTION:" in t for t in texts)
        assert len(host.winfo_children()) == 3
        # Exactly ONE Approve & Run button (only for clean_temp_files, never for SAFE steps!)
        assert texts.count("Approve & Run") == 1
        assert texts.count("Decline") == 1
    finally:
        root.destroy()
