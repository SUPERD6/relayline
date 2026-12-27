"""#1224: a run said to be wrong (`ccx verify <run> --ok 0`) releases nothing, though its queue item still says done."""
import json
from pathlib import Path

import pytest
from test_queue_accept import AcceptEnv
from test_queue_pipeline import checked_output

from ccx import queue as wq
from ccx.config import Paths


class RejectEnv(AcceptEnv):
    def items(self):
        return {i["id"]: i for i in self.q("ls", "--long")["items"]}

    def ready(self):
        return self.q("ls", "--long")["ready"]

    def row(self, item_id):
        return next(x for x in self.q_text().splitlines() if x.startswith(f"{item_id} "))

    def q_text(self):
        r = self.ccx("q", "ls")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def verdict(self, run_id, ok):
        return self.j("verify", run_id, "--ok", "1" if ok else "0")

    def first_done_second_waiting(self, *first):
        """q1 ran (in the project folder), q2 depends on it and has not. -> (q1, q2, q1's run)"""
        check = () if "read" in first else ("--check", checked_output(self.env))
        a = self.q("add", "first", "--brief", "do a", "--minutes", "5", *first, *check)["id"]
        self.q("run", "--once")
        b = self.q("add", "second", "--brief", "do b", "--dep", a, "--minutes", "5", *check)["id"]
        self.assertEqual(self.ready(), [b])
        return a, b, self.items()[a]["run"]

    def redo(self, run_id, new_id, later=1.0, **fields):
        """A record as `ccx resume run_id` leaves it (a copy of run_id's, no verdict), with `fields` over it."""
        rec = self.rec(run_id)
        rec.pop("verdict", None)
        rec.update({"run_id": new_id, "resumed_from": run_id, "continued": False,
                    "resume_chain": int(rec.get("resume_chain") or 0) + 1,        # 0 is a message answered in its session
                    "ts": float(rec.get("ts") or 0) + later, **fields})
        d = self.hub / "ccx" / "runs" / new_id
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return new_id


