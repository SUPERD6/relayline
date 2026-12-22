"""#1156: one very deeply nested JSON line in a CLI's output or in a session / log file (json.loads raises
RecursionError, which is not a ValueError) no longer stops the readers that skip a damaged line with
`except ValueError`: the line is skipped like any damaged line and the other lines are read as usual.

The deep line here is built so that it adds nothing when it does parse (an object of type "noise"): some Pythons parse
a line this deep instead of raising, and every assertion holds in both cases (the normal lines are read, nothing is
raised). Fake data and fake CLIs only."""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, Env

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import quota, quotaprobe, quota_signals, transcript, usage
from ccx.agents import _template
from ccx.agents.codex import parse_codex
from ccx.agents.dsh import parse_dsh
from ccx.agents.gemini import parse_gemini
from ccx.config import Paths, loads_deep_safe

DEPTH = 200000       # far above what any Python parses (#1033's tests use the same); in-process cases only
ENV_DEPTH = 10000    # a line a fake CLI gets through an environment variable (Windows: 32767 characters at most)
# keys that make the readers' cheap pre-filters ('"rate_limit_event"' in line, ...) let the line through to json.loads
KEYS = ("rate_limit_event", "rate_limits", "assistant", "usage", "event_msg", "token_count")


def deep_object(n):
    return '{"type": "noise", ' + ", ".join(f'"{k}": 1' for k in KEYS) + ', "x": ' + "[" * n + "]" * n + "}"


DEEP = deep_object(DEPTH)
DEEP_ENV = deep_object(ENV_DEPTH)
DEEP_ARRAY = "[" * DEPTH + "]" * DEPTH
# one fixed moment for every file time and every "now": the readers keep only the last days / hours, so a real clock
# would turn these tests red some day
TS = "2026-12-12T10:00:00Z"
NOW = datetime.fromisoformat(TS.replace("Z", "+00:00")).timestamp() + 30


def j(**kw):
    return json.dumps(kw)


def lines(*xs):
    return "\n".join(xs) + "\n"


class TestHelper(unittest.TestCase):
    def test_deep_is_a_value_error_or_parses(self):
        try:
            v = loads_deep_safe(DEEP_ARRAY)
        except ValueError:
            return                      # this Python cannot parse it: a ValueError, not a RecursionError
        self.assertIsInstance(v, list)  # this Python can

    def test_other_inputs_behave_as_json_loads(self):
        self.assertEqual(loads_deep_safe('{"a": [1, 2]}'), {"a": [1, 2]})
        self.assertIsNone(loads_deep_safe("null"))
        with self.assertRaises(ValueError):
            loads_deep_safe("{broken")


class TestRunners(unittest.TestCase):
    def test_first_session_id_deep_line_before_the_session_line(self):
        self.assertIsNone(runners._first_session_id("claude", DEEP))
        self.assertEqual(runners._first_session_id("claude", j(type="system", session_id="s-1156")), "s-1156")

    def test_first_session_id_codex(self):
        self.assertIsNone(runners._first_session_id("codex", DEEP))
        self.assertEqual(runners._first_session_id("codex", j(type="thread.started", thread_id="t-1156")), "t-1156")

    def test_json_from_text_deep_answer(self):
        for text in (DEEP, DEEP_ARRAY, "```json\n" + DEEP + "\n```"):
            v = runners._json_from_text(text)
            self.assertTrue(v is None or isinstance(v, dict), v)
        self.assertEqual(runners._json_from_text('{"status": "done"}'), {"status": "done"})


