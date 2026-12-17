"""#1265: a stage stopped in its run, the files edited by hand, then `ccx resume w-... --yes`. The continued run often
changes nothing more (the stage had done its work before the stop); "nothing changed" is then counted from the
stage's first start to the stop, and the hand edits are recorded apart, neither the stage's nor a reason to fail.

| stopped stage        | done before the stop | hand edit | continued run | result                              |
|----------------------|----------------------|-----------|---------------|-------------------------------------|
| build                | a.py                 | yes       | no_changes    | done; a.py its own, notes.txt hand   |
| build                | a.py                 | no        | no_changes    | done                                 |
| build                | nothing              | yes       | no_changes    | failed (kind no_changes), as before  |
| build (fix)          | a.py                 | yes       | no_changes    | done                                 |
| docs                 | README.md            | yes       | no_changes    | done; notes.txt not the docs stage's |
| build (fake CLIs)    | a.py                 | yes       | real resume   | done; the review sees the build's diff |
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pipeline_resume_917 import StopResume, Unit, stopped  # noqa: E402


def write(path: Path, text: str):
    path.write_text(text, encoding="utf-8")


class TheTable(Unit):
    def cut_then(self, stage, did, *, edit=True, kinds=("plan", "build", "review"), **kw):
        """`stage` stops in its first run after `did()` ran; the person edits notes.txt (when `edit`); its continued
        run changes nothing more."""
        def act(n, rec, req):
            if n == 1:
                did()
                stopped(rec)
            else:
                rec.update(kind="no_changes", no_changes=True)
        self.act[stage] = act
        out = self.go(kinds, **kw)
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", stage), out.get("why"))
        if edit:
            write(self.cwd / "notes.txt", "by hand")
        return self.resume(out["pipeline"], yes=edit)

    def row(self, out, stage):
        return [s for s in out["stages"] if s["stage"] == stage][-1]

    def test_build_that_had_done_its_work_and_a_hand_edit(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"))
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual((row["changed_before_stop"], row["hand_edits"]), (["a.py"], ["notes.txt"]))
        self.assertEqual(self.asked[1:3], [("build", None), ("build", "build-1")])

    def test_build_that_had_done_its_work_no_hand_edit(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"), edit=False)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertNotIn("hand_edits", self.row(out, "build"))

    def test_build_that_had_done_nothing_still_fails(self):
        out = self.cut_then("build", lambda: None)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
        self.assertIn("no_changes", out["why"])
        self.assertNotIn("changed_before_stop", self.row(out, "build"))

    def test_the_fix_round(self):
        def review(n, rec, req):
            rec["result"].update(summary="REVIEW: issues", open_questions=["[must] fix it"])
        self.act["review"] = review
        out = self.cut_then("build (fix)", lambda: write(self.cwd / "a.py", "x = 3\n"))
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build (fix)")
        self.assertEqual((row["changed_before_stop"], row["hand_edits"]), (["a.py"], ["notes.txt"]))

    def test_the_docs_stage(self):
        out = self.cut_then("docs", lambda: write(self.cwd / "README.md", "x is 2"), kinds=("build", "docs"))
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertNotIn("outside_paths", self.row(out, "docs"))


class WithTheFakeCLIs(StopResume):
    def test_build_stopped_after_its_work_hand_edit_yes(self):
        wid = self.stop_at("build", "e1")
        write(self.work / "notes.txt", "by hand")
        ask = self.cli("resume", wid, code=1)
        self.assertTrue(ask["needs_yes"], ask)
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done", out.get("why"))
        build = [s for s in out["stages"] if s["stage"] == "build"][-1]
        self.assertEqual((build["changed_before_stop"], build["hand_edits"]), (["a.py"], ["notes.txt"]))
        review = [x for x in self.prompts("claude") if "[ccx review" in x][-1]
        self.assertIn("+x = 2", review)                         # the build's change, not an empty one
        self.assertIn("edited by hand while the build was stopped, not by the builder: notes.txt", review)
        for cmd in out["undo"]:                                  # the receipt's undo puts the build back
            self.cli(*cmd.split()[1:])
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertEqual(json.loads(json.dumps(out["undo"])), out["undo"])
