"""#1087: since Python 3.11 `json.loads` raises a plain `ValueError` (not `json.JSONDecodeError`) for an integer of
more than 4300 digits. The readers that catch only `JSONDecodeError` (`memory.loads_line` callers: board, journal,
journal archive, session archive log, use report, `improve list`; and the per-line parsers of the agents / usage
files) lost the whole file or the whole command over one such line. Now only that line counts as damaged.
Fake data in temporary directories only; the digit limit is set here, not read from the machine."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from ccx import archive, board, memory, relay_usage, usage
from ccx.agents import rollout_codex
from ccx.agents.claude import parse_claude
from ccx.agents.codex import parse_codex
from ccx.agents.dsh import parse_dsh
from ccx.agents.gemini import parse_gemini
from ccx.config import Paths, paths
from test_ccx import Env

BIG = "9" * 5000                         # more than the 4300-digit limit
BIG_LINE = '{"a": ' + BIG + "}"


def jl(rec: dict) -> str:
    return json.dumps(rec) + "\n"


def put(f: Path, text: str) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        old = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(4300)
        self.addCleanup(sys.set_int_max_str_digits, old)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root)


class TestPremise(Base):
    def test_the_line_raises_a_plain_value_error(self):
        with self.assertRaises(ValueError) as cm:
            json.loads(BIG_LINE)
        self.assertNotIsInstance(cm.exception, json.JSONDecodeError)


class TestLoadsLine(Base):
    def test_a_long_integer_is_a_damaged_line(self):
        with self.assertRaises(json.JSONDecodeError) as cm:
            memory.loads_line(BIG_LINE)
        self.assertNotIn("99999", str(cm.exception))          # the line's text is not echoed

    def test_a_readable_line_reads_as_before(self):
        self.assertEqual(memory.loads_line('{"a": 12345}'), {"a": 12345})
        with self.assertRaises(json.JSONDecodeError):
            memory.loads_line("{not json")


class TestStoredLogs(Base):
    def test_journal_entries(self):
        put(memory._journal(self.p), jl({"seq": 1, "text": "a"}) + BIG_LINE + "\n" + jl({"seq": 2, "text": "b"}))
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [1, 2])

    def test_journal_archive(self):
        put(self.p.memory / "journal.archive.jsonl",
            jl({"seq": 1, "text": "a"}) + BIG_LINE + "\n" + jl({"seq": 2, "text": "b"}))
        self.assertEqual([e["seq"] for e in memory.archived_entries(self.p)], [1, 2])

    def test_use_report_reads_the_archive_around_it(self):
        put(self.p.memory / "journal.archive.jsonl",
            jl({"seq": 1, "text": "a", "by": "x"}) + BIG_LINE + "\n" + jl({"seq": 2, "text": "b", "by": "y"}))
        # a "used" event for note 2 (written by y, after the bad line) is attributed to its writer
        put(memory._meta(self.p), jl({"ev": "used", "seq": 2, "ts": "2999-01-01T00:00:00", "by": "z"}))
        self.assertEqual(memory.use_report(self.p)["matrix"], {"y": {"z": 1}})

    def test_board_entries(self):
        put(board._file(self.root), jl({"id": 1, "text": "a"}) + BIG_LINE + "\n" + jl({"id": 2, "text": "b"}))
        self.assertEqual([e["id"] for e in board.entries(self.root)], [1, 2])

    def test_session_archive_log(self):
        put(archive._log(self.p), jl({"session": "s1"}) + BIG_LINE + "\n" + jl({"session": "s2"}))
        self.assertEqual([e["session"] for e in archive._entries(self.p)], ["s1", "s2"])

    def test_a_normal_file_reads_as_before(self):
        put(memory._journal(self.p), jl({"seq": 1, "text": "a"}) + jl({"seq": 2, "text": "b"}))
        put(board._file(self.root), jl({"id": 1}) + jl({"id": 2}))
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [1, 2])
        self.assertEqual([e["id"] for e in board.entries(self.root)], [1, 2])


class TestImproveList(Env):
    def test_list_skips_the_line_and_counts_it(self):
        self.env["PYTHONINTMAXSTRDIGITS"] = "4300"            # the subprocess: no dependence on the machine's setting
        row = lambda t: {"ts": "2026-01-01T00:00:00", "by": "user", "target": t, "problem": "p", "fix": "",
                         "status": "open"}
        put(paths().state / "improvements.jsonl",
            jl(row("first")) + BIG_LINE + "\n" + jl(row("second")))
        r = self.ccx("improve", "list")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual([x["target"] for x in json.loads(r.stdout)], ["first", "second"])
        self.assertIn("a damaged improvement was skipped", r.stderr)
        self.assertNotIn("99999", r.stdout + r.stderr)


class TestUsageFiles(Base):
    def test_claude_session_file(self):
        good = {"type": "assistant", "sessionId": "s1", "timestamp": "2026-01-01T00:00:00Z",
                "message": {"id": "m1", "model": "x", "usage": {"input_tokens": 5, "output_tokens": 1}}}
        bad = '{"type": "assistant", "usage": ' + BIG + "}\n"
        f = self.root / "s1.jsonl"
        put(f, bad + jl(good))
        msgs: dict = {}
        usage._claude_file(f, 0, set(), msgs)
        self.assertEqual(list(msgs), ["m1"])

    def test_codex_rollout_folder_feed(self):
        folder = rollout_codex.RolloutFolder("t1")
        folder.feed('{"type": "turn_context", "n": ' + BIG + "}")
        folder.feed(json.dumps({"type": "turn_context", "payload": {"model": "m1"}}))
        self.assertEqual(folder.model, "m1")

    def test_thread_activity(self):
        home = self.root / "codex"
        f = home / "sessions" / "rollout-thread1.jsonl"
        put(f, '{"type": "event_msg", "n": ' + BIG + "}\n"
            + jl({"type": "event_msg", "timestamp": "2026-01-01T00:00:00Z", "payload": {"type": "task_started"}}))
        self.assertTrue(usage.thread_activity("thread1", home=home, now=1e12)["busy"])


class TestCodexSessionFiles(Base):
    def test_codex_children_skips_the_file_with_the_line(self):
        sess = self.root / "codex" / "sessions"
        put(sess / "rollout-a.jsonl", BIG_LINE + "\n")
        meta = {"type": "session_meta", "payload": {"id": "c1", "source": {"subagent": {"thread_spawn": {"parent_thread_id": "P"}}}}}
        tok = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 10, "cached_input_tokens": 2, "output_tokens": 3}}}}
        put(sess / "rollout-b.jsonl", jl(meta) + jl(tok))
        self.assertEqual(usage.codex_children("P", 0, home=self.root / "codex"),
                         {"c1": {"input": 10, "cached": 2, "output": 3}})

    def test_codex_threads_skips_the_file_with_the_line(self):
        sess = self.root / "codex" / "sessions"
        put(sess / "rollout-a.jsonl", BIG_LINE + "\n")
        put(sess / "rollout-b.jsonl", jl({"payload": {"id": "th2", "cwd": "w", "originator": "codex_tui"}}))
        self.assertEqual([r["thread"] for r in usage.codex_threads(home=self.root / "codex")], ["th2"])


class TestRunners(Base):
    def test_first_session_id_skips_the_line(self):
        from ccx.runners import _first_session_id
        self.assertIsNone(_first_session_id("codex", BIG_LINE))
        self.assertIsNone(_first_session_id("claude", BIG_LINE))
        self.assertEqual(_first_session_id("codex", '{"type": "thread.started", "thread_id": "t1"}'), "t1")

    def test_json_from_text_treats_it_as_not_json(self):
        from ccx.cliparts import _json_from_text
        self.assertIsNone(_json_from_text(BIG_LINE))
        self.assertIsNone(_json_from_text("```json\n" + BIG_LINE + "\n```"))
        self.assertIsNone(_json_from_text("answer: " + BIG_LINE + " end"))
        self.assertEqual(_json_from_text('say {"a": 1} now'), {"a": 1})
        self.assertEqual(_json_from_text('{"a": 12345}'), {"a": 12345})

    def test_a_run_whose_stdout_has_the_line_goes_on(self):
        """execute reads stdout line by line and asks `_first_session_id` of each: before, the ValueError left the
        loop, `_stop()` killed the child and the exception left `execute`, so the run ended in a crash."""
        from ccx.cliparts import Invocation
        from ccx.runners import execute
        script = self.root / "fake_cli.py"
        script.write_text("import sys\nprint('{\"a\": ' + '9' * 5000 + '}')\n"
                          "print('{\"type\": \"thread.started\", \"thread_id\": \"t7\"}')\n"
                          "print('{\"type\": \"turn.completed\", \"usage\": {\"input_tokens\": 1}}')\n", encoding="utf-8")
        seen = []
        env = {**__import__("os").environ, "PYTHONINTMAXSTRDIGITS": "4300"}
        oc, so, _ = execute("codex", Invocation(argv=[sys.executable, str(script)], stdin="", cwd=self.root), 60, env,
                            on_session=seen.append)
        self.assertEqual(seen, ["t7"])
        self.assertEqual(oc.session_id, "t7")


class TestAgentOutput(Base):
    def test_codex(self):
        out = BIG_LINE + "\n" + jl({"type": "thread.started", "thread_id": "t9"})
        self.assertEqual(parse_codex(out, "", 0, None).session_id, "t9")

    def test_claude(self):
        out = BIG_LINE + "\n" + jl({"type": "result", "result": "ok", "session_id": "c1", "usage": {"input_tokens": 1}})
        self.assertEqual(parse_claude(out, "", 0).session_id, "c1")

    def test_claude_output_that_is_only_the_long_line(self):
        # no line parses, so the whole output is tried as one document (the fallback has its own except)
        parse_claude(BIG_LINE + "\n", "", 0)                    # no exception

    def test_dsh_and_gemini(self):
        out = BIG_LINE + "\n" + jl({"type": "session", "sessionId": "d1"})
        self.assertEqual(parse_dsh(out, "", 0).session_id, "d1")
        out = BIG_LINE + "\n" + jl({"type": "init", "session_id": "g1"})
        self.assertEqual(parse_gemini(out, "", 0).session_id, "g1")

    def test_relay_usage_child_output(self):
        out = BIG_LINE + "\n" + jl({"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 2}})
        self.assertIsNotNone(relay_usage.child_usage("codex", out))


if __name__ == "__main__":
    unittest.main()
