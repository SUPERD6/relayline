"""An agent's program that ends without a result: another vendor's agent goes on once, told how far it got. Fake CLIs
only."""
import contextlib
import functools
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

from ccx import doctor, ledger, queue, receipt, relaypack, takeover_run
from ccx.config import Paths, load_config
from ccx.assessment import review_status
from ccx.cliparts import Outcome
from ccx.runners import pid_alive, proc_start, same_process, unreaped
from _own_procs import end_own, noted
from test_adapters import AdapterEnv
from test_ccx import FAKES
from test_stop import wait_for
from test_takeover import CSID, QUOTA_CLAUDE, TOOL, claude_lines

CRASH = '''import os, runpy, sys
from pathlib import Path
name = {name!r}
work = any(a in sys.argv for a in ("exec", "-p", "--print", "--json-schema")) and "--version" not in sys.argv
if work:
    log = Path(os.environ["CRASH_LOG"]) / name
    n = int(log.read_text()) + 1 if log.exists() else 1
    log.write_text(str(n))
    if os.environ.get("CRASH_CHILD") and not os.path.exists(os.environ["CRASH_CHILD"]):       # what the first one leaves running
        import subprocess
        q = subprocess.DEVNULL
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"], stdin=q, stdout=q, stderr=q,
                                 start_new_session="CRASH_SESSION" in os.environ)
        Path(os.environ["CRASH_CHILD"]).write_text(str(child.pid))
    if os.environ.get("CRASH_OWN") and name == "codex":             # the real one, which this small program only starts
        import subprocess
        q = subprocess.DEVNULL
        own = subprocess.Popen([os.environ["CRASH_OWN"], "-c", 'exec 3<>"$0.wait"; read -t 120 -u 3', os.environ["CRASH_OWN"]],
                               stdin=q, stdout=q, stderr=q)
        with open(os.environ["CRASH_OWN"] + ".pid", "a") as f:
            f.write(str(own.pid) + " ")
    if os.environ.get("CRASH_LINGER") and name == "codex":          # its answer is out, and it is not over yet
        import atexit, time
        atexit.register(lambda: (sys.stdout.flush(), os.close(1), os.close(2), time.sleep(1.5)))
    if n in {crash_on!r}:
        sys.stdin.buffer.read()
        Path("half.py").write_text("def half():\\n    # written before it was cut off\\n", encoding="utf-8")
        os._exit(9)
    if name != "claude":                # claude is also the reviewer: it must not change files
        Path("half.py").write_text(f"done = {{n}}\\n", encoding="utf-8")
sys.path.insert(0, {fakes!r})
sys.argv[0] = str(Path({fakes!r}) / {fake!r})
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def _live_workers(started):
    # The OS can recycle the PID before the next attempt. An unknown start is still a possible overlap.
    return [pid for pid, stamp in started if pid_alive(pid) and same_process(pid, stamp)]


@pytest.mark.parametrize("stamp, now, expected", [
    ("nt:400", "nt:400", [42]), ("nt:400", "nt:500", []),
    ("nt:400", None, [42]), (None, "nt:500", [42]),
])
def test_worker_overlap_requires_the_original_process(stamp, now, expected):
    with mock.patch(__name__ + ".pid_alive", return_value=True), mock.patch("ccx.runners.proc_start", return_value=now):
        assert _live_workers([(42, stamp)]) == expected


class TestRun(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.tmp2 = Path(tempfile.mkdtemp())
        self.env.pop("CCX_GEMINI_BIN")             # only the tools a test names
        self.env["CRASH_LOG"] = str(self.tmp2)
        self.repo = self.tmp2 / "repo"
        self.repo.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        self.switch("true")

    def switch(self, value):
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", value).returncode, 0)

    def crashing(self, agent, fake, crash_on):
        f = self.tmp2 / f"{agent}_crash.py"
        f.write_text(CRASH.format(name=agent, crash_on=crash_on, fakes=str(FAKES), fake=fake), encoding="utf-8")
        self.env[f"CCX_{agent.upper()}_BIN"] = str(f)

    def write(self, *args, **kw):
        return self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--no-worktree",
                        "--cwd", str(self.repo), *args, "write half.py", **kw)

    def calls_of(self, agent):
        f = self.tmp2 / agent
        return int(f.read_text()) if f.exists() else 0

    def test_a_question_asked_with_resume_does_not_finish_the_work(self):
        """In the project's own folder, as runs are without --worktree."""
        said = {"FAKE_STATUS_CODEX": "partial", "FAKE_WRITE_CODEX": "half.py=x = 1"}
        for new in ("half.py", ".git/info/exclude"):           # git does not know the file; it knows it, and the change was committed
            first = self.rec(json.loads(self.write("--review", "off", env=said).stdout)["run_id"])
            if new != "half.py":
                subprocess.run(["git", "add", "half.py"], cwd=self.repo, check=True)
                subprocess.run(["git", "commit", "-qm", "x"], cwd=self.repo, check=True)
            rid = first["run_id"]
            for n in range(2):
                rec = self.rec(rid := json.loads(self.ccx("resume", rid, "why so?").stdout)["run_id"])
                got = relaypack.build(Paths(self.hub), rec, self.repo)
                self.assertEqual((rec["mode"], got["from"]["run"], got["from"]["state"]), ("write", first["run_id"], "reported partial"), (new, n))
            said["FAKE_WRITE_CODEX"] = "half.py=x = 2"
        rec = self.rec(json.loads(self.ccx("resume", rid, "do the rest", env={"FAKE_WRITE_CODEX": "half.py=x = 3"}).stdout)["run_id"])
        self.assertEqual(relaypack.build(Paths(self.hub), rec, self.repo)["from"]["state"], "finished")

    def test_so_it_is_when_its_own_test_passes_again_or_the_work_was_cut_off(self):
        test = f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_half.py'
        for cut in (False, True):
            out = self.write("--review", "off", "--check", test,
                             env={"FAKE_STATUS_CODEX": "partial", "FAKE_WRITE_CODEX": f"test_half.py=def test_a(): assert {1 + cut};big.bin={'x' * 9}{cut}"})
            first = json.loads(out.stdout)["run_id"]
            d = self.hub / "ccx" / "runs" / first
            if cut:                                            # as ccx leaves it when it is killed
                snap = json.loads((d / "undo.json").read_text(encoding="utf-8"))
                (d / "undo.json").write_text(json.dumps({k: v for k, v in snap.items() if k != "after" and not k.startswith("end_")}), encoding="utf-8")
                (d / "run.json").write_text(json.dumps({**self.rec(first), "state": "interrupted", "ok": False, "kind": "interrupted", "result": None}), encoding="utf-8")
            rec = self.rec(json.loads(self.ccx("resume", first, "why so?").stdout)["run_id"])
            got = relaypack.build(Paths(self.hub), rec, self.repo)
            self.assertEqual((rec["ok"], got["from"]["run"], got["from"]["state"]), (True, first, "stopped" if cut else "reported partial"), rec["kind"])
            self.assertEqual(rec["kind"], "ok_self_checked")
            snap = json.loads((self.hub / "ccx" / "runs" / rec["run_id"] / "undo.json").read_text(encoding="utf-8"))
            self.assertEqual(("began_as" in snap, "began" in snap), (cut, False))
            if cut:                                            # one that did change something is work
                rec = self.rec(json.loads(self.ccx("resume", first, "go on", env={"FAKE_WRITE_CODEX": "more.py=x = 1"}).stdout)["run_id"])
                self.assertEqual(relaypack.build(Paths(self.hub), rec, self.repo)["from"]["state"], "finished")

    def test_another_vendor_goes_on_and_is_told_how_far_it_got(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        r = self.write("--review", "off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["agent"], rec["ok"], rec["takeover"]["from"], rec["takeover"]["to"]),
                         ("claude", True, "codex", "claude"))
        self.assertEqual(self.calls_of("claude"), 1)
        prompt = self.calls()[-1]["prompt"]
        self.assertIn("write half.py", prompt)
        self.assertIn("- half.py", prompt)                     # from git, not from what the agent said
        self.assertIn("[ccx relay:", prompt)
        self.assertEqual(out["takeover"]["to"], "claude")
        self.assertTrue(out["takeover"]["chosen"])             # what was known about it when it was picked
        kept = self.hub / "ccx" / "runs" / out["run_id"] / out["takeover"]["prompt"]
        self.assertIn("[ccx relay:", kept.read_text(encoding="utf-8"))
        self.assertNotIn("[ccx relay:", (kept.parent / "prompt.md").read_text(encoding="utf-8"))

    def test_critical_work_is_not_handed_over_at_an_effort_whose_ability_is_only_guessed(self):
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        self.crashing("codex", "fake_codex.py", ())
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8", newline="") as f:
            f.write('\n[tiers.T2]\ncodex = { model = "gpt-6.3-astra", effort = "medium" }\n')
        for risk, effort in (("visible", "medium"), ("critical", "xhigh")):
            r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--risk", risk, "--mode", "write",
                         "--no-worktree", "--new", "--review", "off", "--no-ab", "--cwd", str(self.repo), "write half.py")
            rec = self.rec(json.loads(r.stdout)["run_id"])
            last = rec["attempts"][-1]
            self.assertEqual((rec["takeover"]["to"], last["rung"]), ("codex", f"codex:gpt-6.3-astra:{effort}"), r.stderr)

    def test_a_read_run_whose_settings_name_a_writing_tool_is_taken_over_too(self):
        """Claude's read run is refused that tool; the names of such tools were once taken for the reviewer's."""
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        self.crashing("codex", "fake_codex.py", ())
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[claude_subagent]\ntools_read = "Read,Write"\n', encoding="utf-8")
        r = self.ccx("run", "--from", "user", "--to", "claude", "--mode", "read", "--cwd", str(self.repo), "look around")
        self.assertIn("read mode refuses Write", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(json.loads(r.stdout)["takeover"]["to"], "codex", r.stdout + r.stderr)

    def test_an_agent_whose_model_was_named_is_taken_over_too(self):
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        self.crashing("codex", "fake_codex.py", ())
        r = self.ccx("run", "--from", "user", "--to", "claude", "--model", "sonnet", "--mode", "write", "--no-worktree",
                     "--review", "off", "--cwd", str(self.repo), "write half.py; the key is token=abcdef123456")
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["takeover"]["to"]), (0, "codex"), r.stdout + r.stderr)
        self.assertNotIn("sonnet", self.rec(out["run_id"])["attempts"][-1]["model"])
        kept = self.hub / "ccx" / "runs" / out["run_id"] / out["takeover"]["prompt"]
        self.assertNotIn("abcdef123456", kept.read_text(encoding="utf-8"))

    def test_one_whose_quota_is_used_up_is_not_started_and_the_reason_is_said(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        state = Paths(self.hub).state
        state.mkdir(parents=True, exist_ok=True)
        now = time.time()
        (state / "quota.jsonl").write_text(json.dumps({"ts": now, "agent": "claude", "window": "five_hour", "used": 1.0,
                                                       "resets_at": now + 7200, "window_minutes": 300}) + "\n")
        r = self.write("--review", "off")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)
        self.assertRegex(json.loads(r.stdout)["takeover"]["not_switched"], "claude: .*used up")

    def test_as_shipped_only_claude_and_antigravity_go_on_for_each_other(self):
        self.assertEqual(takeover_run.who(load_config(Paths(self.tmp2 / "other"))), {"claude", "antigravity"})
        self.switch("claude;antigravity")
        always = tuple(range(1, 9))
        for name, fake in (("codex", "fake_codex.py"), ("claude", "fake_claude.py"), ("antigravity", "fake_antigravity.py")):
            self.crashing(name, fake, () if name == "antigravity" else always)
        said = json.loads(self.write("--review", "off").stdout)
        self.assertNotIn("takeover", said)                     # Codex was not tried for real yet: it stops, as before
        self.assertEqual((self.calls_of("claude"), self.calls_of("antigravity")), (0, 0))
        said = json.loads(self.write("--review", "off", "--to", "claude").stdout)
        self.assertEqual(said["takeover"]["to"], None)
        self.assertRegex(said["takeover"]["not_switched"], r"antigravity: no model is set up for it at T2 or above: add .*codex: not named in")
        self.antigravity_model()
        said = json.loads(self.write("--review", "off", "--to", "claude").stdout)
        self.assertEqual((said["ok"], said["takeover"]["to"]), (True, "antigravity"), said)

    def test_a_quota_stop_asks_those_named_as_well_as_claude_and_codex(self):
        self.switch("claude;antigravity")
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        for out, to in ((("CLAUDE",), "codex"), (("CLAUDE", "CODEX"), "antigravity")):
            env = {**self.env, **{f"FAKE_STATUS_{a}": "quota" for a in out}}
            if len(out) == 2:                                  # Codex is known to have none left
                self.write("--review", "off", "--no-fallback", env=env)
            said = json.loads(self.write("--review", "off", "--to", "claude", env=env).stdout)
            self.assertEqual(said["quota_fallback"]["to"], to, said)

    def test_a_quota_stop_in_the_fix_round_moves_whoever_wrote_it(self):
        self.switch("claude;antigravity")                      # those that may go on after a program was cut off
        rec = self.quota_in_the_fix_round()                    # Codex writes and is not named: its quota has nothing to do with it
        self.assertEqual((rec["quota_fallback"]["from"], rec["quota_fallback"]["to"]), ("codex", "antigravity"))
        self.assertNotIn("review_void", rec)

    def test_a_value_written_by_hand_that_ccx_does_not_know(self):
        def cfg(value):
            return {"defaults": {"crash_fallback": value}}
        for value, on, says in ((["claude", "antigravity"], True, None), (True, True, None), (False, False, None),
                                (["codx"], False, "codx"), (["Claude", "codex"], True, "Claude"), ("claude", False, "false"),
                                ([3, {}], False, "3, {}")):
            with self.subTest(value=value):
                self.assertEqual(takeover_run.enabled(cfg(value)), on)
                said = takeover_run.wrong(cfg(value))
                self.assertIn(says, said) if says else self.assertIsNone(said)
        self.assertNotIn("defaults.crash_fallback", self.ccx("doctor").stdout)
        with mock.patch("ccx.doctor.load_config", return_value=cfg(["codx"])), mock.patch("builtins.print") as out:
            doctor.doctor(Paths(self.tmp2 / "other"))
        self.assertIn("no agent of this name: codx", str(out.call_args_list))

    def test_switched_off_and_never_with_no_fallback(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        self.assertNotEqual(self.write("--review", "off", "--no-fallback").returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)
        self.switch("false")
        self.assertNotEqual(self.write("--review", "off").returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)

    def leaving(self, own_session, job=None, **env):
        """A write job whose first agent, Codex, leaves a program running: (the answer, the record, that program's number)."""
        started = {}
        f = self.tmp2 / f"child{len(list(self.tmp2.glob('child*')))}"

        def end():
            for pid in noted(f):
                end_own(pid, started.get(pid))
                wait_for(lambda: not pid_alive(pid), 30)             # Windows deletes no folder that a program is in
        self.addCleanup(end)
        r = (job or functools.partial(self.write, "--review", "off"))(env={**self.env, "CRASH_CHILD": str(f), **({"CRASH_SESSION": "1"} if own_session else {}), **env})
        started.update({pid: proc_start(pid) for pid in noted(f)})
        out = json.loads(r.stdout)
        if job:
            out = out["results"][0]
        run = out.get("run_id") or out.get("run")
        return out, run and self.rec(run), int(f.read_text())

    @unittest.skipIf(os.name == "nt", "no process groups or sessions there")
    def test_nobody_goes_on_while_a_program_it_started_still_runs(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        for own_session in (False, True):
            with self.subTest(own_session=own_session):
                out, rec, pid = self.leaving(own_session)
                self.assertEqual(self.calls_of("claude"), 0, out)
                self.assertRegex(rec["takeover"]["not_switched"], rf"\({pid}\) still runs and may edit the files")

    def test_after_a_limit_the_next_one_goes_on_and_is_told_what_still_runs(self):
        self.crashing("claude", "fake_claude.py", ())
        for own_session, limit in ((False, "capacity"), (False, "quota"), (True, "quota")):      # a used-up quota is remembered
            if own_session and os.name == "nt":
                continue
            with self.subTest(own_session=own_session, limit=limit):
                self.crashing("codex", "fake_capacity.py" if limit == "capacity" else "fake_codex.py", ())
                out, rec, pid = self.leaving(own_session, FAKE_STATUS_CODEX="quota", FAKE_CAPACITY_MODELS="all")
                self.assertEqual((out["ok"], rec["attempts"][-1]["agent"], rec["attempts"][-2]["kind"]), (True, "claude", limit), out)
                self.assertTrue(pid_alive(pid), "ccx ended it")
                self.assertEqual([x["pid"] for a in rec["attempts"] for x in a.get("left_running", [])], [pid])
                prompt = self.calls()[-1]["prompt"]
                self.assertRegex(prompt, rf"Still running, started by one before you: .*\({pid}\)")
                self.assertRegex(out["needs_lead"], rf"still running after its AI had ended.* {pid} \(")

    def test_a_list_says_what_a_piece_of_it_left_running(self):
        """#2065: so far only `ccx show` did. Also of one that was split."""
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        go = functools.partial(self.ccx, "q", "run", "--from", "user", "--once", "--cwd", str(self.repo))
        parts = json.dumps([{"title": "p1", "brief": "small one"}, {"title": "p2", "brief": "small two"}])
        for split in (False, True):
            with self.subTest(split=split):
                added = self.ccx("q", "add", f"half {split}", "--brief", "BIG: write half.py", "--to", "codex", "--mode", "write", "--cwd", str(self.repo), "--again")
                self.assertEqual(added.returncode, 0, added.stderr)
                out, rec, pid = self.leaving(False, go, FAKE_STATUS_CODEX="quota", **({"FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts} if split else {}))
                self.assertEqual("split_into" in out, split, out)
                self.assertRegex(out["needs_lead"], rf"still running after its AI had ended.* {pid} \(")
                (Path(self.env["CRASH_LOG"]) / "claude").unlink()

    def test_one_that_the_job_went_on_beside_keeps_nobody_from_going_on_later(self):
        self.antigravity_model()
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        self.crashing("antigravity", "fake_antigravity.py", ())
        out, rec, pid = self.leaving(os.name != "nt", FAKE_STATUS_CODEX="quota")
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["codex", "claude", "antigravity"], rec.get("takeover"))
        self.assertTrue(pid_alive(pid))
        self.assertEqual([[x["pid"] for x in a.get("left_running", [])] for a in rec["attempts"]], [[pid], [], []])
        self.assertRegex(self.calls()[-1]["prompt"], rf"Still running, started by one before you: .*\({pid}\)")

    def test_the_receipt_of_a_fix_round_names_it_too(self):
        from ccx import delegate, wholejob
        from ccx.receipt import left_behind
        p = Paths(self.tmp2 / "other")
        (p.runs / "r2").mkdir(parents=True)
        row = {"left_running": [{"pid": 4242, "name": "node", "started": "2026-12-26T00:00:00Z"}]}
        fix = delegate.link_fix(p, {"run_id": "r1", "review": {"verdict": "issues"}, "attempts": [{"agent": "codex", **row}, {"agent": "claude"}]},
                                {"run_id": "r2", "attempts": [{"agent": "claude"}]})
        self.assertEqual(left_behind(fix), ["4242 (node)"])
        self.assertEqual(wholejob.left_in(fix), [row])                      # for a question about it
        self.assertEqual(left_behind({**fix, "attempts": [row]}), ["4242 (node)"])          # a stop found it again
        self.assertEqual(left_behind({**fix, "work_left": 3}), [])          # a damaged record

    def test_the_command_for_a_person_names_what_was_named_before(self):
        rec = {"run_id": "r1", "mode": "write", "cwd": str(self.repo),
               "attempts": [{"agent": "codex", "left_running": [{"pid": n, "name": "node", "started": "x"} for n in (4241, 4242)]}, {"agent": "claude"}]}
        req = mock.Mock(side_message=False, label="", fallback=True, user_words_file=None, task=None, worktree=False, route={},
                        check=None, max_usd=None, max_tokens=None, reviewer=None, review="auto")
        with mock.patch("ccx.runners.left_others", return_value=[]), \
                mock.patch("ccx.runners.still_at_work", return_value=([], True)), \
                mock.patch("ccx.runners.pid_alive", side_effect=lambda n: n == 4242):
            said = takeover_run.by_hand(req, rec, Outcome(ok=False, exit_code=9), "s-1", lambda: "codex", (1, None, rec))
            self.assertEqual(takeover_run.still_running(1, None, rec, wait=0), [])
        self.assertEqual(said.get("running"), ["node (4242)"], said)

    def test_what_ends_in_time_is_not_named(self):
        with mock.patch("ccx.runners.left_others", side_effect=[[(4242, "node", "")], []]), \
                mock.patch("ccx.runners.still_at_work", return_value=([], True)):
            takeover_run.note_left(rec := {"attempts": [{"agent": "codex"}]}, (1, None, rec))
        self.assertNotIn("left_running", rec["attempts"][0])

    def run_here(self, codex="crash", review="off", **patches):
        """One write job of codex's in this process, whose `patches` ({"module.name": wrapper of the real one}) act
        between ccx's looks. (record, how often claude was started)"""
        from ccx import delegate
        self.crashing("codex", "fake_capacity.py" if codex == "capacity" else "fake_codex.py", tuple(range(1, 9)) if codex == "crash" else ())
        self.crashing("claude", "fake_claude.py", ())
        with mock.patch.dict(os.environ, {**self.env, "FAKE_STATUS_CODEX": codex, "FAKE_CAPACITY_MODELS": "all"}), contextlib.ExitStack() as stack:
            for name, wrap in patches.items():
                module = importlib.import_module("ccx." + name.split(".")[0])
                stack.enter_context(mock.patch.object(module, name.split(".")[1], wrap(getattr(module, name.split(".")[1]))))
            rec = delegate.run(delegate.Request(to="codex", brief="write half.py", cwd=self.repo, mode="write",
                                                caller="user", review=review), Paths(self.hub))
        return rec, self.calls_of("claude")

    def test_nobody_starts_before_the_agent_itself_is_over_on_quota(self):
        self._assert_no_overlap("quota")

    def test_nobody_starts_before_the_agent_itself_is_over_on_capacity(self):
        self._assert_no_overlap("capacity")

    def _assert_no_overlap(self, limit):
        """What it started may run on beside the next one (above); the agent may not, also one that has said its last word."""
        started, alive = [], []

        def one_at_a_time(real):
            def wrapped(*a, on_start, **kw):
                alive.extend(_live_workers(started))

                def remember(pid):
                    started.append((pid, proc_start(pid)))
                    on_start(pid)

                return real(*a, on_start=remember, **kw)
            return wrapped

        with mock.patch.dict(self.env, CRASH_LINGER="1"):
            rec, claude = self.run_here(limit, **{"delegate.execute": one_at_a_time})
        self.assertEqual((claude, alive, [a["agent"] for a in rec["attempts"]][-1]), (1, [], "claude"), rec)

    def test_nobody_goes_on_while_the_agent_s_own_program_runs_on(self):
        """Codex from npm is a small program that starts the real one: the first can be over and the second not."""
        def left(name):
            return lambda real: lambda *a, **kw: ([(4242, name, "")], True)
        with mock.patch.object(takeover_run, "WAIT_S", 0.3):
            for limit in ("quota", "capacity"):
                for name in ("codex", "codex.exe", "Codex.exe"):
                    with self.subTest(limit=limit, name=name):
                        rec, claude = self.run_here(limit, **{"takeover_run._left_by": left(name)})
                        self.assertEqual((claude, [a["agent"] for a in rec["attempts"]][-1], rec["ok"]), (0, "codex", False), rec)
                        said = rec["quota_no_switch"]["why"] if limit == "quota" else rec["capacity_recovery"][-1]["why"]
                        self.assertRegex(said, r"codex itself still runs .*\(4242\)")
                        self.assertNotIn("quota_fallback", rec)
                        self.assertIn("codex itself still runs", json.dumps(receipt.compact(rec)))
                with self.subTest(limit=limit, name="node"):               # a server it started
                    rec, claude = self.run_here(limit, **{"takeover_run._left_by": left("node")})
                    self.assertEqual(claude, 1, rec)
                    (Path(self.env["CRASH_LOG"]) / "claude").unlink()

    def test_nobody_goes_on_when_ccx_could_not_look(self):
        with mock.patch.object(takeover_run, "WAIT_S", 0.3):
            for limit in ("quota", "capacity"):
                with self.subTest(limit=limit):
                    rec, claude = self.run_here(limit, **{"takeover_run._left_by": lambda real: lambda *a, **kw: ([], False)})
                    self.assertEqual((claude, rec["ok"]), (0, False), rec)
                    self.assertIn("not certain that codex itself is over", json.dumps(receipt.compact(rec)))

    @contextlib.contextmanager
    def itself(self):
        """Codex as npm gives it: what ccx starts ends, and a program of its name works on. (their numbers, what ends them)
        It is a copy of bash, which waits by itself for a line that never comes. A copy of `sleep` ends at once where all of
        coreutils are one program that goes by its own name (Ubuntu 26.04)."""
        named = Path(tempfile.mkdtemp(dir=self.tmp2)) / "codex"
        shutil.copyfile(shutil.which("bash"), named)            # its flags stay behind: macOS lets nobody set those of its own files
        named.chmod(0o755)
        os.mkfifo(named.with_name("codex.wait"))

        def pids():
            f = named.with_name("codex.pid")
            return [int(x) for x in f.read_text().split()] if f.exists() else []

        def end():
            for pid in pids():
                end_own(pid, None)
            self.assertTrue(wait_for(lambda: not any(pid_alive(pid) and not unreaped(pid) for pid in pids()), 10))
        try:
            with mock.patch.dict(self.env, CRASH_OWN=str(named)):
                yield pids, end
        finally:
            end()

    def of_another_ccx(self, rec):
        f = Paths(self.hub).runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "ccx_pid": 1}), encoding="utf-8")

    @unittest.skipIf(os.name == "nt", "a program of that name is made from bash")
    def test_nobody_goes_on_later_while_it_runs_on_either(self):
        from ccx import delegate, folderhold
        p = Paths(self.hub)
        for codex in ("quota", "blocked", "ok"):                  # the last two: nobody else was asked to go on
            with self.subTest(codex=codex), self.itself() as (pids, end), mock.patch.object(takeover_run, "WAIT_S", 0.3):
                rec, claude = self.run_here(codex)
                self.assertEqual((claude, sorted(x["pid"] for x in rec["agent_running"])), (0, sorted(pids())), rec)
                with self.assertRaisesRegex(delegate.SessionBusy, "agent itself still runs"):
                    delegate.refuse_if_busy(p, rec)
                delegate.refuse_if_busy(p, rec, not_agent=tuple(pids()))                    # the person looked
                self.of_another_ccx(rec)
                self.assertIn("agent itself still runs", folderhold.at_work(p, self.repo) or "")
                end()
                delegate.refuse_if_busy(p, rec)
                self.assertIsNone(folderhold.at_work(p, self.repo))

    def test_a_successful_ancestor_may_still_have_its_agent(self):
        from ccx import delegate
        from ccx.commands import carry_on
        p = Paths(self.hub)
        for left, whole in (([(os.getpid(), "codex", "")], True), ([], False)):
            with self.subTest(whole=whole):
                rec, _ = self.run_here("ok", **{"takeover_run._left_by": lambda real: lambda *a, **kw: (left, whole)})
                self.assertEqual((rec["state"], rec["ok"], rec["kind"], rec["result"]["status"]),
                                 ("finished", True, "ok", "done"))
                self.assertEqual(bool(rec.get("agent_running")), bool(left))
                f = p.runs / rec["run_id"] / "run.json"
                original = f.read_bytes()
                f.write_text("{", encoding="utf-8")
                prev = {"run_id": "latest", "resumed_from": rec["run_id"], "mode": "write", "cwd": str(self.repo)}
                try:
                    for preflight in (False, True):
                        with self.subTest(preflight=preflight), self.assertRaisesRegex(delegate.SessionBusy, rec["run_id"]):
                            with carry_on.resumed(p, object(), prev, only_look=preflight):
                                self.fail("finished the run, but could not confirm its agent was gone")
                finally:
                    f.write_bytes(original)

    def test_one_that_ended_and_one_that_cannot_be_told(self):
        me, gone = os.getpid(), {"unreaped": True}
        rec = {"run_id": "r1", "agent_running": [{"pid": me, "name": "codex", "started": "", "start": proc_start(me)}]}
        self.assertIn(f"codex ({me})", takeover_run.itself_since(rec))
        self.assertIn(f"codex ({me})", takeover_run.itself_since(rec, doubts=False))
        with mock.patch("ccx.runners.unreaped", lambda pid: gone["unreaped"]):       # over, and nobody took note (a container)
            self.assertIsNone(takeover_run.itself_since(rec))
        self.assertIsNone(takeover_run.itself_since({**rec, "host": "another machine"}))
        rec["agent_running"][0]["start"] = None
        self.assertIn(f"codex ({me})", takeover_run.itself_since(rec))
        self.assertIsNone(takeover_run.itself_since(rec, doubts=False))
        self.assertIsNone(takeover_run.itself_since({**rec, "agent_running": "?"}))

    def test_windows_nothing_read_is_not_nothing_left(self):
        from ccx import runners
        table = {7: (1, "node.exe")}
        for recorded, listed, start, unread in ((None, table, None, True), ("nt:5", None, None, True), ("nt:5", table, None, False),
                                                ("nt:5", {**table, 42: (1, "x")}, None, True), ("nt:5", {**table, 42: (1, "x")}, 9, False)):
            with self.subTest(recorded=recorded, listed=listed), mock.patch.object(runners, "_win_table", lambda listed=listed: listed), \
                    mock.patch.object(runners, "_win_start_int", lambda pid, start=start: start), mock.patch.object(runners.os, "name", "nt"):
                got = runners.win_unread(42, recorded)
            self.assertEqual(got, unread)
        with mock.patch.object(takeover_run, "WAIT_S", 0.3):
            rec, claude = self.run_here("quota", **{"runners.win_unread": lambda real: lambda *a: True})
        self.assertEqual(claude, 0)
        self.assertIn("not certain that codex itself is over", rec["quota_no_switch"]["why"])

    @unittest.skipIf(os.name == "nt", "a program of that name is made from bash")
    def test_a_task_and_the_queue_wait_for_it_too(self):
        self.work = self.repo
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        cp = [sys.executable, str(Path(takeover_run.__file__).parents[1] / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py")]
        tid = subprocess.run([*cp, "init", "--title", "long", "--step", "a"], cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()
        with self.itself() as (pids, end), mock.patch.dict(self.env, FAKE_STATUS_CODEX="quota"):
            r = self.write("--no-fallback", "--review", "off", "--task", tid, "--step", "1")
            self.assertEqual([x["pid"] for x in self.rec(json.loads(r.stdout)["run_id"])["agent_running"]], pids())
            r = self.ccx("task", "resume", tid)
            self.assertEqual((r.returncode != 0, self.calls_of("claude")), (True, 0), r.stdout + r.stderr)
            self.assertIn("agent itself still runs", r.stdout + r.stderr)
            end()
            r = self.ccx("task", "resume", tid)
            self.assertEqual(self.calls_of("claude"), 1, r.stdout + r.stderr)
        self.assertEqual(self.ccx("q", "add", "one", "--brief", "one", "--to", "codex", "--mode", "write").returncode, 0)
        before = self.calls_of("codex")
        with self.itself(), mock.patch.dict(self.env, FAKE_STATUS_CODEX="quota"):
            self.ccx("q", "run", "--from", "user")
            began = self.calls_of("codex")
            r = self.ccx("q", "run", "--from", "user")
            self.assertEqual((began > before, self.calls_of("codex")), (True, began), r.stdout + r.stderr)
            self.assertIn("the AI of q1 is still at work in the project folder although its run has ended", r.stdout)

    @unittest.skipIf(os.name == "nt", "a program of that name is made from bash")
    def test_a_named_retry_waits_for_it_too(self):
        self.work = self.repo
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        self.assertEqual(self.ccx("q", "add", "one", "--brief", "one", "--to", "codex", "--mode", "write").returncode, 0)
        with self.itself() as (_pids, end), mock.patch.dict(self.env, FAKE_STATUS_CODEX="blocked"):
            self.ccx("q", "run", "--from", "user")
            queue.update(self.repo, "q1", status="failed", resume=False)
            began = self.calls_of("codex")
            r = self.ccx("q", "run", "--from", "user", "--retry", "q1", "--force", "--reason", "again")          # said by one who has not looked at that agent
            self.assertEqual(self.calls_of("codex"), began, r.stdout + r.stderr)
            self.assertIn("the AI of q1 is still at work", r.stdout)
            end()
            r = self.ccx("q", "run", "--from", "user", "--retry", "q1", "--force", "--reason", "again")
            self.assertGreater(self.calls_of("codex"), began, r.stdout + r.stderr)

    @unittest.skipIf(os.name == "nt", "a program of that name is made from bash")
    def test_the_fix_round_waits_for_it_and_the_receipt_stays(self):
        """The review found something; the one that is to fix it is still at work. It is on disk before the review is over."""
        self.env["FAKE_REVIEW"] = "issues"
        on_disk = []

        def reviewed(real):
            def wrapped(req, p, cfg, record, cwd, run_dir, *a, **kw):
                on_disk.append(json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("agent_running"))
                return real(req, p, cfg, record, cwd, run_dir, *a, **kw)
            return wrapped
        with self.itself() as (pids, _end):
            rec, _ = self.run_here("ok", review="on", **{"delegate._review": reviewed})
            self.assertEqual((rec["kind"], self.calls_of("codex")), ("review_issues", 1), rec)
            self.assertIn("agent itself still runs", rec["fix_round_not_started"])
            self.assertEqual([[x["pid"] for x in rows or []] for rows in on_disk], [pids()])
            self.assertIn("agent itself still runs", receipt.compact(rec)["fix_round_not_started"])

    @unittest.skipIf(os.name == "nt", "a program of that name is made from bash")
    def test_the_next_piece_of_a_lane_starts_its_own_session(self):
        self.work = self.repo
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        f = self.tmp2 / "plan.json"
        f.write_text(json.dumps({"tasks": [{"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "read", "brief": f"read {i}"}
                                           for i in range(2)]}), encoding="utf-8")
        for i in range(2):
            self.ccx("q", "add", f"look {i}", "--brief", f"look {i}", "--to", "codex", "--mode", "read")
        for argv in (("batch", str(f), "--from", "user", "--lanes", "1"), ("q", "run", "--from", "user", "--max", "1", "--lanes", "1")):
            with self.subTest(argv=argv[0]), self.itself():
                r = self.ccx(*argv)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual([x.get("warm") for x in json.loads(r.stdout)["results"]], [False, False])

    def test_the_rest_of_a_list_sees_it_in_the_project_folder(self):
        from ccx.commands import workqueue
        me = os.getpid()
        rec = {"run_id": "r1", "cwd": str(self.repo), "ok": False, "kind": "quota", "attempts": [{"kind": "quota"}]}
        for running, seen in (([{"pid": me, "name": "codex", "started": "", "start": proc_start(me)}], ["q1"]), (None, [])):
            with self.subTest(seen=seen):
                st = {"left": {}, "busy": {}}
                workqueue._note_left(st, {"id": "q1", "mode": "write"}, {**rec, **({"agent_running": running} if running else {})}, {"status": "todo"})
                self.assertEqual(workqueue._left_inside(Paths(self.hub), st, self.repo), seen)
                if seen:
                    self.assertIn("agent itself still runs", st["busy"]["q1"])

    def test_a_stronger_agent_does_not_start_beside_it_either(self):
        """Not a limit: the work was not good enough, and the next step up is another vendor's agent."""
        other = {}

        def plan(real):
            def wrapped(*a, **kw):
                steps, *rest = real(*a, **kw)
                other.update(rung="claude:x", agent="claude", model="claude-opus-5-6", effort="high", tier=steps[0].get("tier"))
                return [steps[0], {**steps[0], **other}], *rest
            return wrapped
        with mock.patch.object(takeover_run, "WAIT_S", 0.3):
            rec, claude = self.run_here("blocked", **{"delegate.first_plan": plan,
                                                     "takeover_run._left_by": lambda real: lambda *a, **kw: ([(4242, "codex", "")], True)})
        self.assertEqual((claude, [a["agent"] for a in rec["attempts"]]), (0, ["codex"]), rec)
        note = receipt.compact(rec)["takeover"]
        self.assertEqual(takeover_run.how_noted(note), "codex is not over")
        self.assertIn("nobody took over: codex itself still runs", note["not_switched"])

    @staticmethod
    def steps(*then):
        """The plan of a run: its first step, and then these."""
        def plan(real):
            def wrapped(*a, **kw):
                first, *rest = real(*a, **kw)
                return [first[0], *({**first[0], "rung": f"{agent}:{model}", "agent": agent, "model": model, "effort": "high"}
                                    for agent, model in then)], *rest
            return wrapped
        return plan

    def test_nor_does_its_own_stronger_model(self):
        """#2148: the next step up is the same agent in a new session, and the one before still edits the files."""
        plan = self.steps(("codex", "gpt-6.3-astra"))
        with mock.patch.object(takeover_run, "WAIT_S", 0.3):
            for left, whole, runs in (([(os.getpid(), "codex", "")], True, 1), ([(os.getpid(), "node", "")], True, 2),      # node: a server
                                      ([], False, 2)):                         # ccx could not look: another vendor waits, it does not
                with self.subTest(left=left, whole=whole):
                    rec, _ = self.run_here("blocked", **{"delegate.first_plan": plan,
                                                         "takeover_run._left_by": lambda real: lambda *a, **kw: (left, whole)})
                    self.assertEqual((self.calls_of("codex"), len(rec["attempts"])), (runs, runs), rec)
                    (Path(self.env["CRASH_LOG"]) / "codex").unlink()
                    if runs == 1:
                        self.assertEqual([x["pid"] for x in rec["agent_running"]], [os.getpid()])
                        out = receipt.compact(rec)
                        self.assertIn("its next step did not start: codex itself still runs", out["takeover"]["not_switched"])
                        self.assertIn(f"its agent itself still runs and may edit the files: codex ({os.getpid()})", out["needs_lead"])

    def test_it_is_the_program_that_ran_which_is_looked_for(self):
        """#2148: a step that was left out for its money ran nothing."""
        asked = []

        def note(real):
            def wrapped(record, ended, cli, *a, **kw):
                asked.append((cli, ended[0] is not None))
                return real(record, ended, cli, *a, **kw)
            return wrapped
        rec, claude = self.run_here("blocked", **{
            "delegate.first_plan": self.steps(("claude", "claude-opus-5-6"), ("codex", "gpt-6.3-astra")), "takeover_run.itself_at_work": note,
            "daymoney.start": lambda real: lambda p, cfg, to, *a, **kw: (None, {"skip": 0, "why": "no money"}) if to == "claude" else real(p, cfg, to, *a, **kw)})
        self.assertEqual((claude, [a["agent"] for a in rec["attempts"]]), (0, ["codex", "codex"]), rec)
        self.assertEqual(asked, [("codex", True)] * 3, asked)                  # before claude's step, before its own next one, at the end

    def changes_a_hook(self, real):
        """`real`, and while it works something writes a git hook."""
        def wrapped(*a, **kw):
            (self.repo / ".git" / "hooks").mkdir(exist_ok=True)
            hook = self.repo / ".git" / "hooks" / "pre-commit"
            hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
            hook.chmod(0o755)
            return real(*a, **kw)
        return wrapped

    def test_a_hook_changed_before_somebody_goes_on_stops_the_job_before_git_runs(self):
        """While ccx waits for what the stopped agent left running, or asks who can go on; and once it is decided."""
        for codex, where in (("crash", "takeover_run.still_running"), ("crash", "delegate._fallback_plan"),
                             ("quota", "delegate._fallback_plan"), ("quota", "relaypack.render"), ("crash", "relaypack.render")):
            with self.subTest(codex=codex, where=where):
                packets = []

                def packet(real):
                    return lambda *a, **kw: packets.append(1) or real(*a, **kw)
                rec, claude = self.run_here(codex, **{where: self.changes_a_hook, "relaypack.build": packet})
                self.assertEqual(rec["git_held"], ["hooks/pre-commit"])
                self.assertEqual((claude, len(packets)), (0, int(where == "relaypack.render")))
                self.assertEqual([a["agent"] for a in rec["attempts"]], ["codex"])
                self.assertEqual((rec["ok"], rec["kind"]), (False, "env" if codex == "crash" else "quota"))
                self.assertNotIn("quota_fallback", rec)
                if codex == "crash":
                    self.assertIsNone(rec["takeover"]["to"])
                    said = rec["takeover"]["not_switched"]
                else:
                    said = rec["quota_no_switch"]["why"]
                self.assertIn("git_config: settings or hooks", said)       # a person looks first; not "its quota is used up"
            shutil.rmtree(self.hub / "ccx" / "held")
            (self.repo / ".git" / "hooks" / "pre-commit").unlink()

    def test_a_program_that_still_runs_is_named_beside_the_changed_hook(self):
        """It may have changed the hook, and may do it again after the person has looked."""
        rec, claude = self.run_here(**{"takeover_run.still_running": lambda real: self.changes_a_hook(lambda *a: ["node (12)"])})
        self.assertEqual((rec["git_held"], rec["kind"], claude), (["hooks/pre-commit"], "env", 0))
        self.assertIn("node (12) still runs and may edit the files; git_config: settings", rec["takeover"]["not_switched"])

    def test_a_hook_changed_by_the_agent_that_stops_midway_hands_nothing_on(self):
        self.stops_midway_after_a_new_hook()
        out = json.loads(self.write("--review", "off").stdout)
        self.nobody_went_on(out)

    def test_nor_does_one_that_was_only_to_read(self):
        self.stops_midway_after_a_new_hook()
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", "--cwd", str(self.repo), "look")
        self.nobody_went_on(json.loads(r.stdout))

    def test_nor_one_that_only_read_and_carried_on_a_conversation(self):
        self.stops_midway_after_a_new_hook()
        here = str(self.repo.resolve())
        f = Path(self.env["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", here) / f"{CSID}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text("".join(json.dumps({"cwd": here, **x}) + "\n" for x in claude_lines(*TOOL, QUOTA_CLAUDE)),
                     encoding="utf-8", newline="")
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read", "--cwd", str(self.repo),
                     "--carry-on", f"claude:{CSID}")
        out = json.loads(r.stdout)
        self.assertEqual(out["route"]["carried_on"]["session"], CSID, r.stderr)
        self.nobody_went_on(out)

    def nobody_went_on(self, out):
        self.assertFalse(out["ok"])
        self.assertEqual((out["kind"], out["git_held"]), ("env", ["hooks/pre-commit"]), out)
        self.assertEqual((self.calls_of("codex"), self.calls_of("claude")), (1, 0))

    def stops_midway_after_a_new_hook(self):
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        f = self.tmp2 / "codex_crash.py"
        f.write_text(f.read_text(encoding="utf-8").replace("        os._exit(9)", f"""
        Path({str(hook)!r}).parent.mkdir(exist_ok=True)
        Path({str(hook)!r}).write_text("exit 0", encoding="utf-8")
        os.chmod({str(hook)!r}, 0o755)
        os._exit(9)"""), encoding="utf-8")
        self.crashing("claude", "fake_claude.py", ())

    def test_the_packet_carries_the_check_that_failed_before(self):
        self.crashing("codex", "fake_codex.py", tuple(range(2, 9)))
        self.crashing("claude", "fake_claude.py", ())
        check = f'"{sys.executable}" -c "print(\'two rows short\'); raise SystemExit(3)"'
        self.write("--review", "off", "--check", check)
        prompt = next(c["prompt"] for c in self.calls() if "[ccx relay:" in (c.get("prompt") or ""))
        self.assertIn("Last check (failed, before the latest edits)", prompt)
        self.assertIn("| two rows short", prompt)

    def test_the_packet_says_that_the_check_ran_no_test(self):
        pack = relaypack.build(Paths(self.hub), {"run_id": "r1", "result": {}}, self.repo, task="t",
                               check={"cmd": "pytest --collect-only", "passed": True, "none_ran": "it lists the tests"})
        self.assertIn("Last check (passed, but it ran no test): pytest --collect-only", relaypack.render(pack))

    def test_without_git_it_says_the_changes_cannot_be_read(self):
        plain = self.tmp2 / "plain"
        plain.mkdir()
        self.repo = plain
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        r = self.write("--review", "off")
        self.assertEqual(self.calls_of("claude"), 1, r.stdout + r.stderr)
        prompt = self.calls()[-1]["prompt"]
        self.assertIn("[ccx relay:", prompt)
        self.assertIn("git could not tell", prompt)

    def test_a_cap_reached_before_it_starts_is_not_recorded_as_a_takeover(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch("ccx.delegate._capped", side_effect=lambda req, rec, before: len(rec["attempts"]) > 0):
            from ccx.delegate import Request, run
            out = run(Request(to="codex", tier="T2", brief="write half.py", mode="write", review="off", worktree=False,
                              cwd=self.repo), Paths(self.hub))
        self.assertEqual(self.calls_of("claude"), 0)
        self.assertIsNone(out["takeover"]["to"], out["takeover"])
        self.assertIn("budget cap", out["takeover"]["not_switched"])

    def test_a_model_replaced_after_the_takeover_still_gets_the_packet(self):
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        self.crashing("codex", "fake_codex.py", ())
        args = ("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--no-worktree", "--review",
                "off", "--cwd", str(self.repo))
        first = self.rec(json.loads(self.ccx(*args, "write half.py").stdout)["run_id"])
        self.assertEqual(first["takeover"]["to"], "codex")
        (self.tmp2 / "claude").unlink()
        (self.repo / "half.py").unlink()
        r = self.ccx(*args, "write half.py", env={**self.env, "FAKE_UNSUPPORTED": first["model"]})
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertNotEqual(rec["model"], first["model"], rec["attempts"])
        self.assertIn("[ccx relay:", self.calls()[-1]["prompt"])

    def test_each_of_them_has_one_turn(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        r = self.write("--review", "off")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_of("claude"), 1)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual(rec["agent"], "claude")
        self.assertFalse(rec["ok"])

    def test_who_had_the_job_does_not_get_its_fix_round_again(self):
        """codex is cut off, claude goes on, antigravity's review finds a problem, claude is cut off fixing it: not codex
        again; antigravity, which only reviewed, does it, and its review counts no more."""
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        prev = {"takeover": {"from": "codex", "to": "claude"}, "review": {"by": "antigravity:m:default"}}
        r = self.write("--review", "off")
        first = json.loads(r.stdout)["run_id"]
        f = self.hub / "ccx" / "runs" / first / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec.update(prev)
        f.write_text(json.dumps(rec), encoding="utf-8")
        self.crashing("claude", "fake_claude.py", tuple(range(1, 20)))
        from ccx.delegate import Request, run
        with mock.patch.dict(os.environ, self.env, clear=True):
            out = run(Request(to="claude", brief="fix it", resume_run=first, review_round=1, review="off",
                                   cwd=self.repo), Paths(self.hub))
        self.assertEqual([a["agent"] for a in out["attempts"]][-1], "antigravity", out["attempts"])
        self.assertNotIn("codex", [a["agent"] for a in out["attempts"]])
        self.assertEqual((out["takeover"]["from"], out["takeover"]["to"]), ("claude", "antigravity"))
        self.assertEqual(takeover_run.went_through(self.rec(out["run_id"])),
                         ["codex (stopped midway)", "claude (stopped midway)", "antigravity"])
        self.assertIn("antigravity went on with the job it had reviewed", out["review_void"])

    def antigravity_model(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("".join(
            f'[tiers.{t}]\nantigravity = {{ model = "demo-model", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")),
            encoding="utf-8")

    def test_the_cap_says_it_when_the_one_that_goes_on_has_no_price(self):
        """The first plan named only models with a price, so nothing was said before the start (#1616)."""
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        r = self.fix_round("--max-usd", "5")
        self.assertEqual(self.rec(json.loads(r.stdout)["run_id"])["takeover"]["to"], "antigravity", r.stderr)
        self.assertEqual(r.stderr.count("no price for antigravity:demo-model"), 1, r.stderr)

    def fix_round(self, *args):
        """codex writes, claude's review finds a problem, codex is cut off in the fix round."""
        self.crashing("codex", "fake_codex.py", tuple(range(2, 9)))
        self.crashing("claude", "fake_claude.py", ())
        env = {**self.env, "FAKE_REVIEW": "issues,pass"}
        return self.write("--review", "on", *args, env=env)

    def test_a_fix_round_cut_off_moves_only_when_its_writer_is_named(self):
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        for names, to in (("claude;antigravity", None), ("codex;antigravity", "antigravity")):
            with self.subTest(names):
                self.switch(names)
                for f in ("codex", "claude", "antigravity"):
                    (self.tmp2 / f).unlink(missing_ok=True)
                for f in (self.log.parent / "fake-review-count", self.repo / "half.py"):
                    f.unlink(missing_ok=True)
                rec = self.rec(json.loads(self.fix_round().stdout)["run_id"])
                self.assertEqual((rec.get("takeover") or {}).get("to"), to, rec["attempts"])

    def test_a_writer_logged_out_in_the_fix_round_is_passed_over_too(self):
        rec = self.quota_in_the_fix_round(stop="auth")
        self.assertEqual([(a["agent"], a["kind"]) for a in rec["attempts"]], [("codex", "auth"), ("antigravity", "ok")])
        self.assertTrue(rec["review_round"])
        self.assertEqual(rec["takeover"]["to"], "antigravity")

    def quota_in_the_fix_round(self, third=True, stop="quota_real"):
        if third:
            self.crashing("antigravity", "fake_antigravity.py", ())
            self.antigravity_model()
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        wrapper = self.tmp2 / "codex_crash.py"
        wrapper.write_text(wrapper.read_text(encoding="utf-8").replace(
            "if work:\n", "if work:\n    if (Path(os.environ['CRASH_LOG']) / name).exists():\n"
                          f"        os.environ['FAKE_STATUS_CODEX'] = '{stop}'\n", 1), encoding="utf-8")
        return self.rec(json.loads(self.write("--review", "on", env={**self.env, "FAKE_REVIEW": "issues,pass"}).stdout)["run_id"])

    def test_a_quota_stop_in_the_fix_round_switches_only_with_the_setting_on(self):
        rec = self.quota_in_the_fix_round()
        self.assertEqual((rec.get("quota_fallback") or {}).get("to"), "antigravity", rec["attempts"])
        self.assertIn("What is left to do", next(c["prompt"] for c in self.calls() if c.get("agent") == "antigravity"))
        self.switch("false")
        for f in ("codex", "claude", "antigravity"):
            (self.tmp2 / f).unlink(missing_ok=True)
        (self.log.parent / "fake-review-count").unlink()          # the reviewer finds a problem again ...
        (self.repo / "half.py").unlink()                          # ... in a file that is new again
        rec = self.quota_in_the_fix_round()
        self.assertNotIn("quota_fallback", rec)
        self.assertIn("defaults.crash_fallback", rec["quota_no_switch"]["why"])
        self.assertEqual(self.calls_of("antigravity"), 0)

    def test_a_quota_stop_in_the_fix_round_goes_to_the_reviewer_when_nobody_else_can(self):
        self.the_reviewer_wrote(self.quota_in_the_fix_round(third=False), "quota_fallback")

    def test_the_fix_round_of_a_continued_run_passes_on_that_runs_task(self):
        """A new task in an old session: what the old session was first asked is another job, long finished."""
        self.crashing("codex", "fake_codex.py", tuple(range(3, 9)))
        self.crashing("claude", "fake_claude.py", ())
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        first = json.loads(self.write("--review", "off").stdout)["run_id"]
        for args in (["add", "half.py"], ["commit", "-q", "-m", "first task"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        from ccx.delegate import Request, run
        with mock.patch.dict(os.environ, {**self.env, "FAKE_REVIEW": "issues,pass"}, clear=True):
            run(Request(to="codex", tier="T2", brief="SECOND TASK: add bbb.py", mode="write", review="on", worktree=False,
                        cwd=self.repo, resume_run=first, continued=True), Paths(self.hub))
        prompt = next(c["prompt"] for c in self.calls() if c.get("agent") == "antigravity")
        self.assertIn("SECOND TASK", prompt)
        self.assertNotIn("write half.py", prompt)

    def test_the_reviewer_named_for_the_run_is_kept_for_the_review_when_another_can_go_on(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        for third, writer, independent in ((False, "claude", False), (True, "antigravity", None)):
            if third:
                self.crashing("antigravity", "fake_antigravity.py", ())
                self.antigravity_model()
                (self.tmp2 / "codex").unlink()
                (self.repo / "half.py").unlink()
            r = self.write("--reviewer", "claude", env={**self.env, "FAKE_WRITE": "half.py=done = 1"})
            rec = self.rec(json.loads(r.stdout)["run_id"])
            self.assertEqual(rec["takeover"]["to"], writer)
            self.assertTrue(rec["review"]["by"].startswith("claude:"), rec["review"])
            self.assertIs(rec["review"].get("independent"), independent)

    def the_reviewer_wrote(self, rec, how, void="claude went on with the job it had reviewed"):
        """A job that goes on matters more than a review in place: the reviewer wrote the fix, so nobody reviewed the job."""
        self.assertEqual((rec[how]["from"], rec[how]["to"], rec["agent"]), ("codex", "claude", "claude"), rec["attempts"])
        self.assertIn(void, rec["review_void"])
        self.assertIn(rec["review_void"], json.loads(self.ccx("show", rec["run_id"]).stdout)["recap"])
        self.assertIn(review_status(rec), ("not-independent", "not-run", "unknown", "missing"), rec["review"])

    def test_the_reviewer_takes_over_the_fix_round_only_when_nobody_else_can(self):
        self.the_reviewer_wrote(self.rec(json.loads(self.fix_round().stdout)["run_id"]), "takeover")

    def test_the_reviewer_is_known_when_its_answer_named_a_reset_time(self):
        """#1677: with the time on it the receipt named nobody, and nothing said that Claude wrote the fix it asked for."""
        self.env["FAKE_RAW_LINES_CLAUDE"] = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
            "status": "allowed", "resetsAt": 1797962400, "rateLimitType": "five_hour"}})
        rec = self.rec(json.loads(self.fix_round().stdout)["run_id"])
        self.the_reviewer_wrote(rec, "takeover")
        first = self.rec(rec["resumed_from"])["review"]
        self.assertTrue(first["by"].startswith("claude:"), first)

    def unknown_reviewer(self):
        """A receipt that names nobody, whatever the reason (here: written into what ccx makes of any review)."""
        site = self.tmp2 / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import ccx.writers as r\nr._returning_reviewer = lambda result: None\n", encoding="utf-8")
        self.env["PYTHONPATH"] = os.pathsep.join([os.environ["PYTHONPATH"], str(site), str(FAKES.parents[1])])

    def test_whoever_goes_on_may_have_been_a_reviewer_that_is_not_known(self):
        self.unknown_reviewer()
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        rec = self.rec(json.loads(self.fix_round().stdout)["run_id"])
        self.assertEqual(self.rec(rec["resumed_from"])["review"]["by"], "unknown:unknown:unknown")
        self.assertIn(rec["takeover"]["to"], ("claude", "antigravity"), rec.get("takeover"))
        self.assertIn(f"it may have been {rec['takeover']['to']}, which went on with it", rec["review_void"])

    def test_after_a_quota_stop_too(self):
        self.unknown_reviewer()
        rec = self.quota_in_the_fix_round()
        self.assertIn(f"it may have been {rec['quota_fallback']['to']}, which went on with it", rec["review_void"])

    def test_a_third_tool_takes_the_fix_round_with_the_task_and_the_findings(self):
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        r = self.fix_round()
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual((rec["takeover"]["from"], rec["takeover"]["to"]), ("codex", "antigravity"), r.stdout + r.stderr)
        self.assertEqual(self.calls_of("antigravity"), 1)
        prompt = next(c["prompt"] for c in self.calls() if c.get("agent") == "antigravity")
        for piece in ("write half.py", "- half.py", "off by one in the loop", "What is left to do"):
            self.assertIn(piece, prompt)
        self.assertEqual((rec["ok"], rec["review"]["verdict"]), (True, "pass"), rec)


def outcome(**kw):
    return Outcome(**{"ok": False, "kind": "error", "exit_code": 9, **kw})


@pytest.mark.parametrize("oc,expected", [
    (outcome(), True), (outcome(result={"status": "failed"}), False), (outcome(kind="timeout"), False),
    (outcome(kind="quota"), False), (outcome(kind="env"), False), (outcome(kind="user_stopped"), False),
    (outcome(auth_problem=True), False), (Outcome(ok=True), False), (None, False),
    (outcome(exit_code=0), False), (outcome(exit_code=None), False)])
def test_only_a_program_that_ended_without_a_result_counts(oc, expected):
    assert takeover_run.stopped_midway(oc) is expected


def test_nobody_takes_over_while_something_it_started_still_runs():
    with mock.patch("ccx.runners.left_others", return_value=[(4242, "node", "")]):
        assert takeover_run.still_running(1, None, wait=0) == ["node (4242)"]


@pytest.mark.parametrize("table,starts,alive,answer", [
    ({43: (42, "Codex.exe")}, {}, {43}, "unknown"),       # alive, but its start could not be read
    ({43: (42, "codex.exe")}, {}, set(), "unknown"),     # refused access can look like a dead process
    ({42: (9000, "node.exe"), 43: (42, "codex.exe")}, {42: 5}, {43}, "unknown"),  # a handle keeps the launcher listed
    ({42: (9000, "node.exe"), 43: (42, "node.exe")}, {42: 5}, {43}, "over"),
    ({43: (42, "node.exe"), 44: (43, "codex.exe")}, {44: 10}, {43, 44}, "unknown"),
    ({43: (42, "codex.exe")}, {43: 10}, {43}, "running"),
    ({43: (42, "codex.exe")}, {43: 2}, {43}, "over"),    # began before the launcher
    ({43: (42, "node.exe")}, {}, {43}, "over"),          # a generic program by itself is not the agent
    ({43: (7, "codex.exe")}, {}, {43}, "over"),          # someone else's
    (None, {}, set(), "unknown"),                         # a later snapshot cannot complete this one
])
def test_windows_agent_over_uses_the_scan_that_looked_for_children(monkeypatch, table, starts, alive, answer):
    from ccx import agents, runners
    windows = mock.Mock()
    windows.name, windows.getpid.return_value = "nt", 9000
    monkeypatch.setattr(runners, "os", windows)
    monkeypatch.setattr(agents, "find_bin", lambda cli: None)
    monkeypatch.setattr(runners, "pid_alive", alive.__contains__)
    monkeypatch.setattr(runners, "_win_start_int", starts.get)
    monkeypatch.setattr(runners, "proc_start", lambda pid: f"nt:{starts[pid]}" if pid in starts else None)
    snapshot = mock.Mock(side_effect=[table, {9000: (1, "ccx.exe")}])
    monkeypatch.setattr(runners, "_win_table", snapshot)
    rec = {"run_id": "sample", "ok": True, "kind": "ok", "result": {"status": "done"}, "attempts": [{"agent": "codex"}]}
    why = takeover_run.itself_at_work(rec, (42, "nt:5", rec), "codex", wait=0, closing=True)
    row = ledger._slim({**rec, "agent_over": why is None})
    assert (row.get("agent_over") is True) == (answer == "over")
    # A final launch outside the earlier process tree does not cover the earlier attempt.
    retry = {**rec, "attempts": [{"agent": "codex", "ok": False}, *rec["attempts"]]}
    assert "agent_over" not in ledger._slim({**retry, "agent_over": why is None})
    assert bool(rec.get("agent_running")) == (answer == "running")
    snapshot.assert_called_once()
    # The ordinary list still names only the processes whose start it could check.
    snapshot.side_effect = [table]
    assert [p for p, _, _ in runners.win_left(42, "nt:5")] == ([43] if answer == "running" else [])


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_child_the_agent_left_behind_is_seen():
    p = subprocess.Popen([sys.executable, "-c", "import subprocess,sys;"
                          "print(subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']).pid,flush=True)"],
                         stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(p.stdout.readline())
    p.wait()
    try:
        assert takeover_run.still_running(p.pid, None, wait=0)
    finally:
        os.kill(child, 9)


def test_reviewers():
    assert takeover_run.reviewers({"review": {"by": "claude:sonnet:high", "first_by": "gemini:pro:high"}}) == ("claude", "gemini")
    assert takeover_run.reviewers({"review": {"by": "claude:sonnet:high"}}) == ("claude",)
    assert takeover_run.reviewers({"review": {"by": "codex:luna:low + claude:haiku:low + codex:luna:high"}}) == ("codex", "claude")


@pytest.mark.parametrize("prev", [
    {"review": {"by": "unknown:unknown:unknown", "requested_by": "claude:sonnet:high"}}, {"review": {"by": None}},
    {"review": {"by": ":m:high"}}, {"review": {"by": 3}}, {"review": {}}, {"review": None}, {}, None,
    {"review": {"by": "claude:sonnet:high", "first_by": "unknown:unknown:unknown"}}])
def test_a_review_that_does_not_say_who_did_it_may_be_by_any_of_them(prev, tmp_path):
    from ccx import plan
    who = takeover_run.reviewers(prev)
    assert "unknown" in who
    with mock.patch("ccx.agents.others", return_value=["claude", "gemini", "antigravity"]):
        assert plan._switch_candidates(Paths(tmp_path), {"defaults": {"crash_fallback": True}}, "codex", who, True)[1] == []


@pytest.mark.parametrize("rec,tried,through", [
    ({}, (), []), ({"attempts": None, "hands_before": 3}, (), []),
    ({"attempts": [{"agent": "codex", "kind": "check"}, {"agent": "codex", "kind": "quota"}, {"agent": "claude", "kind": "ok"}]},
     ("codex", "claude"), []),                                   # two: the receipt's own keys say it
    ({"hands_before": [{"agent": "codex", "end": "quota"}, {"agent": "claude", "end": "ok"}],
      "attempts": [{"agent": "claude", "kind": "capacity"}, {"agent": "antigravity", "kind": "ok"}]},
     ("codex", "claude", "antigravity"), ["codex (out of quota)", "claude (its model at capacity)", "antigravity"]),
    ({"state": "running", "current": {"agent": "antigravity"},
      "attempts": [{"agent": "codex", "kind": "quota"}, {"agent": "claude", "kind": "error"}]},
     ("codex", "claude"), ["codex (out of quota)", "claude (stopped midway)", "antigravity"])])
def test_who_had_the_job(rec, tried, through):
    assert takeover_run.tried(rec) == tried
    assert takeover_run.went_through(rec) == through


def test_the_fix_round_after_a_model_at_capacity_still_says_who_had_it():
    before = [{"agent": "claude", "end": "capacity"}, {"agent": "codex", "end": "ok"}]
    rec = {"hands_before": before, "attempts": [{"agent": "codex", "kind": "ok"}]}
    assert takeover_run.went_through(rec) == ["claude (its model at capacity)", "codex"]
    assert takeover_run.went_through({**rec, "quota_fallback": {"from": "claude", "to": "codex"}}) == []      # said there
    assert takeover_run.went_through({**rec, "hands_before": [{"agent": "claude", "end": "blocked"}, before[1]]}) == []      # its ladder


def test_the_earliest_reset_is_one_still_to_come():
    now = time.time()
    rec = {"attempts": [{"agent": "claude", "kind": "quota", "retry_after": now - 7200}, {"agent": "codex", "kind": "quota", "retry_after": now + 7200},
                        {"agent": "antigravity", "kind": "quota", "retry_after": now + 3600}]}
    with mock.patch("ccx.quota.pressure", return_value={"pace": {}}):
        left = takeover_run.nobody_left(None, rec, "nobody else")
    assert left["resets_at"] == now + 3600
    assert "claude: out of quota, there again since" in left["why"] and "codex: out of quota until" in left["why"]


def test_a_crowd_that_was_not_left_is_not_a_move():
    from ccx import leadview, mcp_jobs
    rec = {"agent": "claude", "attempts": [{"agent": "claude", "kind": "capacity", "rung": "claude:a:high"}],
           "capacity_recovery": [{"from": "claude:a:high", "to": "codex:b:high", "action": "switch", "same_vendor": False}]}
    assert "reassigned" not in " ".join(leadview.receipt_notes(rec)) and mcp_jobs._moved(rec) == {}     # ended before it could be put right
    takeover_run.crowd_not_left(rec, "a disk is full")
    assert (rec["capacity_recovery"][0]["to"], rec["capacity_recovery"][0]["action"]) == (None, "stop")


def test_one_that_did_start_and_was_at_capacity_itself_stays_a_move():
    """The run ended (a disk is full, git's settings held) before the second stop had an entry of its own."""
    from ccx import leadview
    move = {"from": "claude:a:high", "to": "codex:b:high", "action": "switch", "same_vendor": False}
    rec = {"agent": "codex", "capacity_recovery": [dict(move)], "attempts": [
        {"agent": a, "kind": "capacity", "rung": r} for a, r in (("claude", "claude:a:high"), ("codex", "codex:b:high"))]}
    takeover_run.crowd_not_left(rec, "a disk is full")
    assert rec["capacity_recovery"] == [move]
    assert "reassigned claude→codex" in " ".join(leadview.receipt_notes(rec))


@pytest.mark.parametrize("kinds,now,move", [
    (["error", "quota"], "antigravity", ("codex", "antigravity")), (["quota", "capacity"], "antigravity", ("codex", "antigravity")),
    (["quota", "error"], None, ("claude", "codex")), (["quota"], None, None), (["blocked", "ok"], None, None)])
def test_the_last_move_is_the_last_in_time(kinds, now, move):
    """Not the last of one sort: MCP says from it who is at work."""
    from ccx import mcp_jobs
    rec = {"state": "running", "attempts": [{"agent": a, "kind": k} for a, k in zip(("claude", "codex"), kinds)],
           **({"current": {"agent": now}} if now else {})}
    assert mcp_jobs._moved(rec) == (dict(zip(("from", "to"), move)) if move else {})


@pytest.mark.parametrize("wrote,reviewed,says", [
    (["codex", "claude"], ("claude",), "claude went on"), (["codex", "antigravity"], ("claude",), None),
    (["codex"], ("codex",), None), (["codex"], ("unknown",), None), (["codex", "claude"], ("unknown",), "not known"),
    (["codex", "claude"], ("unknown", "claude"), "claude went on")])
def test_when_the_earlier_review_counts_no_more(wrote, reviewed, says):
    from ccx.request import Request
    req = Request(to="codex", brief="fix it", fix_writer="codex", reviewed_by=reviewed)
    said = takeover_run.review_void({"attempts": [{"agent": a} for a in wrote]}, req, {})
    assert says in said if says else said is None
    refused = [{"agent": a, **({"contributed": False} if a != "codex" else {})} for a in wrote]
    assert takeover_run.review_void({"attempts": refused}, req, {}) is None        # it wrote nothing
    argued = [{**a, "ok": True} for a in refused]          # it changed no file and answered the review: that is its answer
    assert bool(takeover_run.review_void({"attempts": argued}, req, {})) == bool(says)


def test_what_the_one_before_said_is_kept_when_the_next_is_refused_at_once():
    before = []
    assert takeover_run.last_words(outcome(raw_text="half of it is written"), before) == "half of it is written"
    assert takeover_run.last_words(outcome(raw_text="usage limit", error="usage limit reached"), before) == "half of it is written"
    assert takeover_run.last_words(outcome(result={"summary": "nearly there"}), before) == "nearly there"


def test_the_model_list_is_named_when_it_is_the_reason():
    with mock.patch("ccx.plan.no_switch_reason", return_value="gemini: little quota left"):
        why = takeover_run.why_not(None, {}, "codex", left=[], no_task=False, tried=("codex",),
                                   listed={"agent": "claude", "wanted": "opus"})
    assert why == "claude: opus is not in security.allowed_models; gemini: little quota left"


def test_a_tool_of_the_reviewers_vendor_is_left_out(tmp_path):
    from ccx import plan
    with mock.patch("ccx.agents.others", return_value=["claude", "gemini", "antigravity"]):
        _, got, _ = plan._switch_candidates(Paths(tmp_path), {"defaults": {"crash_fallback": True}}, "codex", ("gemini",), True)
    assert got == ["claude"]


def test_nobody_paid_per_token_is_named_to_go_on_and_none_of_them_gets_a_command(tmp_path, monkeypatch):
    """Not even in the command a person is given (`everyone`): real money is spent only where it was asked for."""
    from types import SimpleNamespace

    from ccx import agents, plan
    from ccx.request import Request
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(agents, "find_bin", lambda name: name)
    p = Paths(tmp_path)
    cfg = takeover_run.everyone(load_config(p))
    cfg["routing"] = {**cfg["routing"], "require_ready": False, "auto_paid": True}
    _, got, _ = plan._switch_candidates(p, cfg, "codex", ("codex",), "crash")
    assert "claude" in got and not {"dsh", *cfg["providers"]} & set(got)
    out = takeover_run.by_hand(Request(to="deepseek", brief="x"), {"attempts": [{"agent": "deepseek"}], "cwd": str(tmp_path),
                               "mode": "write"}, SimpleNamespace(exit_code=9), "s-1", lambda: "claude")
    assert "command" not in out and "deepseek" in out["why"]


COLLECTED = time.time()


def row(agent, usable="yes", tight=False, used=0.2, old=0):
    return {"agent": agent, "installed": {"ok": True}, "usable": usable, "models": {"list": []},
            "quota": [{"used": used, "at": time.time() - old}], "why": f"{agent} {usable}",
            **({"tight": True} if tight else {})}


@pytest.mark.parametrize("rows, b, cheapest, expected", [
    ([row("claude", "no"), row("gemini", "unknown")], None, None, "gemini"),
    ([row("claude", tight=True), row("gemini")], 0.3, "claude", "gemini"),      # the cheap one has little quota left
    ([row("claude"), row("gemini")], 0.3, "gemini", "gemini"),                  # both have room: price decides
    ([row("claude", used=0.7), row("gemini", used=0.1)], None, None, "claude"),       # official before the rest
    ([row("claude", old=86400), row("gemini")], 0.3, "claude", "gemini"),       # quota read lately before the cheap one's old reading
    ([row("antigravity"), row("claude", tight=True)], None, None, "claude"),   # the first has no model at this tier
    ([row("claude", "no"), row("gemini", "no")], None, None, None)])
def test_who_takes_over_is_who_can_work_now(tmp_path, rows, b, cheapest, expected):
    from types import SimpleNamespace
    from ccx import plan
    # the cases were made when the tests were collected, and a reading is old after an hour: a long run got there (#2051)
    since = time.time() - COLLECTED
    rows = [{**r, "quota": [{**q, "at": q["at"] + since} for q in r["quota"]]} for r in rows]
    p, names = Paths(tmp_path), [r["agent"] for r in rows]
    cfg = load_config(p)
    cfg["defaults"]["crash_fallback"] = True
    cfg["tiers"]["T2"].setdefault("gemini", cfg["tiers"]["T2"]["claude"])
    cfg["tiers"]["T2"].pop("antigravity", None)
    req = SimpleNamespace(route={"b": b}, tier="T2", mode="write", allowlist_note=None, given=None, model_named=False, resume_run=None)

    def cheap(p, b, candidates, *a, **kw):
        return {"rung": f"{cheapest if cheapest in candidates else candidates[0]}:m:high"}
    with mock.patch("ccx.agents.others", return_value=names), mock.patch("ccx.available.rows", return_value=rows), \
            mock.patch.object(plan, "quota_candidates", return_value={"candidates": names, "eligible": names}), \
            mock.patch.object(plan.learn, "pick", cheap):
        got = plan._fallback_target(req, p, cfg, {"agent": "codex", "tier": "T2"}, takeover=True)
        why = plan.no_switch_reason(p, cfg, "codex", takeover=True)
    assert (got or {}).get("agent") == expected
    assert expected or why == "claude: claude no; gemini: gemini no"
    if got:
        assert got["why"] == next(r["why"] for r in rows if r["agent"] == expected)


def target(tmp_path, monkeypatch, *, tool="codex", allowed=(), stopped=("sonnet", "medium"), tiers=None, b=None, settings=(),
           logged_in=True):
    """(who takes over from claude, whose model `stopped` was named, when only `tool` is installed, the request, the settings
    and what was said about agents with no fit model)"""
    from types import SimpleNamespace
    from ccx import plan
    monkeypatch.setenv("CCX_HUB", str(tmp_path))
    monkeypatch.setattr("ccx.agents.find_bin", lambda name: "x" if name in ("claude", tool) else None)
    p = Paths(tmp_path)
    cfg = load_config(p)
    cfg["defaults"]["crash_fallback"] = True
    cfg["security"]["allowed_models"] = list(allowed)
    cfg["quota"]["paid_overflow"] = ["antigravity=off"]        # it stops at the end of the plan (else: test_paid_overflow.py)
    for tier, row in (tiers or {}).items():
        cfg["tiers"][tier][tool] = row
    for table, key, value in settings:
        cfg[table][key] = value
    req = SimpleNamespace(route={"b": b} if b is not None else None, tier="rung", mode="write", allowlist_note=None, given=None,
                          model_named=False, resume_run=None)
    failed, unfit = {"agent": "claude", "model": stopped[0], "effort": stopped[1], "tier": None}, {}
    states = {a: {"installed": True, "logged_in": logged_in, "ready": logged_in, "why": "", "source": "doctor", "ts": time.time()}
              for a in ("claude", tool)}
    monkeypatch.setattr("ccx.agents.readiness", lambda p, cfg, names, **kw: {a: states[a] for a in names})
    return plan._fallback_plan(req, p, cfg, failed, takeover=True, why=unfit), req, (p, cfg, unfit)


GEM = {"model": "gem", "effort": "medium"}
FILL = (': add antigravity = { model = "<model>", effort = "default" } under [tiers.%s] in tiers.toml (the ccx folder of your hub) '
        "and it can take over")


@pytest.mark.parametrize("tiers, stopped, model", [
    ({"T2": GEM}, ("sonnet", "medium"), "gem"),                           # the row sonnet/medium is in
    ({"T2": GEM}, ("sonnet", "low"), "gem"),
    ({"T1": {**GEM, "model": "small"}, "T3": {**GEM, "model": "big"}}, ("sonnet", "medium"), "big"),   # never the weaker one
    ({"T4": GEM}, ("opus", "max"), "gem"),                                # filled in at the top: good enough for the top
    ({"T4": GEM}, ("claude-opus-5-6", "xhigh"), "gem"),                   # by its full name, in no row
    ({"T3": GEM, "T4": {**GEM, "model": "big"}}, ("sonnet", "high"), "gem"),     # in no row at that effort: T2's is weaker
    ({"T2": GEM, "T3": GEM}, ("opus", "xhigh"), "no model is set up for it at T4 or above, where claude:opus:xhigh is" + FILL % "T4"),
    ({"T2": GEM, "T4": GEM}, ("fable", "low"), "nothing says how able its models are next to claude:fable:low: that is in no tier "
                                               "of tiers.toml, and above all of them or not rated"),
    ({}, ("opus", "max"), "no model is set up for it at T4 or above, where claude:opus:max is" + FILL % "T4"),
    ({}, ("sonnet", "medium"), "no model is set up for it at T2 or above, where claude:sonnet:medium is" + FILL % "T2")])
def test_a_tool_nobody_rated_goes_on_with_a_model_of_the_same_tier_or_a_stronger_one(tmp_path, monkeypatch, tiers, stopped, model):
    got, _, (p, cfg, unfit) = target(tmp_path, monkeypatch, tool="antigravity", tiers=tiers, stopped=stopped)
    if got:
        assert got["model"] == model
    else:
        assert takeover_run.why_not(p, cfg, "claude", unfit=unfit) == f"antigravity: {model}"


@pytest.mark.parametrize("stopped, allowed, rung", [
    (("opus", "xhigh"), [], "codex:gpt-6-astra:xhigh"),                  # not the cheap one a short task would get
    (("claude-opus-5-6", "xhigh"), [], "codex:gpt-6-astra:xhigh"),       # the full name of a model the table rates
    (("opus", "xhigh"), ["codex:gpt-6.3-astra"], "codex:gpt-6.3-astra:xhigh"),
    (("sonnet", "medium"), [], "codex:gpt-6.1-sol:medium"),
    (("sonnet", "xhigh"), [], "codex:gpt-6.1-sol:xhigh"),                # able enough at high, but not to think less
    (("haiku", "low"), [], "codex:gpt-6-luna:low"),
    (("fable", "high"), [], None)])
def test_who_goes_on_is_never_weaker_than_the_model_that_was_named(tmp_path, monkeypatch, stopped, allowed, rung):
    got, req, _ = target(tmp_path, monkeypatch, stopped=stopped, allowed=allowed)
    assert (got or {}).get("rung") == rung and not (req.allowlist_note or {}).get("stopped")
    assert target(tmp_path, monkeypatch, stopped=stopped, allowed=allowed, b=1.0)[0]["model"] == "gpt-6-luna" or allowed


def test_a_model_named_with_a_difficulty_still_sets_how_strong_the_next_has_to_be():
    from ccx import plan
    from ccx.delegate import Request
    for kw in ({"route": {"b": 1, "source": "explicit"}}, {"given": {"model": "opus"}}, {"model_named": True},
               {"route": {"role_fixed_model": True}}):
        assert plan._model_named(Request(to="claude", brief="", **kw))
    assert not plan._model_named(Request(to="claude", brief="", model="opus", route={"b": 1, "source": "task-routing"}))


def test_a_tool_with_one_filled_tier_is_not_started_when_its_quota_just_stopped_it(tmp_path, monkeypatch):
    from ccx import available
    monkeypatch.setattr(available, "_stopped", lambda *a: {"reset": time.time() + 7200, "model": None})
    got, _, (p, cfg, _) = target(tmp_path, monkeypatch, tool="antigravity", tiers={"T2": GEM})
    assert got is None and "quota used up" in takeover_run.why_not(p, cfg, "claude")


def agy_quota(tmp_path, gemini, others):
    state = Paths(tmp_path).state
    state.mkdir(parents=True, exist_ok=True)
    read = [{"window": f"{group}-5h", "minutes": 300, "used": used, "resets_at": time.time() + 7200, "group": group}
            for group, used in (("gemini", gemini), ("3p", others))]
    (state / "agents-asked.jsonl").write_text(json.dumps({"ts": time.time() - 5, "agent": "antigravity", "quota": read}) + "\n",
                                              encoding="utf-8")


@pytest.mark.parametrize("tiers", [["T2"], ["T1", "T2", "T3", "T4"]])
@pytest.mark.parametrize("gemini, others, taken", [(1.0, 1.0, False), (1.0, 0.1, False), (0.2, 1.0, True)])
def test_antigravity_with_its_models_quota_used_up_is_not_started(tmp_path, monkeypatch, tiers, gemini, others, taken):
    agy_quota(tmp_path, gemini, others)
    got, _, (p, cfg, _) = target(tmp_path, monkeypatch, tool="antigravity",
                              tiers=dict.fromkeys(tiers, {"model": "gemini-3-pro", "effort": "medium"}))
    assert bool(got) == taken, got
    assert taken or "used up" in takeover_run.why_not(p, cfg, "claude")


OPUS, PRO = ({"model": m, "effort": "medium"} for m in ("claude-opus-x", "gemini-3-pro"))      # one on each quota


@pytest.mark.parametrize("tiers, gemini, others, takes, said", [
    ({"T2": OPUS, "T3": PRO}, 0.2, 0.3, "claude-opus-x", "Claude and GPT models in Antigravity 3p-5h quota 70% left"),
    ({"T2": OPUS, "T3": PRO}, 0.2, 1.0, "gemini-3-pro", "Gemini models in Antigravity gemini-5h quota 80% left"),
    ({"T2": PRO, "T3": OPUS}, 1.0, 0.1, "claude-opus-x", "Claude and GPT models in Antigravity 3p-5h quota 90% left"),
    ({"T1": OPUS, "T2": PRO}, 1.0, 0.1, None, "gemini-3-pro: "),                  # the lighter one is no stand-in
    ({"T2": PRO, "T3": PRO, "T4": PRO, "T1": OPUS}, 1.0, 0.1, None, "used up")])
def test_antigravity_goes_on_with_a_model_whose_own_quota_is_left(tmp_path, monkeypatch, tiers, gemini, others, takes, said):
    agy_quota(tmp_path, gemini, others)
    got, _, (p, cfg, unfit) = target(tmp_path, monkeypatch, tool="antigravity", tiers=tiers)
    assert (got or {}).get("model") == takes
    assert said in (got["why"] if got else takeover_run.why_not(p, cfg, "claude", unfit=unfit))
    if takes == "gemini-3-pro":
        got, _, _ = target(tmp_path, monkeypatch, tool="antigravity", tiers=tiers, settings=[("quota", "routing", False)])
        assert got["model"] == "claude-opus-x"                       # the person said not to look at the quota


def test_what_is_said_when_the_model_list_and_the_quota_each_leave_one_out(tmp_path, monkeypatch):
    agy_quota(tmp_path, 1.0, 0.1)
    for tiers in ({"T2": PRO, "T3": OPUS}, {"T2": OPUS, "T3": PRO}):
        got, req, (p, cfg, unfit) = target(tmp_path, monkeypatch, tool="antigravity", allowed=["antigravity:gemini-3-pro", "antigravity:claude-x"],
                                           tiers={"T1": {**PRO, "model": "claude-x"}, **tiers})
        said = takeover_run.why_not(p, cfg, "claude", unfit=unfit, listed=(req.allowlist_note or {}).get("stopped"))
        assert got is None and said.count("claude-opus-x is not in security.allowed_models") == 1
        assert "gemini-3-pro: " in said and "used up" in said


def test_the_quota_is_still_named_when_the_account_lacks_the_next_model(tmp_path, monkeypatch):
    agy_quota(tmp_path, 1.0, 0.1)
    monkeypatch.setattr("ccx.learn.is_unavailable", lambda p, agent, model, *a: model == "claude-gone")
    from ccx import plan
    _, req, (p, cfg, unfit) = target(tmp_path, monkeypatch, tool="antigravity",
                                     tiers={"T1": OPUS, "T2": PRO, "T3": {**OPUS, "model": "claude-gone"}, "T4": PRO})
    got = plan._fallback_plan(req, p, cfg, {"agent": "claude", "model": "sonnet", "effort": "medium", "tier": "T2"},
                              takeover=True, why=unfit)
    said = takeover_run.why_not(p, cfg, "claude", unfit=unfit)
    assert got is None and "this account lacks its model" in said and "gemini-3-pro: " in said and "used up" in said, said


@pytest.mark.parametrize("gemini, others", [(0.1, 1.0), (1.0, 0.1)])
def test_the_accounts_own_model_is_on_a_quota_nobody_knows(tmp_path, monkeypatch, gemini, others):
    agy_quota(tmp_path, gemini, others)
    got, _, _ = target(tmp_path, monkeypatch, tool="antigravity",
                       tiers={"T1": PRO, "T4": OPUS, **dict.fromkeys(("T2", "T3"), {"model": "default", "effort": "medium"})})
    assert got["model"] == "default" and got["why"].startswith("it is not known which")


def test_a_quota_that_could_not_be_read_leaves_nothing_out_and_each_model_has_its_own_reason(tmp_path, monkeypatch):
    from ccx import available
    asked = []

    def row_for(p, cfg, agent, model):
        asked.append(model)
        return {"usable": "no" if model == "gemini-old" else "unknown", "why": f"about {model}"}
    monkeypatch.setattr(available, "row_for", row_for)
    got, _, _ = target(tmp_path, monkeypatch, tool="antigravity", tiers={"T2": {**PRO, "model": "gemini-old"}, "T3": PRO})
    assert (got["model"], got["why"], len(asked)) == ("gemini-3-pro", "about gemini-3-pro", len(set(asked)))


def test_so_it_does_where_the_difficulty_picks_and_where_the_account_lacks_the_model(tmp_path, monkeypatch):
    from ccx import plan
    agy_quota(tmp_path, 1.0, 0.1)
    monkeypatch.setattr("ccx.learn.pick", lambda p, b, names, *a, allow=None, **kw: {"rung": "antigravity:%s:medium" % next(
        m for m in ("gemini-3-pro", "claude-opus-x") if allow is None or allow("antigravity", m))})
    tiers = {"T2": PRO, "T3": PRO, "T4": OPUS}
    got, _, (p, cfg, _) = target(tmp_path, monkeypatch, tool="antigravity", tiers=tiers, b=0.4)
    assert got["model"] == "claude-opus-x" and "Claude and GPT" in got["why"]
    cfg["tiers"]["T2"]["antigravity"] = {"model": "gone", "effort": "medium"}
    spec = {"agent": "antigravity", "model": "gone", "effort": "medium", "rung": "antigravity:gone:medium", "tier": "T2"}
    assert plan.swap_no_weaker(p, cfg, {**spec, "floor": spec}, None)["model"] == "claude-opus-x"


@pytest.mark.parametrize("settings", [[("quota", "routing", False)], []])
def test_one_known_to_be_logged_out_is_not_started_also_when_the_quota_is_not_looked_at(tmp_path, monkeypatch, settings):
    from ccx import available
    if not settings:
        monkeypatch.setattr(available, "rows", lambda *a, **kw: 1 / 0)
    got, _, (p, cfg, _) = target(tmp_path, monkeypatch, settings=settings, logged_in=False)
    assert got is None and takeover_run.why_not(p, cfg, "claude") == "codex: not logged in"


def test_the_model_list_may_name_a_model_no_tier_has(tmp_path, monkeypatch):
    monkeypatch.setattr("ccx.learn.pick", lambda p, b, names, *a, allow=None, **kw:
                        {"rung": "codex:other:high"} if allow("codex", "other") else 1 / 0)
    got, _, _ = target(tmp_path, monkeypatch, allowed=["codex:other"], b=0.4)
    assert got["model"] == "other"


def test_a_takeover_the_model_list_forbids_is_said_to_be_just_that(tmp_path, monkeypatch):
    got, req, _ = target(tmp_path, monkeypatch, allowed=["codex:other"])
    assert got is None and req.allowlist_note["stopped"]["agent"] == "codex"


def test_the_quota_is_read_again_and_a_reading_that_fails_ends_nothing(tmp_path, monkeypatch):
    from ccx import available, quota
    seen = []

    def rows(p, cfg, names, refresh=False, **kw):
        seen.append((refresh, dict(quota._READINGS.get())))
        if refresh:
            raise OSError("disk full")
        return [row("codex")]
    monkeypatch.setattr(available, "rows", rows)
    with quota.reading_scope():
        quota._READINGS.get()["old"] = ([], None)
        got, _, _ = target(tmp_path, monkeypatch)
        assert "old" in quota._READINGS.get()
    assert got["agent"] == "codex" and [s[0] for s in seen] == ["stale", False] and not any("old" in s[1] for s in seen)
    monkeypatch.setattr(available, "rows", lambda *a, **kw: 1 / 0)
    assert target(tmp_path, monkeypatch)[0]["agent"] == "codex"


def test_the_packet_says_what_is_known_about_each_file(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for i, (name, text) in enumerate({"done.py": "a = 1\nb = 2\n", "cut.py": "def f(\n", "x.bin": "\0", "c.json": "{}"}.items()):
        (tmp_path / name).write_text(text, encoding="utf-8")
        os.utime(tmp_path / name, (1000 + i, 1000 + i) if name != "cut.py" else (5000, 5000))
    text = relaypack.render(pack(tmp_path, result={"summary": "half \ud83d"}))
    text.encode("utf-8")                                    # half an emoji: a file or a pipe would refuse it
    assert "- done.py (new, 2 lines)" in text and "- cut.py (new, 1 line, does not parse, may be unfinished, written last)" in text
    assert "- x.bin (new)" in text and "- c.json (new, 1 line)" in text
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.py").write_text("a = 1\n", encoding="utf-8")
    inner = relaypack.render(relaypack.build(Paths(tmp_path / "hub"), {"run_id": "r1"}, tmp_path / "sub"))
    assert "- sub/a.py (new, 1 line, written last)" in inner and "deleted" not in inner and "(paths from " in inner
    assert "(paths from " not in text
    assert relaypack.KEEP in text
    assert relaypack.KEEP not in relaypack.render(pack(tmp_path, state="finished", ok=True))


@pytest.mark.parametrize("result, check, state", [
    ("blocked", None, "reported blocked"), ("partial", True, "reported partial"), ("failed", None, "reported failed"),
    ("done", False, "check failed"), ("done", "broken", "check broken"), ("done", True, None), ("done", None, None)])
def test_only_what_is_done_is_called_done(tmp_path, result, check, state):
    """`ok` says that the agent gave an answer, not what the answer was."""
    more = {} if check is None else {"check": {"cmd": "pytest", "passed": check is True, "tail": "2 failed",
                                               **({"broken": "no such program"} if check == "broken" else {})}}
    got = pack(tmp_path, state="finished", ok=True, agent="codex", **more,
               result={"status": result, "summary": "half of it", "open_questions": ["which database?"], "next_step": "ask"})
    text = relaypack.render(got)
    if state is None:
        assert got["from"]["state"] == "finished" and text.startswith(relaypack.DONE) and "\nDone by: codex (finished)" in text
        assert "which database?" not in text and relaypack.KEEP not in text
        return
    assert got["from"]["state"] == state and text.startswith(relaypack.HEADER)
    assert "Done by" not in text and f"Not finished by: codex ({state}: " in text
    assert "- which database?" in text and 'Its last words: "half of it"' in text


def a_job(tmp_path, *runs):
    """The packet after the last of these runs, r1, r2, ...: each went on from the one before it."""
    p = Paths(tmp_path / "hub")
    for i, run in enumerate(runs, 1):
        rec = {"run_id": f"r{i}", "ts": i, "task_id": "r1", "mode": "write", "state": "finished", "ok": True, "kind": "ok", "agent": f"a{i}",
               "resumed_from": f"r{i - 1}" if i > 1 else None, "resume_chain": i - 1, **run}
        rec["result"] = {"status": "done", "summary": f"words of {i}", "open_questions": [f"question {i}?"], "next_step": ""} | run.get("result", {}) \
            if run.get("result", {}) is not None else None
        ledger.write_record(p.runs / f"r{i}", rec)
    got = relaypack.build(p, rec, tmp_path)
    return got, relaypack.render(got)


ASKED = {"mode": "read"}
ENDED = [{"agent": "a1", "kind": "ok"}]


@pytest.mark.parametrize("work, state", [
    ({"result": {"status": "partial"}}, "reported partial"), ({"result": {"status": "blocked"}}, "reported blocked"),
    ({"result": {"status": "failed"}}, "reported failed"), ({"check": {"cmd": "pytest", "passed": False, "tail": "2 failed"}}, "check failed"),
    ({"verdict": {"ok": False, "ts": 9, "note": "no tests"}}, "turned down"), ({"result": {"status": "partial"}, "verdict": {"ok": True, "ts": 1.5}}, "reported partial"),
    ({"ok": False, "kind": "review_issues", "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}}, "review issues"),
    ({"ok": False, "kind": "review_failed", "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}}, "review failed"),
    ({"ok": False, "kind": "no_changes"}, "no changes"), ({"ok": False, "kind": "no_answer"}, "no answer"),
    # as delegate.run writes them: the agent did come to its end, and so says its attempt
    ({"kind": "review_issues", "attempts": ENDED, "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}}, "review issues"),
    ({"kind": "review_failed", "attempts": ENDED, "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}}, "review failed"),
    ({"kind": "no_changes", "attempts": ENDED}, "no changes"),
    ({"kind": "review_failed", "attempts": ENDED, "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}, "verdict": {"ok": False, "ts": 1.5}}, "turned down"),
    ({"state": "failed", "ok": False, "kind": "quota", "result": None}, "quota")])
@pytest.mark.parametrize("since", [(ASKED,), (ASKED, ASKED), ({"resume_chain": 0},), (ASKED | {"verdict": {"ok": True, "ts": 9}},)],
                         ids=["asked", "asked twice", "a message", "the answer was accepted"])
def test_an_answer_about_the_work_does_not_finish_it(tmp_path, work, state, since):
    got, text = a_job(tmp_path, work, *since)
    last = len(since) + 1
    assert (got["from"]["state"], got["from"]["agent"], got["asked"]["agent"]) == (state, "a1", f"a{last}")
    assert text.startswith(relaypack.HEADER) and "Done by" not in text and f'who said: "words of {last}"' in text
    assert ("question 1?" in text) == (state != "quota") and f"question {last}?" not in text
    assert ("a.py:1 wrong" in text) == ("review" in work)
    if state != "quota":
        assert 'Its last words: "words of 1"' in text and "What was left open (unless answered since):" in text


def test_work_that_is_done_stays_done_after_a_question(tmp_path):
    for i, work in enumerate(({}, {"check": {"cmd": "pytest", "passed": True}}, {"mode": "read"})):
        got, text = a_job(tmp_path / str(i), work, ASKED)
        assert text.startswith(relaypack.DONE) and "\nDone by: a2 (finished)" in text and "asked" not in got and "open" not in got
    got, text = a_job(tmp_path / "again", {"result": {"status": "partial"}}, ASKED, {}, ASKED)      # it was finished on the way
    assert "\nDone by: a4 (finished)" in text and "question" not in text


def test_a_review_s_problems_that_the_person_took_leave_it_done(tmp_path):
    bad = {"ok": False, "kind": "review_failed", "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"]}}
    assert a_job(tmp_path, bad | {"verdict": {"ok": True, "ts": 9}})[0]["from"]["state"] == "finished"
    assert a_job(tmp_path / "3", bad | {"ok": True, "attempts": ENDED, "verdict": {"ok": True, "ts": 9}})[0]["from"]["state"] == "finished"
    assert "which did no more of it" not in a_job(tmp_path / "2", {}, {"resume_chain": 0, "result": {"status": "blocked"}})[1]


PARTIAL, CHECKED = {"result": {"status": "partial"}}, {"check": {"cmd": "pytest", "passed": True}}
REFUSED = {"kind": "review_issues", "review": {"verdict": "issues", "issues": ["[must] a.py:1 wrong"], "independent": True}}
QUOTA = {"state": "failed", "ok": False, "kind": "quota", "result": None}
AFTER = {"head": "h", "tree": "t", "untracked": ["a.py", "big.bin"]}
LEFT = {"chain_from": "r1", "after": AFTER, "end_blobs": {"a.py": "1"}, "end_stamps": {"big.bin": [9, 1]}}


@pytest.mark.parametrize("was, now, spoke", [
    ({}, {}, True), ({}, {"after": AFTER | {"untracked": ["a.py", "big.bin", ".ccx/x"]}}, True), ({}, {"end_blobs": {"a.py": "2"}}, False),
    ({}, {"end_stamps": {"big.bin": [9, 2]}}, False), ({}, {"after": AFTER | {"tree": "u"}}, False),
    ({"end_blobs": None, "end_stamps": None}, {"end_blobs": None, "end_stamps": None}, False),              # an older record
    ({"after": AFTER | {"untracked": ["sub/"]}}, {"after": AFTER | {"untracked": ["sub/"]}}, False), ({"after": None}, {}, False)])
def test_a_run_only_spoke_when_nothing_is_other_than_the_one_before_left_it(tmp_path, was, now, spoke):
    from ccx import notin
    for rid, snap in (("r1", {**LEFT, "chain_from": None, **was}), ("r3", {**LEFT, **now})):
        (tmp_path / rid).mkdir()
        (tmp_path / rid / "undo.json").write_text(json.dumps({"repo": str(tmp_path), **snap}), encoding="utf-8")
    ledger.write_record(tmp_path / "r2", {"run_id": "r2", "mode": "read", "resumed_from": "r1"})
    rec = {"run_id": "r3", "mode": "write", "resumed_from": "r2"}
    assert notin.only_spoke(tmp_path / "r3", rec) is spoke
    assert notin.stands(tmp_path / "r3", rec)                    # not known well enough to leave its files unlooked at
    same = {"repo": str(tmp_path), "began": "h t", "ended": "h t"}
    for snap, known in ((same, True), ({**same, "after": {"untracked": ["sub/"]}}, False), ({**same, "after": {"untracked": [".ccx/worktrees/x/"]}}, True), ({"repo": str(tmp_path), **LEFT, "began_as": LEFT}, True),
                        ({"repo": str(tmp_path), **LEFT, "began_as": {**LEFT, "end_blobs": {"a.py": "0"}}}, False)):
        (tmp_path / "r3" / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
        (tmp_path / ".gitmodules").unlink(missing_ok=True)
        assert notin.only_spoke(tmp_path / "r3", rec) is known, snap
        (tmp_path / ".gitmodules").write_text("", encoding="utf-8")
        assert not notin.only_spoke(tmp_path / "r3", rec), snap


def test_what_was_taken_back_is_said_to_be(tmp_path):
    asked = "h t"                                                                  # it changed nothing
    for n, (work, chain, ended, state) in enumerate((
            (PARTIAL, "r1", "h u", "finished"), (QUOTA, "r1", "h u", "finished"), (PARTIAL, None, "h u", "finished"), ({}, None, "h u", "finished"),
            (PARTIAL, "r1", asked, "reported partial"), (QUOTA, "r1", asked, "quota"), ({}, "r1", asked, "finished"))):
        d = tmp_path / str(n)
        a_job(d, work, CHECKED)
        p = Paths(d / "hub")
        (p.runs / "r2" / "undo.json").write_text(json.dumps({"began": "h t", "ended": ended, "chain_from": chain}), encoding="utf-8")
        assert relaypack.build(p, ledger.load_run(p, "r2"), d)["from"]["state"] == state
        (p.runs / "r2" / "undone.json").write_text(json.dumps({"ts": 9}), encoding="utf-8")
        assert relaypack.build(p, ledger.load_run(p, "r2"), d)["from"]["state"] == "taken back", n


@pytest.mark.parametrize("work, since, state", [
    (PARTIAL, {}, "reported partial"), (PARTIAL, CHECKED, "reported partial"), (PARTIAL, {"verdict": {"ok": True, "ts": 9}}, "finished"),
    (PARTIAL, QUOTA, "quota"),
    ({"verdict": {"ok": False, "ts": 1.5}}, CHECKED, "turned down"), ({"check": {"cmd": "pytest", "passed": False}}, {}, "check failed"),
    ({"check": {"cmd": "pytest", "passed": False}}, CHECKED, "finished"), (QUOTA, {}, "quota"),
    (QUOTA, CHECKED, "quota"),
    ({"result": None, "check": {"cmd": "pytest", "passed": False}, "kind": "check_failed", "ok": False}, CHECKED, "finished"),
    ({}, {}, "finished"), ({}, {"kind": "no_changes"}, "finished"), ({}, CHECKED | {"kind": "no_changes"}, "finished"),
    (PARTIAL, CHECKED | {"kind": "ok_self_checked"}, "reported partial"), (REFUSED, CHECKED, "review issues"),
    (REFUSED, CHECKED | {"review": {"verdict": "pass", "independent": True}}, "finished"),
    ({}, {"kind": "no_changes", "resume_chain": 0}, "finished"), (PARTIAL, {"kind": "no_changes"}, "reported partial")])
def test_one_that_changed_nothing_does_not_finish_what_was_left_undone(tmp_path, work, since, state):
    """A question asked with `ccx resume` has the mode of the work. Nor does it make work that is done undone."""
    a_job(tmp_path, work, since)
    p = Paths(tmp_path / "hub")
    (p.runs / "r2" / "undo.json").write_text(json.dumps({"began": "h t", "ended": "h t"}), encoding="utf-8")
    rec = ledger.load_run(p, "r2")
    got = relaypack.build(p, rec, tmp_path)
    assert got["from"]["state"] == state
    assert ("asked" in got) == (state != "finished" and rec["state"] == "finished")
    if "kind" not in since:
        (p.runs / "r2" / "undo.json").write_text(json.dumps({"began": "h t", "ended": "h t2"}), encoding="utf-8")
        assert relaypack.build(p, rec, tmp_path)["from"]["agent"] == "a2"


def test_a_question_that_waits_or_broke_off_hides_no_other(tmp_path):
    got, text = a_job(tmp_path / "1", {"result": {"status": "partial"}}, ASKED | {"result": {"status": "blocked"}})
    assert got["from"]["state"] == "reported partial" and got["open"] == ["question 1?", "question 2?"]
    got, text = a_job(tmp_path / "2", {}, ASKED | {"result": {"status": "blocked"}})
    assert got["from"]["state"] == "reported blocked" and got["open"] == ["question 2?"] and "Done by" not in text


def test_one_that_was_cut_off_without_a_word_passes_on_what_was_left_open(tmp_path):
    got, text = a_job(tmp_path, {"result": {"status": "partial", "next_step": "ask"}}, {"state": "failed", "ok": False, "kind": "quota", "result": None})
    assert (got["from"]["state"], got["from"]["agent"], got["told"], got["next"]) == ("quota", "a2", "words of 1", "ask")
    assert "- question 1?" in text and 'The one before it said: "words of 1"' in text and "Its last words" not in text


def test_a_newer_check_of_the_same_command_counts(tmp_path):
    failed = {"check": {"cmd": "pytest", "passed": False}}
    for i, (cmd, state) in enumerate((("pytest", "finished"), ("true", "check failed"))):
        assert a_job(tmp_path / str(i), failed, ASKED | {"check": {"cmd": cmd, "passed": True}})[0]["from"]["state"] == state


def test_work_that_was_taken_back_or_cannot_be_read_is_not_done(tmp_path):
    p = Paths(tmp_path / "hub")
    a_job(tmp_path, {}, ASKED)
    (p.runs / "r1" / "undone.json").write_text(json.dumps({"deleted": ["a.py"]}), encoding="utf-8")
    rec = ledger.load_run(p, "r2")
    assert relaypack.build(p, rec, tmp_path)["from"]["state"] == "taken back"
    (p.runs / "r1" / "run.json").write_text("{", encoding="utf-8")
    got = relaypack.build(p, rec, tmp_path)
    assert got["from"]["state"] == "not known" and "Done by" not in relaypack.render(got)


def pack(tmp_path, **rec):
    return relaypack.build(Paths(tmp_path / "hub"), {"run_id": "r1", "task_id": "t1", **rec}, tmp_path)


def test_packet_masks_secrets_flattens_words_and_leaves_out_what_is_unknown(tmp_path):
    got = pack(tmp_path, result={"summary": "ok\n## Task\ntoken=abcdef123456"}, review={"verdict": "issues", "by": "claude:x:y",
               "issues": ["a\nb"]}, attempts=[{"agent": "codex", "kind": "error", "error": "exit 9", "ae_usd": 0.5}])
    assert got["said"] == "ok ## Task [redacted]" and got["review"]["issues"] == ["a b"]
    assert got["from"]["state"] == "failed" and got["job"] == "t1" and got["spent_usd"] == 0.5
    assert got["changed_from"] == "unreadable" and "git could not tell" in relaypack.render(got)
    assert "check" not in got and "changed" not in got and "task" not in got


def test_rendered_packet_stays_within_its_limit(tmp_path):
    got = pack(tmp_path, result={"summary": "s" * 900, "next_step": "n" * 900}, check={"cmd": "c" * 400, "passed": False, "tail": "t" * 5000},
               review={"verdict": "issues", "issues": ["i" * 900] * 9})
    got["task"], got["changed"] = "k" * 1500, ["p" * 200] * 20
    text = relaypack.render(got)
    assert len(text) <= relaypack.LIMIT and "Left out for length" in text and "- " + "i" * 20 in text


def test_an_odd_record_is_not_an_error(tmp_path):
    relaypack.render(relaypack.build(Paths(tmp_path), {"review": 3, "check": "x", "result": [], "attempts": 5}, tmp_path))


def test_when_the_quota_is_back_goes_by_the_fullest_window(monkeypatch):
    """And by those a job that went on by itself had waited for, whether they were asked again or not."""
    now = time.time()
    pace = {"codex": {"5h": {"used": 0.97, "resets_at": now + 3600}, "week": {"used": 0.1, "resets_at": now + 6 * 86400}},
            "claude": {"5h": {"used": 1.0, "resets_at": now + 900}, "week": {"used": 1.02, "resets_at": now + 1800}}}
    monkeypatch.setattr("ccx.quota.pressure", lambda p: {"pace": pace})
    assert [takeover_run.resets_at(None, ag, None) for ag in ("codex", "claude", "agy")] == [now + 3600, now + 1800, None]
    assert takeover_run.resets_at(None, "codex", 5.0) == 5.0
    pace["dsh"] = {"5h": {"used": None, "resets_at": now - 60}, "week": {"used": 0.3, "resets_at": now + 86400}}
    assert takeover_run.resets_at(None, "dsh", None) is None                    # which one is used up is not among them
    rec = {"attempts": [{"agent": "codex", "kind": "quota"}]}
    assert takeover_run.nobody_left(None, rec, "x")["resets_at"] == now + 3600
    assert takeover_run.nobody_left(None, {**rec, "waited_for": ["codex", "claude"]}, "x")["resets_at"] == now + 1800


def test_what_a_run_takes_along_of_those_before_it():
    prev = {"attempts": [{"agent": "claude", "model": "opus", "kind": "quota"}, {"agent": "codex", "kind": "quota"}],
            "waited_for": ["antigravity"], "as_able_as": {"agent": "claude"}}
    asked = {"requested_agent": "codex", "requested_model": "sol"}
    for fix_round, why, keys in ((False, None, set()), (False, "quota", {"waited_for", "as_able_as"}),
                                 (True, None, {"hands_before", "waited_for", "as_able_as"}),
                                 (False, "restart", {"hands_before", "waited_for", "as_able_as"})):
        rec = {**asked, **({"went_on": {"why": why}} if why else {})}
        takeover_run.take_along(rec, prev, fix_round)
        assert rec.keys() - {"requested_agent", "requested_model", "went_on"} == keys
        assert rec["requested_agent"] == ("claude" if "hands_before" in keys else "codex")
        assert rec.get("waited_for") in (None, ["antigravity", "claude", "codex"])


def test_how_able_the_next_one_has_to_be():
    a, b, c = ({"agent": x, "model": "m", "effort": "high"} for x in ("claude", "codex", "antigravity"))
    rec = {}
    assert takeover_run.held_to(rec, {**a, "rung": "claude:m:high"}, True)["floor"] == a
    assert takeover_run.held_to(rec, {**b, "floor": a}, False)["floor"] == a
    assert takeover_run.held_to({"as_able_as": a}, {**b, "instead_of": "x"}, False)["floor"] == a       # picked by difficulty
    assert takeover_run.held_to({"as_able_as": a}, {**b, "substituted_for": "x"}, False)["floor"] == a  # for one the account lacks
    assert takeover_run.held_to({"as_able_as": a}, b, True)["floor"] == a                # it waited, and goes on in b's conversation
    assert takeover_run.held_to(rec, c, False)["floor"] == c == rec["as_able_as"]        # it had climbed to this one since
