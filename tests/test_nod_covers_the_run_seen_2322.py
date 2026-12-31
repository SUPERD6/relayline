"""A yes is to the run that was looked at. Work that went on after that run is looked at again before what waits for the
piece starts (#2296, #2322) or before it lands in the project, and a repair that has its yes lands with `ccx q accept`
(#1649)."""
import json
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv

from ccx import queue
from ccx.config import Paths

CHECKED = {"cmd": "test", "passed": True, "exit": 0}


class NodEnv(RejectEnv):
    def pair(self, *more):
        """q1, that has run, and q2 that waits for it, both only read. -> (q1, q2, q1's run)"""
        read = ("--mode", "read", "--minutes", "2", "--to", "codex", *more)
        a = self.q("add", "find the limit", "--brief", "find it", *read)["id"]
        self.q("run", "--gate", "--once")
        return a, self.q("add", "use the limit", "--brief", "use it", *read, "--dep", a)["id"], self.items()[a]["run"]

    def go_on(self, run, new, **fields):
        """The record and the link that `ccx resume run` leaves."""
        self.redo(run, new, **fields)
        queue.note_resume(Paths(self.hub), run, new)
        return new

    def record(self, run, **fields):
        f = self.hub / "ccx" / "runs" / run / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **fields}), encoding="utf-8")

    def say_yes(self, how, piece, run):
        r = self.ccx("q", "done", piece, "--ok", "1") if how == "done" else self.ccx("verify", run, "--ok", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def gated(self):
        return self.q("ls", "--long", "--gate")["ready"]

    def gate_line(self, piece):
        return next(x for x in self.ccx("q", "ls", "--gate").stdout.splitlines() if x.startswith(f"{piece} "))

    def nothing_starts(self, a, b, new):
        """What `ccx q ls` says can start is what `ccx q run` starts: nothing, and both say why."""
        self.assertEqual(self.gated(), [])
        self.assertIn(new, self.gate_line(a))
        calls = len(self.calls())
        out = self.q("run", "--gate", "--once")
        self.assertEqual((out["results"], len(self.calls())), ([], calls))
        self.assertEqual([(w["id"], w["on"]) for w in out["waiting"]], [(b, [a])])
        self.assertIn(new, out["next"])
        return out["next"]


class TestWhatWaitsForIt(NodEnv):
    def look_again(self, order, how, running):
        a, b, first = self.pair()
        new = "20990101-000000-more"
        state = {"state": "running"} if running else {}
        if order == "before":
            self.go_on(first, new, **state)
            said = self.say_yes(how, a, first)["not_looked_at"]             # the answer names both runs
            self.assertIn(first, said["why"])
            self.assertIn(new, said["why"])
            self.assertIn(f"ccx verify {new} --ok 1", said["next"])
        else:
            self.assertNotIn("not_looked_at", self.say_yes(how, a, first))
            self.assertEqual(self.gated(), [b])
            self.go_on(first, new, **state)
        self.assertEqual(self.items()[a]["verdict_run"], first)
        self.assertIn(f"ccx verify {new} --ok 1", self.nothing_starts(a, b, new))
        self.assertEqual(self.ready(), [b])                                 # without --gate as before: done is enough
        if running:
            self.record(new, state="finished")
            self.nothing_starts(a, b, new)                                  # it ended, and nobody looked at it
        self.verdict(new, True)
        self.assertEqual(self.gated(), [b])
        self.assertNotIn(new, self.gate_line(a))
        self.assertEqual([r["id"] for r in self.q("run", "--gate", "--once")["results"]], [b])

    def test_went_on_before_q_done(self):
        self.look_again("before", "done", False)

    def test_still_going_on_at_q_done(self):
        self.look_again("before", "done", True)

    def test_went_on_before_verify(self):
        self.look_again("before", "verify", False)

    def test_still_going_on_at_verify(self):
        self.look_again("before", "verify", True)

    def test_went_on_after_q_done(self):
        self.look_again("after", "done", False)

    def test_goes_on_after_q_done(self):
        self.look_again("after", "done", True)

    def test_went_on_after_verify(self):
        self.look_again("after", "verify", False)

    def test_goes_on_after_verify(self):
        self.look_again("after", "verify", True)

    def test_a_real_resume(self):
        """Its row in the ledger alone names it as well, as one from an older ccx that left no link."""
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        new = self.j("resume", first, "look once more")["run_id"]
        self.nothing_starts(a, b, new)
        (self.hub / "ccx" / "runs" / first / f"q-resume.{new}").unlink()
        self.nothing_starts(a, b, new)
        self.verdict(new, True)
        self.assertEqual(self.gated(), [b])

    def test_every_later_run_is_looked_at(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        second = self.go_on(first, "20990101-000000-more")
        self.verdict(second, True)
        self.assertEqual(self.gated(), [b])
        third = self.go_on(second, "20990102-000000-more", later=2)
        self.nothing_starts(a, b, third)
        self.verdict(second, True)                                          # said again, it is still about that one
        self.nothing_starts(a, b, third)
        self.verdict(third, True)
        self.assertEqual(self.gated(), [b])

    def test_a_run_nobody_can_read_was_not_looked_at(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        new = self.go_on(first, "20990101-000000-more")
        (self.hub / "ccx" / "runs" / new / "run.json").write_text("{", encoding="utf-8")
        self.nothing_starts(a, b, new)

    def test_the_yes_to_a_piece_nobody_judged_is_to_its_last_run(self):
        a, b, first = self.pair()
        new = self.go_on(first, "20990101-000000-more")
        self.verdict(new, True)
        self.assertEqual((self.items()[a]["verdict"], self.items()[a]["verdict_run"]), (True, new))
        self.assertEqual(self.gated(), [b])

    def test_a_no_to_the_later_run_holds_it_without_the_gate_too(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        new = self.go_on(first, "20990101-000000-more")
        self.verdict(new, False)
        self.assertEqual((self.ready(), self.gated()), ([], []))

    def test_it_went_on_while_the_next_one_was_about_to_start(self):
        """The list was read before the resume: it is asked again right before the start."""
        from unittest import mock
        from ccx import cli
        from ccx.commands import workqueue
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        resolve = workqueue.resolve

        def meanwhile(*args, **kw):
            self.go_on(first, "20990101-000000-more")
            return resolve(*args, **kw)
        calls = len(self.calls())
        with mock.patch.dict("os.environ", self.env), mock.patch.object(workqueue, "resolve", meanwhile):
            cli.main(["q", "--cwd", str(self.work), "run", "--gate", "--once"])
        self.assertEqual((len(self.calls()), self.items()[b]["status"]), (calls, "todo"))


class TestWaysOnThatAreEasyToMiss(NodEnv):
    """The work goes on under another label, behind an answer, or behind a record that is gone."""

    def after(self, run, *more):
        return self.j("run", "--from", "user", "--after", run, "--mode", "read", "--to", "codex", "--review", "off", *more, "go on")["run_id"]

    def looked_at(self, a, b, new):
        self.nothing_starts(a, b, new)
        self.verdict(new, True)
        self.assertEqual(self.gated(), [b])

    def test_another_label(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        new = self.after(first, "--label", "other")
        self.assertEqual((self.rec(new)["label"], self.rec(new)["resumed_from"], self.rec(new)["continued"]), ("other", first, False))
        self.nothing_starts(a, b, new)
        (self.hub / "ccx" / "runs" / first / f"q-resume.{new}").unlink()           # one from an older ccx left no link
        self.nothing_starts(a, b, new)
        second = self.after(new, "--label", "another")
        self.looked_at(a, b, second)

    def test_another_label_still_at_work(self):
        for before in (True, False):
            with self.subTest(before=before):
                self.tearDown()
                self.setUp()
                a, b, first = self.pair()
                new = "20990101-000000-more"
                if before:
                    self.go_on(first, new, label="other", state="running")
                    self.assertIn(new, self.say_yes("done", a, first)["not_looked_at"]["why"])
                else:
                    self.say_yes("done", a, first)
                    self.go_on(first, new, label="other", state="running")
                self.nothing_starts(a, b, new)
                self.record(new, state="finished")
                self.looked_at(a, b, new)

    def test_behind_an_answer_still_at_work(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        said = self.go_on(first, "20990101-000000-said", resume_chain=0)
        self.assertEqual(self.gated(), [b])
        self.looked_at(a, b, self.go_on(said, "20990102-000000-more", later=2, resume_chain=1))

    def test_behind_a_record_that_is_gone(self):
        for more in ({}, {"label": "other"}):
            with self.subTest(more):
                self.tearDown()
                self.setUp()
                a, b, first = self.pair()
                self.say_yes("done", a, first)
                gone = self.go_on(first, "20990101-000000-gone")
                new = self.go_on(gone, "20990102-000000-more", later=2, **more)
                (self.hub / "ccx" / "runs" / gone / "run.json").unlink()
                self.nothing_starts(a, b, new)

    def test_a_real_question_leaves_a_link(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        from ccx import delegate
        req = delegate.Request(to="codex", brief="a board message", resume_run=first, caller="claude", escalate=False, cwd=self.work,
                               side_message=True, review="off")
        with mock.patch.dict(os.environ, {**self.env, "CCX_HUB": str(self.hub)}):
            said = delegate.run(req, Paths(self.hub))["run_id"]
        self.assertTrue((self.hub / "ccx" / "runs" / first / f"q-resume.{said}").exists())
        self.assertEqual(self.gated(), [b])
        self.looked_at(a, b, self.go_on(said, "20990102-000000-more", later=2, resume_chain=1))

    def test_another_piece_that_goes_on_in_the_same_conversation(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        self.redo(first, "20990101-000000-other", label=f"q:{b}9", state="running")
        self.go_on(first, "20990102-000000-other", label=f"q:{b}9")
        self.assertEqual(self.gated(), [b])

    def test_the_page_says_it_too(self):
        from ccx import ui
        a, b, first = self.pair()
        self.say_yes("done", a, first)

        def piece():
            tasks = [t for pr in ui.collect(Paths(self.hub), quota_wait=False)["projects"] for t in pr["tasks"]]
            return next(pc for t in tasks for pc in t["pieces"] if pc.get("qid") == a)
        self.assertEqual((piece()["status"], piece()["act"]), ("done", None))
        new = self.go_on(first, "20990101-000000-more")
        now = piece()
        self.assertEqual((now["status"], now["act"]["why"]), ("review", ["hint_queue_newer_run_yes", {"run": first, "new": new}]))
        self.assertIn(new, now["act"]["buttons"][0]["cmd"])
        self.verdict(new, True)
        self.assertEqual((piece()["status"], piece()["act"]), ("done", None))


class TestWhatIsNoLaterRunOfIt(NodEnv):
    """Work that is not this piece leaves the yes as it is."""

    def stays(self, a, b):
        self.assertEqual(self.gated(), [b])
        self.assertNotIn("newer_run", self.items()[a])

    def test_other_work(self):
        a, b, first = self.pair()
        self.say_yes("done", a, first)
        self.go_on(first, "20990101-000000-lane", continued=True)           # another piece in the same conversation
        self.stays(a, b)
        self.redo(first, "20990102-000000-other", resumed_from=None)        # the same number in another project
        self.stays(a, b)
        self.go_on(first, "20990103-000000-asked", side_message=True, resume_chain=0)      # a message answered there
        self.stays(a, b)
        self.go_on(first, "20990104-000000-never", attempts=[], ok=False, kind="quota")    # it never began
        self.stays(a, b)

    def test_an_answer_about_a_change(self):
        a, b, first = self.first_done_second_waiting("--mode", "write", "--to", "codex")
        self.say_yes("done", a, first)
        self.go_on(first, "20990101-000000-asked", mode="read")
        self.stays(a, b)

    def test_an_earlier_run_of_the_one_with_the_yes(self):
        a, b, first = self.pair()
        second = self.go_on(first, "20990101-000000-more")
        self.verdict(second, True)
        self.record(first, ts=self.rec(second)["ts"] + 5)                   # the clock was set back in between
        self.stays(a, b)


class LandEnv(NodEnv):
    def writes(self, run, new, text, *, commit=True, **fields):
        """`ccx resume run`, which writes a.txt in the same worktree."""
        tree = Path(self.rec(run)["cwd"])
        began = git(tree, "rev-parse", "HEAD") + " " + git(tree, "rev-parse", "HEAD^{tree}")
        (tree / "a.txt").write_text(text, encoding="utf-8")
        if commit:
            git(tree, "add", "a.txt")
            git(tree, "commit", "-qm", f"ccx run {new}")
        self.go_on(run, new, **fields)
        head = json.loads((self.hub / "ccx" / "runs" / run / "undo.json").read_text(encoding="utf-8"))["head"]
        (self.hub / "ccx" / "runs" / new / "undo.json").write_text(json.dumps(
            {"repo": str(tree), "head": head, "base": head, "untracked": [], "began": began, "chain_from": run}), encoding="utf-8")
        return new

    def text(self):
        f = self.work / "a.txt"
        return f.read_text(encoding="utf-8") if f.exists() else None


class TestWhatLands(LandEnv):
    def test_accept_takes_in_nothing_that_was_not_looked_at(self):
        """No --gate anywhere."""
        for n, order in enumerate(("before", "after")):
            with self.subTest(order):
                self.tearDown()
                self.setUp()
                self.repo()
                a = self.piece("writer", {"a.txt": "one\n"})
                first = self.items()[a]["run"]
                if order == "after":
                    self.verdict(first, True)
                new = self.writes(first, "20990101-000000-more", "two\n")
                if order == "before":
                    self.assertIn(new, self.verdict(first, True)["not_looked_at"]["why"])
                for flags in (("--dry-run",), ()):
                    why = self.accept(a, *flags, code=2)["refused"][0]["why"]
                    self.assertIn(f"ccx verify {new} --ok 1", why)
                self.accept("--all-ready", code=2)
                self.assertIn(new, self.row(a))
                self.assertIsNone(self.text())
                self.verdict(new, True)
                self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])
                self.assertEqual(self.text(), "two\n")

    def test_one_that_nobody_judged_comes_in_by_what_its_last_run_shows(self):
        """Without a yes a piece lands by its evidence, and that of an earlier run says nothing about what is there now."""
        for check, why in ((None, "not verified"), ({"cmd": "x", "passed": False}, "check failed"), ({"cmd": "x", "passed": True}, "")):
            with self.subTest(check=check):
                self.tearDown()
                self.setUp()
                self.repo()
                a = self.piece("writer", {"a.txt": "one\n"})
                b = queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")["id"]
                new = self.writes(self.items()[a]["run"], "20990101-000000-more", "two\n", check=check)
                if why:
                    said = self.accept(a, code=2)["refused"][0]["why"]
                    self.assertIn(why, said)
                    self.assertIn(f"ccx verify {new} --ok 1", said)
                    self.assertIn(new, self.row(a))
                    self.assertIsNone(self.text())
                else:
                    self.assertIn(new, self.accept(a)["not_looked_at"]["why"])
                    self.assertEqual((self.text(), self.ready(), self.gated()), ("two\n", [b], []))
                    self.assertNotIn("not_merged", self.verdict(new, True))          # it is in the project already
                    self.assertEqual((self.ready(), self.gated()), ([b], [b]))

    def test_another_label_does_not_come_in_either(self):
        for state in ("running", "finished"):
            for grant in (False, True):
                with self.subTest(state=state, all_ready=grant):
                    self.tearDown()
                    self.setUp()
                    self.repo()
                    a = self.piece("writer", {"a.txt": "one\n"})
                    first = self.items()[a]["run"]
                    self.verdict(first, True)
                    new = self.writes(first, "20990101-000000-more", "two\n", label="other", state=state)
                    self.assertIn(new, json.dumps(self.accept(*(["--all-ready"] if grant else [a]), code=2)["refused"]))
                    self.assertIsNone(self.text())

    def test_a_repair_under_another_label_waits_for_its_merge(self):
        """The yes to it is one to the piece: what waits for that one starts once the repair is in the project."""
        for by_run in (False, True):
            with self.subTest(by_run=by_run):
                self.tearDown()
                self.setUp()
                self.repo()
                a = self.piece("writer", {"a.txt": "one\n"})
                b = queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")["id"]
                first = self.items()[a]["run"]
                self.verdict(first, True)
                self.accept(a)
                new = self.writes(first, "20990101-000000-more", "two\n", label="other")
                (self.hub / "ccx" / "runs" / new / "events.jsonl").write_text("", encoding="utf-8")
                self.assertEqual(self.gated(), [])
                self.assertIn(f"ccx verify {new} --ok 1", self.accept(new, code=2)["refused"][0]["why"])      # and makes no row
                self.record(new, ts=time.time(), verdict={"ok": True, "ts": 1.0})   # a yes that the queue knows nothing of
                self.assertEqual(self.gated(), [])
                self.assertIn(f"ccx verify {new} --ok 1", self.accept(a, code=2)["refused"][0]["why"])
                said = self.verdict(new, True)
                self.assertIn(f"ccx q accept {a}", said["not_merged"]["next"])
                self.assertNotIn("not_in_project", said)
                self.assertEqual((self.ready(), self.gated(), self.items()[a]["verdict_run"]), ([], [], new))
                self.accept(new if by_run else a)
                self.assertEqual((self.text(), self.ready(), self.gated(), len(self.items())), ("two\n", [b], [b], 2))

    def test_what_an_older_ccx_merged_is_not_asked_for_again(self):
        """It wrote the yes to the last run only into that run's record, and then merged both."""
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        first = self.items()[a]["run"]
        self.accept(a)
        merged = json.loads((self.hub / "ccx" / "runs" / first / "merge.json").read_text(encoding="utf-8"))["ts"]
        new = self.go_on(first, "20990101-000000-more", verdict={"ok": True, "ts": merged - 1})
        self.record(new, ts=merged + 9)
        self.assertEqual(self.items()[a].get("newer_run"), new)
        self.record(new, ts=merged - 9)
        self.assertNotIn("newer_run", self.items()[a])
        self.record(new, verdict=None)
        self.assertEqual(self.items()[a].get("newer_run"), new)

    def test_a_repair_under_another_label_of_a_piece_said_to_be_wrong(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        first = self.items()[a]["run"]
        self.accept(a)
        self.q("done", a, "--ok", "0")
        new = self.writes(first, "20990101-000000-more", "two\n", label="other")
        self.verdict(new, True)
        self.assertIn(f"ccx q done {a} --ok 1", self.accept(new, code=2)["refused"][0]["why"])
        self.q("done", a, "--ok", "1")
        self.accept(new)
        self.assertEqual((self.text(), len(self.items())), ("two\n", 1))

    def test_another_label_asks_for_nothing_once_it_is_in(self):
        from ccx import notin
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        first = self.items()[a]["run"]
        self.verdict(first, True)
        new = self.writes(first, "20990101-000000-more", "two\n", label="other")
        folder = self.hub / "ccx" / "runs" / new
        (folder / "events.jsonl").write_text("", encoding="utf-8")
        self.verdict(new, True)
        self.assertIsNotNone(notin.waits(folder, self.rec(new)))
        self.accept(a)
        self.assertIsNone(notin.waits(folder, self.rec(new)))

    def test_what_is_open_from_the_first_run_is_not_forgotten(self):
        """The last run has a passed check, and says nothing of what was found in the first."""
        late = {"fix_round_not_started": "x", "review": {"verdict": "issues", "late": True, "issues": ["wrong"], "at": time.time() + 60}}
        for found, why in ((late, "its first run's review found issues"),
                           ({"check": {"cmd": "x", "passed": False}}, "its first run's check failed"), ({}, "still running")):
            with self.subTest(why):
                self.tearDown()
                self.setUp()
                self.repo()
                a = self.piece("writer", {"a.txt": "one\n"})
                first = self.items()[a]["run"]
                new = self.writes(first, "20990101-000000-more", "two\n", check={"cmd": "x", "passed": True}, open_before=None)
                self.record(first, **found)
                if not found:
                    self.redo(first, "20990102-000000-review", label=f"review:{first}", resumed_from=None, state="running", mode="read")
                for flags in (("--dry-run",), ()):
                    self.assertIn(why, self.accept(a, *flags, code=2)["refused"][0]["why"])
                self.assertIsNone(self.text())
                if not found:
                    continue
                self.verdict(new, True)
                if found is late:                               # it ended after that yes: said again
                    self.assertIn(why, self.accept(a, code=2)["refused"][0]["why"])
                    self.record(first, review={**late["review"], "at": 1.0})
                self.accept(a)
                self.assertEqual(self.text(), "two\n")

    def test_a_question_that_changed_no_file(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        first = self.items()[a]["run"]
        self.verdict(first, True)
        new = self.go_on(first, "20990101-000000-asked", kind="no_changes", no_changes=True)
        (self.hub / "ccx" / "runs" / new / "undo.json").write_text(json.dumps({"began": "x y", "ended": "x y"}), encoding="utf-8")
        self.assertNotIn("newer_run", self.items()[a])
        self.record(new, kind="check_failed", check={"cmd": "x", "passed": False})          # what it found out counts
        self.assertEqual(self.items()[a]["newer_run"], new)
        self.record(new, kind="no_changes", check=None)
        self.accept(a)
        self.assertEqual(self.text(), "one\n")

    def test_a_last_run_that_broke_off_proves_nothing(self):
        """Also with a joint check: the work was left half done, and one that waits for a look lands on that check."""
        self.repo()
        good, _ = self.joint()
        a = self.piece("writer", {"a.txt": "one\n"})
        new = self.writes(self.items()[a]["run"], "20990101-000000-more", "two\n",
                          result={"status": "blocked", "summary": "half of it"}, check={"cmd": "x", "passed": True})
        queue.update(self.work, a, status="unverified")
        for flags in (("--dry-run",), (), ("--check", good)):
            self.assertIn(f"went on in {new}, which did not end well", self.accept(a, *flags, code=2)["refused"][0]["why"])
        self.assertIsNone(self.text())
        self.verdict(new, True)
        self.accept(a)
        self.assertEqual(self.text(), "two\n")

    def test_a_piece_that_was_not_verified_is_judged_by_its_last_run(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        first = self.items()[a]["run"]
        queue.update(self.work, a, status="unverified")
        self.record(first, fix_round_not_started="x", review={"verdict": "issues", "late": True, "issues": ["wrong"], "at": 1.0})
        new = self.writes(first, "20990101-000000-more", "two\n")
        self.verdict(new, True)
        self.assertEqual((self.items()[a]["status"], self.items()[a]["verdict_run"]), ("done", new))
        self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])
        self.assertEqual(self.text(), "two\n")

    def test_its_last_run_is_looked_at_again_after_the_joint_check(self):
        from ccx import accept
        from ccx.config import load_config
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        new = self.writes(self.items()[a]["run"], "20990101-000000-more", "two\n")

        def reviewed_meanwhile(*args, **kw):
            self.record(new, fix_round_not_started="x", review={"verdict": "issues", "late": True, "issues": ["wrong"], "at": 1.0})
            return {"cmd": "joint", "passed": True, "exit": 0, "seconds": 0.1, "tail": ""}
        with mock.patch.object(accept, "run_check", reviewed_meanwhile):
            out, code = accept.accept(Paths(self.hub), load_config(Paths(self.hub)), self.work, [a], check="joint")
        self.assertEqual(code, 2, out)
        self.assertIn(f"a review of run {new} that ended during acceptance found issues", json.dumps(out))
        self.assertIsNone(self.text())

    def test_work_that_went_on_after_the_merge(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        b = queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")["id"]
        first = self.items()[a]["run"]
        self.accept(a)
        self.assertEqual(self.gated(), [b])
        new = self.writes(first, "20990101-000000-more", "two\n")
        self.assertEqual((self.ready(), self.gated()), ([b], []))
        self.assertIn(new, self.accept(a, code=2)["refused"][0]["why"])
        self.assertIn(f"ccx q accept {a}", self.verdict(new, True)["not_merged"]["next"])
        self.assertEqual((self.ready(), self.gated()), ([], []))            # its yes, and not in the project yet
        self.accept(a)
        self.assertEqual((self.text(), self.ready(), self.gated()), ("two\n", [b], [b]))

    def test_a_first_run_that_did_nothing_is_no_result_to_say_yes_to(self):
        """`ccx q done` is then for the one run that went on, and says so. It is for the first one where that said or did something."""
        self.repo()
        none, some = {"diffstat": "no changes"}, {"diffstat": "1 file changed"}
        for told, fields, more, whose in (
                ("blocked", none, 1, "new"), ("failed", none, 1, "new"), (None, none, 1, "new"),
                ("blocked", none, 2, "first"),                                    # which of them was looked at is not known
                ("blocked", some, 1, "first"), ("blocked", {"diffstat": None}, 1, "first"),
                ("done", none, 1, "first"), ("partial", none, 1, "first"), ("blocked", {**none, "plain_reply": True}, 1, "first"),
                ("blocked", {**none, "verdict": {"ok": True, "ts": 1}}, 1, "first"),
                ("blocked", {**none, "undo": {"head": "0" * 40}}, 1, "first"), ("blocked", {**none, "undo": {"untracked": ["new.txt"]}}, 1, "first"),
                ("blocked", {**none, "undo": {"untracked": None}}, 1, "first"),
                ("blocked", {**none, "tries": [{"run": "20200101-000000-aaaa", "why": "failed"}]}, 1, "first")):
            with self.subTest(told=told, fields=fields, more=more):
                a = self.q("add", "make it", "--brief", "make it", "--mode", "write", "--minutes", "2", "--to", "codex")["id"]
                self.q("run", "--once", env={"FAKE_STATUS": "blocked"})
                first = self.items()[a]["run"]
                rec = self.rec(first)
                self.assertEqual((self.items()[a]["status"], rec["diffstat"]), ("blocked", "no changes"))
                snap = self.hub / "ccx" / "runs" / first / "undo.json"
                if undo := fields.pop("undo", None):
                    was = json.loads(snap.read_text(encoding="utf-8"))
                    snap.write_text(json.dumps({**was, "after": {**was["after"], **undo}}), encoding="utf-8")
                if "tries" in fields:
                    queue._append(self.work, {"ev": "update", "id": a, "tries": fields.pop("tries")})
                self.record(first, result={**rec["result"], "status": told}, **fields)
                new = first
                for n in range(more):
                    new = self.go_on(new, f"20990101-00000{n}-{a}", ok=True, kind="ok", diffstat="1 file changed", plain_reply=False,
                                     result={**rec["result"], "status": "done"})
                said, now = self.say_yes("done", a, first), self.items()[a]
                if whose == "new":
                    self.assertEqual((now["verdict_run"], now.get("newer_run"), said["judged_run"]["runs"]), (new, None, {a: new}))
                else:
                    self.assertEqual((now["verdict_run"], now.get("newer_run"), "judged_run" in said), (first, new, False))
                    self.assertIn(new, said["not_looked_at"]["why"])


    def nothing_then_more(self):
        """(a piece whose first run did nothing, that run, the one that went on with it)"""
        a = self.q("add", "make it", "--brief", "make it", "--mode", "write", "--minutes", "2", "--to", "codex")["id"]
        self.q("run", "--once", env={"FAKE_STATUS": "blocked"})
        first = self.items()[a]["run"]
        return a, first, self.go_on(first, f"20990101-000000-{a}", ok=True, kind="ok", diffstat="1 file changed",
                                    result={**self.rec(first)["result"], "status": "done"})

    def test_a_no_and_a_yes_by_a_grant_say_it_too(self):
        from ccx import cli, grant_actions, ui_grants
        from test_grants_actions_1358 import Verifier
        self.repo()
        a, _, new = self.nothing_then_more()
        self.assertEqual(json.loads(self.ccx("q", "done", a, "--ok", "0").stdout)["judged_run"]["runs"], {a: new})
        self.assertIs(self.rec(new)["verdict"]["ok"], False)
        b, _, new = self.nothing_then_more()
        argv = ["q", "done", b, "--ok", "1", "--cwd", str(self.work)]
        g = grant_actions.guard(Paths(self.hub))
        gid = g.draft(**ui_grants.op_for(Paths(self.hub), ["ccx", *argv], cli.parse), strength="verified")["id"]
        g.approve(gid, Verifier())
        out = json.loads(self.ccx(*argv, "--grant", gid).stdout)
        self.assertEqual(out["judged_run"]["runs"], {b: new}, out)
        self.assertEqual((self.items()[b]["verdict_run"], self.rec(new)["verdict"]["ok"]), (new, True))

    def test_a_word_on_a_piece_that_was_cut_off_says_which_run_it_is_for(self):
        self.repo()
        for judged in (None, False):
            with self.subTest(judged=judged):
                a, first, new = self.nothing_then_more()
                self.record(first, diffstat="1 file changed")                 # it had done a part
                queue._append(self.work, {"ev": "update", "id": a, "status": "doing"})
                if judged is not None:
                    self.verdict(first, judged)
                said = self.say_yes("done", a, first)
                self.assertEqual(self.items()[a]["verdict_run"], new)
                self.assertEqual("judged_run" in said, judged is None)
                self.assertNotIn("no result", json.dumps(said))

    def test_a_first_run_judged_wrong_did_give_a_result(self):
        self.repo()
        a, first, new = self.nothing_then_more()
        self.verdict(first, False)
        self.assertNotIn("judged_run", self.say_yes("done", a, first))
        self.assertEqual(self.items()[a]["verdict_run"], new)


class TestARepairLands(LandEnv):
    """#1649: a piece that is merged already, judged wrong and repaired in its worktree."""

    def repaired(self, **how):
        self.repo()
        a = self.piece("writer", {"a.txt": "one\n"})
        self.accept(a)
        b = queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")["id"]
        first = self.items()[a]["run"]
        self.verdict(first, False)
        return a, b, first, self.writes(first, "20990101-000000-repair", "two\n", **how)

    def test_after_the_yes_accept_merges_it(self):
        for commit in (True, False):
            for named in (True, False):
                with self.subTest(commit=commit, named=named):
                    self.tearDown()
                    self.setUp()
                    a, b, first, new = self.repaired(commit=commit)
                    before = self.items()[a]["merged"]
                    self.assertIn(new, self.accept(a, code=2)["refused"][0]["why"])      # no yes yet
                    self.assertEqual(self.text(), "one\n")
                    said = self.verdict(new, True)["not_merged"]["next"]
                    self.assertIn(f"ccx q accept {a}", said)
                    self.assertIn(f"ccx q accept {a}", self.row(a))
                    self.assertEqual(self.ready(), [])
                    out = self.accept(*([a] if named else ["--all-ready"]))
                    self.assertEqual([(x["id"], x["run"]) for x in out["accepted"]], [(a, new)])
                    self.assertEqual((self.text(), self.ready()), ("two\n", [b]))
                    it = self.items()[a]
                    self.assertNotEqual(it["merged"], before)
                    self.assertEqual((it["merged"], it["verdict"], it["verdict_run"]), (git(self.work, "rev-parse", "HEAD"), True, new))
                    self.assertIs(self.rec(first)["verdict"]["ok"], False)
                    self.assertIn("already accepted", self.accept(a, code=2)["refused"][0]["why"])

    def test_the_merge_of_each_run_stays_on_record(self):
        """`ccx undo` finds a merge by the run's own merge.json."""
        a, _, first, new = self.repaired()
        runs = self.hub / "ccx" / "runs"
        old = (runs / first / "merge.json").read_text(encoding="utf-8")
        self.verdict(new, True)
        self.accept(a)
        self.assertEqual((runs / first / "merge.json").read_text(encoding="utf-8"), old)
        self.assertEqual(json.loads((runs / new / "merge.json").read_text(encoding="utf-8"))["head"], self.items()[a]["merged"])

    def test_a_repair_taken_out_again_leaves_the_first_merge(self):
        a, b, first, new = self.repaired()
        runs = self.hub / "ccx" / "runs"
        old = (runs / first / "merge.json").read_text(encoding="utf-8")
        self.verdict(new, True)
        self.accept(a)
        self.assertEqual(self.j("undo", new, "--apply")["applied"], True)
        self.assertEqual((self.text(), self.ready()), ("one\n", []))
        git(self.work, "revert", "--no-edit", "HEAD")           # the person wants it after all
        self.assertEqual([x["run"] for x in self.accept(a)["accepted"]], [new])
        self.assertEqual((runs / first / "merge.json").read_text(encoding="utf-8"), old)

    def test_a_joint_check_that_fails_takes_only_the_repair_back(self):
        a, b, _, new = self.repaired()
        self.verdict(new, True)
        head, merged = git(self.work, "rev-parse", "HEAD"), self.items()[a]["merged"]
        fail, _ = self.joint(fail_if="a.txt")
        self.assertEqual([x["id"] for x in self.accept(a, "--check", fail, code=2)["rolled_back"]], [a])
        self.assertEqual((git(self.work, "rev-parse", "HEAD"), self.text(), self.ready()), (head, "one\n", []))
        self.assertEqual(self.items()[a]["merged"], merged)
        self.accept(a)
        self.assertEqual((self.text(), self.ready()), ("two\n", [b]))

    def test_an_accept_cut_off_before_its_check_is_settled_first(self):
        """The first merge of the piece is no word about the merge of its repair."""
        from ccx import plan_check, unfinished
        a, b, _, new = self.repaired()
        self.verdict(new, True)
        fail, _ = self.joint(fail_if="a.txt")
        tree, p, head = Path(self.items()[a]["worktree"]), Paths(self.hub), git(self.work, "rev-parse", "HEAD")
        sha, into = git(tree, "rev-parse", "HEAD"), git(self.work, "rev-parse", "--symbolic-full-name", "HEAD")
        note = unfinished.begin(p, self.work.resolve(), {
            "id": a, "run": new, "branch": self.items()[a]["branch"], "into": into.removeprefix("refs/heads/"), "ref": into, "prev": head,
            "sha": sha, "check": fail, "check_origin": plan_check.FLAG, "what": f"ccx q accept {a}", "root": str(self.work.resolve())})
        git(self.work, "merge", "-q", "--no-ff", "--no-edit", sha)
        unfinished.merged(note, git(self.work, "rev-parse", "HEAD"))
        self.q("done", a, "--ok", "1")                                      # git shows it, and nothing checked it yet
        self.assertEqual(self.ready(), [])
        self.assertEqual([x["id"] for x in self.accept(a, code=2)["rolled_back"]], [a])
        self.assertEqual((git(self.work, "rev-parse", "HEAD"), self.text(), self.ready()), (head, "one\n", []))

    def test_one_merged_by_hand_is_only_written_down(self):
        a, b, _, new = self.repaired()
        self.verdict(new, True)
        git(self.work, "merge", "-q", "--no-edit", self.items()[a]["branch"])
        head = git(self.work, "rev-parse", "HEAD")
        self.accept(a)
        self.assertEqual((git(self.work, "rev-parse", "HEAD"), self.ready()), (head, [b]))

    def test_a_worktree_that_is_gone_is_still_for_the_person(self):
        a, _, _, new = self.repaired()
        self.verdict(new, True)
        subprocess.run(["git", "worktree", "remove", "--force", self.items()[a]["worktree"]], cwd=self.work, check=True, capture_output=True)
        why = self.accept(a, code=2)["refused"][0]["why"]
        self.assertIn("worktree is gone", why)
        self.assertIn(f"ccx q done {a} --ok 1", why)
        self.assertEqual(self.text(), "one\n")