class TestAdapters(unittest.TestCase):
    RESULT = json.dumps({"status": "done"})

    def check(self, out, sid):
        self.assertTrue(out.ok, out)
        self.assertEqual(out.session_id, sid)
        self.assertEqual(out.result, {"status": "done"})

    def test_codex(self):
        for so in (lines(DEEP, j(type="thread.started", thread_id="t-1"),
                         j(type="item.completed", item={"type": "agent_message", "text": self.RESULT})),
                   lines(j(type="thread.started", thread_id="t-1"), DEEP,
                         j(type="item.completed", item={"type": "agent_message", "text": self.RESULT}))):
            self.check(parse_codex(so, "", 0, None), "t-1")

    def test_dsh(self):
        so = lines(DEEP, j(type="session", sessionId="d-1"), DEEP, j(type="final", text=self.RESULT))
        self.check(parse_dsh(so, "", 0), "d-1")

    def test_gemini(self):
        so = lines(DEEP, j(type="init", session_id="g-1"), j(type="message", role="assistant", content=self.RESULT),
                   j(type="result", status="success", stats={}))
        self.check(parse_gemini(so, "", 0), "g-1")

    def test_template(self):
        so = lines(DEEP, j(type="session", id="x-1"), j(type="final", text=self.RESULT))
        self.check(_template.parse(so, "", 0), "x-1")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1156-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.home = self.root / "codex"
        (self.home / "sessions").mkdir(parents=True)

    def rollout(self, name, *ls):
        f = self.home / "sessions" / f"rollout-{name}.jsonl"
        f.write_text(lines(*ls), encoding="utf-8", newline="")
        os.utime(f, (NOW, NOW))
        return f


