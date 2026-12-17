"""#794: Haiku 5.5 prices a request whose prompt is over 100k tokens at 5x (#759/#790). `ccx report` (lead events) and
`recover.close_dead` (a run whose ccx process is gone) now price per request too. Hand-built transcripts only; no
real CLI is run.

Hand calculation (Haiku 5.5, per MTok: input 0.10, 1h cache write 0.10 * 2.0, read 0.01, output 0.50; the table's
unit is $ per MTok, see skills/task-routing/data/priors.toml):
  one request: 1,000 fresh + 1,000 write(1h) + 149,000 read + 2,000 out        prompt 151,000 > 100,000
  flat : 1000*0.10 + 1000*0.20 + 149000*0.01 + 2000*0.50 = 100 + 200 + 1,490 + 1,000 = 2,790 -> $0.00279
  long : x5                                                                      = 13,950 -> $0.01395
Exactly 100,000 is not over the limit: stays flat.
"""
import json
import os
import re
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, recover, report  # noqa: E402
from ccx.config import Paths, paths  # noqa: E402
from test_ccx import Env  # noqa: E402

HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-5"


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def msg(mid, model, fresh, write, read, out, sid, ts):
    return {"type": "assistant", "sessionId": sid, "timestamp": iso(ts),
            "message": {"id": mid, "model": model,
                        "usage": {"input_tokens": fresh, "cache_creation_input_tokens": write,
                                  "cache_read_input_tokens": read, "output_tokens": out,
                                  "cache_creation": {"ephemeral_1h_input_tokens": write}}}}


class TestReportLeadEvents(Env):
    def lead_ae(self, *sessions):
        d = self.home_claude / "projects" / "-work"
        d.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for i, (sid, model, parts) in enumerate(sessions):
            (d / f"{sid}.jsonl").write_text(
                "\n".join(json.dumps(msg(f"{sid}-m", model, *parts, sid, now - 60 + i)) for _ in range(2)) + "\n",
                encoding="utf-8")        # the same message twice: one request
        with mock.patch.dict(os.environ, self.env):
            p = paths()
            ev = report.collect(p, 7)["events"]
        return {e["session"]: e["ae"] for e in ev if e["role"] != "sub"}

    def test_haiku_long_request_is_5x_and_other_cases_unchanged(self):
        got = self.lead_ae(("long", HAIKU, (1000, 1000, 149000, 2000)),      # prompt 151,000
                           ("edge", HAIKU, (1000, 1000, 98000, 2000)),       # prompt exactly 100,000
                           ("short", HAIKU, (1000, 1000, 9000, 2000)),
                           ("sonnet", SONNET, (1000, 1000, 149000, 2000)))
        flat = lambda w, r: 1000 * 0.10 + w * 0.20 + r * 0.01 + 2000 * 0.50      # noqa: E731  (per MTok)
        self.assertAlmostEqual(got["long"], 5 * flat(1000, 149000) / 1e6, places=9)    # $0.01395
        self.assertAlmostEqual(got["edge"], flat(1000, 98000) / 1e6, places=9)
        self.assertAlmostEqual(got["short"], flat(1000, 9000) / 1e6, places=9)
        # sonnet has no long-prompt tier: priced as ever, from the same table
        from ccx import learn
        u = {"input_tokens": 1000, "cache_write_tokens": 1000, "cache_write_1h_tokens": 1000,
             "cached_input_tokens": 149000, "output_tokens": 2000}
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(got["sonnet"], learn.price_usd(paths(), "claude", SONNET, u))


class TestOtherVendors(Env):
    def test_codex_and_deepseek_ignore_requests(self):
        from ccx import learn
        u = {"input_tokens": 1000, "cache_write_tokens": 0, "cache_write_1h_tokens": 0,
             "cached_input_tokens": 400000, "output_tokens": 2000}      # a 400k-token request
        with mock.patch.dict(os.environ, self.env):
            p = paths()
            for agent, model in (("codex", "gpt-6.1-sol"), ("deepseek", "deepseek-flash")):
                flat = learn.price_usd(p, agent, model, u)
                self.assertIsNotNone(flat, agent)
                self.assertEqual(report._ae(p, agent, model, u, requests=[u]), flat, agent)


def _slug(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(path.resolve()))