class TestRejectedRunHoldsTheQueue(RejectEnv):
    def test_nothing_built_on_it_starts_until_the_verdict_is_changed(self):
        a, b, run = self.first_done_second_waiting()
        self.verdict(run, False)
        self.assertEqual(self.ready(), [])
        self.assertIn(f"{a} rejected", self.row(a))
        self.assertIn(f"`ccx verify {run} --ok 0`", self.row(a))
        self.assertIn(f"ccx resume {run}", self.row(a))
        self.assertIn(f"blocked: {a} judged wrong", self.row(b))
        self.assertIn("judged wrong", self.ccx("q", "tree").stdout)
        calls = len(self.calls())
        out = self.q("run")
        self.assertEqual((out["results"], len(self.calls())), ([], calls))     # q2 was not dispatched
        self.assertEqual(out["waiting"], [{"id": b, "on": [a], "rejected": [a]}])
        self.assertEqual(list(out["rejected"]), [a])
        self.assertIn(f"ccx resume {run}", out["next"])
        self.assertNotIn("ccx q done", out["next"])
        refused = self.accept(a, code=2)["refused"]
        self.assertIn(f"you rejected this run (`ccx verify {run} --ok 0`)", refused[0]["why"])

        self.verdict(run, True)
        self.assertEqual(self.ready(), [b])
        self.assertNotIn("rejected", self.q_text())
        self.assertEqual([r["id"] for r in self.q("run")["results"]], [b])

    def test_q_done_ok_releases_it_again(self):
        a, b, run = self.first_done_second_waiting()
        self.verdict(run, False)
        self.q("done", a, "--ok", "1")
        self.assertEqual(self.ready(), [b])

    def test_a_piece_further_down_waits_too(self):
        a, b, run = self.first_done_second_waiting()
        self.q("run", "--once")
        c = self.q("add", "third", "--brief", "do c", "--dep", b, "--minutes", "5")["id"]
        self.assertEqual(self.ready(), [c])
        self.verdict(run, False)
        self.assertEqual(self.ready(), [])
        self.assertIn(f"blocked: {a} judged wrong", self.row(c))

    def test_the_parts_of_a_split_piece_wait_for_what_it_waited_for(self):
        self.q("add", "first", "--brief", "do a")
        it = wq.load(self.work)
        q = {"items": {"q1": {**it["items"]["q1"], "status": "done", "rejected": "x"},
                       "q2": {"id": "q2", "deps": ["q1"], "status": "split"},
                       "q3": {"id": "q3", "deps": [], "parent": "q2", "status": "todo"},
                       "q4": {"id": "q4", "deps": ["q2"], "status": "todo"}},
             "order": ["q1", "q2", "q3", "q4"]}
        self.assertEqual(wq.ready(q), [])
        self.assertEqual(wq.rejected_behind(q, "q3"), ["q1"])
        del q["items"]["q1"]["rejected"]
        self.assertEqual([x["id"] for x in wq.ready(q)], ["q3"])

    def test_a_piece_sharing_a_file_waits(self):
        plan = self.work / "plan.json"
        checked_output(self.env)
        # #1341 + #1339: a file check (a plan command would not run), so the first piece is done, not unverified
        piece = {"id": "a", "title": "first", "files": ["x.py"], "check": {"file_exists": "output.json"}}
        plan.write_text(json.dumps({"pieces": [piece]}), encoding="utf-8")
        self.q("add", "--plan", str(plan))
        self.q("run", "--once")
        plan.write_text(json.dumps({"pieces": [{"id": "b", "title": "second", "files": ["x.py"]}]}), encoding="utf-8")
        self.q("add", "--plan", str(plan))
        self.assertEqual(self.ready(), ["q2"])
        self.verdict(self.items()["q1"]["run"], False)
        self.assertEqual(self.ready(), [])

    def test_the_session_start_line_counts_it_as_not_ready(self):
        from ccx.lang import say
        a, b, run = self.first_done_second_waiting()
        self.assertEqual(wq.unfinished_line(self.work), say("hint_queue", n=1, r=1))
        self.verdict(run, False)
        self.assertEqual(wq.unfinished_line(self.work), say("hint_queue", n=1, r=0))

    def test_all_ready_and_dry_run_refuse_it_and_land_the_rest(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        b = self.piece("second", {"b.txt": "b\n"}, deps=[a])
        c = self.piece("alone", {"c.txt": "c\n"})
        self.verdict(self.items()[a]["run"], False)
        for args in (("--all-ready", "--dry-run"), ("--all-ready",)):
            out = self.accept(*args, code=2)
            why = {x["id"]: x["why"] for x in out["refused"]}
            self.assertEqual(sorted(why), [a, b])
            self.assertIn("you rejected this run", why[a])
            self.assertIn(f"it builds on {a}, judged wrong", why[b])
            self.assertEqual([x["id"] for x in out.get("plan") or out["accepted"]], [c])
        self.assertFalse((self.work / "a.txt").exists() or (self.work / "b.txt").exists())
        self.assertTrue((self.work / "c.txt").exists())

    def test_rejected_after_it_was_merged_says_the_changes_are_in(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        b = self.piece("second", {"b.txt": "b\n"}, deps=[a])
        self.accept(a, b)
        self.verdict(self.items()[a]["run"], False)
        said = "its changes are already in the checked-out branch, and so are those of " + b
        why = self.accept(a, code=2)["refused"][0]["why"]
        self.assertIn("already accepted (merged), but you rejected this run", why)
        self.assertIn(said, why)
        self.assertIn(said, self.row(a))
        self.assertTrue((self.work / "a.txt").exists())      # only said: nothing is taken back

    def test_rejected_after_only_what_builds_on_it_was_merged(self):
        self.repo()
        a, _, run = self.first_done_second_waiting("--mode", "read")
        c = self.piece("third", {"c.txt": "c\n"}, deps=[a])
        self.accept(c)
        self.verdict(run, False)
        self.assertIn(f"already in the checked-out branch, built on it: {c}", self.row(a))

    def test_a_rejection_after_you_accepted_the_item(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        wq.add(self.work, "second", "second", deps=[a])
        for _ in range(2):              # the second: "it is in the project", which git cannot show here (#1219)
            self.q("done", a, "--ok", "1")
        self.assertEqual(self.ready(), ["q2"])
        self.verdict(self.items()[a]["run"], False)
        self.assertEqual(self.ready(), [])
        self.assertIn("judged wrong", self.row("q2"))

    def test_accept_lands_nothing_built_on_it(self):
        self.repo()
        a, _, run = self.first_done_second_waiting("--mode", "read")
        c = self.piece("third", {"c.txt": "c\n"}, deps=[a])
        self.verdict(run, False)
        out = self.accept(c, code=2)
        self.assertEqual(out["accepted"], [])
        self.assertIn(f"it builds on {a}, judged wrong", out["refused"][0]["why"])
        self.assertFalse((self.work / "c.txt").exists())
        self.verdict(run, True)
        self.assertEqual([x["id"] for x in self.accept(c)["accepted"]], [c])


class TestTheNewestRunDecides(RejectEnv):
    def resume(self, run_id, **env):
        return self.ccx("resume", run_id, "fix it", env=env or None)

    def redone(self, **env):
        """q1's run rejected, then `ccx resume` of it outside the queue (the item still names the first run)."""
        a, b, run = self.first_done_second_waiting()
        self.verdict(run, False)
        out = self.resume(run, **env)
        new = json.loads(out.stdout)["run_id"]
        self.assertEqual((self.rec(new)["resumed_from"], self.items()[a]["run"]), (run, run))
        self.assertEqual(self.rec(new)["resume_chain"], 1)       # what `redo` writes for it
        return a, b, run, new

    def test_a_redo_that_passed_lifts_the_old_rejection(self):
        a, b, _, new = self.redone()
        self.assertEqual(self.ready(), [b])
        self.assertEqual(self.items()[a]["latest_run"], new)
        self.assertNotIn("rejected", self.items()[a])
        self.q("nod")
        self.q("run", "--max", "1")
        self.assertEqual(self.items()[b]["status"], "done")

    def test_a_redo_that_did_not_finish_the_work_keeps_holding(self):
        a, b, _, new = self.redone(FAKE_STATUS="blocked")
        self.assertEqual(self.ready(), [])
        self.assertIn(f"the newer run {new} has not passed", self.row(a))
        self.q("done", a, "--ok", "1")                       # your verdict goes to the newest run
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertEqual(self.ready(), [b])

    def test_a_redo_that_two_companies_reviewed_for_each_other_waits_for_the_person(self):
        a, b, _, new = self.redone()
        f = self.hub / "ccx" / "runs" / new / "run.json"
        f.write_text(json.dumps({**self.rec(new), "review": {"verdict": "pass", "mutual": True, "independent": False}}), encoding="utf-8")
        self.assertEqual(self.ready(), [])
        self.assertIn("only reviewed by each other", self.row(a))
        self.q("done", a, "--ok", "1")
        self.assertEqual(self.ready(), [b])

    def test_a_rejected_redo_holds(self):
        a, b, _, new = self.redone()
        self.verdict(new, False)
        self.assertEqual(self.ready(), [])
        self.assertIn(f"`ccx verify {new} --ok 0`", self.row(a))
        self.verdict(new, True)
        self.assertEqual(self.ready(), [b])

    def test_only_the_redo_rejected(self):
        a, b, run = self.first_done_second_waiting()
        new = self.redo(run, "20990101-000000-redo")
        self.assertEqual(self.ready(), [b])
        self.verdict(new, False)
        self.assertEqual(self.ready(), [])
        self.assertIn(new, self.row(a))

    def asked(self, run_id, new_id, later=1.0):
        """A question about run_id, answered: it goes on from it and only reads."""
        return self.redo(run_id, new_id, later, mode="read", check=None, review={"verdict": "not-run"},
                         result={"status": "done", "summary": "that is why"})

    def test_a_yes_to_an_answer_lets_no_rejected_work_in(self):
        self.repo()
        a = self.piece("one", {"a.txt": "a\n"})
        run = self.items()[a]["run"]
        self.verdict(run, False)
        answer = self.asked(run, "20271029-120500-ask")
        self.verdict(answer, True)
        self.assertIs(self.items()[a].get("verdict"), False)
        self.assertIn(f"`ccx verify {run} --ok 0`", self.row(a))
        self.assertIn(f"you rejected this run (`ccx verify {run} --ok 0`)", self.accept(a, code=2)["refused"][0]["why"])
        self.assertFalse((self.work / "a.txt").exists())
        # work that went on from the answer is the work done again, and an answer after that stands in nobody's way
        again = self.redo(answer, "20271029-120600-fix", 2.0, mode="write", result={"status": "done", "summary": "x"})
        self.asked(again, "20271029-120700-ask", 3.0)
        self.verdict(again, True)
        self.assertIs(self.items()[a].get("verdict"), True)
        self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])

    def test_a_yes_to_a_message_answered_in_its_session_lets_no_rejected_work_in(self):
        self.repo()
        a = self.piece("one", {"a.txt": "a\n"})
        run = self.items()[a]["run"]
        self.verdict(run, False)
        answer = self.redo(run, "20271029-120500-msg", resume_chain=0, result={"status": "done", "summary": "hello"})    # it may write, as `run` could
        self.verdict(answer, True)
        self.assertIs(self.items()[a].get("verdict"), False)
        self.assertIn(f"you rejected this run (`ccx verify {run} --ok 0`)", self.accept(a, code=2)["refused"][0]["why"])
        self.assertFalse((self.work / "a.txt").exists())

    def test_a_no_to_an_answer_turns_no_work_down(self):
        a, b, run = self.first_done_second_waiting()
        self.verdict(self.asked(run, "20271029-120500-ask"), False)
        self.assertEqual(self.ready(), [b])

    def test_a_question_is_answered_again_by_reading(self):
        a, b, run = self.first_done_second_waiting("--mode", "read")
        self.verdict(run, False)
        self.verdict(self.redo(run, "20271029-120500-again"), True)
        self.assertEqual(self.ready(), [b])

    def test_a_redo_still_running_keeps_holding(self):
        a, _, run = self.first_done_second_waiting()
        self.verdict(run, False)
        self.redo(run, "20990101-000000-live", state="running")
        self.assertEqual(self.ready(), [])
        self.assertIn("it did not finish (execution:", self.row(a))     # running, or swept as interrupted

    def test_the_next_piece_of_the_same_session_is_not_a_redo(self):
        """Warm lanes (ccx/lanes.py): `continued` runs resume the session for another piece."""
        a, b, run = self.first_done_second_waiting()
        other = self.redo(run, "20990101-000000-lane", continued=True, label="q:q9")
        self.verdict(other, False)
        self.assertEqual(self.ready(), [b])
        self.assertNotIn("latest_run", self.items()[a])

    def test_the_last_of_several_redos_decides(self):
        a, b, run = self.first_done_second_waiting()
        self.verdict(run, False)
        one = self.redo(run, "20990101-000000-r1")
        self.assertEqual(self.ready(), [b])
        two = self.redo(one, "20990101-000001-r2", result={"status": "blocked", "summary": "no"})
        self.assertEqual(self.ready(), [])
        self.assertIn(f"the newer run {two}", self.row(a))
        three = self.redo(two, "20990101-000002-r3", result={"status": "done", "summary": "x"})
        self.assertEqual(self.ready(), [b])
        self.assertEqual(self.items()[a]["latest_run"], three)

    def test_q_done_on_a_failed_piece_reaches_its_newest_run(self):
        a, b, run = self.first_done_second_waiting()
        self.q("done", a, "--ok", "0")
        new = json.loads(self.resume(run).stdout)["run_id"]
        self.verdict(new, False)
        self.q("done", a, "--ok", "1")
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertEqual(self.ready(), [b])

    def test_accept_goes_by_the_redo_not_the_rejected_first_run(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        run = self.items()[a]["run"]
        self.verdict(run, False)
        self.assertIn("you rejected this run", self.accept(a, code=2)["refused"][0]["why"])
        new = self.redo(run, "20990101-000000-redo", check=None)
        refused = self.accept(a, code=2)["refused"][0]        # the first run's check says nothing about the redo
        why = refused["why"]
        self.assertEqual(refused["assessment"]["decision"], "pending")        # the redo's, as `why` is
        self.assertIn("not verified", why)
        self.assertIn(f"ccx verify {new} --ok 1", why)
        self.verdict(new, True)
        self.assertEqual(self.accept(a, "--dry-run")["plan"][0]["assessment"]["decision"], "accepted")
        self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])
        again = self.accept(a, code=2)["refused"][0]
        self.assertEqual((again["why"], again["assessment"]["decision"]), ("already accepted (merged)", "accepted"))
        self.assertIs(self.rec(run)["verdict"]["ok"], False)  # the rejection of the first run stays as it was
        self.assertEqual(self.rec(new)["verdict"]["ok"], True)


