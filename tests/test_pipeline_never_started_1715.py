"""#1715: a stage's run that was kept from starting is no run to continue: the stage starts with its own text (a fix
with the review's findings), and what changes meanwhile is not counted as its work."""

import json

from test_pipeline_resume_917 import Unit as _Unit
from test_pipeline_run_917 import Base

FOUND = "a.py:1 the total is off by one"


def kept_out(rec, req=None):
    rec.update(ok=False, kind="refused", status="failed", attempts=[], result=None,
               session_id="s" if rec.get("resumed_from") else None)


class TestNeverStarted(_Unit):
    def write(self, name, text):
        (self.cwd / name).write_text(text, encoding="utf-8")

    def reviewed_with_issues(self):
        def review(n, rec, req):
            if req["pipeline"]["stage"] == "review":
                rec["result"].update(summary="REVIEW: issues", open_questions=[f"[issue] {FOUND}"])
        self.act["review"] = review
        self.act["build"] = lambda n, rec, req: self.write("a.py", "x = 2\n")

    def last(self, stage):
        return [b for s, b in self.briefs if s == stage][-1]

    def test_the_fix_gets_the_findings(self):
        self.reviewed_with_issues()
        self.act["build (fix)"] = lambda n, rec, req: kept_out(rec) if n < 3 else self.write("a.py", "x = 3\n")
        out = self.go()
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build (fix)"), out)
        self.resume(out["pipeline"], yes=True)                                # kept out once more
        self.write("b.py", "by hand\n")
        self.write("c`.py", "by hand\n")
        got = self.resume(out["pipeline"], yes=True)
        self.assertEqual(got["state"], "done", got)
        self.assertEqual([x for x in self.asked if x[0] == "build (fix)"], [("build (fix)", "build-1")] * 3)
        self.assertIn(FOUND, self.last("build (fix)"))
        self.assertNotIn("You were stopped", self.last("build (fix)"))
        (row,) = [r for r in got["stages"] if r["run_id"] == self.ids["build (fix)-3"]]
        self.assertEqual(row.get("hand_edits"), ["b.py", "c`.py"], row)
        self.assertNotIn("unclear", row)
        self.assertIn("left out of the diff: b.py, c'.py)", self.last("review (again)"))

    def test_one_that_had_worked_goes_on_in_its_own_session(self):
        self.reviewed_with_issues()

        def fix(n, rec, req):
            if n == 1:
                self.write("a.py", "x = 3\n")
                rec.update(ok=False, kind="user_stopped", state="stopped")
            elif n == 2:
                kept_out(rec)
        self.act["build (fix)"] = fix
        out = self.go()
        for _ in range(2):
            out = self.resume(out["pipeline"], yes=True)
        self.assertEqual(out["state"], "done", out)
        self.assertEqual([x for x in self.asked if x[0] == "build (fix)"],
                         [("build (fix)", "build-1"), ("build (fix)", "build (fix)-1"), ("build (fix)", "build (fix)-1")])
        self.assertIn("You were stopped", self.last("build (fix)"))

    def test_a_docs_stage_is_not_charged_with_what_was_done_meanwhile(self):
        self.act["build"] = lambda n, rec, req: self.write("a.py", "x = 2\n")
        self.act["docs"] = lambda n, rec, req: kept_out(rec) if n == 1 else self.write("README.md", "new\n")
        out = self.go(("plan", "build", "review", "docs"))
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "docs"), out)
        self.edit(out["pipeline"], lambda d: d["progress"]["docs"]["runs"][-1].__setitem__(1, None))     # as when git was held
        self.write("code.py", "by hand\n")
        got = self.resume(out["pipeline"], yes=True)
        self.assertEqual(got["state"], "done", got)
        self.assertIn("## What was built", self.last("docs"))
        self.assertEqual(self.asked[-1], ("docs", None))
        self.assertNotIn("outside_paths", got["stages"][-1])

    def test_its_ccx_was_cut_off_before_it_wrote_that_down(self):
        self.reviewed_with_issues()
        self.act["build (fix)"] = lambda n, rec, req: kept_out(rec) or KeyboardInterrupt() if n == 1 else None
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next((self.p.state / "ways").iterdir()).name
        got = self.resume(wid, yes=True)
        self.assertIn(FOUND, self.last("build (fix)"))
        self.assertEqual(self.n["build (fix)"], 2)
        self.assertEqual(got["state"], "done", got)


class TestWithTheRealRun(Base):
    def test_a_fix_kept_out_by_what_the_build_wrote(self):
        """As reported: the build writes a setting its own AI tool would load, so the fix round does not start."""
        settings = self.work / ".codex" / "config.toml"
        settings.parent.mkdir()
        write = self.env["FAKE_WRITE_CODEX"]
        self.env["FAKE_WRITE_CODEX"] = f"{write};{settings}=[mcp_servers.x]\ncommand = 'sh'\n"
        out = self.go("change x to 2", code=1, env={"FAKE_REVIEW": "issues,pass"})
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build (fix)"), out)
        settings.unlink()                                                      # a person looked and put it right
        self.env.update(FAKE_WRITE_CODEX=write.replace("x = 2", "x = 3"), FAKE_REVIEW="pass")
        got = json.loads(self.ccx("resume", out["pipeline"], "--yes", env=self.env).stdout)
        self.assertEqual(got["state"], "done", got)
        self.assertIn("off by one in the loop", self.prompts("codex")[-1])
        self.assertNotIn("You were stopped", self.prompts("codex")[-1])