class TestQuota(Base):
    LIMITS = j(timestamp=TS, payload={"rate_limits": {"primary": {"used_percent": 25, "resets_at": 1900000000,
                                                                 "window_minutes": 300}}})

    def test_codex_readings_skip_the_deep_line(self):
        self.rollout("a", DEEP, self.LIMITS)
        rows = quota.codex_readings(home=self.home, now=NOW, write_cache=False)
        self.assertEqual([(r["window"], r["used"]) for r in rows], [("primary", 0.25)])

    def test_codex_readings_deep_cache_file(self):
        self.rollout("a", self.LIMITS)
        (self.p.state / "codex-quota-cache.json").write_text(DEEP, encoding="utf-8", newline="")
        rows = quota.codex_readings(p=self.p, home=self.home, now=NOW)
        self.assertEqual([(r["window"], r["used"]) for r in rows], [("primary", 0.25)])

    def test_refresh_state_deep_file(self):
        (self.p.state / "quota-refresh.json").write_text(DEEP, encoding="utf-8", newline="")
        self.assertIsInstance(quotaprobe._refresh_state(self.p), dict)

    def test_stop_evidence(self):
        rejected = j(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": 1900000000})
        ev = quota.stop_evidence("claude", lines(DEEP, rejected), "", None)
        self.assertEqual(ev["by"], "rate_limit_event")
        self.assertEqual(ev["event"]["status"], "rejected")


class TestQuotaSignals(unittest.TestCase):
    QUOTA = j(type="error", error={"code": "usage_limit_reached"})

    def test_identify_text(self):
        self.assertEqual(quota_signals.identify(lines(DEEP, self.QUOTA))["kind"], "quota")
        self.assertEqual(quota_signals.identify(DEEP)["kind"], "unknown")

    def test_terminal_error(self):
        self.assertEqual(quota_signals.terminal_error(lines(DEEP, self.QUOTA))["kind"], "quota")
        self.assertIsNone(quota_signals.terminal_error(DEEP))


class TestUsage(Base):
    def test_claude_file(self):
        f = self.root / "s1.jsonl"
        f.write_text(lines(DEEP, j(type="assistant", sessionId="s1", timestamp=TS, message={
            "id": "m1", "model": "claude-x", "usage": {"input_tokens": 3, "output_tokens": 4}})),
            encoding="utf-8", newline="")
        msgs = {}
        usage._claude_file(f, 0.0, set(), msgs)
        self.assertEqual(list(msgs), ["m1"])
        self.assertEqual(msgs["m1"]["usage"]["output_tokens"], 4)

    def test_rollout_folder_feed(self):
        folder = usage.RolloutFolder("fallback")
        folder.feed(DEEP)
        folder.feed(j(type="session_meta", timestamp=TS, payload={"id": "abc", "timestamp": TS}))
        self.assertEqual(folder.sid, "abc")

    def test_codex_children_deep_token_count_line(self):
        meta = j(type="session_meta", payload={"id": "kid", "source": {"subagent": {"thread_spawn": {
            "parent_thread_id": "p-1"}}}})
        count = j(type="event_msg", payload={"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2}}})
        self.rollout("kid", meta, DEEP, count)
        got = usage.codex_children("p-1", 0.0, home=self.home)
        self.assertEqual(got, {"kid": {"input": 10, "cached": 4, "output": 2}})

    def test_codex_children_deep_first_line(self):
        self.rollout("kid", DEEP)
        self.assertEqual(usage.codex_children("p-1", 0.0, home=self.home), {})

    def test_codex_threads_deep_first_line(self):
        self.rollout("a-deep", DEEP)
        self.rollout("b-ok", j(type="session_meta", payload={"id": "t-ok", "cwd": "w", "originator": "tui"}))
        with mock.patch("time.time", return_value=NOW):       # codex_threads keeps the last 48 hours
            threads = usage.codex_threads(home=self.home)
        self.assertIn("t-ok", [t["thread"] for t in threads])

    def test_thread_activity(self):
        self.rollout("zz-thread", DEEP, j(type="event_msg", timestamp=TS, payload={"type": "task_started"}))
        self.assertTrue(usage.thread_activity("zz-thread", home=self.home, now=NOW)["busy"])


class TestTranscript(Base):
    def test_read_codex(self):
        f = self.root / "x.jsonl"
        f.write_text(lines(
            DEEP,
            j(type="response_item", payload={"type": "function_call", "name": "shell",
                                             "arguments": '{"x": ' + DEEP_ARRAY + "}"}),
            j(type="event_msg", payload={"type": "agent_message", "message": "all done"})),
            encoding="utf-8", newline="")
        d = transcript.read_codex(f)
        self.assertEqual(d["texts"], ["all done"])
        self.assertEqual(d["final"], "all done")

    def test_read_claude(self):
        f = self.root / "c.jsonl"
        f.write_text(lines(DEEP, j(type="assistant", message={"content": [{"type": "text", "text": "fine"}]})),
                     encoding="utf-8", newline="")
        d = transcript.read_claude(f)
        self.assertIn("fine", " ".join(d["texts"]))


# a claude that prints one deeply nested line first, before its init line, then behaves as tests/fakes/fake_claude.py
WRAP = ("import os, runpy, sys\n"
        "sys.path.insert(0, os.environ['FAKE_1156_DIR'])\n"
        "if 'stream-json' in sys.argv:\n"
        "    print(os.environ['FAKE_1156_FIRST'], flush=True)\n"
        "runpy.run_path(os.path.join(os.environ['FAKE_1156_DIR'], 'fake_claude.py'), run_name='__main__')\n")


class TestThroughRun(Env):
    """A whole `ccx run`: the deep line comes before the line that carries the session id (the case #1154's test did
    not reach), or between normal lines."""

    def event(self):
        return json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": "0.25", "resetsAt": 1900000000},
            "seven_day": {"utilization": 0.5, "resetsAt": 1900100000}}}})

    def run_claude(self, env):
        return self.ccx("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low",
                        "--no-fallback", "x", env=env)

    def test_deep_line_before_the_session_line(self):
        wrap = self.hub.parent / "fake_claude_1156.py"
        wrap.write_text(WRAP, encoding="utf-8", newline="")
        r = self.run_claude({"CCX_CLAUDE_BIN": str(wrap), "FAKE_1156_DIR": str(FAKES), "FAKE_1156_FIRST": DEEP_ENV,
                             "FAKE_RAW_LINES_CLAUDE": self.event()})
        self.assertEqual(json.loads(r.stdout)["status"], "done", (r.stdout, r.stderr))
        f = self.hub / "ccx" / "quota.jsonl"
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({x["window"]: x["used"] for x in rows}, {"five_hour": 0.25, "seven_day": 0.5})

    def test_deep_line_between_normal_lines(self):
        r = self.run_claude({"FAKE_RAW_LINES_CLAUDE": DEEP_ENV + "\n" + self.event()})
        self.assertEqual(json.loads(r.stdout)["status"], "done", (r.stdout, r.stderr))


if __name__ == "__main__":
    unittest.main()
