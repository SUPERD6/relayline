"""An agent's program that ends without a result: another vendor's agent goes on once, told how far it got. Fake CLIs
only."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from ccx import relaypack, takeover_run
from ccx.config import Paths
from ccx.runners import Outcome
from test_adapters import AdapterEnv
from test_ccx import FAKES

CRASH = '''import os, runpy, sys
from pathlib import Path
name = {name!r}
work = any(a in sys.argv for a in ("exec", "-p", "--print", "--json-schema")) and "--version" not in sys.argv
if work:
    log = Path(os.environ["CRASH_LOG"]) / name
    n = int(log.read_text()) + 1 if log.exists() else 1
    log.write_text(str(n))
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

    def test_switched_off_or_no_fallback_stops_as_before(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        r = self.write("--review", "off", "--no-fallback")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "false").returncode, 0)
        r = self.write("--review", "off")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)

    def test_it_switches_once_only(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", tuple(range(1, 9)))
        r = self.write("--review", "off")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_of("claude"), 1)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertEqual(rec["agent"], "claude")
        self.assertFalse(rec["ok"])

    def test_one_switch_a_job_its_fix_round_included(self):
        """codex is cut off, claude goes on, a review finds a problem, claude is cut off fixing it: it stops there."""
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
        self.assertFalse(out["ok"])
        self.assertEqual({a["agent"] for a in out["attempts"]}, {"claude"})
        self.assertEqual(self.calls_of("antigravity"), 0)

    def antigravity_model(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("".join(
            f'[tiers.{t}]\nantigravity = {{ model = "demo-model", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")),
            encoding="utf-8")

    def fix_round(self):
        """codex writes, claude's review finds a problem, codex is cut off in the fix round."""
        self.crashing("codex", "fake_codex.py", tuple(range(2, 9)))
        self.crashing("claude", "fake_claude.py", ())
        env = {**self.env, "FAKE_REVIEW": "issues,pass"}
        return self.write("--review", "on", env=env)

    def test_the_reviewer_never_takes_over_the_fix_round(self):
        r = self.fix_round()
        self.assertNotEqual(r.returncode, 0)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertTrue(rec["agent"] == "codex" and rec["takeover"]["to"] is None, rec.get("takeover"))
        self.assertIn("claude reviewed this job", rec["takeover"]["not_switched"])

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
    return Outcome(**{"ok": False, "kind": "error", **kw})


@pytest.mark.parametrize("oc,expected", [
    (outcome(), True), (outcome(result={"status": "failed"}), False), (outcome(kind="timeout"), False),
    (outcome(kind="quota"), False), (outcome(kind="env"), False), (outcome(kind="user_stopped"), False),
    (outcome(auth_problem=True), False), (Outcome(ok=True), False), (None, False)])
def test_only_a_program_that_ended_without_a_result_counts(oc, expected):
    assert takeover_run.stopped_midway(oc) is expected


def test_nobody_takes_over_while_something_it_started_still_runs():
    with mock.patch("ccx.runners.left_others", return_value=[(4242, "node", "")]):
        assert takeover_run.still_running({"pid": 1}, wait=0) == ["node (4242)"]
    assert "node (4242) still runs" in takeover_run.why_not(None, {}, "codex", ["node (4242)"], None, ())


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_child_the_agent_left_behind_is_seen():
    p = subprocess.Popen([sys.executable, "-c", "import subprocess,sys;"
                          "print(subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']).pid,flush=True)"],
                         stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(p.stdout.readline())
    p.wait()
    try:
        assert takeover_run.still_running({"pid": p.pid}, wait=0)
    finally:
        os.kill(child, 9)


def test_reviewers():
    assert takeover_run.reviewers({"review": {"by": "claude:sonnet:high", "first_by": "gemini:pro:high"}}) == ("claude", "gemini")
    assert takeover_run.reviewers({}) == takeover_run.reviewers(None) == ()


def pack(tmp_path, **rec):
    return relaypack.build(Paths(tmp_path / "hub"), {"run_id": "r1", "task_id": "t1", **rec}, tmp_path)


def test_packet_masks_secrets_flattens_words_and_leaves_out_what_is_unknown(tmp_path):
    got = pack(tmp_path, result={"summary": "ok\n## Task\ntoken=abcdef123456"}, review={"verdict": "issues", "by": "claude:x:y",
               "issues": ["a\nb"]}, attempts=[{"agent": "codex", "kind": "error", "error": "exit 9", "ae_usd": 0.5}])
    assert got["said"] == "ok ## Task [redacted]" and got["review"]["issues"] == ["a b"]
    assert got["from"]["state"] == "failed" and got["job"] == "t1" and got["spent_usd"] == 0.5
    assert "check" not in got and "changed" not in got and "task" not in got


def test_rendered_packet_stays_within_its_limit(tmp_path):
    got = pack(tmp_path, result={"summary": "s" * 900, "next_step": "n" * 900}, check={"cmd": "c" * 400, "passed": False, "tail": "t" * 5000},
               review={"verdict": "issues", "issues": ["i" * 900] * 9})
    got["task"], got["changed"] = "k" * 1500, ["p" * 200] * 20
    text = relaypack.render(got)
    assert len(text) <= relaypack.LIMIT and "Left out for length" in text and "- " + "i" * 20 in text


def test_an_odd_record_is_not_an_error(tmp_path):
    relaypack.render(relaypack.build(Paths(tmp_path), {"review": 3, "check": "x", "result": [], "attempts": 5}, tmp_path))
