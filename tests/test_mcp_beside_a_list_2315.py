"""A piece that a list (`ccx q`) goes on with is not gone on with over MCP too (#2315): the same work was done, and paid for, twice.
Fake AI tools; each of their starts is counted."""
import json
import os
import subprocess
import unittest

from ccx import firstchange, ledger, queue as wq, queueruns
from ccx.config import Paths
from test_mcp_jobs import JobsEnv


class TestBesideAList(JobsEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)

    def q(self, *args, root=None, **env):
        return self.ccx("q", *args, "--cwd", str(root or self.repo), env=env)

    def item(self, i="q1", root=None):
        return wq.load(root or self.repo)["items"][i]

    def piece(self, *yes, root=None, **env):
        """A piece the list did once. -> its run"""
        self.q("add", "write half.py", "--mode", "write", "--to", "codex", root=root)
        for word in yes:
            self.q(word, root=root)
        said = self.q("run", "--from", "claude", "--once", root=root, **env).stdout
        self.assertTrue(self.item(root=root).get("run"), said)
        return self.item(root=root)["run"]

    def limited(self, *yes):
        """One that really met its usage limit half way, with nobody else to take over: the list made it ready to go on."""
        run = self.piece(*yes, FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none")
        self.assertEqual((self.item()["status"], self.item()["resume"]), ("todo", "limit"))
        return run

    def worked(self):
        """How each AI began that was started for the work: in a conversation it had before, or in a new one."""
        return ["resume" in c["argv"] or "--resume" in c["argv"] for c in self.calls() if c.get("prompt") and "[ccx review" not in c["prompt"]]

    def refused(self, run, does=" run`", **more):
        before, c = (self.runs(), self.worked()), self.client("write")
        for only_look in {}, {"plan_only": True}:
            said = c.call("run", True, task="go on", after=run, **more, **only_look)
            self.assertIn("goes on with it", said["error"])
            self.assertIn(does, said["error"])
        self.assertEqual((self.runs(), self.worked()), before, "something was started")

    def goes_on(self, run, **more):
        """Over MCP, as with any other job. -> its run"""
        before, c = self.worked(), self.client("write")
        out = self.done(c, c.call("run", task="go on", after=run, **more)["id"])
        self.assertEqual(len(self.worked()), len(before) + 1, out)
        return out["id"]

    def once(self, *yes, **more):
        run = self.limited(*yes)
        self.refused(run, **more)
        self.assertEqual(self.worked(), [False])
        self.q("run", "--from", "claude", "--once")
        self.assertEqual(self.worked(), [False, True])
        self.assertEqual([x for x in self.runs() if ledger.load_run(self.p, x).get("resumed_from") == run], [self.item()["run"]])

    def test_after_a_limit_it_is_done_once(self):
        self.once()

    def test_nor_does_another_ai_begin_with_it(self):
        self.once(to="claude", mode="read")

    def test_nor_where_the_person_said_yes_to_the_list(self):
        self.once("nod")

    def test_a_yes_that_does_not_cover_it_any_more_is_named(self):
        run = self.limited("nod")
        wq.update(self.repo, "q1", brief="write half.py, and more")
        self.refused(run, does=" nod`, once the person agrees to that")

    def test_after_two_limits_the_first_round_is_the_list_s_too(self):
        run = self.limited()
        self.q("run", "--from", "claude", "--once", FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none")
        self.assertEqual((self.item()["status"], self.item()["run"] == run), ("todo", False))
        self.refused(run)
        self.refused(self.item()["run"])

    def test_one_that_asks_gets_its_answer_from_the_list(self):
        run = self.piece("nod", FAKE_STATUS="blocked", FAKE_QUESTION="Which currency?")
        self.assertEqual(wq.open_question(self.item())["id"], "q1.1")
        self.refused(run, does=' decide q1.1 --answer "..."`')

    def test_while_the_list_is_at_work_no_command_is_named(self):
        run = self.limited()
        wq.update(self.repo, "q1", status="doing", live="20990101-000000-0000")
        (wq.qdir(self.repo) / queueruns.RUNNER).write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        self.refused(run, does="The list is at work now")

    def test_a_round_cut_off_with_its_list_is_the_list_s_as_is_the_one_before(self):
        """Without a yes `ccx q run` leaves such a piece as it is: `ccx q resume` goes on with it, once."""
        run = self.limited()
        self.q("run", "--from", "claude", "--once", FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none")
        live = self.item()["run"]
        self.assertNotEqual(live, run)
        wq.update(self.repo, "q1", status="doing", run=run, live=live)          # as the list stood while it was at work on `live`
        for rid in run, live:
            self.refused(rid, does=" resume`")
        began = len(self.worked())
        self.q("run", "--from", "claude", "--once")
        self.assertEqual(len(self.worked()), began)
        self.q("resume", "--from", "claude", "--once")
        self.assertEqual((len(self.worked()), self.item()["status"] in ("todo", "doing")), (began + 1, False))

    def test_one_that_waits_until_the_piece_before_it_is_put_right(self):
        self.q("add", "write first.py", "--mode", "write", "--to", "codex")
        self.q("add", "write half.py", "--mode", "write", "--to", "codex", "--dep", "q1")
        self.q("run", "--from", "claude", "--once")
        self.q("done", "q1", "--ok", "1")
        self.q("run", "--from", "claude", "--once", FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none")
        run = self.item("q2").get("run")
        self.assertEqual((self.item("q2")["status"], self.item("q2").get("resume")), ("todo", "limit"))
        self.q("done", "q1", "--ok", "0")
        self.assertEqual(self.item("q2")["status"], "dep_blocked")
        self.refused(run, does=" run`, once q1 is put right")

    def test_a_correction_after_the_review_belongs_to_it(self):
        """The list knows the run by its first id, MCP by its last."""
        run = self.limited()
        first = self.p.runs / run
        fix = {**ledger.read_record(first / "run.json"), "run_id": f"{run[:-4]}zzzz", "review_round": 1, "resumed_from": run}
        (self.p.runs / fix["run_id"]).mkdir()
        ledger.write_record(self.p.runs / fix["run_id"], fix)
        ledger.write_record(first, {**ledger.read_record(first / "run.json"), "fixed_by": fix["run_id"], "review_fix_run": fix["run_id"]})
        for rid in run, fix["run_id"]:
            self.refused(rid)

    def test_what_the_list_let_go_of_goes_on(self):
        run = self.limited()
        for fields in {"status": "done"}, {"status": "blocked", "why": wq.STOPPED}, {"status": "failed"}:
            with self.subTest(fields):
                wq.update(self.repo, "q1", **fields)
                self.goes_on(run)

    def test_one_that_stopped_because_files_have_to_change_goes_on_here_and_the_list_does_not_do_it_again(self):
        """The list waits for somebody to let a run change files, and never does that by itself, under a yes neither."""
        for i, yes in ("q1", False), ("q2", True):
            with self.subTest(yes=yes):
                self.q("add", f"look at {i}", "--mode", "read", "--to", "codex")
                if yes:
                    self.q("nod")
                self.q("run", "--from", "claude", FAKE_STATUS="blocked", FAKE_SUMMARY=f"NEEDS_WRITE: edit {i}.py")
                run = self.item(i)["run"]
                self.assertEqual(self.item(i)["status"], "needs_write")
                went_on = self.goes_on(run, mode="write")
                began = len(self.worked())
                self.q("run", "--from", "claude")
                self.ccx("verify", went_on, "--ok", "1", "--note", "looked")
                self.q("run", "--from", "claude")
                self.assertEqual((len(self.worked()), self.item(i)["status"]), (began, "done"))

    def test_a_piece_of_another_list_with_the_same_number_is_another_one(self):
        other = self.top / "other"
        other.mkdir()
        for args in ["init", "-q"], ["-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "start"]:
            subprocess.run(["git", *args], cwd=other, check=True, capture_output=True)
        firstchange.agree(other, hub=self.hub)
        self.j("projects", "scan", "--root", str(self.top))              # so that both lists are looked at
        self.j("autonomy", "set", "L2", "--project", self.repo.name)
        self.piece(root=other, FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none")
        run = self.piece()
        self.assertEqual((self.item(root=other)["status"], self.item()["status"] in ("todo", "doing")), ("todo", False))
        self.goes_on(run)

    def test_a_piece_in_a_copy_is_found_too_also_of_the_list_of_a_folder_inside(self):
        """That copy is one of the whole repository, so its folder does not say whose list it is."""
        inner = self.repo / "inner"
        (inner / ".ccx").mkdir(parents=True)
        (inner / ".ccx" / "context.md").write_text("# inner\n", encoding="utf-8", newline="")
        (inner / ".ccx" / ".gitignore").write_text("queue/\n", encoding="utf-8", newline="")
        for args in ["add", "inner"], ["commit", "-q", "-m", "inner"]:
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        firstchange.agree(inner, hub=self.hub)
        self.j("projects", "scan", "--root", str(self.top))
        for root in self.repo, inner:
            with self.subTest(root=root.name):
                for file in "one.py", "two.py":             # of two that change files at once, each has a copy
                    self.q("add", "write " + file, "--mode", "write", "--to", "codex", root=root)
                said = self.q("run", "--from", "claude", root=root, FAKE_STATUS_CODEX="quota", CCX_CLAUDE_BIN="none").stdout
                mine = [it for it in wq.load(root)["items"].values() if it.get("worktree")]
                self.assertTrue(mine, said)
                self.refused(mine[0]["run"])

    def test_a_list_that_cannot_be_read_holds_up_its_own_pieces_only(self):
        run, c = self.limited(), self.client("write")
        free = self.done(c, c.call("run", task="add other.py", mode="write")["id"])["id"]
        file = wq.journal(self.repo, self.p)
        kept = file.read_bytes()
        file.unlink()
        file.mkdir()
        before = self.worked()
        self.assertIn("cannot read the work queue", c.call("run", True, task="go on", after=run)["error"])
        self.assertEqual(self.worked(), before)
        self.goes_on(free)
        file.rmdir()
        file.write_bytes(kept)


if __name__ == "__main__":
    unittest.main()
