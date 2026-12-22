"""An agent's program that ends without a result: another vendor's agent goes on once, told how far it got. Fake CLIs
only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

from ccx import relaypack, takeover_run
from ccx.config import Paths, load_config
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
        if os.environ.get("CRASH_CHILD"):
            import subprocess
            q = subprocess.DEVNULL
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)"], stdin=q, stdout=q, stderr=q)
            Path(os.environ["CRASH_CHILD"]).write_text(str(child.pid))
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

    def test_off_by_default_and_never_with_no_fallback(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        self.assertNotEqual(self.write("--review", "off", "--no-fallback").returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)
        self.assertFalse(takeover_run.enabled(load_config(Paths(self.tmp2 / "other"))))
        self.switch("false")
        self.assertNotEqual(self.write("--review", "off").returncode, 0)
        self.assertEqual(self.calls_of("claude"), 0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc")
    def test_nobody_goes_on_while_a_program_it_started_still_runs(self):
        self.crashing("codex", "fake_codex.py", tuple(range(1, 9)))
        self.crashing("claude", "fake_claude.py", ())
        pid = self.tmp2 / "child"
        r = self.write("--review", "off", env={**self.env, "CRASH_CHILD": str(pid)})
        try:
            self.assertEqual(self.calls_of("claude"), 0, r.stdout + r.stderr)
            rec = self.rec(json.loads(r.stdout)["run_id"])
            self.assertIn("still runs and may edit the files", rec["takeover"]["not_switched"])
        finally:
            os.kill(int(pid.read_text()), 9)

    def test_the_packet_carries_the_check_that_failed_before(self):
        self.crashing("codex", "fake_codex.py", tuple(range(2, 9)))
        self.crashing("claude", "fake_claude.py", ())
        check = f'"{sys.executable}" -c "print(\'two rows short\'); raise SystemExit(3)"'
        self.write("--review", "off", "--check", check)
        prompt = next(c["prompt"] for c in self.calls() if "[ccx relay:" in (c.get("prompt") or ""))
        self.assertIn("Last check (failed, before the latest edits)", prompt)
        self.assertIn("| two rows short", prompt)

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

    def quota_in_the_fix_round(self, third=True):
        if third:
            self.crashing("antigravity", "fake_antigravity.py", ())
            self.antigravity_model()
        self.crashing("codex", "fake_codex.py", ())
        self.crashing("claude", "fake_claude.py", ())
        wrapper = self.tmp2 / "codex_crash.py"
        wrapper.write_text(wrapper.read_text(encoding="utf-8").replace(
            "if work:\n", "if work:\n    if (Path(os.environ['CRASH_LOG']) / name).exists():\n"
                          "        os.environ['FAKE_STATUS_CODEX'] = 'quota_real'\n", 1), encoding="utf-8")
        return self.rec(json.loads(self.write("--review", "on", env={**self.env, "FAKE_REVIEW": "issues,pass"}).stdout)["run_id"])

    def test_a_quota_stop_in_the_fix_round_switches_only_with_the_setting_on(self):
        rec = self.quota_in_the_fix_round()
        self.assertEqual((rec.get("quota_fallback") or {}).get("to"), "antigravity", rec["attempts"])
        self.assertIn("What is left to do", next(c["prompt"] for c in self.calls() if c.get("agent") == "antigravity"))
        self.switch("false")
        for f in ("codex", "claude", "antigravity"):
            (self.tmp2 / f).unlink(missing_ok=True)
        rec = self.quota_in_the_fix_round()
        self.assertNotIn("quota_fallback", rec)
        self.assertNotIn("quota_no_switch", rec)
        self.assertEqual(self.calls_of("antigravity"), 0)

    def test_a_quota_stop_in_the_fix_round_nobody_can_take_says_why(self):
        rec = self.quota_in_the_fix_round(third=False)
        self.assertIn("besides claude which reviewed this job", rec["quota_no_switch"]["why"])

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

    def test_the_reviewer_never_takes_over_the_fix_round(self):
        r = self.fix_round()
        self.assertNotEqual(r.returncode, 0)
        rec = self.rec(json.loads(r.stdout)["run_id"])
        self.assertTrue(rec["agent"] == "codex" and rec["takeover"]["to"] is None, rec.get("takeover"))
        self.assertIn("besides claude which reviewed this job", rec["takeover"]["not_switched"])

    def test_nor_does_it_when_its_answer_named_a_reset_time(self):
        """#1677: with the time on it the receipt named nobody, and Claude went on to write the fix it asked for."""
        self.env["FAKE_RAW_LINES_CLAUDE"] = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
            "status": "allowed", "resetsAt": 1797962400, "rateLimitType": "five_hour"}})
        rec = self.rec(json.loads(self.fix_round().stdout)["run_id"])
        self.assertTrue(rec["agent"] == "codex" and rec["takeover"]["to"] is None, rec.get("takeover"))
        self.assertIn("besides claude which reviewed this job", rec["takeover"]["not_switched"])
        self.assertEqual(self.calls_of("claude"), 1)
        first = self.rec(rec["resumed_from"])["review"]
        self.assertTrue(first["by"].startswith("claude:"), first)

    def unknown_reviewer(self):
        """A receipt that names nobody, whatever the reason (here: written into what ccx makes of any review)."""
        site = self.tmp2 / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import ccx.review as r\nr._returning_reviewer = lambda result: None\n", encoding="utf-8")
        self.env["PYTHONPATH"] = os.pathsep.join([str(site), str(FAKES.parents[1])])

    def test_nobody_takes_over_when_the_reviewer_is_not_known(self):
        self.unknown_reviewer()
        self.crashing("antigravity", "fake_antigravity.py", ())
        self.antigravity_model()
        rec = self.rec(json.loads(self.fix_round().stdout)["run_id"])
        self.assertEqual(self.rec(rec["resumed_from"])["review"]["by"], "unknown:unknown:unknown")
        self.assertTrue(rec["agent"] == "codex" and rec["takeover"]["to"] is None, rec.get("takeover"))
        self.assertIn("not known who reviewed this job", rec["takeover"]["not_switched"])
        self.assertEqual((self.calls_of("claude"), self.calls_of("antigravity")), (1, 0))

    def test_nor_after_a_quota_stop(self):
        self.unknown_reviewer()
        rec = self.quota_in_the_fix_round()
        self.assertNotIn("quota_fallback", rec)
        self.assertIn("not known who reviewed this job", rec["quota_no_switch"]["why"])
        self.assertEqual((self.calls_of("claude"), self.calls_of("antigravity")), (1, 0))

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


