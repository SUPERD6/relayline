"""#1002: a board / memory log is one JSON record per line, cut at "\\n" and nowhere else.

`json.dumps(ensure_ascii=False)` leaves U+2028, U+2029 and U+0085 as they are, and `str.splitlines()` cuts a line at
each of them: a record with one of these in its text was read as two halves, neither of them JSON, so it was lost
(a damaged record). Now the readers cut only at "\\n"; a file the old readers broke up reads whole again, and
`mem compact` writes such a record back as it was. Fake data in temporary directories only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ccx import board, memory
from ccx.config import Paths, paths
from test_ccx import Env

SEPARATORS = {"U+2028": "\u2028", "U+2029": "\u2029", "U+0085": "\u0085"}


def put(f: Path, data: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def jl(rec: dict, nl: bytes = b"\n") -> bytes:
    """One record the way the writers write it (ensure_ascii=False: the separators stay as they are)."""
    return json.dumps(rec, ensure_ascii=False).encode("utf-8") + nl


def bnote(i: int, text: str = "plain") -> dict:
    return {"id": i, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": text}


def mnote(i: int, text: str = "plain note", topic: str = "api") -> dict:
    return {"seq": i, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": topic, "text": text}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)


class TestLogLines(unittest.TestCase):
    def test_cut_only_at_newline(self):
        self.assertEqual(memory.log_lines("a\u2028b\nc\u2029d\ne\u0085f"), ["a\u2028b", "c\u2029d", "e\u0085f"])

    def test_crlf_and_trailing_newline(self):
        # regression guard: this read the same before the change
        self.assertEqual(memory.log_lines('{"a": 1}\r\n{"b": 2}\r\n'), ['{"a": 1}', '{"b": 2}'])
        self.assertEqual(memory.log_lines(""), [])
        self.assertEqual(memory.log_lines("x\n\ny"), ["x", "", "y"])      # a blank line in the middle stays a line

    def test_a_cr_inside_a_line_is_not_a_cut(self):
        self.assertEqual(memory.log_lines("a\rb\nc"), ["a\rb", "c"])


class TestBoard(Base):
    def setUp(self):
        super().setUp()
        self.f = self.root / ".ccx" / "board.jsonl"

    def test_post_and_read_back_whole(self):
        for name, ch in SEPARATORS.items():
            with self.subTest(name):
                text = f"before{ch}after"
                e = board.post(self.root, "claude", "codex", text, via="claude")
                got = [x for x in board.entries(self.root) if x["id"] == e["id"]]
                self.assertEqual([x["text"] for x in got], [text])
                self.assertIn(ch.encode("utf-8"), self.f.read_bytes())      # still written as it was: no format change

    def test_a_file_the_old_reader_broke_reads_whole(self):
        put(self.f, jl(bnote(1)) + jl(bnote(2, "a\u2028b")) + jl(bnote(3)))
        self.assertEqual([(e["id"], e["text"]) for e in board.entries(self.root)],
                         [(1, "plain"), (2, "a\u2028b"), (3, "plain")])

    def test_crlf_file(self):
        # regression guard for the CRLF case: it read fine before too (only the separator inside was the fault)
        put(self.f, jl(bnote(1), b"\r\n") + jl(bnote(2, "x\u2029y"), b"\r\n") + jl(bnote(3), b"\r\n"))
        self.assertEqual([(e["id"], e["text"]) for e in board.entries(self.root)],
                         [(1, "plain"), (2, "x\u2029y"), (3, "plain")])


class TestMemory(Base):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.root)
        memory.ensure(self.p)
        self.j = memory._journal(self.p)

    def test_add_and_read_back_whole(self):
        # `add` normalises the note text and the topic (#1010); the source is written as given
        for name, ch in SEPARATORS.items():
            with self.subTest(name):
                source = f"a{ch}file"
                e = memory.add(self.p, f"note {name}", by="claude", topic=f"t{ch}opic", source=source)
                got = [x for x in memory.entries(self.p) if x["seq"] == e["seq"]]
                self.assertEqual([(x["topic"], x["source"]) for x in got], [("t opic", source)])
                self.assertIn(ch.encode("utf-8"), self.j.read_bytes())      # still written as it was: no format change

    def test_journal_archive_and_meta_with_a_separator(self):
        put(self.j, jl(mnote(1, "a\u2028b")) + jl(mnote(2, "c\u2029d")) + jl(mnote(3, "e\u0085f")))
        self.assertEqual([e["text"] for e in memory.entries(self.p)], ["a\u2028b", "c\u2029d", "e\u0085f"])
        put(self.p.memory / "journal.archive.jsonl", jl(mnote(1, "a\u2028b")) + jl(mnote(2, "c\u2029d")))
        self.assertEqual([e["seq"] for e in memory.archived_entries(self.p)], [1, 2])
        put(memory._meta(self.p), jl({"ev": "used", "seq": 1, "project": "p\u2028q"}) + jl({"ev": "used", "seq": 2}))
        self.assertEqual([e["seq"] for e in memory._meta_events(self.p)], [1, 2])

    def test_use_report_counts_a_record_with_a_separator(self):
        put(self.p.memory / "journal.archive.jsonl", jl(mnote(1, "a\u2028b")))
        put(memory._meta(self.p), jl({"ev": "used", "seq": 1, "by": "claude", "ts": "2999-01-01T00:00:00"}))
        rep = memory.use_report(self.p)
        self.assertEqual(rep["matrix"], {"codex": {"claude": 1}})         # note 1 (in the archive) was found: its writer

    def test_crlf_journal(self):
        # regression guard, like the board's CRLF test
        put(self.j, jl(mnote(1), b"\r\n") + jl(mnote(2, "x\u2028y"), b"\r\n"))
        self.assertEqual([(e["seq"], e["text"]) for e in memory.entries(self.p)], [(1, "plain note"), (2, "x\u2028y")])

    def test_compact_folds_a_record_with_a_separator_and_keeps_the_others(self):
        put(self.p.memory_index, memory.SNAPSHOT_TEMPLATE.encode("utf-8"))
        broken = b'{"seq": 3, "text": "half'      # a truly damaged line: stays in the journal as it was
        put(self.j, jl(mnote(1, "a\u2028b")) + jl(mnote(2, "c\u2029d")) + broken + b"\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            res = memory.compact(self.p)
        self.assertEqual(res["folded"], 2)                              # both whole, not four halves
        self.assertEqual(self.j.read_bytes().replace(b"\r\n", b"\n"), broken + b"\n")
        arch = (self.p.memory / "journal.archive.jsonl").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(arch, jl(mnote(1, "a\u2028b")) + jl(mnote(2, "c\u2029d")))      # written back whole
        self.assertEqual([e["text"] for e in memory.archived_entries(self.p)], ["a\u2028b", "c\u2029d"])

    def test_compact_leaves_a_whole_but_unplaced_line_with_a_separator_alone(self):
        put(self.p.memory_index, memory.SNAPSHOT_TEMPLATE.encode("utf-8"))
        odd = jl({"note": "no seq\u2028here"}, b"")                         # whole JSON, but not a note: stays as written
        put(self.j, jl(mnote(1)) + odd + b"\n")
        with contextlib.redirect_stderr(io.StringIO()):
            res = memory.compact(self.p)
        self.assertEqual(res["folded"], 1)
        self.assertEqual(self.j.read_bytes().replace(b"\r\n", b"\n"), odd + b"\n")


class TestProjectJournalTail(Base):
    """`projects._journal_tail` (the project overview) reads the same log: its last n lines are n whole records."""

    def test_last_records_with_a_separator(self):
        from ccx import projects
        f = self.root / ".ccx" / "journal.jsonl"
        put(f, jl(mnote(1, "first")) + jl(mnote(2, "a\u2028b")) + jl(mnote(3, "c\u2029d")) + jl(mnote(4, "e\u0085f")))
        self.assertEqual(projects._journal_tail(self.root, 3), ["a\u2028b", "c\u2029d", "e\u0085f"])


class TestCli(Env):
    """The real commands (a subprocess in the repo's isolated test environment)."""

    def test_board_shows_a_message_with_a_separator(self):
        for name, ch in SEPARATORS.items():
            with self.subTest(name):
                r = self.ccx("say", "--to", "codex", "--from", "claude", f"left{ch}right {name}")
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        r = self.ccx("board", "--all", "--limit", "10")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for name in SEPARATORS:
            self.assertIn(f"right {name}", r.stdout)                      # each message came back as one record

    def test_mem_show_with_a_topic_with_a_separator(self):
        r = self.ccx("mem", "add", "first note", "--topic", "a\u2028b", "--by", "claude")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        r = self.ccx("mem", "add", "second note", "--topic", "c\u0085d", "--by", "claude")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        p = paths()
        self.assertEqual([e["seq"] for e in memory.entries(p)], [1, 2])
        r = self.ccx("mem", "show")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("first note", r.stdout)
        self.assertIn("second note", r.stdout)


if __name__ == "__main__":
    unittest.main()
