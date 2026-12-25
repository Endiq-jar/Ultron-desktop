"""The shipped skill library and how Ultron finds the right one.

The repo ships 100+ skills. Only a slice fits into a prompt, so the index
must surface the relevant ones first and the rest must stay reachable
through ``skill_list query=...``.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ULTRON_UDATA", tempfile.mkdtemp(prefix="ultron-skills-"))
os.environ["ULTRON_MOCK"] = "1"

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ROOT / "ultroncli" / "skills" / "bundled"


class TestSkillLibrary(unittest.TestCase):
    def test_library_is_shipped(self):
        from ultroncli.skills.store import BUNDLED_DIR, SkillStore
        self.assertEqual(BUNDLED_DIR, BUNDLED)
        skills = SkillStore(bundled=BUNDLED,
                            folder=Path(tempfile.mkdtemp())).load_all()
        self.assertGreaterEqual(len(skills), 100, "the uploaded library")
        ids = {s.id for s in skills}
        self.assertEqual(len(ids), len(skills), "ids must be unique")
        for sk in skills:
            self.assertTrue(sk.description, sk.id)
            self.assertIn("## Steps", sk.body, sk.id)

    def test_starter_skills_survive(self):
        from ultroncli.skills.store import SkillStore
        ids = {s.id for s in SkillStore(
            folder=Path(tempfile.mkdtemp()), bundled=BUNDLED).load_all()}
        # clean-windows-temp was replaced by the learned v2, fix-no-internet
        # was not in the archive and must still ship
        self.assertIn("clean-windows-temp", ids)
        self.assertIn("fix-no-internet", ids)

    def test_no_archive_left_in_the_repo(self):
        leftovers = list(BUNDLED.glob("*.zip")) + list(BUNDLED.glob("*.tar*"))
        self.assertEqual(leftovers, [], "the upload archive must be extracted, "
                                        "not committed")

    def test_every_file_is_plain_lf_markdown(self):
        for path in BUNDLED.glob("*.md"):
            raw = path.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{path.name} has CRLF line endings")
            self.assertTrue(raw.startswith(b"---"), path.name)


class TestRelevantIndex(unittest.TestCase):
    """The prompt slice must hold the skills that match the request."""

    def setUp(self):
        from ultroncli.skills.store import SkillStore
        self.store = SkillStore()

    def test_context_pulls_matching_skills_to_the_front(self):
        lines = self.store.index_lines(
            "my laptop is slow and the disk is full, free some space")
        self.assertIn("Clean Windows temp junk", lines[0])
        top = " ".join(lines[:5]).lower()
        self.assertTrue("temp" in top or "disk" in top, top)

    def test_gaming_request(self):
        lines = self.store.index_lines("optimize my pc for gaming, boost fps")
        self.assertIn("Optimize for Gaming", lines[0])

    def test_pdf_request(self):
        top = self.store.index_lines("summarize this pdf for me")[:3]
        self.assertTrue(any("PDF" in line for line in top), top)

    def test_no_context_keeps_old_order(self):
        plain = self.store.index_lines()
        self.assertEqual(plain, self.store.index_lines(""))
        self.assertEqual(len(plain), len(self.store.load_all()))

    def test_limit(self):
        self.assertEqual(len(self.store.index_lines(limit=5)), 5)


class TestSkillSearch(unittest.TestCase):
    def setUp(self):
        from ultroncli.skills.store import SkillStore
        self.store = SkillStore()

    def test_search_finds_by_trigger(self):
        names = [s.name for s in self.store.search("gaming")]
        self.assertTrue(any("Gaming" in n for n in names), names)

    def test_search_is_bounded(self):
        self.assertLessEqual(len(self.store.search("file", limit=4)), 4)
        self.assertGreaterEqual(len(self.store.search("file", limit=4)), 1)

    def test_search_without_matches(self):
        self.assertEqual(self.store.search("zxqvbnm"), [])

    def test_skill_list_tool_query(self):
        from ultroncli.core.tools import execute
        out = execute("skill_list", {"query": "backup"})
        self.assertIn("backup", out.lower())
        self.assertNotIn("No skill matches", out)
        # the whole list is still available without a query
        full = execute("skill_list", {})
        self.assertGreaterEqual(len(full.splitlines()), 100)

    def test_skill_list_tool_miss(self):
        from ultroncli.core.tools import execute
        out = execute("skill_list", {"query": "zxqvbnm"})
        self.assertIn("No skill matches", out)
        self.assertIn("broader word", out)


class TestPromptBudget(unittest.TestCase):
    def _prompt(self, cfg, index, user_text):
        from ultroncli.core import prompts
        return prompts.build_system_prompt(cfg, index, [], provider_name="mock")

    def test_slice_is_capped_and_the_rest_is_advertised(self):
        from ultroncli.config import get_config
        from ultroncli.skills.store import SkillStore
        cfg = get_config()
        cfg.setdefault("learning", {})["max_skills_in_prompt"] = 6
        index = SkillStore().index_lines("clean up my disk space")
        text = self._prompt(cfg, index, "clean up my disk space")
        shown = [line.split(" (v")[0] for line in index[:6]]
        hidden = [line.split(" (v")[0] for line in index[6:20]]
        for name in shown:
            self.assertIn(name, text)
        for name in hidden:
            self.assertNotIn(f"  - {name} (v", text)
        self.assertIn(f"plus {len(index) - 6} more skills not listed here", text)
        self.assertIn("skill_list", text)
        self.assertIn("Clean Windows temp junk", text)

    def test_no_hint_when_everything_fits(self):
        from ultroncli.config import get_config
        cfg = get_config()
        cfg.setdefault("learning", {})["max_skills_in_prompt"] = 40
        text = self._prompt(cfg, ["Only skill (v1, uses 0) - one line"], "")
        self.assertNotIn("more skills not listed here", text)


class TestAgentUsesTheRequest(unittest.TestCase):
    def test_system_message_ranks_by_the_user_message(self):
        from ultroncli.core.agent import Agent
        from ultroncli.config import get_config
        cfg = get_config()
        cfg.setdefault("learning", {})["max_skills_in_prompt"] = 5
        agent = Agent(cfg=cfg)
        prompt = agent.system_message(
            [{"role": "user", "content": "my pc is slow, free up disk space"}]
        )["content"]
        self.assertIn("Clean Windows temp junk", prompt)
        self.assertIn("plus", prompt)

    def test_multimodal_content(self):
        from ultroncli.core.agent import _last_user_text
        messages = [{"role": "user", "content": [
            {"type": "text", "text": "resize these images"},
            {"type": "image_url", "image_url": {"url": "data:..."}}]}]
        self.assertIn("resize these images", _last_user_text(messages))
        self.assertEqual(_last_user_text([]), "")
        self.assertEqual(_last_user_text(None), "")


if __name__ == "__main__":
    unittest.main()
