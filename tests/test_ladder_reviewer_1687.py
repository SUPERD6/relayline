"""#1687: DeepSeek's ladder goes on on Claude. In a fix round that must not be the Claude that reviewed the job (it
would write the fix it asked for), nor any other vendor when it is not known who reviewed. Fake CLIs only."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import takeover_run  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402
from test_ccx import FAKES  # noqa: E402

# one program for both, as in real life: DeepSeek is Claude Code with another address. Its second call is the fix round
WRAPPER = '''import json, os, runpy, sys, time
from pathlib import Path
real = "--version" not in sys.argv and any(a in sys.argv for a in ("-p", "--print"))
if real and "deepseek" in os.environ.get("ANTHROPIC_BASE_URL", ""):
    log = Path(os.environ["DS_LOG"])
    n = int(log.read_text()) + 1 if log.exists() else 1
    log.write_text(str(n))
    if n == 1 and os.environ.get("DS_OTHER_JOB"):        # meanwhile another job uses up what is left of today's money
        with open(os.environ["DS_OTHER_JOB"], "a", encoding="utf-8") as f:
            f.write(json.dumps({{"run_id": "20261201-000000-0ther", "ts": time.time(), "to": "deepseek", "ok": True,
                                "ae_by_agent": {{"deepseek": 5.0}}}}) + "\\n")
    if n > 1 and os.environ["DS_FIX"] == "crash":
        sys.stdin.buffer.read()
        os._exit(9)
    if n > 1:
        os.environ["FAKE_STATUS_CLAUDE"] = os.environ["DS_FIX"]
        os.environ["FAKE_WRITE"] = "a.py=x = 200"        # another size: Python then compiles it again
sys.argv[0] = {fake!r}
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name="__main__")
'''


class TestFixRound(AdapterEnv):
    def setUp(self):
        super().setUp()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        wrapper = self.work.parent / "claude_or_deepseek.py"
        wrapper.write_text(WRAPPER.format(fake=str(FAKES / "fake_claude.py")), encoding="utf-8")
        self.env.update(CCX_CLAUDE_BIN=str(wrapper), DS_LOG=str(self.work.parent / "ds.log"),
                        DEEPSEEK_API_KEY="sk-test", FAKE_REVIEW="issues,pass", FAKE_WRITE="a.py=x = 1", DS_FIX="done")

    def go(self, *args, reviewer="claude", **env):
        r = self.ccx("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "max",
                     "--mode", "write", "--no-worktree", "--reviewer", reviewer, *args, "write a.py",
                     env={**self.env, **env})
        out = json.loads(r.stdout)
        return out, self.rec(out["run_id"])

    def wrote(self):
        """Who was asked to write, in order: the calls that are no review."""
        return ["deepseek" if "deepseek" in (c.get("base_url") or "") else c.get("agent", "claude")
                for c in self.calls() if "--version" not in c["argv"] and "[ccx review" not in c["prompt"]]

    def stays_with_deepseek(self, how):
        out, rec = self.go(DS_FIX=how)
        self.assertTrue(self.rec(rec["resumed_from"])["review"]["by"].startswith("claude:"), rec)
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"deepseek"})
        self.assertEqual(set(self.wrote()), {"deepseek"})
        self.assertIn("left out of the plan (claude reviewed this job)", " ".join(out["rung_why"]["changes"]))
        self.assertIn("claude:", " ".join(out["rung_why"]["changes"]))
        return rec

    def test_the_claude_that_reviewed_does_not_go_on_after_a_crash(self):
        self.stays_with_deepseek("crash")

    def test_nor_when_deepseek_is_blocked(self):
        self.stays_with_deepseek("blocked")

    def test_nor_when_deepseek_says_it_failed(self):
        self.assertEqual(self.stays_with_deepseek("failed")["result"]["status"], "failed")

    def test_nor_after_a_failed_check(self):
        check = "python -c \"import a, sys; sys.exit(a.x == 200)\""
        _, rec = self.go("--check", check)
        self.assertTrue(rec["review_round"], rec)
        self.assertIs(rec["check"]["passed"], False, rec["check"])
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"deepseek"})
        self.assertNotIn("claude", self.wrote())

    def test_nobody_else_goes_on_when_the_reviewer_is_not_known(self):
        site = self.work.parent / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import ccx.writers as r\nr._returning_reviewer = lambda result: None\n", encoding="utf-8")
        out, rec = self.go(DS_FIX="blocked", PYTHONPATH=os.pathsep.join([os.environ["PYTHONPATH"], str(site), str(FAKES.parents[1])]))
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"deepseek"})
        self.assertIn("it is not known who reviewed this job", " ".join(out["rung_why"]["changes"]))

    def test_claude_goes_on_when_another_vendor_reviewed(self):
        out, rec = self.go(reviewer="codex", DS_FIX="blocked", FAKE_SUMMARY="REVIEW: issues")
        self.assertTrue(self.rec(rec["resumed_from"])["review"]["by"].startswith("codex:"), rec)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["deepseek", "claude"], out)
        self.assertNotIn("changes", rec["rung_why"])

    def test_a_first_run_climbs_as_before(self):
        out, rec = self.go(FAKE_BLOCK_MODELS="deepseek-flash", FAKE_REVIEW="pass")
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["deepseek", "claude"], out)

    def ledger(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        return str(self.hub / "ccx" / "ledger.jsonl")

    def test_no_rung_left_keeps_the_finished_run_and_its_issues(self):
        """DeepSeek's budget for today is used up after the first run and only the reviewer's rung is left: no fix round."""
        out, rec = self.go(DS_OTHER_JOB=self.ledger())
        self.assertEqual((rec["kind"], rec["review"]["verdict"]), ("review_issues", "issues"), out)
        self.assertIn("budget is used up", out["fix_round_not_started"])
        self.assertIn("left out of the plan (claude reviewed this job)", out["fix_round_not_started"])
        from ccx.commands.records import _fix_may_start
        self.assertTrue(_fix_may_start({**rec, "fix_round_not_started": None}))
        self.assertFalse(_fix_may_start(rec))                       # `ccx show --wait` and the MCP job end at once
        shown = self.ccx("show", rec["run_id"])
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("fix_round_not_started", json.loads(shown.stdout))
        self.assertNotIn("fix_round", json.loads(shown.stdout))
        self.assertEqual(self.wrote(), ["deepseek"])
        self.assertEqual(len(list((self.hub / "ccx" / "runs").iterdir())), 2)          # the run and its review

    def test_a_fix_round_that_starts_on_another_agent_is_told_the_task(self):
        """Codex reviewed and DeepSeek's budget for today is used up, so Claude starts the fix round: not in DeepSeek's session."""
        _, rec = self.go(reviewer="codex", FAKE_SUMMARY="REVIEW: issues", DS_OTHER_JOB=self.ledger())
        self.assertTrue(rec["review_round"], rec)
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"claude"})
        call = next(c for c in self.calls() if c["prompt"] and c.get("agent", "claude") == "claude" and not c.get("base_url") and "[ccx review" not in c["prompt"])
        self.assertNotIn("--resume", call["argv"])
        self.assertIn("write a.py", call["prompt"])
        self.assertIn("What is left to do (an independent review asked for it)", call["prompt"])

    def test_nor_when_what_is_left_is_not_installed(self):
        """Codex reviewed, so Claude might go on, but its program is not on this machine (#1658)."""
        site = self.work.parent / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import ccx.delegate as d\nreal = d.not_installed\n"
            "d.not_installed = lambda cfg, a: 'no program' if a == 'claude' else real(cfg, a)\n", encoding="utf-8")
        out, rec = self.go(reviewer="codex", FAKE_SUMMARY="REVIEW: issues", DS_OTHER_JOB=self.ledger(),
                           PYTHONPATH=os.pathsep.join([os.environ["PYTHONPATH"], str(site), str(FAKES.parents[1])]))
        self.assertEqual((rec["kind"], rec["review"]["verdict"]), ("review_issues", "issues"), out)
        self.assertIn("is not installed: no program", out["fix_round_not_started"])
        self.assertEqual(self.wrote(), ["deepseek"])


