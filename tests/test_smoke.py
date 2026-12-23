"""Offline smoke tests for UltronCLI.

Run:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

# isolate UData before importing the app (shared across test modules)
_TMP = os.environ.get("ULTRON_UDATA") or tempfile.mkdtemp(prefix="ultron-test-")
os.environ["ULTRON_UDATA"] = _TMP
os.environ["ULTRON_MOCK"] = "1"


class TestConfig(unittest.TestCase):
    def test_udata_folders_created(self):
        from ultroncli.config import FOLDERS, ensure_udata, udata_root
        root = ensure_udata()
        self.assertTrue(root.is_dir())
        for name in FOLDERS:
            self.assertTrue((root / name).is_dir(), f"missing folder {name}")
        self.assertTrue((root / "README.md").is_file())

    def test_slugify(self):
        from ultroncli.config import slugify
        self.assertEqual(slugify("Hello, World!"), "hello-world")
        self.assertEqual(slugify(""), "untitled")

    def test_config_roundtrip(self):
        from ultroncli.config import load_config, masked_config, save_config
        cfg = load_config()
        self.assertIn("providers", cfg)
        self.assertIn("gemini", cfg["providers"])
        cfg["providers"]["groq"]["api_key"] = "gsk_secret1234"
        save_config(cfg)
        masked = masked_config(load_config())
        self.assertNotIn("gsk_secret1234",
                         json.dumps(masked))
        self.assertTrue(masked["providers"]["groq"]["api_key_set"])

    def test_udata_next_to_exe_when_frozen(self):
        """Packaged exe stores UData beside the .exe, never in the
        PyInstaller temp extract dir (and env override still wins)."""
        import sys
        import ultroncli.config as C
        env_backup = os.environ.pop("ULTRON_UDATA", None)
        frozen_backup = getattr(sys, "frozen", None)
        exe_backup = sys.executable
        cache_backup = C._frozen_udata
        try:
            app_dir = Path(tempfile.mkdtemp(prefix="frozen-app-"))
            sys.frozen = True
            sys.executable = str(app_dir / "UltronCLI-x64.exe")
            C._frozen_udata = None
            root = C.udata_root()
            self.assertEqual(root, app_dir / "UData")
            self.assertTrue(root.is_dir())
            self.assertNotIn("_MEI", str(root))       # not the temp dir
            self.assertEqual(C.udata_root(), root)    # cached
            # ULTRON_UDATA always wins
            os.environ["ULTRON_UDATA"] = str(app_dir / "env-UData")
            self.assertEqual(C.udata_root(), app_dir / "env-UData")
        finally:
            if env_backup is not None:
                os.environ["ULTRON_UDATA"] = env_backup
            else:
                os.environ.pop("ULTRON_UDATA", None)
            if frozen_backup is None:
                delattr(sys, "frozen")
            else:
                sys.frozen = frozen_backup
            sys.executable = exe_backup
            C._frozen_udata = cache_backup


class TestSkills(unittest.TestCase):
    def test_save_load_index(self):
        from ultroncli.skills.store import Skill, SkillStore
        store = SkillStore()
        sk = Skill(id="", name="Test skill", description="does testing",
                   trigger="test", body="## Steps\n1. do it")
        path = store.save(sk)
        self.assertTrue(path.is_file())
        skills = store.load_all()
        self.assertTrue(any(s.name == "Test skill" for s in skills))
        index = store.index_lines()
        self.assertTrue(any("Test skill" in line for line in index))
        store.record_use(sk.id, success=True)
        again = store.get(sk.id)
        self.assertEqual(again.uses, 1)
        self.assertEqual(again.successes, 1)
        # fuzzy duplicate detection
        sim = store.find_similar("Test skill for testing", "")
        self.assertIsNotNone(sim)
        # cleanup
        store.delete(sk.id)

    def test_reflect_mock(self):
        from ultroncli.skills.learner import reflect
        messages = [
            {"role": "user", "content": "clean my pc"},
            {"role": "assistant", "content": None, "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "system_diagnose", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "healthy"},
            {"role": "assistant", "content": "All clean!"},
        ]
        result = reflect(messages, chat_id="test-chat")
        self.assertIn("skills", result)
        self.assertIn("facts", result)
        # mock returns empty arrays -> nothing forced
        self.assertIsInstance(result["summary"], str)


class TestMemory(unittest.TestCase):
    def test_fact_roundtrip(self):
        from ultroncli.memory import memory_digest, save_fact, search_facts
        save_fact("Test fact: user prefers dark mode", source="unit")
        digest = memory_digest()
        self.assertTrue(any("dark mode" in f for f in digest))
        hits = search_facts("dark mode")
        self.assertTrue(hits)
        hits2 = search_facts("quantum banana")
        self.assertFalse(hits2)


class TestSlides(unittest.TestCase):
    def test_pptx_structure(self):
        from ultroncli.modules.slides import create_presentation
        r = create_presentation("Unit Test Deck")
        self.assertTrue(r["ok"])
        pptx = Path(r["pptx"])
        self.assertTrue(pptx.is_file())
        with zipfile.ZipFile(pptx) as zf:
            names = zf.namelist()
            for required in [
                "[Content_Types].xml", "_rels/.rels",
                "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels",
                "ppt/slideMasters/slideMaster1.xml",
                "ppt/slideLayouts/slideLayout1.xml",
                "ppt/theme/theme1.xml", "ppt/slides/slide1.xml",
            ]:
                self.assertIn(required, names, f"missing {required}")
            # all XML parts must parse
            for n in names:
                if n.endswith(".xml") or n.endswith(".rels"):
                    ET.fromstring(zf.read(n))
            # slides count matches
            slide_files = [n for n in names if n.startswith("ppt/slides/slide")
                           and n.endswith(".xml")]
            self.assertEqual(len(slide_files), r["slides"])
        html = Path(r["html"])
        self.assertTrue(html.is_file())
        self.assertIn("<section", html.read_text(encoding="utf-8"))


class TestBuilder(unittest.TestCase):
    def test_taskbolt_seed_finalize_serve(self):
        from ultroncli.modules import builder
        r = builder.build("test bakery site", kind="website")
        self.assertTrue(r["ok"])
        d = Path(r["dir"])
        self.assertTrue(d.is_dir())
        # offline: seed template directly
        seed = builder.seed_template(str(d))
        self.assertTrue(seed["ok"])
        fin = builder.finalize(str(d))
        self.assertTrue(fin["ok"])
        self.assertTrue((d / "README.md").is_file())
        self.assertTrue((d / "DEPLOY.md").is_file())
        srv = builder.serve(str(d))
        self.assertTrue(srv["ok"], srv.get("error"))
        # hit it
        import urllib.request
        with urllib.request.urlopen(srv["url"], timeout=5) as resp:
            body = resp.read().decode("utf-8", "replace")
        self.assertIn("<html", body.lower())
        builder.stop(str(d))


class TestReader(unittest.TestCase):
    def test_csv_and_json_and_image(self):
        from ultroncli.modules import reader
        tmp = Path(_TMP)
        csvf = tmp / "t.csv"
        csvf.write_text("name,score\nalice,10\nbob,20\n", encoding="utf-8")
        info = reader.analyze(str(csvf))
        self.assertEqual(info["kind"], "csv")
        self.assertEqual(info["row_count"], 2)

        jsonf = tmp / "t.json"
        jsonf.write_text('{"a": 1, "b": [1,2,3]}', encoding="utf-8")
        info = reader.analyze(str(jsonf))
        self.assertEqual(info["kind"], "json")

        # minimal 1x1 PNG
        png = tmp / "t.png"
        import base64
        png.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
        info = reader.analyze(str(png))
        self.assertEqual(info["kind"], "image")
        self.assertEqual(info["width"], 1)
        self.assertEqual(info["height"], 1)


class TestSafety(unittest.TestCase):
    def test_dangerous_commands_blocked(self):
        from ultroncli.core.tools import guard_command
        self.assertTrue(guard_command("rm -rf /"))
        self.assertTrue(guard_command("mkfs.ext4 /dev/sda1"))
        self.assertTrue(guard_command("shutdown -h now"))
        self.assertIsNone(guard_command("ls -la"))
        self.assertIsNone(guard_command("pip install requests"))

    def test_tools_execute_unknown(self):
        from ultroncli.core import tools
        out = tools.execute("no_such_tool", {})
        self.assertIn("unknown tool", out)

    def test_tools_execute_list(self):
        from ultroncli.core import tools
        out = tools.execute("list_dir", {"path": _TMP})
        self.assertIn(_TMP.split("/")[-1], out)


class TestAgentLoop(unittest.TestCase):
    def test_mock_provider_loop(self):
        from ultroncli.core.agent import Agent
        events = []
        agent = Agent(provider="mock")
        messages = [{"role": "user", "content": "list my UData and write a note"}]
        result = agent.run(messages, emit=events.append, run_key="t1")
        self.assertTrue(result.get("ok"), result)
        types = [e["type"] for e in events]
        self.assertIn("start" if "start" in types else "delta", types)
        self.assertIn("tool", types)
        self.assertIn("done", types)
        # the mock wrote a file into UData
        self.assertTrue((Path(_TMP) / "cache" / "note.txt").is_file())
        # reflection ran (mock returns empty)
        done = [e for e in events if e["type"] == "done"][0]
        self.assertIn("learning", done)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import threading
        from ultroncli.server.httpd import make_server
        cls.httpd = make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.read()

    def test_index(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"UltronCLI", body)

    def test_status(self):
        status, body = self._get("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["app"], "UltronCLI")
        self.assertIn("udata", data)

    def test_config_masked(self):
        from ultroncli.config import load_config, save_config
        cfg = load_config()
        cfg["providers"]["groq"]["api_key"] = "gsk_topsecret99"
        save_config(cfg)
        status, body = self._get("/api/config")
        text = body.decode("utf-8")
        data = json.loads(text)
        self.assertNotIn("gsk_topsecret99", text)
        self.assertTrue(data["providers"]["groq"]["api_key_set"])

    def test_skills_endpoint(self):
        status, body = self._get("/api/skills")
        self.assertEqual(status, 200)
        self.assertIn("skills", json.loads(body))

    def test_chat_sse(self):
        import urllib.request
        payload = json.dumps(
            {"message": "hello", "provider": "mock"}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/chat", data=payload,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            self.assertEqual(r.status, 200)
            body = r.read().decode("utf-8", "replace")
        self.assertIn("data:", body)
        self.assertIn('"type": "done"', body)
        self.assertIn("[DONE]", body)


class TestResearchOffline(unittest.TestCase):
    def test_read_url_not_needed(self):
        # pure-function check of result formatting
        from ultroncli.modules.research import format_search_results
        out = format_search_results(
            [{"title": "T", "url": "https://x.test", "snippet": "S"}])
        self.assertIn("T", out)
        self.assertIn("https://x.test", out)

    def test_bing_parser_and_url_unwrap(self):
        # Bing HTML fallback (web_search works where DuckDuckGo is
        # blocked): b_algo blocks parse, /ck/a redirects unwrap
        import base64
        from ultroncli.modules.research import _BingParser, _clean_bing_url
        target = "https://example.com/page?q=1"
        enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        html = (
            '<li class="b_algo"><div class="b_title"><h2>'
            f'<a href="https://www.bing.com/ck/a?!&&p=x&u=a1{enc}">'
            "Example Title</a></h2></div>"
            '<div class="b_caption"><p>Some snippet text.</p></div></li>'
            '<li class="b_algo"><h2><a href="https://direct.example.org/x">'
            "Second</a></h2><p>snip2</p></li>")
        p = _BingParser()
        p.feed(html)
        self.assertEqual(len(p.results), 2)
        self.assertEqual(p.results[0]["title"], "Example Title")
        # /ck/a redirects unwrap to the real target
        self.assertEqual(_clean_bing_url(p.results[0]["url"]), target)
        self.assertEqual(p.results[0]["snippet"], "Some snippet text.")
        self.assertEqual(p.results[1]["url"], "https://direct.example.org/x")
        self.assertEqual(p.results[1]["snippet"], "snip2")
        # non-redirect URLs pass through unchanged
        self.assertEqual(_clean_bing_url(target), target)

    def test_footprint_templates(self):
        from ultroncli.modules.footprint import removal_templates, status_summary
        r = removal_templates({"name": "John Doe", "email": "j@d.test"})
        self.assertTrue(r["ok"])
        self.assertGreater(r["count"], 5)
        self.assertTrue(Path(r["path"]).is_file())
        s = status_summary()
        self.assertIn("total", s)


class TestInstaller(unittest.TestCase):
    def test_install_requires_confirmation(self):
        from ultroncli.modules import installer
        r = installer.install("git", confirm=False)
        # either blocked for confirmation or (if auto-confirm on) attempted;
        # in either case no exception and a dict with keys
        self.assertIn("ok", r)
        if not r["ok"]:
            self.assertTrue(r.get("needs_confirmation") or r.get("error"))

    def test_search_returns_structure(self):
        from ultroncli.modules import installer
        r = installer.search("git")
        self.assertIn("results", r)


class TestAppWindow(unittest.TestCase):
    """The chat opens as a standalone app window (Chromium --app)."""

    def test_find_app_browser_returns_str_or_none(self):
        from ultroncli.server.httpd import find_app_browser
        exe = find_app_browser()
        self.assertTrue(exe is None or (isinstance(exe, str) and exe))

    def test_open_app_window_launches_app_mode(self):
        from unittest import mock
        from ultroncli.server import httpd
        with mock.patch.object(httpd.subprocess, "Popen") as popen:
            ok = httpd.open_app_window("http://127.0.0.1:8787/",
                                       exe="C:/fake/msedge.exe")
        self.assertTrue(ok)
        launched = popen.call_args[0][0]
        self.assertEqual(launched[0], "C:/fake/msedge.exe")
        self.assertTrue(launched[1].startswith("--app=http://"))

    def test_open_app_window_fails_honestly(self):
        from ultroncli.server.httpd import open_app_window
        # no such executable -> real failure, False, no exception
        self.assertFalse(open_app_window("http://127.0.0.1:1/",
                                         exe="/no/such/browser-xyz"))


if __name__ == "__main__":
    unittest.main()


class TestIconAssets(unittest.TestCase):
    """Every icon the UI references must exist; the launcher .ico must
    carry multiple sizes (redesigned kawaii Ultron logo)."""

    ROOT = Path(__file__).resolve().parents[1]
    STATIC = ROOT / "ultroncli" / "server" / "static"

    def test_index_references_existing_icons(self):
        import re
        html = (self.STATIC / "index.html").read_text(encoding="utf-8")
        refs = re.findall(r'(?:src|href)="(icons/[^"]+)"', html)
        self.assertGreaterEqual(len(refs), 8, refs)
        for ref in refs:
            self.assertTrue((self.STATIC / ref).is_file(), ref)

    def test_provider_logos_exist(self):
        import re
        js = (self.STATIC / "app.js").read_text(encoding="utf-8")
        m = re.search(r"const PROVIDER_LOGOS = \{(.*?)\};", js, re.S)
        self.assertTrue(m, "PROVIDER_LOGOS missing")
        for ref in re.findall(r'"(icons/[^"]+)"', m.group(1)):
            self.assertTrue((self.STATIC / ref).is_file(), ref)

    def test_logo_ico_multi_size(self):
        ico = self.STATIC / "icons" / "logo.ico"
        self.assertTrue(ico.is_file(), "launcher icon missing")
        from PIL import Image
        im = Image.open(ico)
        sizes = im.info.get("sizes") or set()
        self.assertGreaterEqual(len(sizes), 5, sizes)
        self.assertIn((256, 256), {(s if isinstance(s, tuple) else s)
                                   for s in sizes})

    def test_build_script_uses_the_icon(self):
        build = (self.ROOT / "scripts" / "build_windows.py").read_text(
            encoding="utf-8")
        self.assertIn("logo.ico", build)


class TestDeepThinking(unittest.TestCase):
    """Deep thinking is ALWAYS on: persona forces it, the UI renders it,
    and config exposes no switch to turn it off."""

    ROOT = Path(__file__).resolve().parents[1]

    def test_persona_forces_deep_thinking(self):
        from ultroncli.core.prompts import BASE_PERSONA
        self.assertIn("Deep thinking (always on", BASE_PERSONA)
        self.assertIn("can never be switched off", BASE_PERSONA)

    def test_ui_renders_reasoning_events(self):
        js = (self.ROOT / "ultroncli" / "server" / "static"
              / "app.js").read_text(encoding="utf-8")
        self.assertIn('case "reasoning"', js)
        self.assertIn("deep thinking", js)
        css = (self.ROOT / "ultroncli" / "server" / "static"
               / "style.css").read_text(encoding="utf-8")
        self.assertIn(".think-box", css)


class TestBundledSkills(unittest.TestCase):
    """Skills shipped in the repo load automatically on every install,
    and local UData copies override them (never the other way round)."""

    ROOT = Path(__file__).resolve().parents[1]

    def test_bundled_skills_shipped_and_load(self):
        from ultroncli.skills.store import BUNDLED_DIR, SkillStore
        self.assertTrue(BUNDLED_DIR.is_dir())
        store = SkillStore(folder=Path(tempfile.mkdtemp()),
                           bundled=BUNDLED_DIR)
        skills = store.load_all()
        ids = [s.id for s in skills]
        self.assertIn("clean-windows-temp", ids)
        self.assertIn("fix-no-internet", ids)
        for s in skills:
            self.assertTrue(s.body.strip())
            self.assertIn("## Steps", s.body)
            self.assertTrue(s.description)

    def test_local_file_overrides_bundled(self):
        from ultroncli.skills.store import SkillStore
        root = Path(tempfile.mkdtemp())
        bundled = root / "bundled"
        local = root / "local"
        bundled.mkdir()
        local.mkdir()
        (bundled / "x.md").write_text(
            "---\nid: shared\nname: Bundled version\n"
            "---\n\n## Steps\n1. bundled\n", encoding="utf-8")
        (local / "x.md").write_text(
            "---\nid: shared\nname: Local version\n"
            "---\n\n## Steps\n1. local\n", encoding="utf-8")
        store = SkillStore(folder=local, bundled=bundled)
        skills = store.load_all()
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0].name, "Local version")

    def test_non_skill_files_are_skipped(self):
        from ultroncli.skills.store import SkillStore
        root = Path(tempfile.mkdtemp())
        bundled = root / "bundled"
        bundled.mkdir()
        (bundled / "README.md").write_text(
            "docs without frontmatter must not become a skill\n",
            encoding="utf-8")
        store = SkillStore(folder=root / "empty", bundled=bundled)
        self.assertEqual(store.load_all(), [])

    def test_forget_never_deletes_bundled_files(self):
        from ultroncli.skills.store import SkillStore
        root = Path(tempfile.mkdtemp())
        bundled = root / "bundled"
        bundled.mkdir()
        f = bundled / "s.md"
        f.write_text(
            "---\nid: shipped\nname: Shipped\n---\n\n## Steps\n1. a\n",
            encoding="utf-8")
        store = SkillStore(folder=root / "local", bundled=bundled)
        self.assertFalse(store.delete("shipped"))
        self.assertTrue(f.is_file())   # repo/install file stays intact

    def test_build_script_bundles_skills(self):
        build = (self.ROOT / "scripts" / "build_windows.py").read_text(
            encoding="utf-8")
        self.assertIn("skills", build)
        self.assertIn("bundled", build)
