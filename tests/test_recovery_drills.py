"""Recovery drills: a delegation cut off half way, followed to the end with fake CLIs on a throwaway hub.

Each drill asks the same four things: is the work already done still there; does coming back find the same piece of
work; is nothing started or written twice; is the spending counted once, not zero and not twice. Situations already
covered elsewhere are not repeated here (ccx killed while the sub-agent runs: test_recover; around final.lock and the
ledger row: test_recover_final_lock_1132, test_take_over_final_lock_1132; the same workbench click twice and two
windows confirming at once: test_workbench; a second `ccx q accept` afterwards: test_queue_accept; undo after later
edits: test_undo_shared_dir_833; `q run` killed with its whole tree: test_recover).

A test marked xfail describes what should happen and names the issue about it. Its preconditions raise Broken, not
AssertionError, so a drill that did not reach the situation cannot pass as an expected failure.
"""
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from test_adapters import AdapterEnv
from test_ccx import FAKES
from test_queue_accept import AcceptEnv, git
from test_workbench import _find, _job, _run

from ccx import board, ledger, queue as wq
from ccx.agents import cache_login
from ccx.config import Paths
from ccx.runners import kill_tree, pid_alive
from ccx.workbench import Desk
from ccx.workbench_actions import Clerk, Refused

DRILL = str(FAKES / "ccx_drill.py")
DIED = 9
CODEX = ["run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--no-ab"]


class Broken(RuntimeError):
    """A drill did not get to the situation it is about."""


def need(cond, why):
    if not cond:
        raise Broken(why)
    return cond


@contextmanager
def getting_there():
    """An assert that fails on the way to a situation is Broken too: an xfail drill must not count it as its finding."""
    try:
        yield
    except AssertionError as e:
        raise Broken(str(e)) from e


def gated_check(folder, code=0):
    """A check command that writes `<gate>.held`, waits for the file <gate> (30 s at most) and exits with `code`."""
    gate, script = folder / "check-gate", folder / "gated_check.py"
    script.write_text("import os, sys, time\n"
                      f"g = {str(gate)!r}\n"
                      "open(g + '.held', 'w').close()\n"
                      "end = time.monotonic() + 30\n"
                      "while not os.path.exists(g) and time.monotonic() < end:\n"
                      "    time.sleep(0.02)\n"
                      f"sys.exit({code})\n", encoding="utf-8")
    return gate, f'"{sys.executable}" "{script}"'


def wait_for(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while True:
        got = cond()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.02)


