"""Windows PC control tests (Parts 4-12, 15).

Cross-platform engines (files, permissions, history, planner, executor,
system monitor) are tested fully on any OS. Windows-only engines are
tested for honest capability reporting and safety guards - on Linux they
must raise/report real platform limitations, never fake success.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

_TMP = os.environ.get("ULTRON_UDATA") or tempfile.mkdtemp(prefix="ultron-pc-")
os.environ["ULTRON_UDATA"] = _TMP
os.environ["ULTRON_MOCK"] = "1"

import platform
IS_WIN = platform.system() == "Windows"


class TestFileSystem(unittest.TestCase):
    def setUp(self):
        from ultroncli.pc.files import FileSystemManager
        self.fs = FileSystemManager()
        self.dir = Path(tempfile.mkdtemp(prefix="fs-test-"))

    def test_create_read_edit(self):
        p = str(self.dir / "a.txt")
        r = self.fs.create_file(p, "hello world")
        self.assertTrue(r["ok"], r)
        r = self.fs.read_file(p)
        self.assertTrue(r["ok"])
        self.assertEqual(r["content"], "hello world")
        # overwrite protection
        r = self.fs.create_file(p, "new")
        self.assertFalse(r["ok"])
        self.assertIn("already exists", r["error"])
        r = self.fs.create_file(p, "new", overwrite=True)
        self.assertTrue(r["ok"])
        self.assertTrue((self.dir / "a.txt.bak").exists())
        # edit: replace + append
        r = self.fs.edit_file(p, old="new", new="edited")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.fs.read_file(p)["content"], "edited")
        r = self.fs.edit_file(p, old="missing", new="x")
        self.assertFalse(r["ok"])
        r = self.fs.edit_file(p, append="\nmore")
        self.assertTrue(r["ok"])
        self.assertIn("more", self.fs.read_file(p)["content"])

    def test_rename_copy_move_delete(self):
        p = str(self.dir / "src.txt")
        self.fs.create_file(p, "data")
        # rename needs approval first
        r = self.fs.rename(p, "dst.txt")
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_approval"))
        r = self.fs.rename(p, "dst.txt", confirm=True)
        self.assertTrue(r["ok"], r)
        dst = str(self.dir / "dst.txt")
        # copy
        r = self.fs.copy(dst, str(self.dir / "copy.txt"))
        self.assertTrue(r["ok"])
        # move needs approval
        r = self.fs.move(str(self.dir / "copy.txt"), str(self.dir / "moved.txt"))
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_approval"))
        r = self.fs.move(str(self.dir / "copy.txt"), str(self.dir / "moved.txt"),
                         confirm=True)
        self.assertTrue(r["ok"], r)
        # delete needs approval + works after
        r = self.fs.delete(str(self.dir / "moved.txt"))
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_approval"))
        r = self.fs.delete(str(self.dir / "moved.txt"), confirm=True)
        self.assertTrue(r["ok"], r)
        self.assertFalse((self.dir / "moved.txt").exists())

    def test_search_kinds(self):
        (self.dir / "findme.py").write_text("print('x')\n")
        (self.dir / "other.txt").write_text("needle in here\n")
        r = self.fs.search("findme", str(self.dir), kind="name")
        self.assertTrue(r["ok"])
        self.assertTrue(any(h["path"].endswith("findme.py") for h in r["hits"]))
        r = self.fs.search("needle", str(self.dir), kind="content")
        self.assertTrue(any(h["path"].endswith("other.txt") for h in r["hits"]))
        r = self.fs.search(".py", str(self.dir), kind="ext")
        self.assertTrue(any(h["path"].endswith("findme.py") for h in r["hits"]))

    def test_zip_unzip_and_zip_slip(self):
        f = self.dir / "z.txt"
        f.write_text("zip me")
        out = str(self.dir / "arch.zip")
        r = self.fs.zip_paths([str(f)], out)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entries"], 1)
        r = self.fs.unzip(out, str(self.dir / "unz"))
        self.assertTrue(r["ok"], r)
        self.assertTrue((self.dir / "unz" / "z.txt").exists())
        # zip-slip: malicious archive entry escaping dest
        import zipfile
        evil = str(self.dir / "evil.zip")
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../../evil.txt", "pwn")
        r = self.fs.unzip(evil, str(self.dir / "safe"))
        self.assertFalse(r["ok"])
        self.assertIn("unsafe", r["error"])

    def test_meta_and_mkdir(self):
        p = str(self.dir / "m.txt")
        self.fs.create_file(p, "line1\nline2\n")
        r = self.fs.metadata(p)
        self.assertTrue(r["ok"])
        self.assertEqual(r["lines"], 2)
        self.assertEqual(r["ext"], ".txt")
        r = self.fs.mkdir(str(self.dir / "sub" / "deeper"))
        self.assertTrue(r["ok"])
        self.assertTrue((self.dir / "sub" / "deeper").is_dir())

    def test_organize_dry_run_then_apply(self):
        (self.dir / "pic.png").write_bytes(b"x")
        (self.dir / "doc.pdf").write_bytes(b"x")
        (self.dir / "script.py").write_text("pass")
        r = self.fs.organize(str(self.dir))
        self.assertTrue(r["ok"])
        self.assertEqual(r["planned"], 3)
        self.assertTrue((self.dir / "pic.png").exists())  # dry run
        r = self.fs.organize(str(self.dir), confirm=True)
        self.assertEqual(r["moved"], 3)
        self.assertTrue((self.dir / "Images" / "pic.png").exists())
        self.assertTrue((self.dir / "Code" / "script.py").exists())

    def test_system_write_guard(self):
        r = self.fs.create_file("/etc/ultron-evil.conf", "x")
        self.assertFalse(r["ok"])
        self.assertIn("system", r["error"].lower())


class TestPermissions(unittest.TestCase):
    def setUp(self):
        from ultroncli.pc.permissions import (PermissionManager,
                                              set_emergency_stop)
        set_emergency_stop(False)
        self.pm = PermissionManager()

    def tearDown(self):
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(False)

    def test_levels(self):
        self.assertEqual(self.pm.level_of("pc_mouse"), 1)
        self.assertEqual(self.pm.level_of("pc_file_delete"), 2)
        self.assertEqual(self.pm.level_of("disable_security"), 3)

    def test_level1_automatic(self):
        d = self.pm.check("pc_mouse")
        self.assertTrue(d.allowed)

    def test_level2_needs_approval_then_approves(self):
        d = self.pm.check("pc_file_delete", confirmed=False)
        self.assertEqual(d.verdict, "need_approval")
        d = self.pm.check("pc_file_delete", confirmed=True)
        self.assertTrue(d.allowed)

    def test_level3_always_denied(self):
        d = self.pm.check("credential_access", confirmed=True)
        self.assertEqual(d.verdict, "deny")
        d = self.pm.check("disable_security", confirmed=True)
        self.assertEqual(d.verdict, "deny")

    def test_restricted_pattern_in_args(self):
        d = self.pm.check("pc_powershell",
                          args={"command": "Set-MpPreference -DisableRealtimeMonitoring $true"})
        self.assertEqual(d.verdict, "deny")

    def test_emergency_stop_blocks_pc_tools(self):
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(True)
        d = self.pm.check("pc_mouse")
        self.assertEqual(d.verdict, "deny")
        self.assertIn("EMERGENCY STOP", d.reason)
        set_emergency_stop(False)
        d = self.pm.check("pc_mouse")
        self.assertTrue(d.allowed)

    def test_pc_disabled_switch(self):
        cfg = {"pc": {"enabled": False, "require_approval_level": 2},
               "security": {}}
        from ultroncli.pc.permissions import PermissionManager
        pm = PermissionManager(cfg)
        d = pm.check("pc_screenshot")
        self.assertEqual(d.verdict, "deny")


class TestActionHistory(unittest.TestCase):
    def test_record_tail_stats_redaction(self):
        from ultroncli.pc.history import ActionHistory
        h = ActionHistory(path=str(Path(_TMP) / "logs" / "t-actions.jsonl"))
        h.record("pc_file_create", {"path": "/x"}, "allow", "ok", True)
        h.record("pc_powershell", {"command": "x"}, "approved",
                 "output with Bearer sk-abcdefghijklmn123456", False)
        tail = h.tail(10)
        self.assertEqual(len(tail), 2)
        self.assertNotIn("sk-abcdefghijklmn123456",
                         json.dumps(tail))       # redacted
        stats = h.stats()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["failures"], 1)


class TestPowerShell(unittest.TestCase):
    def test_guard_blocks_destructive(self):
        from ultroncli.pc.powershell import PowerShellExecutor
        ps = PowerShellExecutor()
        r = ps.run("Remove-Item -Recurse C:\\")
        self.assertFalse(r["ok"])
        self.assertIn("BLOCKED", r["error"])

    def test_honest_unavailable_error_or_real_run(self):
        from ultroncli.pc.powershell import PowerShellExecutor, find_powershell
        ps = PowerShellExecutor()
        r = ps.run("Write-Output 'hi'")
        if find_powershell() is None:
            self.assertFalse(r["ok"])
            self.assertIn("PowerShell not found", r["error"])
        else:
            self.assertIn("ok", r)

    def test_elevation_requires_approval(self):
        from ultroncli.pc.powershell import PowerShellExecutor
        r = PowerShellExecutor().run("Get-Acl", elevated=True, confirm=False)
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_approval"))

    def test_available_report(self):
        from ultroncli.pc.powershell import PowerShellExecutor
        cap = PowerShellExecutor.available()
        self.assertIn("is_windows", cap)
        self.assertIn("powershell", cap)


class TestApps(unittest.TestCase):
    def test_open_reports_honestly(self):
        from ultroncli.pc.apps import ApplicationManager
        am = ApplicationManager()
        if IS_WIN:
            r = am.open("notepad")
            # on Windows notepad should exist; accept either real launch
            # or an honest not-found
            self.assertIn("ok", r)
        else:
            r = am.open("definitely-not-an-app-xyz")
            self.assertFalse(r["ok"])
            self.assertIn("not found", r["error"])

    def test_list_running_works_posix(self):
        from ultroncli.pc.apps import ApplicationManager
        r = ApplicationManager().list_running("python")
        self.assertTrue(r["ok"], r)
        self.assertIsInstance(r["matches"], list)

    def test_close_requires_approval(self):
        from ultroncli.pc.apps import ApplicationManager
        r = ApplicationManager().close("anything", confirm=False)
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_approval"))

    def test_capabilities(self):
        from ultroncli.pc.apps import ApplicationManager
        cap = ApplicationManager.available()
        self.assertIn("is_windows", cap)
        self.assertIn("known_apps", cap)


class TestMouseKeyboard(unittest.TestCase):
    def test_capabilities_honest(self):
        from ultroncli.pc.mouse_keyboard import MouseKeyboardEngine
        cap = MouseKeyboardEngine.capabilities()
        if IS_WIN or cap["pyautogui"]:
            self.assertTrue(cap["available"])
        else:
            self.assertFalse(cap["available"])
            self.assertIn("Windows", cap["note"])

    def test_action_blocked_without_engine(self):
        from ultroncli.pc import PlatformError
        from ultroncli.pc.mouse_keyboard import MouseKeyboardEngine
        mk = MouseKeyboardEngine()
        if not mk.capabilities()["available"]:
            with self.assertRaises(PlatformError):
                mk.click(10, 10)
        # clipboard has a chance on any OS via xclip etc.
        r = mk.read_clipboard()
        self.assertIn("ok", r)


class TestWindowMgr(unittest.TestCase):
    def test_list_windows_platform_honest(self):
        from ultroncli.pc.windowmgr import WindowManager
        r = WindowManager().list_windows()
        if IS_WIN:
            self.assertTrue(r["ok"])
        else:
            self.assertFalse(r["ok"])
            self.assertIn("Windows", r["error"])


class TestVisionOcr(unittest.TestCase):
    def test_available_structure(self):
        from ultroncli.pc.ocr import OCRManager
        from ultroncli.pc.vision import ScreenVision
        ocr = OCRManager().available()
        self.assertIn("backend", ocr)
        self.assertIn("note", ocr)
        v = ScreenVision().available()
        self.assertIn("capture_engine", v)
        self.assertIn("ocr", v)

    def test_capture_fails_gracefully_headless(self):
        from ultroncli.pc.vision import ScreenVision
        r = ScreenVision().capture()
        if r.get("ok"):
            self.assertTrue(Path(r["path"]).exists())
        else:
            # honest failure (headless / missing engine)
            self.assertIn("error", r)

    def test_ocr_unavailable_message(self):
        from ultroncli.pc.ocr import OCRManager
        ocr = OCRManager()
        if ocr.backend() == "none":
            r = ocr.image_to_text("/nonexistent.png")
            self.assertFalse(r["ok"])
            self.assertIn("OCR unavailable", r["error"])


class TestSystemMonitor(unittest.TestCase):
    def test_cpu_memory_disks(self):
        from ultroncli.pc.systemmon import SystemMonitor
        mon = SystemMonitor()
        cpu = mon.cpu_percent(sample=0.15)
        if cpu is not None:
            self.assertGreaterEqual(cpu, 0)
            self.assertLessEqual(cpu, 100)
        mem = mon.memory()
        self.assertTrue(mem.get("ok") or "error" in mem)
        disks = mon.disks()
        self.assertGreaterEqual(len(disks), 1)
        self.assertIn("free_percent", disks[0])

    def test_network_and_diagnose(self):
        from ultroncli.pc.systemmon import SystemMonitor
        mon = SystemMonitor()
        net = mon.network()
        self.assertIn("internet", net)
        d = mon.diagnose()
        self.assertTrue(d["ok"])
        self.assertIn("issues", d)
        report = mon.report()
        self.assertIn("# System report", report)

    def test_processes_and_version(self):
        from ultroncli.pc.systemmon import SystemMonitor
        mon = SystemMonitor()
        procs = mon.processes(5)
        self.assertIsInstance(procs, list)
        ver = mon.windows_version()
        self.assertIn("system", ver)
        hw = mon.hardware()
        self.assertIn("cpu_count", hw)


class TestPlannerExecutor(unittest.TestCase):
    def setUp(self):
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(False)
        # clear approvals between tests
        from ultroncli.config import write_json, udata_path
        write_json(udata_path("cache", "approvals.json"), {"pending": {}})

    def tearDown(self):
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(False)

    def test_plan_created_with_valid_tools(self):
        from ultroncli.pc.planner import PLANNABLE_TOOLS, TaskPlanner
        planner = TaskPlanner()
        plan = planner.create("create a note and list the folder")
        self.assertTrue(plan.steps)
        for s in plan.steps:
            self.assertIn(s["action"], PLANNABLE_TOOLS)
            self.assertLessEqual(int(s.get("risk_level", 1)), 2)
        # persistence + list + reload
        again = planner.load(plan.id)
        self.assertIsNotNone(again)
        self.assertEqual(again.id, plan.id)
        self.assertIn(plan.id, [t["id"] for t in planner.list()])

    def test_plan_validation_drops_unknown_and_level3(self):
        from ultroncli.pc.planner import TaskPlanner
        data = TaskPlanner._validate_steps({"goal": "x", "steps": [
            {"id": "1", "action": "not_a_tool", "args": {}},
            {"id": "2", "action": "pc_powershell",
             "args": {"command": "x"}, "risk_level": 3},
            {"id": "3", "action": "list_dir", "args": {"path": "UData"},
             "risk_level": 1},
        ]})
        self.assertEqual(len(data["steps"]), 1)
        self.assertEqual(data["steps"][0]["id"], "3")

    def test_executor_runs_plan_end_to_end(self):
        from ultroncli.pc.executor import ActionExecutor
        from ultroncli.pc.planner import TaskPlanner
        planner = TaskPlanner()
        plan = planner.create("create a note and list the folder")
        events = []
        ex = ActionExecutor(planner, emit=events.append)
        result = ex.run(plan.id, approval_timeout=2)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["done"], result["total"])
        types = [e["type"] for e in events]
        self.assertIn("task_start", types)
        self.assertIn("step_start", types)
        self.assertIn("step_done" if "step_done" in types else "step_end",
                      types)
        self.assertIn("task_done", types)
        # plan file reflects final state
        done_plan = planner.load(plan.id)
        self.assertEqual(done_plan.status, "done")

    def test_approval_flow_denied(self):
        from ultroncli.pc.executor import (ActionExecutor, ApprovalHub)
        from ultroncli.pc.planner import TaskPlan
        # manual plan with one level-2 step
        data = {"goal": "delete something", "steps": [{
            "id": "1", "description": "delete temp",
            "action": "pc_file_delete",
            "args": {"path": str(Path(tempfile.mkdtemp()) / "v.txt")},
            "depends_on": [], "verify": "deleted", "risk_level": 2}]}
        (Path(data["steps"][0]["args"]["path"])).write_text("x")
        plan = TaskPlan(data, "task-approval-test")
        from ultroncli.pc.planner import TaskPlanner
        planner = TaskPlanner()
        planner.save(plan)

        hub = ApprovalHub()
        events = []
        ex = ActionExecutor(planner, emit=events.append)

        def deny_soon():
            # wait until executor files the approval, then deny it
            for _ in range(100):
                pend = hub.pending()
                if pend:
                    hub.decide(pend[0]["id"], False)
                    return
                time.sleep(0.05)
        t = threading.Thread(target=deny_soon, daemon=True)
        t.start()
        result = ex.run(plan.id, approval_timeout=5)
        t.join(timeout=5)
        self.assertIn(result["status"], ("done", "failed"))
        approval_events = [e for e in events
                           if e["type"] == "approval_required"]
        self.assertEqual(len(approval_events), 1)
        # file still exists because denial skipped the delete
        self.assertTrue(Path(data["steps"][0]["args"]["path"]).exists())

    def test_approval_flow_approved(self):
        from ultroncli.pc.executor import ActionExecutor, ApprovalHub
        from ultroncli.pc.planner import TaskPlan, TaskPlanner
        target = Path(tempfile.mkdtemp()) / "v.txt"
        target.write_text("x")
        data = {"goal": "delete temp", "steps": [{
            "id": "1", "description": "delete temp file",
            "action": "pc_file_delete", "args": {"path": str(target)},
            "depends_on": [], "verify": "gone", "risk_level": 2}]}
        plan = TaskPlan(data, "task-approval-ok")
        planner = TaskPlanner()
        planner.save(plan)
        hub = ApprovalHub()
        ex = ActionExecutor(planner, emit=lambda e: None)

        def approve_soon():
            for _ in range(100):
                pend = hub.pending()
                if pend:
                    hub.decide(pend[0]["id"], True)
                    return
                time.sleep(0.05)
        t = threading.Thread(target=approve_soon, daemon=True)
        t.start()
        result = ex.run(plan.id, approval_timeout=5)
        t.join(timeout=5)
        self.assertTrue(result["ok"], result)
        self.assertFalse(target.exists())   # approved -> actually deleted

    def test_emergency_stop_cancels_task(self):
        from ultroncli.pc.executor import ActionExecutor
        from ultroncli.pc.permissions import set_emergency_stop
        from ultroncli.pc.planner import TaskPlanner
        planner = TaskPlanner()
        plan = planner.create("list the folder")
        set_emergency_stop(True)
        try:
            ex = ActionExecutor(planner, emit=lambda e: None)
            result = ex.run(plan.id, approval_timeout=1)
            self.assertFalse(result["ok"])
            self.assertTrue(result.get("cancelled"))
        finally:
            set_emergency_stop(False)


class TestPcTools(unittest.TestCase):
    def setUp(self):
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(False)

    def test_all_pc_tools_registered(self):
        from ultroncli.core.tools import TOOLS
        names = {t.name for t in TOOLS}
        for expected in ("pc_mouse", "pc_keys", "pc_clipboard",
                         "pc_screenshot", "pc_window", "pc_app", "pc_file",
                         "pc_powershell", "pc_system", "pc_vision",
                         "task_plan", "task_run", "task_status",
                         "task_history", "pc_status", "pc_control"):
            self.assertIn(expected, names)

    def test_pc_status_tool(self):
        from ultroncli.core import tools
        out = tools.execute("pc_status", {})
        data = json.loads(out)
        self.assertIn("capabilities", data)
        self.assertIn("permissions", data)

    def test_pc_file_tool_roundtrip(self):
        from ultroncli.core import tools
        p = str(Path(tempfile.mkdtemp()) / "tool.txt")
        out = tools.execute("pc_file", {"op": "create", "path": p,
                                        "content": "hi"})
        self.assertIn('"ok": true', out)
        out = tools.execute("pc_file", {"op": "read", "path": p})
        self.assertIn("hi", out)

    def test_delete_tool_requires_confirm(self):
        from ultroncli.core import tools
        p = str(Path(tempfile.mkdtemp()) / "d.txt")
        tools.execute("pc_file", {"op": "create", "path": p, "content": "x"})
        out = tools.execute("pc_file", {"op": "delete", "path": p})
        self.assertIn("APPROVAL_REQUIRED", out)
        self.assertTrue(Path(p).exists())
        out = tools.execute("pc_file", {"op": "delete", "path": p,
                                        "confirm": True})
        self.assertIn('"ok": true', out)
        self.assertFalse(Path(p).exists())

    def test_emergency_stop_tool_blocks(self):
        from ultroncli.core import tools
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(True)
        try:
            out = tools.execute("pc_screenshot", {})
            self.assertIn("EMERGENCY STOP", out)
            # clearing via the control tool works
            out = tools.execute("pc_control", {"op": "clear_stop"})
            self.assertIn('"emergency_stop": false', out)
            out = tools.execute("pc_status", {})   # allowed after clear
            self.assertIn("capabilities", out)
        finally:
            set_emergency_stop(False)

    def test_task_plan_and_status_tools(self):
        from ultroncli.core import tools
        out = tools.execute("task_plan", {"instruction": "make a note"})
        data = json.loads(out)
        self.assertTrue(data["ok"])
        tid = data["task_id"]
        out = tools.execute("task_status", {"task_id": tid})
        self.assertIn(tid, out)
        out = tools.execute("task_history", {"view": "stats"})
        self.assertIn("stats", out)

    def test_powershell_tool_guard(self):
        from ultroncli.core import tools
        out = tools.execute("pc_powershell", {"command": "format C:"})
        self.assertIn("BLOCKED", out)

    def test_system_tool_report(self):
        from ultroncli.core import tools
        out = tools.execute("pc_system", {"view": "diagnose"})
        data = json.loads(out)
        self.assertTrue(data["ok"])
        out = tools.execute("pc_system", {"view": "report"})
        self.assertIn("System report", out)


class TestController(unittest.TestCase):
    def test_status_complete(self):
        from ultroncli.pc.controller import get_controller
        st = get_controller(refresh=True).status()
        for key in ("platform", "is_windows", "enabled", "emergency_stop",
                    "permissions", "capabilities", "pending_approvals",
                    "history_stats", "recent_actions"):
            self.assertIn(key, st)
        caps = st["capabilities"]
        for key in ("mouse_keyboard", "screen_capture", "ocr", "powershell",
                    "window_management", "browser", "apps"):
            self.assertIn(key, caps)


class TestBrowserStillWorks(unittest.TestCase):
    """Preserve existing functionality (Part 15: no broken features)."""

    def test_browser_engine_status(self):
        from ultroncli.modules.browser import engine_status
        st = engine_status()
        self.assertIn("engine", st)

    def test_engine_status_is_honest_about_binary(self):
        """playwright engine only when a launchable browser exists;
        otherwise the note must say how to install one."""
        from ultroncli.modules import browser
        st = browser.engine_status()
        self.assertIn(st["engine"], ("playwright", "fallback", "none"))
        try:
            import playwright.sync_api  # noqa: F401
            have_pw = True
        except Exception:
            have_pw = False
        if st["engine"] == "playwright":
            self.assertTrue(have_pw)
            self.assertTrue(browser._browser_available())
        elif have_pw and st["engine"] == "fallback":
            self.assertIn("install", st["note"].lower())
        if st["engine"] != "none":
            self.assertIsInstance(st["playwright_installed"], bool)
        # the UI capability row keys off `available`
        self.assertEqual(st["available"], st["engine"] == "playwright")

    def test_custom_chromium_env_marks_available(self):
        """ULTRON_CHROMIUM pointing at a binary flips the engine to
        playwright (provisioned browser path) without any download."""
        import os
        import tempfile
        from ultroncli.modules import browser
        st0 = browser.engine_status()
        if not st0["playwright_installed"]:
            self.skipTest("playwright package not installed")
        with tempfile.NamedTemporaryFile(suffix="-chrome") as f:
            os.environ["ULTRON_CHROMIUM"] = f.name
            try:
                st = browser.engine_status()
                self.assertEqual(st["engine"], "playwright")
                self.assertTrue(st["available"])
            finally:
                os.environ.pop("ULTRON_CHROMIUM", None)
        self.assertEqual(browser.engine_status()["available"],
                         st0["available"])

    def test_browser_open_returns_dict_even_when_broken(self):
        """A dead URL or missing browser yields a clean {ok: False}
        dict - never an exception out of the tool."""
        from ultroncli.modules.browser import open_url
        r = open_url("http://127.0.0.1:9/nothing-here")
        self.assertIsInstance(r, dict)
        self.assertIn("ok", r)

    def test_pw_page_launches_or_raises_install_hint(self):
        from ultroncli.modules import browser
        try:
            import playwright.sync_api  # noqa: F401
            have_pw = True
        except Exception:
            have_pw = False
        if not have_pw:
            with self.assertRaises(Exception):
                browser._pw_page()
        elif browser._browser_available():
            page = browser._pw_page()
            self.assertIsNotNone(page)
            browser.close()
        else:
            with self.assertRaisesRegex(RuntimeError, "playwright install"):
                browser._pw_page()

    def test_research_and_slides_still_work(self):
        from ultroncli.modules.research import format_search_results
        out = format_search_results([{"title": "t", "url": "u",
                                      "snippet": "s"}])
        self.assertIn("1.", out)
        self.assertIn("u", out)
        from ultroncli.modules.slides import create_presentation
        r = create_presentation("PC Test Deck")
        self.assertTrue(r["ok"])


if __name__ == "__main__":
    unittest.main()
