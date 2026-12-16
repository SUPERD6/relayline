"""#1224: a run said to be wrong (`ccx verify <run> --ok 0`) releases nothing, though its queue item still says done."""
import json

from test_queue_accept import AcceptEnv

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
        a = self.q("add", "first", "--brief", "do a", "--minutes", "5", *first)["id"]
        self.q("run", "--once")
        b = self.q("add", "second", "--brief", "do b", "--dep", a, "--minutes", "5")["id"]
        self.assertEqual(self.ready(), [b])
        return a, b, self.items()[a]["run"]

    def redo(self, run_id, new_id, later=1.0, **fields):
        """A record as `ccx resume run_id` leaves it (a copy of run_id's, no verdict), with `fields` over it."""
        rec = self.rec(run_id)
        rec.pop("verdict", None)
        rec.update({"run_id": new_id, "resumed_from": run_id, "continued": False,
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
        plan.write_text(json.dumps({"pieces": [{"id": "a", "title": "first", "files": ["x.py"]}]}), encoding="utf-8")
        self.q("add", "--plan", str(plan))
        self.q("run", "--once")
        plan.write_text(json.dumps({"pieces": [{"id": "b", "title": "second", "files": ["x.py"]}]}), encoding="utf-8")
        self.q("add", "--plan", str(plan))
        self.assertEqual(self.ready(), ["q2"])
        self.verdict(self.items()["q1"]["run"], False)
        self.assertEqual(self.ready(), [])

    def test_the_session_start_line_counts_it_as_not_ready(self):
        a, b, run = self.first_done_second_waiting()
        before = wq.unfinished_line(self.work)
        self.verdict(run, False)
        after = wq.unfinished_line(self.work)
        self.assertNotEqual(before, after)

    def test_a_rejection_after_you_accepted_the_item(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        wq.add(self.work, "second", "second", deps=[a])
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
        return a, b, run, new

    def test_a_redo_that_passed_lifts_the_old_rejection(self):
        a, b, _, new = self.redone()
        self.assertEqual(self.ready(), [b])
        self.assertEqual(self.items()[a]["latest_run"], new)
        self.assertNotIn("rejected", self.items()[a])

    def test_a_redo_that_did_not_finish_the_work_keeps_holding(self):
        a, b, _, new = self.redone(FAKE_STATUS="blocked")
        self.assertEqual(self.ready(), [])
        self.assertIn(f"the newer run {new} has not passed", self.row(a))
        self.q("done", a, "--ok", "1")                       # your verdict goes to the newest run
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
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

    def test_accept_goes_by_the_redo_not_the_rejected_first_run(self):
        self.repo()
        a = self.piece("first", {"a.txt": "a\n"})
        run = self.items()[a]["run"]
        self.verdict(run, False)
        self.assertIn("you rejected this run", self.accept(a, code=2)["refused"][0]["why"])
        new = self.redo(run, "20990101-000000-redo", check=None)
        why = self.accept(a, code=2)["refused"][0]["why"]     # the first run's check says nothing about the redo
        self.assertIn("not verified", why)
        self.assertIn(f"ccx verify {new} --ok 1", why)
        self.verdict(new, True)
        self.assertEqual([x["id"] for x in self.accept(a)["accepted"]], [a])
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
