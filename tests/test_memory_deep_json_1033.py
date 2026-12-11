"""#1033: a journal line that is JSON nested very deep makes `json.loads` raise RecursionError, not JSONDecodeError.
It has to be a damaged line like any other: skipped, left in the file as written, no command fails. Fake data in
temporary directories only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ccx import memory
from ccx.config import Paths

# The default recursion limit is 1000 and the C scanner of 3.12/3.13 stops far below 200000 levels, so this depth
# raises RecursionError on 3.11-3.13 alike. It is a short line (400 KB) and fails fast.
DEEP = "[" * 200000 + "]" * 200000


def note(seq: int, text: str) -> str:
    return json.dumps({"seq": seq, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "t", "text": text})


class TestDeepJsonLine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Paths(Path(tmp.name).resolve())
        memory.ensure(self.p)
        self.journal = self.p.memory / "journal.jsonl"
        self.write(note(1, "first"), DEEP, note(2, "second"))

    def write(self, *lines: str) -> None:
        self.journal.write_bytes("".join(ln + "\n" for ln in lines).encode("utf-8"))

    def test_premise_json_loads_raises_recursion_error(self):
        with self.assertRaises(RecursionError):
            json.loads(DEEP)

    def test_loads_line_raises_decode_error(self):
        with self.assertRaises(json.JSONDecodeError):
            memory.loads_line(DEEP)

    def test_entries_skip_the_line(self):
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [1, 2])

    def test_add_and_delta(self):
        new = memory.add(self.p, "third", by="codex", topic="t")
        self.assertEqual(new["seq"], 3)
        with contextlib.redirect_stderr(io.StringIO()):
            seen = memory.delta(self.p, "claude", advance=False)
        self.assertEqual([e["text"] for e in seen], ["first", "second", "third"])

    def test_meta_and_archive_lines(self):
        (self.p.memory / "journal-meta.jsonl").write_bytes((DEEP + "\n").encode("utf-8"))
        (self.p.memory / "journal.archive.jsonl").write_bytes((DEEP + "\n" + note(7, "old") + "\n").encode("utf-8"))
        self.assertEqual(memory._meta_events(self.p), [])
        self.assertEqual([e["seq"] for e in memory.archived_entries(self.p)], [7])
        self.assertEqual(memory._left_seqs([DEEP, note(9, "x")]), [9])

    def test_compact_leaves_the_line_as_written(self):
        with contextlib.redirect_stderr(io.StringIO()):
            out = memory.compact(self.p)
        self.assertEqual(out["folded"], 2)
        left = self.journal.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(left, (DEEP + "\n").encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
