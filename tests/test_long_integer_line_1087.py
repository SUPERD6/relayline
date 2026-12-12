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

    def test_premise_the_line_raises_a_plain_value_error(self):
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
        self.assertIsInstance(memory.use_report(self.p), dict)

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
        folder = usage.RolloutFolder("t1")
        folder.feed('{"type": "turn_context", "n": ' + BIG + "}")
        folder.feed(json.dumps({"type": "turn_context", "payload": {"model": "m1"}}))
        self.assertEqual(folder.model, "m1")

    def test_thread_activity(self):
        home = self.root / "codex"
        f = home / "sessions" / "rollout-thread1.jsonl"
        put(f, '{"type": "event_msg", "n": ' + BIG + "}\n"
            + jl({"type": "event_msg", "timestamp": "2026-01-01T00:00:00Z", "payload": {"type": "task_started"}}))
        self.assertTrue(usage.thread_activity("thread1", home=home, now=1e12)["busy"])


class TestAgentOutput(Base):
    def test_codex(self):
        out = BIG_LINE + "\n" + jl({"type": "thread.started", "thread_id": "t9"})
        self.assertEqual(parse_codex(out, "", 0, None).session_id, "t9")

    def test_claude(self):
        out = BIG_LINE + "\n" + jl({"type": "result", "result": "ok", "usage": {"input_tokens": 1}})
        parse_claude(out, "", 0)                    # no exception

    def test_dsh_and_gemini(self):
        out = BIG_LINE + "\n" + jl({"type": "session", "id": "d1"})
        parse_dsh(out, "", 0)
        parse_gemini(out, "", 0)

    def test_relay_usage_child_output(self):
        out = BIG_LINE + "\n" + jl({"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 2}})
        self.assertIsNotNone(relay_usage.child_usage("codex", out))


if __name__ == "__main__":
    unittest.main()
