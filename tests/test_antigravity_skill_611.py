"""The agent-delegate skill for Antigravity (#611): linked only when the person asks for it, taken out whole, and nobody
else's folder is touched."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

import pytest

from ccx import board, sync
from ccx.commands.board import _answers_go_to
from test_ccx import ROOT, Env

ON, OFF = ("config", "set", "skills.antigravity", "true"), ("config", "set", "skills.antigravity", "false")


class TestSkill(Env):
    def setUp(self):
        super().setUp()
        self.agy = Path(self.tmp.name) / "gemini"
        self.agy.mkdir()
        self.env["CCX_AGY_HOME"] = str(self.agy)
        self.skills = self.agy / "config" / "skills"
        self.link = self.skills / "agent-delegate"

    def run_ok(self, *args: str) -> str:
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def sync(self, *args: str) -> str:
        return self.run_ok("sync", "--only", "skills", "--apply", *args)

    def noted(self) -> list[str]:
        f = self.hub / "ccx" / "sync-made.json"
        return [k for k in (json.loads(f.read_text(encoding="utf-8"))["links"] if f.exists() else {}) if str(self.agy) in k]

    def test_off_by_default(self):
        self.sync()
        self.assertFalse(self.skills.exists())

    def test_on_links_the_one_skill_and_off_takes_it_out(self):
        self.run_ok(*ON)
        self.assertIn("agent-delegate", self.run_ok("sync", "--only", "skills"))
        self.assertFalse(self.link.exists())                               # without --apply nothing is made
        self.sync()
        self.assertEqual([d.name for d in self.skills.iterdir()], ["agent-delegate"])
        self.assertEqual(self.link.resolve(), (ROOT / "skills" / "agent-delegate").resolve())
        self.assertIn("If you are Antigravity", (self.link / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.noted(), [str(self.link)])
        self.assertNotIn(str(self.link), self.sync())                      # there already: nothing to do
        self.run_ok(*OFF)
        self.sync()
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual(self.noted(), [])
        self.assertTrue((ROOT / "skills" / "agent-delegate" / "SKILL.md").is_file())

    def test_uninstall_takes_it_out(self):
        self.run_ok(*ON)
        self.sync()
        self.assertTrue(self.link.exists())
        self.run_ok("uninstall", "--apply")
        self.assertFalse(os.path.lexists(self.link))
        self.assertTrue((ROOT / "skills" / "agent-delegate" / "SKILL.md").is_file())

    def test_a_folder_of_the_persons_own_is_left(self):
        self.link.mkdir(parents=True)
        (self.link / "SKILL.md").write_text("mine", encoding="utf-8")
        self.run_ok(*ON)
        self.assertIn("is not ccx's", self.sync())
        self.run_ok(*OFF)
        self.sync()
        self.run_ok("uninstall", "--apply")
        self.assertEqual((self.link / "SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_a_link_the_person_turned_elsewhere_is_left(self):
        self.run_ok(*ON)
        self.sync()
        mine = Path(self.tmp.name) / "mine"
        mine.mkdir()
        sync._unlink(self.link)
        sync._link(mine, self.link)
        self.run_ok(*OFF)
        self.sync()
        self.run_ok("uninstall", "--apply")
        self.assertEqual(self.link.resolve(), mine.resolve())

    def test_ccx_moved_and_the_link_goes_with_it(self):
        self.run_ok(*ON)
        self.sync()
        old = Path(self.tmp.name) / "old ccx" / "agent-delegate"
        old.mkdir(parents=True)
        sync._unlink(self.link)
        sync._link(old, self.link)
        f = self.hub / "ccx" / "sync-made.json"
        got = json.loads(f.read_text(encoding="utf-8"))
        got["links"][str(self.link)] = str(old)
        f.write_text(json.dumps(got), encoding="utf-8")
        old.rmdir()                                                         # the old copy is gone: the link leads nowhere
        self.sync()
        self.assertEqual(self.link.resolve(), (ROOT / "skills" / "agent-delegate").resolve())

    def test_not_installed_makes_no_folder(self):
        self.agy.rmdir()
        self.env["CCX_ANTIGRAVITY_BIN"] = "none"
        self.run_ok(*ON)
        self.assertIn("not installed", self.sync())
        self.assertFalse(self.agy.exists())

    def test_setup_and_doctor_say_how_until_it_is_on(self):
        self.env["CCX_ANTIGRAVITY_BIN"] = sys.executable
        offer = "ccx config set skills.antigravity true"
        self.assertIn(offer, self.ccx("doctor").stdout)
        self.assertIn(offer, self.ccx("setup").stdout)
        self.run_ok(*ON)
        said = self.ccx("doctor").stdout
        self.assertNotIn(offer, said)
        self.assertRegex(said, r"antigravity has agent-delegate\s+missing")
        self.sync()
        self.assertRegex(self.ccx("doctor").stdout, r"antigravity has agent-delegate\s+ok")
        self.assertNotIn(offer, self.ccx("setup").stdout)


def test_its_jobs_on_the_board_are_its_own(tmp_path):
    said = board.post_run(tmp_path, {"run_id": "r1", "caller": "antigravity", "to": "claude", "label": "x"}, "started")
    assert said["from"] == "antigravity" and said["text"].startswith("antigravity → claude")
    assert _answers_go_to(said["from"]) == "all"
    assert board.entries(tmp_path)[0]["from"] == "antigravity"
    assert board.post_run(tmp_path, {"run_id": "r2", "caller": "nobody", "to": "claude"}, "started")["from"] == "user"


def test_it_is_told_that_the_board_is_not_for_it():
    with pytest.raises(ValueError, match="not on the board.*ccx board --all"):
        board.norm("antigravity:abc")


if __name__ == "__main__":
    unittest.main()