class Drill(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.procs, self.pids = [], []          # only what this test started is ever ended

    def tearDown(self):
        for pid in self.pids:
            if pid_alive(pid):
                kill_tree(pid)
        for proc in self.procs:
            if proc.poll() is None:
                kill_tree(proc.pid)
            try:
                proc.communicate(timeout=20)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                pass
        wait_for(lambda: not any(pid_alive(x) for x in self.pids), 10)
        super().tearDown()

    # ---- what is on disk
    def records(self):
        runs = self.p.runs
        return {d.name: ledger.read_record(d / "run.json") for d in sorted(runs.iterdir())
                if (d / "run.json").exists()} if runs.exists() else {}

    def record(self, run_id):
        return ledger.read_record(self.p.runs / run_id / "run.json")

    def only_run(self):
        recs = self.records()
        need(len(recs) == 1, f"one run expected, got {list(recs)}")
        return next(iter(recs.items()))

    def rows(self, run_id=None):
        return [r for r in ledger.rows(self.p) if not r.get("type") and (run_id is None or r["run_id"] == run_id)]

    def agent_calls(self):
        """The sub-agents that were given something to do (not `--version` or a login check)."""
        return [c for c in self.calls() if c.get("agent") and c.get("prompt")]

    # ---- cutting it off
    def die(self, point, *args, env=None):
        """`ccx args`, ending like a killed process at `point` (tests/fakes/ccx_drill.py)."""
        r = self.ccx_drill(args, {"CCX_DRILL_DIE": point, **(env or {})})
        out, err = r.communicate(timeout=60)
        need(r.returncode == DIED, f"ccx did not die at {point}: exit {r.returncode}\n{out}\n{err}")

    def ccx_drill(self, args, env, cwd=None):
        proc = subprocess.Popen([sys.executable, DRILL, *args], cwd=cwd or self.work, env={**self.env, **env},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.procs.append(proc)
        return proc

    def hold(self, point, *args, env=None):
        """`ccx args`, stopped at `point` until the returned gate is opened."""
        gate = self.work.parent / f"gate{len(self.procs)}"
        proc = self.ccx_drill(args, {"CCX_DRILL_HOLD": f"{point}|{gate}", **(env or {})})
        need(wait_for(lambda: Path(f"{gate}.held").exists() or proc.poll() is not None) and proc.poll() is None,
             f"ccx never got to {point}: {proc.communicate() if proc.poll() is not None else 'still going'}")
        return proc, gate

    def background(self, *args, env=None):
        """A --bg run that hangs in its sub-agent: (run id, its record once the sub-agent and its session are known)."""
        pid_file = self.work.parent / "agent.pid"
        r = self.ccx(*args, "--bg", env={"FAKE_STATUS": "hang", "FAKE_HANG_S": "45", "FAKE_PID": str(pid_file),
                                         **(env or {})})
        need(r.returncode == 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]

        def started():
            f = self.p.runs / run_id / "run.json"
            rec = ledger.read_record(f) if f.exists() else {}
            return rec.get("pid") and rec.get("session_id") and pid_file.exists() and rec
        rec = need(wait_for(started), "the background run never started its sub-agent")
        self.pids += [rec["ccx_pid"], rec["pid"]]
        return run_id, rec

    def kill_only_ccx(self, rec):
        """The run's ccx ends; the sub-agent it started is left as it is."""
        os.kill(rec["ccx_pid"], signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
        need(wait_for(lambda: not pid_alive(rec["ccx_pid"])), "the run's ccx survived the kill (sandboxed?)")
        self.pids.remove(rec["ccx_pid"])        # gone: its number may be someone else's by tearDown

    def age(self, run_id, seconds=700):
        """No sign of life from the run for `seconds`, without waiting for them."""
        then = time.time() - seconds
        for name in ("beat", "run.json", "final.lock"):
            f = self.p.runs / run_id / name
            if f.exists():
                os.utime(f, (then, then))


# ------------------------------------------------------------------ 1. quota stop, another vendor takes over
class TestQuotaHandover(Drill):
    def handover(self, second, env=None):
        args = ["run", "--from", "codex", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off",
                "--no-ab", "add the parser"]
        out = self.j(*args, env={"FAKE_STATUS_CODEX": "quota_after_work", "FAKE_WRITE_CODEX": "half.py=done = 1\n",
                                 **(env or {})})
        run_id, rec = self.only_run()
        self.assertEqual((self.work / "half.py").read_text(encoding="utf-8"), "done = 1\n")       # A: work kept
        self.assertEqual([(a["agent"], a["kind"]) for a in rec["attempts"]], [("codex", "quota"), (second, "ok")])
        self.assertEqual(out["run_id"], run_id)                                   # B: one run, under its own id
        self.assertEqual([c["agent"] for c in self.agent_calls()], ["codex", second])            # C: each once
        self.assertEqual(len(self.rows(run_id)), 1)                                             # C, D
        second_usage = rec["attempts"][1]["usage"]
        self.assertGreater(second_usage["output_tokens"], 0)
        self.assertEqual(self.rows(run_id)[0]["usage4"]["output_tokens"],
                         sum(a["usage"]["output_tokens"] for a in rec["attempts"]))            # D: summed once
        return run_id, rec

    def test_claude_takes_over_and_a_resume_stays_with_it(self):
        run_id, rec = self.handover("claude")
        self.j("resume", run_id, "and its tests", "--review", "off")
        argv = self.agent_calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], rec["session_id"])          # B: the same conversation
        self.assertEqual(len(self.rows()), 2)                                           # one row per run

    def test_without_claude_another_vendor_takes_over(self):
        cache_login(self.p, "claude", False)      # as `ccx doctor` leaves it when Claude is not logged in
        out = self.j("run", "--from", "codex", "--to", "gemini", "--tier", "T2", "--mode", "write", "--review", "off",
                     "--no-ab", "add the parser", env={"FAKE_STATUS_GEMINI": "quota"})
        run_id, rec = self.only_run()
        self.assertEqual([(a["agent"], a["kind"]) for a in rec["attempts"]], [("gemini", "quota"), ("codex", "ok")])
        self.assertEqual(out["run_id"], run_id)                                                        # B
        self.assertEqual([c["agent"] for c in self.agent_calls()], ["gemini", "codex"])                # C
        self.assertEqual(len(self.rows(run_id)), 1)                                                    # C, D
        self.assertGreater(self.rows(run_id)[0]["usage4"]["output_tokens"], 0)


# ------------------------------------------------------------------ 2. ccx itself is killed
class TestCcxKilled(Drill):
    def write_run(self, die_at, *extra, env=None):
        check = f'"{sys.executable}" -c "print(1)"'
        self.die(die_at, *CODEX, "--mode", "write", "--review", "off", "--check", check, *extra, "BUILD-THE-PARSER",
                 env={"FAKE_WRITE": "parser.py=x = 1\n", **(env or {})})
        return self.only_run()

    def closes_once_and_resumes(self, run_id, rec):
        """What must hold for any run cut off after its sub-agent answered."""
        self.assertEqual((self.work / "parser.py").read_text(encoding="utf-8"), "x = 1\n")             # A
        self.ccx("show", run_id)
        closed = self.record(run_id)
        self.assertEqual(closed["state"], "interrupted")
        self.assertEqual([(a["kind"], a["usage"]["output_tokens"]) for a in closed["attempts"]], [("ok", 150)])
        self.ccx("show", run_id)
        self.ccx("stats")
        self.assertEqual([r["usage4"]["output_tokens"] for r in self.rows(run_id)], [150])               # C, D
        self.j("resume", run_id, "go on", "--review", "off")
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", rec["session_id"]])       # B
        self.assertEqual(len(self.records()), 2)
        self.assertEqual(len(self.rows()), 2)

    def test_killed_while_the_check_runs(self):
        gate, check = gated_check(self.work.parent)
        proc = self.ccx_drill([*CODEX, "--mode", "write", "--review", "off", "--check", check, "BUILD-THE-PARSER"],
                              {"FAKE_WRITE": "parser.py=x = 1\n"})
        need(wait_for(lambda: Path(f"{gate}.held").exists() or proc.poll() is not None) and proc.poll() is None,
             "the check never started")
        run_id, rec = self.only_run()
        os.kill(rec["ccx_pid"], signal.SIGTERM if os.name == "nt" else signal.SIGKILL)     # ccx only, mid-check
        gate.write_text("go")
        proc.communicate(timeout=60)
        self.assertEqual((rec["state"], len(rec["attempts"])), ("running", 1))
        self.closes_once_and_resumes(run_id, rec)

    def test_killed_after_the_check_before_the_final_record(self):
        run_id, rec = self.write_run("ccx.ledger:claim_final:before")
        self.assertEqual(rec["state"], "running")
        self.closes_once_and_resumes(run_id, rec)
        self.assertFalse(self.record(run_id)["ok"])              # its check result was not on disk yet: no pass

    def test_killed_right_after_the_ledger_row(self):
        run_id, _ = self.write_run("ccx.ledger:append:after")
        before = self.record(run_id)
        self.assertEqual((before["state"], before["ok"]), ("finished", True))
        self.ccx("show", run_id)
        self.ccx("stats")
        self.assertEqual(self.record(run_id), before)                                              # B
        self.assertEqual((self.work / "parser.py").read_text(encoding="utf-8"), "x = 1\n")             # A
        self.assertEqual(len(self.rows(run_id)), 1)                                                # C, D
        self.assertEqual(len(self.agent_calls()), 1)

    def test_killed_before_the_sub_agent_started(self):
        run_id, rec = self.write_run("ccx.delegate:execute:before")
        self.assertEqual((rec["state"], rec["attempts"], self.agent_calls()), ("running", [], []))
        self.age(run_id)                       # no pid on record yet (as today): only 10 quiet minutes tell
        self.ccx("show", run_id)
        self.assertEqual(self.record(run_id)["state"], "interrupted")
        self.ccx("stats")
        self.assertEqual([r["usage4"].get("output_tokens", 0) for r in self.rows(run_id)], [0])
        self.assertEqual((self.work / "parser.py").exists(), False)

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1215")
    def test_resume_of_a_run_killed_before_its_session_sends_the_task(self):
        run_id, _ = self.write_run("ccx.delegate:execute:before")
        self.age(run_id)
        self.ccx("show", run_id)
        need(self.record(run_id)["state"] == "interrupted", "the sweep did not close the run")
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        calls = self.agent_calls()
        # either the new session is told the task, or ccx refuses and says how to start again
        self.assertTrue((calls and "BUILD-THE-PARSER" in calls[-1]["prompt"]) or (not calls and r.returncode != 0),
                        calls[-1]["prompt"] if calls else r.stdout + r.stderr)

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1213")
    def test_resume_does_not_start_a_second_agent_beside_one_still_running(self):
        run_id, rec = self.background(*CODEX, "--mode", "write", "--review", "off", "x")
        self.kill_only_ccx(rec)
        need(pid_alive(rec["pid"]), "the sub-agent ended with its ccx")
        r = self.ccx("resume", run_id, "go on", "--review", "off")
        second = len(self.agent_calls()) > 1
        self.assertFalse(second and pid_alive(rec["pid"]),
                         f"two sub-agents in one session and folder at once\n{r.stdout}")


# ------------------------------------------------------------------ 3. the sub-agent is lost
class TestSubAgentLost(Drill):
    def agent_dies(self):
        run_id, rec = self.background(*CODEX, "--mode", "write", "--review", "off", "--no-escalate", "x")
        # the fake writes its first token count at once, then every 2 s
        need(wait_for(lambda: any("token_count" in f.read_text(encoding="utf-8")
                                  for f in self.home_codex.rglob("rollout-*.jsonl"))), "no usage on disk yet")
        kill_tree(rec["pid"])
        need(wait_for(lambda: not pid_alive(rec["ccx_pid"])), "ccx did not end after its sub-agent")
        return run_id, rec

    def test_its_process_disappears(self):
        run_id, rec = self.agent_dies()
        closed = self.record(run_id)
        self.assertEqual((closed["state"], closed["kind"], closed["ok"]), ("finished", "error", False))
        self.assertEqual(closed["session_id"], rec["session_id"])                                      # B
        self.assertEqual((len(closed["attempts"]), len(self.rows(run_id))), (1, 1))                    # C
        self.j("resume", run_id, "go on", "--review", "off")
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", rec["session_id"]])

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1214")
    def test_what_it_spent_before_disappearing_is_counted_or_called_unknown(self):
        run_id, _ = self.agent_dies()
        attempt = self.record(run_id)["attempts"][-1]
        self.assertTrue((attempt.get("usage") or {}).get("output_tokens", 0) > 0 or attempt.get("ae_usd") is None,
                        f"recorded as free: {attempt.get('usage')} ae_usd={attempt.get('ae_usd')}")

    def test_goes_quiet_after_writing_then_resume(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[run]\nstall_minutes = 0.03\n", encoding="utf-8")
        out = self.j(*CODEX, "--mode", "write", "--review", "off", "--no-escalate", "x",
                     env={"CCX_CODEX_BIN": str(FAKES / "fake_timeout.py")}, code=2)
        run_id, rec = self.only_run()
        self.assertEqual((out["run_id"], rec["kind"], rec["attempts"][-1].get("stalled")), (run_id, "timeout", True))
        self.assertEqual((self.work / "new file.txt").read_text(encoding="utf-8"), "partial work\n")    # A
        self.assertEqual(len(self.rows(run_id)), 1)                                                    # C
        (self.work / "new file.txt").write_text("edited by hand\n", encoding="utf-8")
        self.j("resume", run_id, "go on", "--review", "off")
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", "timeout-session"])     # B
        self.assertEqual((self.work / "new file.txt").read_text(encoding="utf-8"), "edited by hand\n")
        self.assertEqual(len(self.rows()), 2)                                                          # D


# ------------------------------------------------------------------ 4. confirmed, no answer seen, confirmed again
@pytest.mark.parametrize("action", ["accept", "reject", "reply"])
def test_confirming_again_from_the_old_page_writes_nothing(tmp_path, action):
    """The answer to a workbench confirmation never arrived and the server was restarted, so it knows nothing of the
    first one. The page still shows the item as it was and asks for the same thing again."""
    p, root = Paths(tmp_path / "hub"), tmp_path / "work"
    _run(p, root, "r1", check={"passed": True, "cmd": "pytest"})
    match = {"run_id": "r1"}
    if action == "reply":
        match = {"message_id": board.post(root, "codex:aa", "all", "@person which file?", "topic")["id"]}
    old_page = _find(Desk(p, None, 7), **match)
    clerk = Clerk(p, None, 7)
    clerk.confirm({"nonce": clerk.prepare(_job(old_page, action, "read it"))["nonce"]})
    written = (ledger.rows(p), board.entries(root))
    with pytest.raises(Refused) as again:
        Clerk(p, None, 7).prepare(_job(old_page, action, "read it"))
    assert again.value.code == "changed"                               # B: told the item moved on, not "not written"
    assert again.value.info["now"]["actions"] == []
    assert (ledger.rows(p), board.entries(root)) == written                                            # C


# ------------------------------------------------------------------ 5. two windows at once
class TestTwoWindows(Drill):
    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1216")
    def test_two_resumes_started_together_use_the_session_one_at_a_time(self):
        with getting_there():
            first = self.j(*CODEX, "x")["run_id"]
        a, gate = self.hold("ccx.delegate:execute", "resume", first, "go A", "--review", "off")
        b = self.ccx("resume", first, "go B", "--review", "off")
        gate.write_text("go")
        a.communicate(timeout=60)
        need(a.returncode == 0, "the first resume did not finish")
        need(b.returncode in (0, 3) and "Traceback" not in b.stderr, b.stdout + b.stderr)     # it ran or was refused
        self.assertEqual((b.returncode, len(self.agent_calls())), (3, 2), b.stdout + b.stderr)


class TestTwoAccepts(AcceptEnv):
    """One piece accepted from two windows; the first one's joint check is still running when the second starts."""
    def both(self, first_fails):
        with getting_there():
            self.repo()
            q1 = self.piece("piece", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        gate, check = gated_check(self.work.parent, int(first_fails))
        a = subprocess.Popen([sys.executable, str(FAKES / "ccx_drill.py"), "q", "accept", q1, "--check", check],
                             cwd=self.work, env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            need(wait_for(lambda: Path(f"{gate}.held").exists() or a.poll() is not None) and a.poll() is None,
                 "the first accept never got to its joint check")
            b = self.ccx("q", "accept", q1)
        finally:
            gate.write_text("go")
            out, err = a.communicate(timeout=60)
        need(a.returncode == (2 if first_fails else 0), f"first accept: {a.returncode}\n{out}\n{err}")
        item = wq.load(self.work)["items"][q1]
        landed = (self.work / "a.txt").exists()
        with getting_there():
            need(git(self.work, "rev-parse", "--verify", item["branch"]), "the piece's branch is gone")    # A
        return q1, b, item, landed

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1212")
    def test_never_accepted_while_its_merge_was_taken_back(self):
        _, b, item, landed = self.both(first_fails=True)
        need(not landed, "the first accept's failed check did not take the merge back")
        self.assertIsNot(item.get("verdict"), True,
                         f"the queue says accepted and merged ({item.get('merged')}), the project has no a.txt\n"
                         f"{b.stdout}")

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1212")
    def test_the_merge_is_recorded_once(self):
        _, _, _, landed = self.both(first_fails=False)
        need(landed, "nothing was merged")
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")], ["merged"])


# ------------------------------------------------------------------ 6. the workspace changed in between
class TestWorkspaceChanged(Drill):
    @getting_there()
    def first_run_on_a_branch(self):
        git(self.work, "init", "-q")
        (self.work / "a.py").write_text("base\n", encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "base")
        git(self.work, "checkout", "-q", "-b", "feature")
        run_id = self.j(*CODEX, "--mode", "write", "--review", "off", "x", env={"FAKE_WRITE": "a.py=first\n"})["run_id"]
        git(self.work, "commit", "-qam", "half way")
        git(self.work, "checkout", "-q", "-b", "other", "HEAD~1")
        return run_id

    def test_another_branch_checked_out(self):
        run_id = self.first_run_on_a_branch()
        session = self.record(run_id)["session_id"]
        self.j("resume", run_id, "go on", "--review", "off", env={"FAKE_WRITE": "a.py=second\n"})
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", session])            # B
        self.assertEqual(git(self.work, "show", "feature:a.py"), "first")          # A: the first run's commit stays
        self.assertEqual(git(self.work, "branch", "--show-current"), "other")      # ccx switches nothing
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "second\n")
        self.assertEqual((len(self.agent_calls()), len(self.rows())), (2, 2))      # C, D

    @pytest.mark.xfail(strict=True, raises=AssertionError, reason="#1217")
    def test_resume_says_the_branch_is_not_the_one_the_run_worked_on(self):
        run_id = self.first_run_on_a_branch()
        r = self.ccx("resume", run_id, "go on", "--review", "off", env={"FAKE_WRITE": "a.py=second\n"})
        said = r.stdout + r.stderr
        # it either went on or refused; a crash is neither
        need(r.returncode in (0, 2, 3) and "Traceback" not in said, said)
        need(r.returncode != 0 or len(self.agent_calls()) == 2, said)
        self.assertIn("feature", said)

    def test_project_folder_moved_away_and_back(self):
        folder = self.work / "project"
        folder.mkdir()

        def ccx(cwd, *args, env=None):
            return subprocess.run([sys.executable, str(self.ccx_entrypoint), *args], cwd=cwd,
                                  env={**self.env, **(env or {})}, capture_output=True, text=True, encoding="utf-8")
        r = ccx(folder, *CODEX, "--mode", "write", "--review", "off", "x", env={"FAKE_WRITE": "half.py=done = 1\n"})
        need(r.returncode == 0, r.stdout + r.stderr)
        run_id, first = self.only_run()
        folder.rename(self.work / "moved")
        r = ccx(self.work, "resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(len(self.agent_calls()), 1)                               # C: nothing started elsewhere
        self.assertFalse(folder.exists())                                          # nor an empty folder made
        self.assertEqual(self.record(run_id), first)                               # B: the run is as it was
        refused = [x for x in self.rows() if x["run_id"] != run_id]
        self.assertEqual([(x["kind"], x["usage4"].get("output_tokens", 0)) for x in refused], [("env", 0)])     # D
        (self.work / "moved").rename(folder)
        self.assertEqual((folder / "half.py").read_text(encoding="utf-8"), "done = 1\n")                # A
        r = ccx(self.work, "resume", run_id, "go on", "--review", "off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.agent_calls()[-1]["argv"][:3], ["exec", "resume", first["session_id"]])


# ------------------------------------------------------------------ 7. the queue stops half way
class TestQueueCutOff(Drill):
    def two_pieces_dying_before_the_first_is_written_back(self):
        one = self.q_add("first", "--brief", "FIRST-PIECE", "--to", "codex", "--mode", "read")
        two = self.q_add("second", "--brief", "SECOND-PIECE", "--to", "codex", "--mode", "read", "--dep", one)
        self.die("ccx.commands.workqueue:compact:before", "q", "run", "--from", "claude")
        items = wq.load(self.work)["items"]
        need((items[one]["status"], items[two]["status"]) == ("doing", "todo"), str(items))
        need(len(self.agent_calls()) == 1, "the second piece had started")
        return one, two

    def q_add(self, title, *args):
        return self.j("q", "add", title, *args)["id"]

    def test_resume_takes_the_finished_piece_and_runs_the_other_once(self):
        one, two = self.two_pieces_dying_before_the_first_is_written_back()
        done_run, _ = self.only_run()
        out = self.j("q", "resume", "--from", "claude")
        self.assertEqual(out["restored"], {one: "finished"})                                         # B
        items = wq.load(self.work)["items"]
        self.assertEqual([items[one]["status"], items[two]["status"]], ["done", "done"])
        self.assertEqual(items[one]["run"], done_run)
        prompts = [c["prompt"] for c in self.agent_calls()]
        self.assertEqual([("FIRST-PIECE" in x, "SECOND-PIECE" in x) for x in prompts],
                         [(True, False), (False, True)])                                             # C
        self.assertEqual(len(self.rows()), 2)
        for i in (one, two):                                                                         # D
            self.assertAlmostEqual(items[i]["cost_usd"], self.rows(items[i]["run"])[0]["ae_usd"], places=6)

    def test_plain_run_does_not_hand_the_cut_off_piece_out_again(self):
        one, two = self.two_pieces_dying_before_the_first_is_written_back()
        self.j("q", "run", "--from", "claude")
        items = wq.load(self.work)["items"]
        self.assertEqual([items[one]["status"], items[two]["status"]], ["doing", "todo"])
        self.assertEqual((len(self.agent_calls()), len(self.rows())), (1, 1))