class TestCloseDead(Env):
    def close(self, agent, model, lines, cli=None, sid="sess-794"):
        p = Paths(self.hub)
        run_id = time.strftime("%Y%m%d-%H%M%S-") + f"k794-{sid}"
        d = p.runs / run_id
        d.mkdir(parents=True)
        if lines is not None:
            proj = self.home_claude / "projects" / _slug(self.work)
            proj.mkdir(parents=True, exist_ok=True)
            (proj / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        t0 = time.time() - 30
        ledger.write_record(d, {"run_id": run_id, "to": agent, "state": "running", "attempts": [], "ts": t0,
                                "cwd": str(self.work), "session_id": sid,
                                "current": {"n": 0, "agent": agent, "cli": cli or agent, "model": model, "tier": "x",
                                            "rung": f"{agent}:{model}:low", "effort": "low", "t0": t0}})
        with mock.patch.dict(os.environ, self.env):
            rec = recover.close_dead(p, run_id, "interrupted", "interrupted", "gone", "test", attempt_kind="killed")
        return rec["attempts"][0]

    def test_haiku_long_request_in_a_killed_run_is_priced_long(self):
        now = time.time()
        a = self.close("claude", "haiku", [msg("a", HAIKU, 1000, 1000, 149000, 2000, "sess-794", now),
                                           msg("a", HAIKU, 1000, 1000, 149000, 2000, "sess-794", now)])
        self.assertEqual(a["usage"]["cached_input_tokens"], 149000)          # the usage itself is unchanged
        self.assertAlmostEqual(a["ae_usd"], 0.01395, places=6)

    def test_short_and_exactly_100k_requests_stay_flat(self):
        now = time.time()
        a = self.close("claude", "haiku", [msg("a", HAIKU, 1000, 1000, 98000, 2000, "sess-794", now)])
        self.assertAlmostEqual(a["ae_usd"], (100 + 200 + 980 + 1000) / 1e6, places=6)
        b = self.close("claude", "haiku", [msg("b", HAIKU, 1000, 1000, 9000, 2000, "sess-794", now)], sid="sess-794b")
        self.assertAlmostEqual(b["ae_usd"], (100 + 200 + 90 + 1000) / 1e6, places=6)

    def test_a_long_request_among_short_ones_only_surcharges_itself(self):
        now = time.time()
        a = self.close("claude", "haiku", [msg("s", HAIKU, 1000, 0, 9000, 500, "sess-794", now),
                                           msg("l", HAIKU, 1000, 1000, 149000, 2000, "sess-794", now)])
        short = (100 + 0 + 90 + 250) / 1e6
        long_flat = 2790 / 1e6
        self.assertAlmostEqual(a["ae_usd"], short + 5 * long_flat, places=6)

    def test_other_models_and_agents_unchanged(self):
        now = time.time()
        s = self.close("claude", "sonnet", [msg("a", SONNET, 1000, 1000, 149000, 2000, "sess-794", now)])
        from ccx import learn
        with mock.patch.dict(os.environ, self.env):
            flat = learn.price_usd(Paths(self.hub), "claude", "sonnet", s["usage"])
        self.assertEqual(s["ae_usd"], round(flat, 6))
        # no transcript at all: no usage, no price, nothing guessed
        n = self.close("claude", "haiku", None, sid="sess-none")
        self.assertEqual((n["usage"], n["ae_usd"]), ({}, None))
        # Codex / DeepSeek-style attempts never go through the Claude request lines
        c = self.close("codex", "gpt-6-luna", None, sid="sess-codex")
        self.assertEqual((c["usage"], c["ae_usd"]), ({}, None))

    def test_partial_usage_is_the_same_as_before_the_refactor(self):
        now = time.time()
        proj = self.home_claude / "projects" / _slug(self.work)
        proj.mkdir(parents=True)
        (proj / "sess-pu.jsonl").write_text(json.dumps(msg("a", HAIKU, 10, 20, 30, 40, "sess-pu", now)) + "\n",
                                            encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            u, total = recover.partial_usage("claude", "sess-pu", cwd=self.work)
            from_stdout, _ = recover.partial_usage("claude", None, stdout=json.dumps(
                msg("a", HAIKU, 1, 2, 3, 4, "x", now)) + "\n")
        self.assertEqual((u["input_tokens"], u["cache_write_tokens"], u["cached_input_tokens"], u["output_tokens"]),
                         (10, 20, 30, 40))
        self.assertIsNone(total)
        self.assertEqual(from_stdout, {})          # #818: no session to read, never the stream's placeholders


if __name__ == "__main__":
    unittest.main()
