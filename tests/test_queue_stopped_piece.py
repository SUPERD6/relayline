"""A queue piece ended with `ccx stop` is not started again by `ccx q run` or `ccx q resume`, only by its name; it then
goes on in the session it was stopped in. Fake CLIs only."""
import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ccx import delegate, ledger, pagebuttons, queue as wq, queuerules, recover, stop, ui
from _own_procs import end_own
from ccx.commands import workqueue
from ccx.config import Paths, load_config
from ccx.delegate import SessionBusy
from test_ccx import ROOT
from test_queue_pipeline import NEW_FILE, QEnv
from test_stop import wait_for

HANG = {"FAKE_STATUS": "hang", "FAKE_HANG_S": "60"}


class TestStoppedPiece(QEnv):
    def add(self, title, *args, mode="read"):
        return self.q("add", title, "--brief", title, "--to", "codex", "--mode", mode, *args)["id"]

    def item(self, i):
        return wq.load(self.work)["items"][i]

    @contextmanager
    def at_work(self, *ids):
        """`ccx q run` working on these pieces: (its process, their runs' records). Ended when the block ends."""
        qrun = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude"],
                                cwd=self.work, env={**self.env, **HANG}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", stdin=subprocess.DEVNULL)

        def begun(i):                 # a record that cannot be read just now is "not yet" (#1856)
            rec = ledger.look_record(self.runs / str(self.item(i).get("live")) / "run.json")[0] or {}
            return rec.get("session_id") and rec.get("pid") and rec
        recs = []
        try:
            recs = [wait_for(lambda i=i: begun(i), 40) for i in ids]
            self.assertTrue(all(recs), "a piece never got to work")
            yield qrun, recs
        finally:
            if qrun.poll() is None:
                qrun.kill()
            for rec in filter(None, recs):
                end_own(rec["pid"], rec.get("pid_start"))
            qrun.communicate(timeout=60)

    def record_of(self, run_id):
        return ledger.read_record(self.runs / run_id / "run.json")

    def stop(self, rec):
        r = self.ccx("stop", rec["run_id"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertTrue(out["stopped"], r.stdout)
        self.assertEqual(out.get("resume"), stop.way_on(rec))
        self.assertIn(f"run --retry {rec['label'][2:]}", out["resume"])

    def stop_while_at_work(self, *ids):
        """`ccx stop` ends the runs of these pieces. What q run then printed, and the runs."""
        with self.at_work(*ids) as (qrun, recs):
            for rec in recs:
                self.stop(rec)
            out, err = qrun.communicate(timeout=60)
            self.assertTrue(out.strip(), err)
            return json.loads(out), recs

    def stays_stopped(self, i):
        """`q resume` settles the piece its `q run` left `doing`, as stopped, and starts nothing."""
        before = len(list(self.runs.iterdir()))
        out = self.q("resume", "--from", "claude")
        self.assertEqual([(r["id"], r["status"], r["why"]) for r in out["results"]], [(i, "blocked", "stopped")])
        it = self.item(i)
        self.assertEqual((it["status"], it["why"], it.get("failures") or 0, it["live"]), ("blocked", "stopped", 0, None))
        self.assertEqual(self.q("resume", "--from", "claude")["results"], [])
        self.assertEqual(len(list(self.runs.iterdir())), before)
        self.assertEqual(self.q("run", "--retry", i, "--from", "claude")["restored"], {i: "resumed"})
        self.assertEqual(self.item(i)["status"], "done")

    @property
    def runs(self):
        return self.hub / "ccx" / "runs"

    def record(self, i):
        return ledger.read_record(self.runs / self.item(i)["run"] / "run.json")

    def test_neither_run_nor_resume_starts_it_again_and_its_name_does(self):
        one = self.add("FIRST-PIECE")
        two = self.add("SECOND-PIECE", "--dep", one)
        out, (rec,) = self.stop_while_at_work(one)
        row = out["results"][0]
        self.assertEqual((row["status"], row["why"]), ("blocked", "stopped"))
        self.assertIn(f"`ccx q run --retry {one}` goes on with it", row["next"])
        self.assertIn(f"ccx q run --retry {one}", out["next"])
        self.assertNotIn("settle", out)                                  # `next` has it
        it = self.item(one)
        self.assertEqual((it["status"], it["why"], it.get("failures") or 0), ("blocked", "stopped", 0))
        cost = it["cost_usd"]
        for cmd in ("resume", "run"):
            again = self.q(cmd, "--from", "claude")
            self.assertEqual(again["results"], [], cmd)
            self.assertIn(f"ccx q run --retry {one}", again["next"])
        self.assertEqual((self.item(one)["status"], self.item(two)["status"]), ("blocked", "dep_blocked"))
        self.assertEqual(len(list(self.runs.iterdir())), 1)
        self.assertIn(f"ccx q run --retry {one}", self.ccx("q", "ls").stdout)
        # named by the person: it goes on where it was, and what waited on it follows with the next run
        named = self.q("run", "--retry", one, "--from", "claude")
        self.assertEqual([(r["id"], r["status"]) for r in named["results"]], [(one, "done")])
        it = self.item(one)
        now = self.record(one)
        self.assertEqual((now["session_id"], now["resumed_from"]), (rec["session_id"], rec["run_id"]))
        self.assertEqual(named["restored"], {one: "resumed"})
        self.assertIn("resume", self.calls()[-1]["argv"])                # the sub-agent's own session, not a new one
        self.assertIsNone(it.get("why"))
        self.assertEqual([r["id"] for r in self.q("run", "--from", "claude")["results"]], [two])
        # what it cost before the stop still counts, and going on costs as much as the piece that was never stopped
        self.assertAlmostEqual(it["cost_usd"] - cost, self.item(two)["cost_usd"], places=9)
        self.assertGreater(min(cost, self.item(two)["cost_usd"]), 0)

    def test_a_stopped_writer_goes_on_in_its_own_worktree(self):
        self.git_init()
        (self.work / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
        for args in (["add", ".gitignore"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        ids = [self.add(x, "--check", NEW_FILE, mode="write") for x in ("FIRST-PIECE", "SECOND-PIECE")]
        out, recs = self.stop_while_at_work(*ids)
        self.assertEqual([r["why"] for r in out["results"]], ["stopped", "stopped"])
        trees = [self.item(i)["worktree"] for i in ids]
        self.assertTrue(all(trees) and trees[0] != trees[1], trees)
        named = self.q("run", "--retry", ids[1], "--from", "claude")
        self.assertEqual([r["id"] for r in named["results"]], [ids[1]])
        self.assertEqual((self.record(ids[1])["cwd"], self.item(ids[1])["worktree"]), (recs[1]["cwd"], trees[1]))
        self.assertEqual((self.item(ids[0])["status"], self.item(ids[0])["why"]), ("blocked", "stopped"))

    def test_stopped_after_its_q_run_died(self):
        one = self.add("FIRST-PIECE")
        with self.at_work(one) as (qrun, (rec,)):
            qrun.kill()
            qrun.wait(30)
            self.stop(rec)
        self.assertEqual(self.record_of(rec["run_id"])["kind"], "user_stopped")
        self.stays_stopped(one)

    def test_stopped_but_its_q_run_died_before_it_could_write_that(self):
        one = self.add("FIRST-PIECE")
        with self.at_work(one) as (qrun, (rec,)):
            qrun.kill()                                     # the request is there, the run's own ccx never reads it
            qrun.wait(30)
            stop._request(self.runs / rec["run_id"], rec["host"])
        early = self.ccx("q", "run", "--retry", one, "--from", "claude")      # still `doing`: told what comes first
        self.assertNotEqual(early.returncode, 0)
        self.assertIn("`ccx q resume` writes down how it ended", early.stdout + early.stderr)
        self.ccx("stats")                                   # the sweep closes the record
        self.assertEqual(self.record_of(rec["run_id"])["kind"], "interrupted")
        self.stays_stopped(one)

    def test_stopped_after_a_sweep_had_closed_it_as_interrupted(self):
        one = self.add("FIRST-PIECE")
        with self.at_work(one) as (qrun, (rec,)):
            qrun.kill()
            qrun.wait(30)
            self.ccx("stats")
            self.stop(rec)                                  # its sub-agent was still at work
        self.stays_stopped(one)

    def test_a_stop_whose_end_is_not_confirmed_still_counts(self):
        one = self.add("FIRST-PIECE")
        with self.at_work(one) as (qrun, (rec,)):
            qrun.kill()
            qrun.wait(30)
            self.ccx("stats")
            left = recover.left_running(self.record_of(rec["run_id"]), self.runs / rec["run_id"])
            with mock.patch.object(stop, "_unconfirmed", return_value=left), \
                    mock.patch.multiple(stop, kill_tree=mock.DEFAULT, end_tree=mock.DEFAULT), mock.patch.dict(os.environ, self.env):
                self.assertFalse(stop.stop(Paths(self.hub), rec["run_id"], 0.1)["stopped"])
        self.stays_stopped(one)

    def test_a_named_start_that_is_refused_leaves_it_stopped(self):
        one = self.add("FIRST-PIECE")
        self.stop_while_at_work(one)
        before = self.item(one)
        q = {**before, "_retry_reason": "x"}
        for step, error in (("run", stop.DispatchStopped("paused")), ("run", SessionBusy("its agent is still at work")),
                            ("resolve", ValueError("before it had a run"))):
            with self.subTest(error), mock.patch.object(workqueue, step, side_effect=error), \
                    mock.patch.dict(os.environ, self.env):
                p = Paths(self.hub)
                row = workqueue._one(q, self.work, "claude", p, load_config(p), got={})
                self.assertIn(str(error), row["skipped"])
                now = self.item(one)
                self.assertEqual([now.get(k) for k in ("status", "why", "run", "resume", "failures", "live")],
                                 [before.get(k) for k in ("status", "why", "run", "resume", "failures", "live")])

    def test_a_named_start_without_the_record_of_its_session(self):
        for i, gone in enumerate((lambda f: f.unlink(), lambda f: f.write_text("{bad", encoding="utf-8"),
                                  lambda f: f.write_text("[]", encoding="utf-8"))):
            with self.subTest(i):
                self.no_record(self.add(f"PIECE-{i}"), gone)

    def test_one_with_an_empty_record_can_be_closed_too(self):
        one = self.add("PIECE")
        _, (rec,) = self.stop_while_at_work(one)
        (self.runs / rec["run_id"] / "run.json").write_text("{}", encoding="utf-8")
        self.assertNotEqual(self.ccx("q", "done", one, "--ok", "1").returncode, 0)
        self.assertIn(f"ccx q done {one} --ok 0", self.ccx("q", "ls").stdout)
        self.q("done", one, "--ok", "0")
        self.assertEqual((self.item(one)["status"], self.item(one)["verdict"]), ("failed", False))

    def no_record(self, one, gone):
        _, (rec,) = self.stop_while_at_work(one)
        gone(self.runs / rec["run_id"] / "run.json")
        r = self.ccx("q", "run", "--retry", one, "--from", "claude")
        self.assertIn("skipped", r.stdout)
        it = self.item(one)
        self.assertEqual([it["status"], it["why"], it.get("failures") or 0, it["resume"]], ["blocked", "stopped", 0, False])
        self.assertEqual(self.q("run", "--from", "claude")["results"], [])
        runs = {d.name for d in self.runs.iterdir()}
        r = self.ccx("q", "run", "--retry", one, "--from", "claude")             # nor from the beginning: what it was held to is lost
        (named,), hint = json.loads(r.stdout)["results"], json.loads(r.stdout)["next"]
        self.assertIn("the job limits cannot be checked", named["skipped"])
        self.assertEqual({d.name for d in self.runs.iterdir()}, runs)
        for said in (named["next"], hint):                                       # and only ways on that work
            self.assertIn("ccx q add", said)
            self.assertNotIn("--retry", said)
            self.assertNotIn("--ok 1", said)
            self.assertIn(f"ccx q done {one} --ok 0", said)
        self.assertNotEqual(self.ccx("q", "done", one, "--ok", "1").returncode, 0)                   # a yes needs the run it is about
        self.assertEqual(self.item(one)["status"], "blocked")
        same = {"files": ["a.py"]}
        wq.update(self.work, one, **same)
        held = wq.held_by(wq.load(self.work), {"id": "new", **same})
        self.q("done", one, "--ok", "0")
        it = self.item(one)
        self.assertEqual((held, it["status"], it["verdict"]), ([one], "failed", False))
        self.assertEqual(wq.held_by(wq.load(self.work), {"id": "new", **same}), [])

    def test_a_named_start_beside_a_resume_outside_the_queue(self):
        one = self.add("FIRST-PIECE")
        _, (rec,) = self.stop_while_at_work(one)
        before = {d.name for d in self.runs.iterdir()}
        other = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "resume", rec["run_id"], "go on"], cwd=self.work,
                                 env={**self.env, **HANG}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL)

        def begun():
            for d in self.runs.iterdir():
                if d.name not in before and (r := ledger.look_record(d / "run.json")[0]) and r.get("pid"):
                    return r
        new = wait_for(begun, 40)
        try:
            self.assertTrue(new)
            self.assertEqual(stop.way_on(new), f"ccx resume {new['run_id']}")      # not the queue's own run
            r = self.ccx("q", "run", "--retry", one, "--from", "claude")
            self.assertIn("SessionBusy", r.stdout)
            it = self.item(one)
            self.assertEqual([it["status"], it["why"], it.get("failures") or 0, it["resume"]],
                             ["blocked", "stopped", 0, True])
            self.assertEqual(self.q("run", "--from", "claude")["results"], [])
        finally:
            if new:
                self.ccx("stop", new["run_id"])
            other.wait(60)

    def test_the_page_offers_to_go_on_in_the_queue(self):
        one = self.add("FIRST-PIECE")
        self.stop_while_at_work(one)
        rows = [x for pr in ui.collect(Paths(self.hub))["projects"] for t in pr["tasks"] for x in t["pieces"]]
        buttons = [b for x in rows for b in (x.get("act") or {}).get("buttons", [])]
        run = [b["cmd"] for b in buttons if b.get("run")]
        self.assertEqual(len(run), 1, buttons)
        self.assertRegex(run[0], rf"^ccx q --cwd .* run --retry {one} --if-run {self.item(one)['run']}$")

    def test_the_command_names_the_queue_s_folder_only_when_it_is_known(self):
        rec = {"run_id": "r", "label": "q:q1", "parent_run": "q-1"}
        for cwd, want in (("/w/pkg", "ccx q --cwd /w/pkg run --retry q1 --if-run r"), ("/w (1)", 'ccx q --cwd "/w (1)" run --retry q1 --if-run r'),
                          (r"D:\w\pkg", r'ccx q --cwd "D:\w\pkg" run --retry q1 --if-run r'),      # Git Bash would eat the backslashes
                          ("/w/.ccx/worktrees/r", "ccx q run --retry q1 --if-run r"), (None, "ccx q run --retry q1 --if-run r")):
            with self.subTest(cwd):
                self.assertEqual(stop.way_on({**rec, "cwd": cwd}), want)
        self.assertEqual(stop.way_on({**rec, "parent_run": None}), "ccx resume r")

    def test_a_busy_session_names_the_queue_only_for_a_stopped_piece(self):
        rec = {"run_id": "r", "label": "q:q1", "parent_run": "q-1", "cwd": "/w", "session_id": "s", "to": "codex"}
        with mock.patch.object(delegate, "_in_session", return_value=("r", ((4711, 1.0), True))):
            for kind, want in (("user_stopped", "`ccx q --cwd /w run --retry q1 --if-run r`"), ("ok", "`ccx resume r`")):
                with self.subTest(kind), self.assertRaises(SessionBusy) as busy:
                    delegate.refuse_if_busy(Paths(self.hub), {**rec, "kind": kind})
                self.assertIn(want, str(busy.exception))

    def test_what_to_do_when_its_own_budget_is_used_up(self):
        it = {"id": "q1", "status": "blocked", "why": "stopped", "budget_usd": 1, "cost_usd": 0.4}
        self.assertIn("q run --retry q1", workqueue._go_on(it))
        self.assertNotIn("--retry", workqueue._go_on({**it, "cost_usd": 1.2}))

    def test_the_words_of_retry(self):
        one = self.add("FIRST-PIECE")
        wq.update(self.work, one, status="failed", failures=3)
        q = wq.load(self.work)
        with self.assertRaisesRegex(ValueError, "--force"):
            queuerules._check_retry_options(one, False, None, q)         # a failed one: as before
        wq.update(self.work, one, status="blocked", why=wq.STOPPED)
        q = wq.load(self.work)
        queuerules._check_retry_options(one, False, None, q)
        queuerules._check_retry(q, one, False)
        with self.assertRaisesRegex(ValueError, "--force"):
            queuerules._check_retry_options(one, False, "half a reason", q)
        wq.update(self.work, one, why=None)
        with self.assertRaisesRegex(ValueError, "nor one that was stopped"):
            queuerules._check_retry(wq.load(self.work), one, False)      # blocked for another reason: not this way


class TestRules(unittest.TestCase):
    def test_what_shares_a_file_with_it_waits(self):
        q = {"root": None, "order": ["q1", "q2"], "items": {
            "q1": {"id": "q1", "status": "blocked", "why": "stopped", "files": ["a.py"], "deps": []},
            "q2": {"id": "q2", "status": "todo", "files": ["a.py"], "deps": []}}}
        self.assertEqual(wq.held_by(q, q["items"]["q2"]), ["q1"])
        q["items"]["q1"]["why"] = None
        self.assertEqual(wq.held_by(q, q["items"]["q2"]), [])

    def test_only_with_a_session_does_it_go_on_there(self):
        rec = {"kind": "user_stopped", "ok": False, "session_id": "s"}
        self.assertEqual(workqueue._settle(rec, True), ("blocked", "stopped"))
        self.assertTrue(workqueue._same_session("stopped", rec))
        self.assertFalse(workqueue._same_session("stopped", {**rec, "session_id": None}))
        self.assertFalse(workqueue._same_session("partial", rec))

    def test_a_late_stop_is_no_failure_and_done_work_stays_done(self):
        rec = {"run_id": "r", "ok": True, "state": "finished", "stop_requested": True, "result": {"status": "done"},
               "check": {"passed": True, "exit": 0, "cmd": "c"}}
        p = SimpleNamespace(runs=Path("nowhere"))
        for kind, want in (("ok", ("done", None)), ("review_issues", ("blocked", "stopped")),
                           ("check_failed", ("blocked", "stopped"))):
            with self.subTest(kind):
                self.assertEqual(workqueue._settle({**rec, "kind": kind}, stop.asked(p, {**rec, "kind": kind})), want)
        self.assertEqual(workqueue._settle({**rec, "kind": "review_issues"}), ("failed", None))
        self.assertTrue(stop.asked(p, {"run_id": "r", "kind": "abandoned"}))
        self.assertFalse(stop.asked(p, {"run_id": "r", "kind": "interrupted"}))
        self.assertIn("the work had finished", workqueue._stop_words({**rec, "kind": "review_issues"})["hint"])
        self.assertIn("had passed", workqueue._stop_words({**rec, "kind": "user_stopped"})["hint"])
        self.assertEqual(workqueue._stop_words({**rec, "kind": "user_stopped", "check": None}), {})

    def test_a_split_proposed_before_the_stop_is_not_carried_out(self):
        rec = {"run_id": "r", "ok": True, "kind": "ok", "result": {"status": "blocked", "next_step": "x"}}
        with mock.patch.object(wq, "parse_split", return_value=[{"title": "a"}]):
            self.assertEqual(workqueue._settle(rec, True), ("blocked", "stopped"))
            self.assertEqual(workqueue._settle(rec), ("blocked", None))
        self.assertEqual(workqueue._settle({**rec, "result": {"status": "blocked"}}, True), ("blocked", None))

    def test_what_the_review_had_found_is_told_when_it_goes_on(self):
        runs = {"a": {"review": {"verdict": "issues", "issues": ["[must] short"], "issues_full": ["[must] the whole text"]}},
                "b": {"review": {"verdict": "pass", "issues": []}}, "c": {}, "d": {"review": {"verdict": "issues", "issues": 3}}}
        with mock.patch.object(workqueue.ledger, "load_run", side_effect=lambda p, i: runs[i]):
            self.assertIn("- [must] the whole text\n", workqueue._open_issues(None, "a"))
            self.assertEqual([workqueue._open_issues(None, i) for i in "bcd"], ["", "", ""])

    def test_the_page_may_run_its_button(self):
        argv = ["ccx", "q", "--cwd", "/w", "run", "--retry", "q1"]
        self.assertEqual((pagebuttons._op(argv), pagebuttons.person_kind(argv)), ("spend", "spend"))
