"""#1068: ccx's review fix round keeps the settings of the run it fixes: --no-subagents, --subagents N, --budget and
--mcp (and a `ccx batch --merge` run's fixed "no sub-agents"). Fake CLIs only.

run() is driven in this process (as test_allowlist_enforce_1059 does) so that the review can be a stub that finds one
problem and then passes, whatever the CLI: the fix round is then the only thing under test. What the sub-agent was
started with is read from the fake CLIs' call log (argv); the budget, which is no argv, from what `_spend_watch`
(the watch over a sub-agent's own sub-agents) is given.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import delegate, merge  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402

THREADS = "agents.max_concurrent_threads_per_session="


class StubReview:
    """The review of the first run finds a problem; every later review passes."""

    def __init__(self):
        self.n = 0

    def __call__(self, req, p, cfg, record, cwd, run_dir, **kw):
        self.n += 1
        if self.n == 1:
            record["review"] = {"verdict": "issues", "issues": ["[must] a.py:1 - should be 2"], "summary": "wrong value",
                                "reason": "stub", "by": "claude:haiku:low", "run_id": "stub-review"}
            record["kind"] = "review_issues"
        else:
            record["review"] = {"verdict": "pass", "issues": [], "summary": "ok", "reason": "stub",
                                "by": "claude:haiku:low", "run_id": "stub-review"}


class Base(Env):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def request(self, to="codex", **kw):
        base = dict(to=to, brief="change x to 2 in a.py", mode="write", cwd=self.work, caller="user", review="on",
                    fallback=False, escalate=False)
        base.update({"model": "gpt-6-luna", "effort": "low"} if to == "codex" else {"tier": "T2"})
        base.update(kw)
        return delegate.Request(**base)

    def drive(self, req):
        """-> (the fix round's record, the first call's argv, the fix round's argv, the budgets _spend_watch got)."""
        budgets, real = [], delegate._spend_watch

        def spy(p, cfg, cli, spec, record, since, budget=None, cwd=None):
            budgets.append(budget)
            return real(p, cfg, cli, spec, record, since, budget, cwd)

        before = len(self.calls())                  # a test may drive two runs
        env = {"FAKE_LOG": str(self.log), "FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n"}
        with mock.patch.dict(os.environ, env), mock.patch.object(delegate, "_review", StubReview()), \
                mock.patch.object(delegate, "_spend_watch", spy):
            rec = delegate.run(req, Paths(self.hub))
        self.assertEqual((rec["review_round"], rec["resumed_from"] is not None), (1, True), rec)
        calls = [c for c in self.calls()[before:] if c["argv"][:1] != ["--version"]
                 and "[ccx review" not in c.get("prompt", "")]
        self.assertEqual(len(calls), 2, [c["argv"] for c in calls])
        return rec, calls[0]["argv"], calls[1]["argv"], budgets


def disabled(argv):
    return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--disable"]


class TestFixRoundInherits(Base):
    def test_no_subagents_is_kept(self):
        rec, first, fix, _ = self.drive(self.request(allow_subagents=False, subagents="off"))
        self.assertIn("multi_agent", disabled(first))              # the first round: Codex's own sub-agents are off
        self.assertIn("multi_agent", disabled(fix))                # ... and so are they in the fix round
        self.assertIn("multi_agent_v2", disabled(fix))

    def test_subagents_count_is_kept(self):
        _, first, fix, _ = self.drive(self.request(subagents="3"))
        self.assertIn(THREADS + "3", first)
        self.assertIn(THREADS + "3", fix)

    def test_budget_is_kept(self):
        _, _, _, budgets = self.drive(self.request(budget_usd=0.37))
        self.assertEqual(budgets, [0.37, 0.37])                    # one watch per round, the same cap

    def test_mcp_is_kept(self):
        _, first, fix, _ = self.drive(self.request(to="claude", mcp=True))
        self.assertNotIn("--strict-mcp-config", first)             # --mcp: the MCP tool definitions are loaded
        self.assertNotIn("--strict-mcp-config", fix)

    def test_a_run_that_gave_none_of_them_is_unchanged(self):
        # the defaults: Codex's own sub-agents allowed, count and model its own, no per-piece cap, no MCP
        _, first, fix, budgets = self.drive(self.request())
        for argv in (first, fix):
            self.assertEqual(disabled(argv), [])
            self.assertFalse(any(a.startswith("agents.") for a in argv), argv)
        self.assertEqual(budgets, [None, None])
        _, first, fix, _ = self.drive(self.request(to="claude"))
        self.assertIn("--strict-mcp-config", first)
        self.assertIn("--strict-mcp-config", fix)

    def test_batch_merge_run_keeps_its_fixed_no_subagents_in_the_fix_round(self):
        # ccx/merge.py merged_request: allow_subagents=False, budget_usd=None, whatever the pieces asked for
        pieces = [self.request(allow_subagents=True, subagents="3", budget_usd=1.0, label=f"p{k}") for k in (1, 2)]
        m = merge.merged_request(pieces, [{}, {}])
        self.assertFalse(m.allow_subagents)
        rec, first, fix, budgets = self.drive(m)
        self.assertIn("multi_agent", disabled(first))
        self.assertIn("multi_agent", disabled(fix))
        self.assertEqual(budgets, [])                              # sub-agents off: nothing to watch, in either round


if __name__ == "__main__":
    unittest.main()