@pytest.mark.parametrize("prev", [
    {"review": {"by": "unknown:unknown:unknown", "requested_by": "claude:sonnet:high"}}, {"review": {"by": None}},
    {"review": {"by": ":m:high"}}, {"review": {"by": 3}}, {"review": {}}, {"review": None}, {}, None,
    {"review": {"by": "claude:sonnet:high", "first_by": "unknown:unknown:unknown"}}])
def test_a_review_that_does_not_say_who_did_it_leaves_nobody_to_take_over(prev, tmp_path):
    from ccx import plan
    who = takeover_run.reviewers(prev)
    assert "unknown" in who
    with mock.patch("ccx.agents.others", return_value=["claude", "gemini", "antigravity"]):
        assert plan._switch_candidates(Paths(tmp_path), {}, "codex", who, True)[1] == []
        why = takeover_run.why_not(Paths(tmp_path), {}, "codex", reviewed=who)
    assert why.startswith("it is not known who reviewed this job")


@pytest.mark.parametrize("prev,expected", [
    ({}, False), ({"takeover": {"from": "codex", "to": None}}, False), ({"takeover": {"to": "claude"}}, True),
    ({"quota_fallback": {"to": "claude"}}, True), ({"capacity_recovery": [{"to": "codex:b:high", "same_vendor": True}]}, False),
    ({"capacity_recovery": [{"to": "claude:b:high", "same_vendor": False}]}, True), ({"capacity_recovery": 3}, False)])
def test_what_counts_as_the_jobs_one_switch(prev, expected):
    assert takeover_run.switched_before(prev) is expected


def test_the_model_list_is_named_when_it_is_the_reason():
    why = takeover_run.why_not(None, {}, "codex", left=[], no_task=False, tried=("codex",), reviewed=(),
                               listed={"agent": "claude", "why": "is not in security.allowed_models"})
    assert why == "claude is not in security.allowed_models"


def test_a_tool_of_the_reviewers_vendor_is_left_out(tmp_path):
    from ccx import plan
    with mock.patch("ccx.agents.others", return_value=["claude", "gemini", "antigravity"]):
        _, got, _ = plan._switch_candidates(Paths(tmp_path), {}, "codex", ("gemini",), True)
    assert got == ["claude"]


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