class TestNoRejectionChangesNothing(RejectEnv):
    def test_queue_is_read_as_it_was(self):
        from ccx.verdicts import _soft_verdict
        a, b, run = self.first_done_second_waiting()
        p = Paths(self.hub)

        def unchanged():
            self.assertEqual(wq.judged(p, wq.load(self.work)), wq.load(self.work))
            self.assertEqual(self.ready(), [b])
            self.assertEqual(set(self.items()[a]), set(wq.load(self.work)["items"][a]))

        unchanged()                                           # nobody said anything
        before = self.q_text()
        _soft_verdict(p, self.rec(run), False, "wrong", "check")                # ccx's own "probably wrong" changes nothing
        self.assertIs(self.rec(run)["verdict"]["soft"], True)
        unchanged()
        self.assertEqual(self.q_text(), before)
        self.verdict(run, True)
        unchanged()

    def test_a_rejection_of_some_other_run_changes_nothing(self):
        a, b, run = self.first_done_second_waiting()
        other = self.redo(run, "20990101-000000-other", resumed_from=None)
        self.verdict(other, False)
        p = Paths(self.hub)
        self.assertEqual(wq.judged(p, wq.load(self.work)), wq.load(self.work))
        self.assertEqual(self.ready(), [b])


class TestWhatItReads(RejectEnv):
    """The runs folder grows without end: it is listed, and a session start reads run records, only when a done piece
    really was rejected."""

    def watch(self, records=False):
        from ccx import ledger
        runs = self.hub / "ccx" / "runs"
        real_list, real_read = Path.iterdir, ledger.read_record

        def listing(path):
            if path == runs:
                raise AssertionError("the runs folder was listed")
            return real_list(path)

        def reading(f):
            if records:
                raise AssertionError(f"a run record was read: {f}")
            return real_read(f)
        mp = pytest.MonkeyPatch()
        self.addCleanup(mp.undo)
        mp.setattr(Path, "iterdir", listing)
        mp.setattr(ledger, "read_record", reading)

    def test_no_rejection(self):
        self.first_done_second_waiting()
        self.watch(records=True)
        wq.unfinished_line(self.work)

    def test_a_piece_failed_by_q_done_is_not_looked_after(self):
        a, _, _ = self.first_done_second_waiting()
        self.q("done", a, "--ok", "0")
        c = self.q("add", "other", "--brief", "do c", "--minutes", "5", "--check", checked_output(self.env))["id"]
        self.q("run", "--once")
        self.q("add", "after other", "--brief", "do d", "--dep", c, "--minutes", "5")
        self.watch(records=True)
        wq.unfinished_line(self.work)

    def test_no_rejection_lists_nothing(self):
        self.first_done_second_waiting()
        self.watch()
        wq.judged(Paths(self.hub), wq.load(self.work))
