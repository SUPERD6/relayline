"""#997: a board / memory log whose last line was cut in the middle of a multi-byte character must still be readable.

Before, one such byte made the whole file unreadable (`UnicodeDecodeError`), so no record could be read or added. Now
only the damaged line counts as a damaged record (skipped, like #989); the rest reads as usual, a new record can be
appended after it, and the paths that rewrite a log (`mem compact`) give every other line back unchanged.
Fake data in temporary directories only; the CLI runs in a scrubbed environment."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from ccx import board, memory
from ccx.config import Paths, paths
from test_ccx import Env

NL = os.linesep.encode()              # what a text-mode handle writes for "\n"
CUT = "写到一半".encode("utf-8")[:-1]   # the last Chinese character, one byte short
RAW = b"\xff\xfe"                      # bytes that are not UTF-8 at all


def put(f: Path, data: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def jl(rec: dict, nl: bytes = b"\n") -> bytes:
    return json.dumps(rec, ensure_ascii=False).encode("utf-8") + nl


def bnote(i: int, text: str = "好的记录") -> dict:
    return {"id": i, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": text}


def mnote(i: int, text: str = "好的笔记") -> dict:
    return {"seq": i, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "api", "text": text}


def cut_line(prefix: str) -> bytes:
    return prefix.encode("utf-8") + CUT         # no closing quote, no newline


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)


class TestBoard(Base):
    def setUp(self):
        super().setUp()
        self.f = self.root / ".ccx" / "board.jsonl"

    def test_cut_tail_only_the_cut_line_is_lost(self):
        put(self.f, jl(bnote(1)) + jl(bnote(2)) + cut_line('{"id": 3, "text": "'))
        self.assertEqual([e["id"] for e in board.entries(self.root)], [1, 2])

    def test_post_after_a_cut_tail(self):
        before = jl(bnote(1)) + cut_line('{"id": 2, "text": "')
        put(self.f, before)
        e = board.post(self.root, "claude", "codex", "新的消息", via="claude")
        self.assertEqual(e["id"], 2)
        self.assertEqual([x["text"] for x in board.entries(self.root)], ["好的记录", "新的消息"])
        self.assertTrue(self.f.read_bytes().startswith(before))      # the damaged bytes stay as they were

    def test_bad_bytes_in_the_middle_line(self):
        mid = b'{"id": 2, "text": "a' + RAW + b'b"}\n'      # valid JSON text once decoded loosely, but not UTF-8
        put(self.f, jl(bnote(1)) + mid + jl(bnote(3)))
        self.assertEqual([e["id"] for e in board.entries(self.root)], [1, 3])

    def test_only_a_half_character(self):
        put(self.f, CUT)
        self.assertEqual(board.entries(self.root), [])
        e = board.post(self.root, "claude", "codex", "hi")
        self.assertEqual([x["id"] for x in board.entries(self.root)], [e["id"]])

    def test_bom_first_line(self):
        put(self.f, b"\xef\xbb\xbf" + jl(bnote(1)) + jl(bnote(2)))
        self.assertEqual([e["id"] for e in board.entries(self.root)], [2])      # the BOM line is a damaged record

    def test_empty_file(self):
        put(self.f, b"")
        self.assertEqual(board.entries(self.root), [])


class TestMemory(Base):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.root)
        memory.ensure(self.p)
        self.j = memory._journal(self.p)

    def test_cut_tail_only_the_cut_line_is_lost(self):
        put(self.j, jl(mnote(1)) + jl(mnote(2)) + cut_line('{"seq": 3, "text": "'))
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [1, 2])

    def test_add_after_a_cut_tail(self):
        before = jl(mnote(1)) + cut_line('{"seq": 2, "text": "')
        put(self.j, before)
        e = memory.add(self.p, "新笔记", by="claude")
        self.assertEqual(e["seq"], 2)
        self.assertEqual([x["text"] for x in memory.entries(self.p)], ["好的笔记", "新笔记"])
        self.assertTrue(self.j.read_bytes().startswith(before))

    def test_bad_bytes_in_a_valid_looking_line_are_not_a_note(self):
        mid = b'{"seq": 2, "ts": "t", "by": "x", "topic": "api", "text": "a' + RAW + b'b"}\n'
        put(self.j, jl(mnote(1)) + mid + jl(mnote(3)))
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [1, 3])

    def test_only_a_half_character_and_empty_and_bom(self):
        put(self.j, CUT)
        self.assertEqual(memory.entries(self.p), [])
        put(self.j, b"")
        self.assertEqual(memory.entries(self.p), [])
        put(self.j, b"\xef\xbb\xbf" + jl(mnote(1)) + jl(mnote(2)))
        self.assertEqual([e["seq"] for e in memory.entries(self.p)], [2])

    def test_meta_and_archive_with_a_cut_tail(self):
        put(memory._meta(self.p), jl({"ev": "used", "seq": 1}) + cut_line('{"ev": "used", "project": "'))
        self.assertEqual([e["ev"] for e in memory._meta_events(self.p)], ["used"])
        put(self.p.memory / "journal.archive.jsonl", jl(mnote(1)) + cut_line('{"seq": 2, "text": "'))
        self.assertEqual([e["seq"] for e in memory.archived_entries(self.p)], [1])
        a = memory.add(self.p, "after", by="claude")["seq"]
        memory.verify(self.p, 1, by="claude")                 # needs the archive to be readable
        memory.mark_used(self.p, [a], by="claude")
        self.assertEqual([e["ev"] for e in memory._meta_events(self.p)], ["used", "verify", "used"])
        memory.use_report(self.p)                             # reads journal, meta and archive: must not raise

    def test_compact_keeps_the_cut_line_byte_for_byte(self):
        put(self.p.memory_index, memory.SNAPSHOT_TEMPLATE.encode("utf-8"))
        bad = cut_line('{"seq": 4, "text": "')
        mid = b'{"seq": 3, "ts": "t", "by": "x", "topic": "api", "text": "a' + RAW + b'b"}'
        put(self.j, jl(mnote(1)) + jl(mnote(2)) + mid + b"\n" + bad)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = memory.compact(self.p)
        self.assertEqual(res["folded"], 2)
        left = self.j.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(left, mid + b"\n" + bad + b"\n")      # only the two damaged lines stay, as they were
        self.assertIn("2 damaged memory notes were skipped", err.getvalue())
        self.assertNotIn("写", err.getvalue())                  # counts and type names only, never content
        arch = (self.p.memory / "journal.archive.jsonl").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(arch, jl(mnote(1)) + jl(mnote(2)))
        # a note added after the compact lands after the damaged lines and reads fine
        e = memory.add(self.p, "再来一条", by="claude")
        self.assertEqual([x["text"] for x in memory.entries(self.p)], ["再来一条"])
        self.assertGreaterEqual(e["seq"], 3)


class TestCli(Env):
    """The real commands (a subprocess in the repo's isolated test environment): the cut tail used to kill them."""

    def test_board_and_mem_show_with_a_cut_tail(self):
        put(self.work / ".ccx" / "board.jsonl", jl(bnote(1)) + cut_line('{"id": 2, "text": "'))
        r = self.ccx("board", "--all")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("好的记录", r.stdout)
        p = paths()
        memory.ensure(p)
        put(memory._journal(p), jl(mnote(1)) + cut_line('{"seq": 2, "text": "'))
        r = self.ccx("mem", "show")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("好的笔记", r.stdout)


if __name__ == "__main__":
    unittest.main()
