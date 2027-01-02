"""The agent-delegate skill for Antigravity (#611): linked only when the person asks for it, taken out whole, and nobody
else's folder is touched."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from ccx import board, sync, viewdata
from test_ccx import FAKES, ROOT, Env

ON, OFF = ("skills", "antigravity", "on"), ("skills", "antigravity", "off")
OURS = ROOT / "skills" / "agent-delegate"


class TestSkill(Env):
    def setUp(self):
        super().setUp()
        self.agy = Path(self.tmp.name) / "gemini"
        (self.agy / "antigravity-cli").mkdir(parents=True)
        self.env["CCX_AGY_HOME"] = str(self.agy)
        self.skills = self.agy / "config" / "skills"
        self.link = self.skills / "agent-delegate"
        self.record = self.hub / "ccx" / "sync-made.json"

    def run_ok(self, *args: str) -> str:
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def noted(self) -> list[str]:
        links = json.loads(self.record.read_text(encoding="utf-8"))["links"] if self.record.exists() else {}
        return [k for k in links if str(self.agy) in k]

    def assertOurs(self):
        self.assertEqual(self.link.resolve(), OURS.resolve())
        self.assertTrue((OURS / "SKILL.md").is_file())

    def assertGone(self):
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual(self.noted(), [])
        self.assertTrue((OURS / "SKILL.md").is_file())                     # the link went, not what it led to

    def test_a_sync_alone_links_nothing(self):
        self.run_ok("sync", "--only", "skills", "--apply")
        self.assertFalse(self.skills.exists())

    def test_on_links_the_one_skill_and_off_takes_it_out(self):
        self.assertIn("dry run", self.run_ok(*ON))
        self.assertFalse(self.link.exists())
        self.run_ok(*ON, "--apply")
        self.assertEqual([d.name for d in self.skills.iterdir()], ["agent-delegate"])
        self.assertOurs()
        self.assertIn("If you are Antigravity", (self.link / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.noted(), [str(self.link)])
        self.assertIn("nothing to do", self.run_ok(*ON, "--apply"))
        self.assertNotIn(str(self.link), self.run_ok("sync", "--only", "skills", "--apply"))
        self.assertIn("dry run", self.run_ok(*OFF))
        self.assertOurs()
        self.run_ok(*OFF, "--apply")
        self.assertGone()

    def test_from_the_install_to_an_accepted_job_and_out_again(self):
        """What someone does, with a made-up Claude: the skill, a job from a command of Antigravity's, its verdict, uninstall."""
        self.run_ok(*ON, "--apply")
        self.env.update(ANTIGRAVITY_AGENT="1", ANTIGRAVITY_CONVERSATION_ID="c-1", CCX_CLAUDE_BIN=str(FAKES / "fake_claude.py"))
        r = self.ccx("run", "--to", "claude", "--mode", "read", "--cwd", str(self.work), "Say what this folder is for")
        run = json.loads(r.stdout)["run_id"]
        self.run_ok("verify", run, "--ok", "1")
        said = self.ccx("show", run, "--full").stdout                       # the record, then lines for a person
        rec = json.JSONDecoder().raw_decode(said)[0]
        self.assertEqual((rec["caller"], rec["lead_session"], rec["to"]), ("antigravity", "c-1", "claude"))
        self.assertIn("judged right by an AI (antigravity)", said)
        for k in ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID"):
            del self.env[k]
        self.assertIn(f"the folder {self.skills.parent}: ", self.run_ok("uninstall"))
        self.assertIn(f"`{sync.AGY_SKILL_ON}`, then `ccx doctor`", self.run_ok("uninstall", "--apply"))
        self.assertGone()
        self.assertFalse(self.skills.parent.exists())                       # both made for the link, and empty
        self.assertNotIn(sync.AGY_SKILL_ON, self.run_ok("uninstall", "--apply"))

    def test_off_takes_the_folders_made_for_it_along(self):
        self.run_ok(*ON, "--apply")
        self.run_ok(*OFF, "--apply")
        self.assertFalse(self.skills.parent.exists())
        self.assertEqual(json.loads(self.record.read_text(encoding="utf-8")).get("folders"), {})
        self.run_ok(*ON, "--apply")
        (self.skills.parent / "hooks.json").write_text("{}", encoding="utf-8")
        self.run_ok(*OFF, "--apply")
        self.assertEqual([x.name for x in self.skills.parent.iterdir()], ["hooks.json"])

    def test_ccx_moved_and_no_sync_since(self):
        for what in (OFF, ("uninstall",)):
            self.moved()
            self.run_ok(*what, "--apply")
            self.assertGone()

    def test_a_folder_of_the_persons_own_is_left(self):
        self.link.mkdir(parents=True)
        (self.link / "SKILL.md").write_text("mine", encoding="utf-8")
        for what in (ON, OFF):
            self.assertIn("no record that it made it", self.run_ok(*what, "--apply"))
        self.run_ok("uninstall", "--apply")
        self.assertEqual((self.link / "SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_a_link_the_person_turned_elsewhere_is_left(self):
        self.run_ok(*ON, "--apply")
        mine = Path(self.tmp.name) / "mine"
        mine.mkdir()
        sync._unlink(self.link)
        sync._link(mine, self.link)
        self.run_ok("sync", "--only", "skills", "--apply")
        said = self.run_ok(*OFF, "--apply")
        self.assertIn("left as it is", said)
        self.assertIn("leads elsewhere than where ccx made it lead", said)
        self.run_ok("uninstall", "--apply")
        self.assertEqual(self.link.resolve(), mine.resolve())

    def test_a_record_that_cannot_be_read_is_said_when_it_is_turned_off(self):
        self.run_ok(*ON, "--apply")
        self.record.write_text("{ not json", encoding="utf-8")
        said = self.run_ok(*OFF, "--apply")
        self.assertIn("cannot be read", said)
        self.assertIn("remove it yourself", said)
        self.assertOurs()

    def moved(self) -> None:
        """ccx stood elsewhere when it made the link, and that copy is gone."""
        self.run_ok(*ON, "--apply")
        old = Path(self.tmp.name) / "old ccx" / "agent-delegate"
        old.mkdir(parents=True)
        sync._unlink(self.link)
        sync._link(old, self.link)
        got = json.loads(self.record.read_text(encoding="utf-8"))
        got["links"][str(self.link)] = str(old)
        self.record.write_text(json.dumps(got), encoding="utf-8")
        old.rmdir()

    def test_ccx_moved_and_a_sync_of_the_skills_takes_the_link_along(self):
        self.moved()
        self.assertRegex(self.ccx("doctor").stdout, r"antigravity has agent-delegate\s+missing .*ccx sync --apply")
        self.run_ok("sync", "--only", "hooks", "--apply")
        self.assertFalse(self.link.exists())                                # not asked for the skills
        self.run_ok("sync", "--only", "skills", "--apply")
        self.assertOurs()
        self.run_ok(*OFF, "--apply")
        self.assertGone()

    def test_moved_and_no_record_of_it_as_in_another_hub(self):
        self.moved()
        self.record.unlink()
        for said in (self.ccx("doctor").stdout, self.run_ok("sync", "--only", "skills", "--apply"), self.run_ok(*ON, "--apply")):
            self.assertIn(sync.AGY_SKILL_AGAIN, said)
        sync._unlink(self.link)
        self.run_ok(*ON, "--apply")
        self.assertOurs()

    def test_also_where_the_persons_own_script_links_the_other_skills(self):
        self.run_ok("init", "--external-sync", f'"{sys.executable}" --version', "--force")
        self.moved()
        self.run_ok("sync", "--only", "skills", "--apply")
        self.assertOurs()

    def test_not_installed_makes_no_folder(self):
        (self.agy / "antigravity-cli").rmdir()                              # ~/.gemini alone may be Gemini CLI's
        self.env["CCX_ANTIGRAVITY_BIN"] = "none"
        self.assertIn("not installed", self.run_ok(*ON, "--apply"))
        self.assertFalse(self.skills.exists())
        self.assertNotIn("antigravity has", self.ccx("doctor").stdout)

    def test_setup_and_doctor_say_how_until_it_is_on(self):
        for has in ({"CCX_ANTIGRAVITY_BIN": "none"}, {"CCX_ANTIGRAVITY_BIN": sys.executable}):      # the desktop app alone; agy
            self.env.update(has)
            self.assertIn(sync.AGY_SKILL_ON, self.ccx("doctor").stdout)
            self.assertIn(sync.AGY_SKILL_ON, self.ccx("setup").stdout)
        self.run_ok(*ON, "--apply")
        self.assertRegex(self.ccx("doctor").stdout, r"antigravity has agent-delegate\s+ok")
        self.assertNotIn(sync.AGY_SKILL_ON, self.ccx("setup").stdout)


def test_its_jobs_on_the_board_are_its_own(tmp_path):
    said = board.post_run(tmp_path, {"run_id": "r1", "caller": "antigravity", "to": "claude", "label": "x"}, "started")
    assert said["from"] == "antigravity" and said["text"].startswith("antigravity → claude")
    assert board.entries(tmp_path)[0]["from"] == "antigravity"
    assert board.post_run(tmp_path, {"run_id": "r2", "caller": "nobody", "to": "claude"}, "started")["from"] == "user"


@pytest.mark.parametrize("sender, to", [("antigravity:c-1", "all"), ("user", "all"), ("codex:s", "codex:s"), ("dsh", "dsh")])
def test_an_answer_goes_where_someone_reads_it(sender, to):
    assert board.answers_go_to(sender) == viewdata._reply_address({"from": sender}) == to


def test_it_is_told_that_the_board_is_not_for_it():
    with pytest.raises(ValueError, match="not on the board.*ccx board --all"):
        board.norm("antigravity:abc")
