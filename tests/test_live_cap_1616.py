"""`--max-usd` stops a sub-agent that is working (#1616): after the request that reaches the cap, its changes and its session
kept. Fake CLIs that report one request and then go on working for a long time."""
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, Env

from ccx import livecap
from ccx.agents import NAMES, get
from ccx.config import Paths

LONG = "60"                       # what the fakes would go on for; a stopped run ends long before
CLI = {"claude": ("--to", "claude", "--model", "sonnet", "--effort", "low"),
       "codex": ("--to", "codex", "--model", "gpt-6-luna", "--effort", "low")}


class TestStopped(Env):
    def go(self, who, cap, *extra, env=None, mode="read"):
        t0 = time.monotonic()
        r = self.ccx("run", "--from", "user", *CLI[who], "--mode", mode, "--force", *(("--max-usd", cap) if cap else ()), *extra,
                     "look at a.py", env={"FAKE_STATUS": "hang", "FAKE_HANG_S": LONG, **(env or {})})
        self.took = time.monotonic() - t0
        self.err = r.stderr
        return json.loads(r.stdout)

    def record(self, out):
        return json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))

    def test_it_is_stopped_after_the_request_that_reaches_the_cap(self):
        for who, env in (("claude", {"FAKE_TRANSCRIPT_OUT": "900"}), ("codex", {})):
            with self.subTest(who):
                out = self.go(who, "0.0001", "--review", "on", env=env)
                self.assertLess(self.took, 40)
                self.assertEqual((out["ok"], out["kind"]), (False, "max_usd"))
                self.assertEqual(out["max_usd"]["stopped_before"], "rest of the attempt")
                self.assertGreaterEqual(out["max_usd"]["spent"], 0.0001)
                self.assertIn("ccx resume", out["hint"])
                rec = self.record(out)
                self.assertTrue(rec["session_id"])                      # `ccx resume` goes on in it
                self.assertEqual(len(rec["attempts"]), 1)               # no other rung, no other vendor
                self.assertGreater(rec["attempts"][0]["ae_usd"], 0)
                self.assertNotIn("verdict", rec.get("review") or {})

    def test_what_it_changed_stays_and_a_resume_goes_on_in_its_session(self):
        out = self.go("claude", "0.0001", mode="write", env={"FAKE_TRANSCRIPT_OUT": "900", "FAKE_HANG_WRITE": "half.py=x = 1\n"})
        self.assertEqual(out["kind"], "max_usd")
        self.assertEqual((self.work / "half.py").read_text(encoding="utf-8"), "x = 1\n")
        more = json.loads(self.ccx("resume", out["run_id"], "--from", "user", "--max-usd", "5", "go on").stdout)
        self.assertTrue(more["ok"], more)
        self.assertEqual(self.record(more)["session_id"], self.record(out)["session_id"])

    def test_an_ephemeral_claude_run_counts_what_its_stream_shows(self):
        out = self.go("claude", "0.0001")                               # no transcript: input and cache of the stream
        self.assertEqual(out["kind"], "max_usd")
        self.assertLess(self.took, 40)

    def test_under_the_cap_it_works_on(self):
        out = self.go("codex", "5", env={"FAKE_HANG_S": "7"})
        self.assertEqual((out["ok"], out.get("max_usd")), (True, None))
        self.assertEqual(self.err.count("--max-usd"), 0)


class TestCount(unittest.TestCase):
    """What each CLI's output or session file says so far."""

    def usage(self, cli, text):
        return livecap.so_far(cli, None, text, Path.cwd(), 0.0)

    def test_antigravity_counts_each_finished_request(self):
        # the numbers of a real run (agy 1.6.2, 2026-12-22): cache reads are not in its own total_tokens
        step = {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage": {
            "input_tokens": 35835, "output_tokens": 16303, "thinking_tokens": 15403, "cache_read_tokens": 0,
            "total_tokens": 52138}}}
        more = {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage": {
            "input_tokens": 36928, "output_tokens": 4479, "thinking_tokens": 3579, "cache_read_tokens": 35836,
            "total_tokens": 41407}}}
        first, second = (json.dumps(x) + "\n" for x in (step, more))
        self.assertEqual(sum(self.usage("antigravity", "").values()), 0)
        u = self.usage("antigravity", first + second)
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (72763, 35836, 20782))

    def test_dsh_counts_each_finished_step(self):
        step = json.dumps({"type": "status", "phase": "step_end", "usage": {
            "inputTokens": 1200, "outputTokens": 100, "cacheReadTokens": 3000}}) + "\n"
        u = self.usage("dsh", step * 2)
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (2400, 6000, 200))

    def test_every_adapter_says_where_or_that_it_cannot(self):
        self.assertEqual({n: get(n).usage_live for n in NAMES},
                         {"claude": "session", "codex": "session", "gemini": "", "dsh": "stream", "antigravity": "stream"})

    def test_the_cap_counts_what_was_spent_before(self):
        cap = livecap.Cap(1.0, 0.7, lambda u: u, lambda text: 0.1 * text.count("x"))
        cap.add("xx")
        self.assertIsNone(cap.watch())
        cap.add("x")
        self.assertEqual(cap.watch()[0], "max_usd")
        self.assertEqual(cap.total, 1.0)

    def test_the_sub_agents_own_cap_is_looked_at_as_often_as_before(self):
        cap, now, seen = livecap.Cap(1.0, 0.0, lambda u: 0.0, lambda text: {}), [0.0], []
        with mock.patch("time.monotonic", lambda: now[0]):
            watch, every = livecap.together(cap, lambda: seen.append(now[0]), 20.0)
            for _ in range(9):
                now[0] += every
                watch()
        self.assertEqual((every, seen), (livecap.EVERY, [20.0, 40.0]))
        self.assertEqual(livecap.together(None, "w", 20.0), ("w", 20.0))    # no cap: exactly as before


class TestSaidBefore(Env):
    def setUp(self):
        super().setUp()
        self.env.update({f"CCX_{n.upper()}_BIN": str(FAKES / f"fake_{n}.py") for n in ("gemini", "antigravity")})

    def test_a_cli_that_reports_only_at_its_end(self):
        args = ("--from", "user", "--to", "gemini", "--model", "flash", "--mode", "read", "--force", "--max-usd", "1", "look at a.py")
        out = json.loads(self.ccx("run", "--dry-run", *args).stdout)
        self.assertEqual(out["max_usd_late"]["agents"], ["gemini"])
        self.assertIn("30 min", out["max_usd_late"]["note"])
        r = self.ccx("run", *args)
        self.assertIn("cannot stop gemini while it works", r.stderr)
        self.assertIn("max_usd_late", json.loads(r.stdout))

    def test_a_model_without_a_price(self):
        r = self.ccx("run", "--from", "user", "--to", "antigravity", "--model", "gemini-4-hydrogen-medium", "--mode", "read", "--force",
                     "--max-usd", "1", "look at a.py")
        self.assertIn("no price for antigravity:gemini-4-hydrogen-medium", r.stderr)

    def test_nothing_is_said_without_a_cap(self):
        r = self.ccx("run", "--from", "user", "--to", "gemini", "--model", "flash", "--mode", "read", "--force", "look at a.py")
        self.assertNotIn("max-usd", r.stderr)
        self.assertNotIn("max_usd_late", r.stdout)
        self.assertNotIn("max_usd_late", (Paths(self.hub).runs / json.loads(r.stdout)["run_id"] / "run.json")
                         .read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