@pytest.mark.parametrize("agent,reviewed,may", [
    ("claude", ("claude",), False), ("claude", ("codex",), True), ("claude", ("codex", "claude"), False),
    ("claude", ("unknown",), False), ("claude", (), True), ("deepseek-codex", ("claude",), True),
    ("deepseek", ("deepseek",), True), ("deepseek", ("unknown",), True)])
def test_who_may_climb(agent, reviewed, may):
    from ccx.config import Paths, load_config
    cfg = load_config(Paths(Path(__file__).parent / "no-such-hub"))
    assert takeover_run.may_climb(agent, "deepseek", reviewed, cfg) is may


def test_what_claude_wrote_after_climbing_stays_with_claude(tmp_path, monkeypatch):
    """DeepSeek was blocked, Claude did the work, another Claude session reviewed it (nobody else is installed). `to` is
    still deepseek in the fix round, but Claude is the writer: it fixes its own work, as before."""
    from ccx.config import Paths, load_config
    from ccx.delegate import Request, first_plan
    from ccx.plan import NoRungLeft
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKES / "fake_claude.py"))
    p = Paths(tmp_path)
    cfg = load_config(p)

    def rungs(writer, reviewed):
        req = Request(to="deepseek", model="sonnet", effort="high", mode="write", brief="fix it", resume_run="r1",
                      review_round=1, route={"ladder": ["claude:sonnet:high"]}, fix_writer=writer, reviewed_by=reviewed)
        return [x["rung"] for x in first_plan(req, p, cfg, 1)[0]]

    for reviewed in (("claude",), ("unknown",), ("codex",)):
        assert "claude:sonnet:high" in rungs("claude", reviewed), reviewed
    with pytest.raises(NoRungLeft, match="claude reviewed this job"):
        rungs("deepseek", ("claude",))
