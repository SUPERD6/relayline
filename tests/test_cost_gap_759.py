"""#759: ccx showed ~$0.10 for a run whose CLI reported ~$0.52. Cause: Haiku 5.5 charges 5x on every line for a request
whose prompt is over 100k tokens, and ccx priced the 490k-token cache write at the flat (<=100k) rate. Hand-built
event streams only; no real CLI is run.

Hand calculation for the stream below (Haiku 5.5, per MTok; platform.claude.com pricing page, checked 2026-12-01):
  one request: 3,000 fresh + 490,000 cache write (1h) + 12,000 output; prompt 493,000 > 100,000 -> long tier
  flat   : 3000*0.10 + 490000*0.10*2.0 + 12000*0.50 = 300 + 98,000 + 6,000      = 104,300 -> $0.1043  (the old figure)
  long   : the same lines at 5x                                                    = 521,500 -> $0.5215  (CLI total)
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import delegate, learn, reqstats  # noqa: E402
from ccx.agents.claude import parse_claude  # noqa: E402
from ccx.agents.codex import parse_codex  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


def assistant(mid, fresh, write, read, out, w1h=None, **extra):
    cc = {"ephemeral_1h_input_tokens": write if w1h is None else w1h, "ephemeral_5m_input_tokens": 0}
    return {"type": "assistant", "session_id": "s1",
            "message": {"id": mid, "model": "claude-haiku-5-5",
                        "usage": {"input_tokens": fresh, "cache_creation_input_tokens": write,
                                  "cache_read_input_tokens": read, "output_tokens": out, "cache_creation": cc}}, **extra}


def result(fresh, write, read, out, cost=None, w1h=None):
    ev = {"type": "result", "subtype": "success", "is_error": False, "session_id": "s1",
          "result": '{"status": "done"}', "structured_output": {"status": "done"},
          "usage": {"input_tokens": fresh, "cache_creation_input_tokens": write, "cache_read_input_tokens": read,
                    "output_tokens": out,
                    "cache_creation": {"ephemeral_1h_input_tokens": write if w1h is None else w1h,
                                       "ephemeral_5m_input_tokens": 0}}}
    if cost is not None:
        ev["total_cost_usd"] = cost
    return ev


def stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


# the issue's shape: one 493k-token request (write-heavy, tools loaded by --mcp), CLI says $0.5215
BIG = stream(assistant("m1", 3000, 490000, 0, 12000), assistant("m1", 3000, 490000, 0, 12000),
             result(3000, 490000, 0, 12000, cost=0.5215))
BIG_NO_COST = stream(assistant("m1", 3000, 490000, 0, 12000), result(3000, 490000, 0, 12000))


class TestHaikuLongPrompt(Env):
    def price(self, stdout, requests=True):
        oc = parse_claude(stdout, "", 0)
        reqs = reqstats.claude_request_usages(stdout.splitlines()) if requests else None
        return oc, learn.price_usd(Paths(self.hub), "claude", "haiku", oc.usage, requests=reqs)

    def test_old_flat_price_reproduces_the_issue_figure(self):
        oc, flat = self.price(BIG, requests=False)
        self.assertAlmostEqual(flat, 0.1043, places=4)           # "cost=~$0.10"
        self.assertAlmostEqual(oc.cost_usd, 0.5215, places=4)    # what the CLI said

    def test_a_long_request_is_priced_at_the_long_tier(self):
        oc, est = self.price(BIG)
        self.assertAlmostEqual(est, 0.5215, places=4)
        self.assertLess(abs(est - oc.cost_usd) / oc.cost_usd, 0.01)

    def test_works_without_a_self_reported_cost(self):
        oc, est = self.price(BIG_NO_COST)
        self.assertIsNone(oc.cost_usd)
        self.assertAlmostEqual(est, 0.5215, places=4)             # the estimate carries it alone

    def test_a_short_request_keeps_the_flat_price(self):
        s = stream(assistant("m1", 50, 9000, 4000, 300, w1h=9000), result(50, 9000, 4000, 300, cost=0.0))
        oc, est = self.price(s)
        _, flat = self.price(s, requests=False)
        self.assertEqual(est, flat)

    def test_only_the_long_request_of_a_run_pays_the_surcharge(self):
        s = stream(assistant("m1", 10, 20000, 0, 100), assistant("m2", 10, 300, 150000, 200),
                   result(10, 20300, 150000, 200))
        reqs = reqstats.claude_request_usages(s.splitlines())
        self.assertEqual(len(reqs), 2)
        total = {"input_tokens": 20, "cache_write_tokens": 20300, "cache_write_1h_tokens": 20300,
                 "cached_input_tokens": 150000, "output_tokens": 300}
        p = Paths(self.hub)
        flat = learn.price_usd(p, "claude", "haiku", total)
        got = learn.price_usd(p, "claude", "haiku", total, requests=reqs)
        # m2 (150,310 prompt tokens) at 5x: 10*0.1 + 300*0.1*2 + 150000*0.01 + 200*0.5 = 1,661 -> +4*1,661 = 6,644
        self.assertAlmostEqual(got - flat, 6644 / 1e6, places=9)

    def test_other_models_and_vendors_are_priced_as_before(self):
        p = Paths(self.hub)
        usage = {"input_tokens": 3000, "cache_write_tokens": 490000, "cache_write_1h_tokens": 490000,
                 "cached_input_tokens": 0, "output_tokens": 12000}
        reqs = [usage]                                      # a 493k request, but no tier in these price entries
        for agent, model in (("claude", "sonnet"), ("claude", "opus"), ("codex", "gpt-6.1-sol"),
                             ("deepseek", "deepseek-flash")):
            self.assertEqual(learn.price_usd(p, agent, model, usage),
                             learn.price_usd(p, agent, model, usage, requests=reqs), (agent, model))


class TestCliCostSuffix(unittest.TestCase):
    def rec(self, *pairs, **extra):
        return {"run_id": "r", "ok": True, "kind": "ok", "attempts": [{"ae_usd": a, "cost_usd": c} for a, c in pairs],
                **extra}

    def test_the_cli_figure_is_appended_when_it_shows_differently(self):
        self.assertIn("cost=~$0.1043 (cli $0.5215)", delegate.recap(self.rec((0.1043, 0.5215)), {}))

    def test_nothing_is_appended_when_they_show_the_same_or_the_cli_reported_none(self):
        for pairs in (((0.52151, 0.52153),), ((0.5, None),), ()):
            line = delegate.recap(self.rec(*pairs), {})
            self.assertNotIn("(cli", line, pairs)

    def test_the_cli_figure_is_kept_when_ccx_has_no_estimate(self):
        rec = {"run_id": "r", "ok": True, "kind": "ok",
               "attempts": [{"started_at": "t", "ae_usd": None, "cost_usd": 0.5, "usage": {}}]}
        self.assertIn("cost=unknown (cli $0.5000)", delegate.recap(rec, {}))

    def test_codex_reports_no_dollar_figure_so_nothing_is_appended(self):
        oc = parse_codex(stream({"type": "turn.completed",
                                 "usage": {"input_tokens": 1000, "cached_input_tokens": 500, "output_tokens": 50}}),
                         "", 0, None)
        self.assertIsNone(oc.cost_usd)
        self.assertNotIn("(cli", delegate.recap(self.rec((0.01, oc.cost_usd)), {}))

    def test_a_fix_round_chain_total_gets_no_suffix(self):
        line = delegate.recap(self.rec((0.1, 0.5), cost_chain={"ae_usd": 0.3, "runs": ["a", "b"]}), {})
        self.assertNotIn("(cli", line)


class TestLongPromptEndToEnd(Env):
    """The wiring in delegate.py: a Claude attempt's `ae_usd` is priced per request from its own stream."""

    def test_run_json_carries_the_long_prompt_price(self):
        import subprocess
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        r = self.ccx("run", "--to", "claude", "--model", "haiku", "--effort", "low", "--mode", "write",
                     "--no-fallback", "change x to 2 in a.py",
                     env={"FAKE_LONG_PROMPT": "1", "FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n"})
        self.assertIn(r.returncode, (0, 1, 2), r.stderr)
        res = json.loads(r.stdout)
        rec = json.loads((Paths(self.hub).runs / res["run_id"] / "run.json").read_text(encoding="utf-8"))
        att = rec["attempts"][0]
        # 3,000 fresh + 490,000 1h cache write + 12,000 output, one request of 493,000 tokens: every line at 5x
        self.assertAlmostEqual(att["ae_usd"], 0.5215, places=4)       # the flat rate would have given 0.1043
        self.assertEqual(att["cost_usd"], 0.0123)                      # the fake CLI's own number, kept as is
        self.assertIn("(cli $0.0123)", res["recap"])          # the recap's total also holds the (cheap) review


if __name__ == "__main__":
    unittest.main()
