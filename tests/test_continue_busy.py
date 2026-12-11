"""#839: an automatic continue whose session another run is using starts a new session instead of failing or sharing
it; an explicit resume (`ccx resume`, --seat) keeps failing when busy, and (#855) also while another run has claimed the
session and is still starting. Fake CLIs only; no fixed sleeps decide a test
(waits poll for a state, with a deadline)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from test_ccx import FAKES, Env

from ccx.runners import proc_start

LUNA = ["--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low"]
LEAD = {"CCX_LEAD_SESSION": "lead-pr839", "CCX_NO_AUTO_ARCHIVE": "1"}


class BusyEnv(Env):
    def start(self, *args, env=None):
        return subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *args], cwd=self.work, text=True,
                                env={**self.env, **LEAD, **(env or {})}, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, encoding="utf-8")

    def go(self, *args, env=None, code=0):
        r = self.ccx(*args, env={**LEAD, **(env or {})})
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def run_ok(self, *args, env=None):
        return json.loads(self.go("run", *LUNA, *args, env=env).stdout)

    def rec(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))

    def wait_running(self, n=1, deadline=60):
        """Poll until n run records say running with a live ccx process (the child is up), not a sleep."""
        end = time.monotonic() + deadline
        while time.monotonic() < end:
            runs = []
            for f in (self.hub / "ccx" / "runs").glob("*/run.json"):
                try:
                    r = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if r.get("state") == "running" and r.get("ccx_pid"):
                    runs.append(r["run_id"])
            if len(runs) >= n:
                return runs
            time.sleep(0.05)
        self.fail("no running run appeared")

    def finish(self, p):
        out, err = p.communicate(timeout=120)
        return p.returncode, out, err

    def claims(self):
        d = self.hub / "ccx" / "session-claims"
        return sorted(d.glob("*")) if d.exists() else []

    def put_claim(self, run_id, pid, ts, raw=None):
        sid = self.rec(run_id)["session_id"]
        d = self.hub / "ccx" / "session-claims"
        d.mkdir(parents=True, exist_ok=True)
        (d / sid).write_text(raw if raw is not None else json.dumps({"pid": pid, "ts": ts}), encoding="utf-8")


SLOW = {"FAKE_STATUS": "hang", "FAKE_HANG_S": "8"}


class TestBusyContinue(BusyEnv):
    def test_idle_session_is_still_continued_and_the_claim_is_let_go(self):
        a = self.run_ok("x")
        b = self.run_ok("y")
        self.assertEqual(b.get("continued_from"), a["run_id"])
        self.assertEqual(self.rec(b["run_id"])["session_id"], self.rec(a["run_id"])["session_id"])
        self.assertNotIn("continue_skipped_session_busy", json.dumps(b))
        self.assertEqual(self.claims(), [])           # each process removed its own claim when it ended

    def test_new_is_unchanged(self):
        a = self.run_ok("x")
        b = self.run_ok("--new", "y")
        self.assertNotIn("continued_from", b)
        self.assertNotEqual(self.rec(b["run_id"])["session_id"], self.rec(a["run_id"])["session_id"])

    def test_busy_session_gets_a_new_session_not_an_error(self):
        a = self.run_ok("x")
        slow = self.start("run", *LUNA, "slow", env=SLOW)
        try:
            [slow_id] = self.wait_running()
            r = self.go("run", *LUNA, "third")                 # exit code 0, not 3
            c = json.loads(r.stdout)
            self.assertNotIn("continued_from", c)
            self.assertNotEqual(self.rec(c["run_id"])["session_id"], self.rec(slow_id)["session_id"])
            self.assertIsNone(self.rec(c["run_id"])["resumed_from"])
            self.assertIn("starts a new session and does not continue it", r.stderr)
            self.assertIn(slow_id, r.stderr)
            self.assertEqual([w["code"] for w in c["brief_warnings"]], ["continue_skipped_session_busy"])
            self.assertEqual([w["code"] for w in self.rec(c["run_id"])["brief_warnings"]],
                             ["continue_skipped_session_busy"])
        finally:
            code, _, _ = self.finish(slow)
        self.assertEqual(code, 0)
        self.assertEqual(self.rec(slow_id)["resumed_from"], a["run_id"])      # the first took the idle session

    def test_three_started_together_get_three_different_sessions(self):
        self.run_ok("first")
        procs = [self.start("run", *LUNA, f"par{i}", env=SLOW) for i in range(3)]
        outs = [self.finish(p) for p in procs]
        self.assertEqual([o[0] for o in outs], [0, 0, 0], [o[2] for o in outs])
        sessions = {self.rec(json.loads(o[1])["run_id"])["session_id"] for o in outs}
        self.assertEqual(len(sessions), 3)
        self.assertEqual(self.claims(), [])

    def test_explicit_resume_of_a_busy_session_still_exits_3(self):
        self.run_ok("first")
        slow = self.start("run", *LUNA, "slow", env=SLOW)
        try:
            [slow_id] = self.wait_running()
            r = self.go("resume", slow_id, "more", code=3)
            self.assertIn("is still working in that session", r.stdout + r.stderr)
        finally:
            self.finish(slow)

    def test_busy_seat_still_exits_3(self):
        self.run_ok("--seat", "reviewer", "first")
        slow = self.start("run", *LUNA, "--seat", "reviewer", "slow", env=SLOW)
        try:
            self.wait_running()
            r = self.go("run", *LUNA, "--seat", "reviewer", "again", code=3)
            self.assertIn("is still working in that session", r.stdout + r.stderr)
        finally:
            self.finish(slow)


class TestClaim(BusyEnv):
    def second(self, a, expect_continued):
        r = self.go("run", *LUNA, "y")
        b = json.loads(r.stdout)
        if expect_continued:
            self.assertEqual(b.get("continued_from"), a["run_id"], r.stderr)
        else:
            self.assertNotIn("continued_from", b)
            self.assertIn("does not continue it", r.stderr)
            self.assertIn(f"process {os.getpid()}", r.stderr)
        return b

    def test_a_fresh_claim_of_a_live_process_means_busy(self):
        a = self.run_ok("x")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.second(a, False)

    def test_a_claim_over_a_minute_old_still_holds_while_the_run_has_no_ccx_pid(self):
        a = self.run_ok("x")
        self.put_claim(a["run_id"], os.getpid(), time.time() - 120)       # a slow set-up: no fixed 60 s window
        self.second(a, False)

    def test_a_claim_is_no_longer_read_once_a_run_record_has_the_pid(self):
        a = self.run_ok("x")
        rec = self.rec(a["run_id"])
        rec.update(ccx_pid=os.getpid(), ccx_start=proc_start(os.getpid()), state="done")   # this process, as ccx would write it
        d = self.hub / "ccx" / "runs" / "99991231-000000-pr839"
        d.mkdir()
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.second(a, True)

    def test_an_old_claim_is_ignored(self):
        a = self.run_ok("x")
        self.put_claim(a["run_id"], os.getpid(), time.time() - 3600)
        self.second(a, True)

    def test_a_claim_of_a_dead_process_is_ignored(self):
        a = self.run_ok("x")
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.put_claim(a["run_id"], dead.pid, time.time())
        self.second(a, True)

    def test_no_lock_means_a_new_session_and_never_a_failed_run(self):
        a = self.run_ok("x")
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time; sys.path.insert(0, sys.argv[1]); from pathlib import Path\n"
             "from ccx.config import Paths; from ccx.sessionguard import lock\n"
             "with lock(Paths(Path(sys.argv[2])), timeout=5):\n"
             "    print('held', flush=True); time.sleep(9)",
             str(Path(__file__).resolve().parents[1]), str(self.hub)],
            stdout=subprocess.PIPE, text=True, env=self.env)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")      # held for sure before the run starts
            r = self.go("run", *LUNA, "y")
            b = json.loads(r.stdout)
            self.assertNotIn("continued_from", b)
            self.assertIn("cannot tell whether it is in use", r.stderr)
            self.assertEqual([w["code"] for w in b["brief_warnings"]], ["continue_skipped_session_busy"])
            self.assertNotEqual(self.rec(b["run_id"])["session_id"], self.rec(a["run_id"])["session_id"])
        finally:
            holder.wait(timeout=60)

    def test_an_error_in_the_claim_means_a_reason_not_an_exception(self):
        from unittest import mock

        from ccx.commands.common import claim_session
        from ccx.config import paths
        a = self.run_ok("x")
        with mock.patch("ccx.sessionguard.lock", side_effect=TimeoutError("busy")):
            self.assertIn("cannot tell whether it is in use", claim_session(paths(), a["run_id"]))
        self.assertIn("cannot tell", claim_session(paths(), "no-such-run"))

    def test_a_broken_claim_is_ignored(self):
        a = self.run_ok("x")
        for raw in ("", "{not json", "[]", '{"pid": "x"}'):
            self.put_claim(a["run_id"], 0, 0, raw=raw)
            a = self.second(a, True)                                    # the latest run, for the next round


class TestExplicitResumeAndClaims(BusyEnv):
    """#855. The claim is the test process's pid: alive, not the ccx child, and in no run record."""

    def run_dirs(self):
        return sorted(d.name for d in (self.hub / "ccx" / "runs").iterdir() if d.is_dir())

    def refused(self, *args):
        before = self.run_dirs()
        r = self.go(*args, code=3)
        self.assertIn(f"process {os.getpid()} has just taken that session", r.stdout + r.stderr)
        self.assertEqual(self.run_dirs(), before)             # nothing started

    def test_resume_of_a_claimed_session_exits_3_and_leaves_the_claim(self):
        a = self.run_ok("x")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.refused("resume", a["run_id"], "more")
        [claim] = self.claims()                               # only read: still the other process's
        self.assertEqual(json.loads(claim.read_text(encoding="utf-8"))["pid"], os.getpid())

    def test_bg_resume_of_a_claimed_session_exits_3_before_detaching(self):
        a = self.run_ok("x")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.refused("resume", a["run_id"], "--bg", "more")

    def test_a_claimed_seat_exits_3(self):
        a = self.run_ok("--seat", "reviewer", "first")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.refused("run", *LUNA, "--seat", "reviewer", "again")

    def test_a_claimed_seat_under_bg_ends_with_a_refused_record(self):
        a = self.run_ok("--seat", "reviewer", "first")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        r = self.go("run", *LUNA, "--seat", "reviewer", "--bg", "--wait", "90", "again", code=2)
        out = json.loads(r.stdout)
        self.assertIn("has just taken that session", r.stdout)
        self.assertEqual(self.rec(out["run_id"])["kind"], "refused")

    def test_seat_new_does_not_ask_about_the_claimed_session(self):
        a = self.run_ok("--seat", "reviewer", "first")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        b = self.run_ok("--seat", "reviewer", "--new", "again")
        self.assertNotEqual(self.rec(b["run_id"])["session_id"], self.rec(a["run_id"])["session_id"])

    def resumes(self, run_id):
        r = json.loads(self.go("resume", run_id, "more").stdout)
        self.assertEqual(self.rec(r["run_id"])["resumed_from"], run_id)
        return r

    def test_without_a_claim_that_counts_resume_runs_as_before(self):
        a = self.run_ok("x")
        a = self.resumes(a["run_id"])                                    # no claim at all
        for pid, ts, raw in self.ignored_claims():
            self.put_claim(a["run_id"], pid, ts, raw=raw)
            a = self.resumes(a["run_id"])

    def ignored_claims(self):
        """Dead, old, broken, and pids no process can have (huge, negative, infinite), all with a fresh time."""
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        now = time.time()
        return [(dead.pid, now, None), (os.getpid(), now - 3600, None), (0, 0, "{not json"), (0, 0, "[]"),
                (10 ** 30, now, None), (-1, now, None), (0, 0, '{"pid": 1e999, "ts": %f}' % now)]

    def test_without_a_claim_that_counts_the_seat_goes_on_as_before(self):
        a = self.run_ok("--seat", "reviewer", "first")
        for i, (pid, ts, raw) in enumerate(self.ignored_claims()):
            self.put_claim(a["run_id"], pid, ts, raw=raw)
            b = self.run_ok("--seat", "reviewer", f"again {i}")
            self.assertEqual(b.get("continued_from"), a["run_id"])
            a = b

    def test_an_impossible_pid_is_no_claim_for_an_automatic_continue_either(self):
        a = self.run_ok("x")
        for pid in (10 ** 30, -1):
            self.put_claim(a["run_id"], pid, time.time())
            b = self.run_ok("y")
            self.assertEqual(b.get("continued_from"), a["run_id"])
            a = b

    def test_run_passes_the_explicit_choice_on_to_the_check(self):
        from unittest import mock

        from ccx.config import paths
        from ccx.delegate import Request, run
        a = self.run_ok("x")
        for explicit in (False, True):
            with mock.patch.dict(os.environ, self.env), \
                    mock.patch("ccx.delegate.refuse_if_busy", side_effect=KeyError("stop here")) as check:
                with self.assertRaises(KeyError):
                    run(Request(to="codex", brief="more", resume_run=a["run_id"], explicit_session=explicit), paths())
            self.assertEqual(check.call_args.kwargs, {"claims": explicit})

    def test_a_record_written_between_the_two_checks_is_not_missed(self):
        """The claiming run writes its ccx_pid while the records are being scanned: the claim was read before."""
        from unittest import mock

        from ccx.config import paths
        from ccx.delegate import SessionBusy, refuse_if_busy
        a = self.run_ok("x")
        rec = self.rec(a["run_id"])
        other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)

        def scan_then_record(*_):          # the scan saw nothing; the record appears right after it
            d = self.hub / "ccx" / "runs" / "99991231-000000-pr855b"
            d.mkdir()
            (d / "run.json").write_text(json.dumps({**rec, "ccx_pid": other.pid, "state": "running"}),
                                        encoding="utf-8")

        try:
            self.put_claim(a["run_id"], other.pid, time.time())
            with mock.patch.dict(os.environ, self.env), \
                    mock.patch("ccx.delegate._busy", side_effect=scan_then_record):
                with self.assertRaises(SessionBusy):
                    refuse_if_busy(paths(), rec, claims=True)
        finally:
            other.communicate(timeout=60)

    def test_resume_is_not_refused_once_a_run_record_has_the_claiming_pid(self):
        a = self.run_ok("x")
        rec = self.rec(a["run_id"])
        rec.update(ccx_pid=os.getpid(), ccx_start=proc_start(os.getpid()), state="done")   # this process, as ccx would write it
        d = self.hub / "ccx" / "runs" / "99991231-000000-pr855"
        d.mkdir()
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.put_claim(a["run_id"], os.getpid(), time.time())
        self.resumes(a["run_id"])

    def test_only_an_explicit_choice_asks_about_claims(self):
        """ccx's own follow-ups (the review fix round, queue lanes) keep going as before; a process's own claim never
        refuses it."""
        from ccx.config import paths
        from ccx.delegate import SessionBusy, refuse_if_busy
        from unittest import mock
        a = self.run_ok("x")
        other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        try:
            with mock.patch.dict(os.environ, self.env):
                prev = self.rec(a["run_id"])
                self.put_claim(a["run_id"], other.pid, time.time())
                refuse_if_busy(paths(), prev)
                with self.assertRaisesRegex(SessionBusy, "after 30 minutes at most"):
                    refuse_if_busy(paths(), prev, claims=True)
                self.put_claim(a["run_id"], os.getpid(), time.time())
                refuse_if_busy(paths(), prev, claims=True)
        finally:
            other.communicate(timeout=60)
