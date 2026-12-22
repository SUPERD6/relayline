"""#1037 (first part): one very deeply nested JSON line in a run's output, in a Codex session file, or a quota cache
file whose top level is a list, no longer stops `ccx run` (timeout evidence), the usage read-back of a killed run,
the credential guard's refusal count, or `quota.codex_readings`.

Same shape as test_deep_nested_1156: the deep line is an object of type "noise", so it adds nothing when this Python
does parse it; every assertion holds whether the Python parses a line this deep or refuses it (RecursionError).
Fake data and fake CLIs only."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pytest
from test_ccx import FAKES, Env

from ccx import runners  # noqa: F401  first: ccx.runners and ccx.agents import each other
from ccx import credential_guard, ledger, quota, recover
from ccx.agents import sessions_claude
from ccx.config import Paths
from ccx.timeouts import last_assistant_message

DEPTH = 200000       # far above what any Python parses; in-process cases
RUN_DEPTH = 100000   # a line the fake CLI prints itself (FAKE_TIMEOUT_DEEP)
# the keys that let each reader's cheap pre-filter pass the line on to the JSON parser
KEYS = ("usage", "assistant", "token_count", "token_usage_record", "command_execution")
TS = "2026-12-12T10:00:00Z"
NOW = 1796000000.0   # fixed: readers keep only the last days, a real clock would turn these red some day


def deep_object(n):
    return '{"type": "noise", ' + ", ".join(f'"{k}": 1' for k in KEYS) + ', "x": ' + "[" * n + "]" * n + "}"


DEEP = deep_object(DEPTH)


def j(**kw):
    return json.dumps(kw)


def lines(*xs):
    return "\n".join(xs) + "\n"


class TestTimeoutsMessage(unittest.TestCase):
    def test_codex_message_after_a_deep_line(self):
        msg = j(type="item.completed", item={"type": "agent_message", "text": "Partial result: kept"})
        self.assertEqual(last_assistant_message("codex", lines(DEEP, msg)), "Partial result: kept")
        self.assertEqual(last_assistant_message("codex", lines(msg, DEEP)), "Partial result: kept")

    def test_claude_message_between_deep_lines(self):
        msg = j(type="assistant", message={"content": [{"type": "text", "text": "Partial result: kept"}]})
        self.assertEqual(last_assistant_message("claude", lines(DEEP, msg, DEEP)), "Partial result: kept")

    def test_only_a_deep_line_is_unknown(self):
        self.assertIsNone(last_assistant_message("codex", lines(DEEP)))


class TestRecoverUsage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1037-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "codex"
        (self.home / "sessions").mkdir(parents=True)

    def test_claude_usage_skips_the_deep_line(self):
        ok = j(type="assistant", message={"id": "m1", "usage": {"input_tokens": 7, "output_tokens": 3}})
        u = sessions_claude._claude_usage(lines(DEEP, ok).splitlines())
        self.assertEqual((u["input_tokens"], u["output_tokens"]), (7, 3))

    def test_claude_usage_of_a_stream_with_only_a_deep_line(self):
        u = sessions_claude._claude_usage(lines(DEEP).splitlines())
        self.assertFalse(any(u.values()))

    def test_lines_that_are_not_objects_are_skipped(self):
        ok = j(type="assistant", message={"id": "m1", "usage": {"input_tokens": 7, "output_tokens": 3}})
        u = sessions_claude._claude_usage(['["usage", "assistant"]', '"usage assistant"', ok])
        self.assertEqual((u["input_tokens"], u["output_tokens"]), (7, 3))
        rec = j(type="token_usage_record", timestamp=TS, payload={"usage": {"input_tokens": 5, "output_tokens": 1}})
        (self.home / "sessions" / "rollout-x-sid1037b.jsonl").write_text(
            lines('["token_usage_record", "token_count"]', rec), encoding="utf-8", newline="")
        spent, _ = recover._codex_attempt("sid1037b", 0.0, self.home)
        self.assertEqual(spent, {"input": 5, "cached": 0, "output": 1})

    def test_codex_attempt_skips_the_deep_line(self):
        rec = j(type="token_usage_record", timestamp=TS, payload={"usage": {
            "input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3}})
        (self.home / "sessions" / "rollout-x-sid1037.jsonl").write_text(
            lines(DEEP, rec), encoding="utf-8", newline="")
        spent, total = recover._codex_attempt("sid1037", 0.0, self.home)
        self.assertEqual(spent, {"input": 10, "cached": 4, "output": 3})
        self.assertIsNone(total)


class TestCredentialGuardDenials(unittest.TestCase):
    def test_codex_denials_counted_around_a_deep_line(self):
        denied = j(type="item.completed", item={"type": "command_execution", "exit_code": 1,
                                                "aggregated_output": "Permission denied"})
        self.assertEqual(credential_guard.observed_denials("codex", lines(DEEP, denied, DEEP, denied), None),
                         {"access_denied_commands": 2})

    def test_only_a_deep_line_counts_nothing(self):
        self.assertEqual(credential_guard.observed_denials("codex", lines(DEEP), None),
                         {"access_denied_commands": 0})


class TestQuotaCacheShape(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ccx-1037-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root / "hub")
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.home = self.root / "codex"
        (self.home / "sessions").mkdir(parents=True)
        f = self.home / "sessions" / "rollout-a.jsonl"
        f.write_text(lines(j(timestamp=TS, payload={"rate_limits": {"primary": {
            "used_percent": 25, "resets_at": 1900000000, "window_minutes": 300}}})), encoding="utf-8", newline="")
        os.utime(f, (NOW, NOW))

    def readings(self):
        rows = quota.codex_readings(p=self.p, home=self.home, now=NOW + 30)
        return [(r["window"], r["used"]) for r in rows]

    def test_cache_file_that_is_a_list(self):
        for text in ("[]", '["a", 1]', "null", "3", '"text"'):
            with self.subTest(text=text):
                (self.p.state / "codex-quota-cache.json").write_text(text, encoding="utf-8", newline="")
                self.assertEqual(self.readings(), [("primary", 0.25)])

    def test_a_list_cache_is_replaced_when_there_are_new_readings(self):
        cf = self.p.state / "codex-quota-cache.json"
        cf.write_text("[]", encoding="utf-8", newline="")
        self.readings()
        self.assertIsInstance(json.loads(cf.read_text(encoding="utf-8")), dict)

    def test_cache_entry_with_a_bad_shape(self):
        f = self.home / "sessions" / "rollout-a.jsonl"
        for entry in (5, [1], [NOW, 1], [NOW, f.stat().st_size, "x"], {"a": 1}, "abc", None):
            with self.subTest(entry=entry):
                (self.p.state / "codex-quota-cache.json").write_text(
                    json.dumps({str(f): entry}), encoding="utf-8", newline="")
                self.assertEqual(self.readings(), [("primary", 0.25)])


@pytest.mark.serial
class TestThroughRun(Env):
    """A whole `ccx run` that times out while its CLI printed one very deep line after its last message."""

    def setUp(self):
        super().setUp()
        for args in (("init", "-q"), ("config", "user.name", "test"), ("config", "user.email", "test@example.com")):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        for name, body in (("a.py", "x = 1\n"), ("delete.txt", "remove me\n"), (".gitignore", ".ccx/\n")):
            (self.work / name).write_text(body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "a.py", "delete.txt", ".gitignore"], cwd=self.work, check=True,
                       capture_output=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=self.work, check=True, capture_output=True)
        for key, value in (("defaults.timeout_sec", "1"), ("worktree.fetch", "false")):
            r = self.ccx("config", "set", key, value)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def timed_out(self, agent):
        r = self.ccx("run", "--from", "user", "--to", agent, "--tier", "T1", "--mode", "write", "--review", "off",
                     "--no-escalate", "--no-fallback", "--no-ab", "edit a.py",
                     env={f"CCX_{agent.upper()}_BIN": str(FAKES / "fake_timeout.py"),
                          "FAKE_TIMEOUT_DEEP": str(RUN_DEPTH)})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        record = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((out["kind"], out["ok"], out["status"]), ("timeout", False, "error"))
        self.assertEqual(record["attempts"][-1]["kind"], "timeout")       # the attempt is in the record
        rows = [x for x in ledger.rows(Paths(self.hub)) if x.get("run_id") == out["run_id"] and not x.get("type")]
        self.assertEqual(len(rows), 1)                                    # and its one ledger row was written
        self.assertTrue(out["timeout_context"]["last_assistant_message"].startswith("Partial result:"))
        self.assertEqual(out["timeout_context"], record["attempts"][-1]["timeout_context"])
        return out, record

    def test_timeout_with_a_deep_line_codex(self):
        self.timed_out("codex")

    def test_timeout_with_a_deep_line_claude(self):
        # Claude's killed attempt has no usage line: its usage is read back from the stream, deep line included
        self.timed_out("claude")


if __name__ == "__main__":
    unittest.main()
