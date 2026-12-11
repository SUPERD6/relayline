"""#991: `compact` writes the snapshot's `seq` as the highest number the journal has handed out, also when the line
with that number is one it leaves in the journal (a note without words, say). Otherwise a hand edit that removes that
line lets `add` hand the same numbers out again, and a session whose cursor is already past them never sees the new
notes in `delta`. Fake data in temporary directories only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ccx import memory
from ccx.config import Paths


def note(seq: int, text: str, topic: str = "t") -> str:
    return json.dumps({"seq": seq, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": topic, "text": text},
                      ensure_ascii=False)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Paths(Path(tmp.name).resolve())
        memory.ensure(self.p)

    def write_journal(self, *lines: str) -> None:
        (self.p.memory / "journal.jsonl").write_bytes("".join(ln + "\n" for ln in lines).encode("utf-8"))

    def journal_bytes(self) -> bytes:
        return (self.p.memory / "journal.jsonl").read_bytes().replace(b"\r\n", b"\n")     # Windows text mode

    def compact(self) -> dict:
        with contextlib.redirect_stderr(io.StringIO()):
            return memory.compact(self.p)


class TestHeaderCountsLeftLines(Base):
    def test_issue_steps(self):
        bad = json.dumps({"seq": 5, "topic": "t"})                     # no text: stays in the journal
        self.write_journal(note(1, "first"), bad)
        memory._save_cursors(self.p, {"claude": 5})                    # a session that has already seen up to #5
        self.assertEqual(memory.load_cursors(self.p), {"claude": 5})
        self.assertEqual(self.compact()["seq"], 5)
        self.assertEqual(memory.snapshot_seq(self.p), 5)
        self.assertEqual(self.journal_bytes(), (bad + "\n").encode("utf-8"))
        self.write_journal()                                           # the line is removed by hand
        new = memory.add(self.p, "second", by="codex", topic="t")
        self.assertEqual(new["seq"], 6)
        with contextlib.redirect_stderr(io.StringIO()):
            seen = memory.delta(self.p, "claude", advance=False)
        self.assertEqual([e["text"] for e in seen], ["second"])

    def test_left_seq_not_an_int_does_not_raise_it(self):
        for label, line in [
            ("string", json.dumps({"seq": "9", "topic": "t"})),
            ("bool", json.dumps({"seq": True, "topic": "t"})),
            ("float", json.dumps({"seq": 9.0, "topic": "t"})),
            ("missing", json.dumps({"topic": "t"})),
            ("null", json.dumps({"seq": None, "topic": "t"})),
            ("not an object", json.dumps([9, 9])),
            ("not json", "{\"seq\": 9"),
            ("words not a string", json.dumps({"seq": 9, "topic": "t", "text": 5})),   # int seq: counts, see below
        ]:
            with self.subTest(label):
                self.setUp()
                self.write_journal(note(1, "first"), line)
                seq = self.compact()["seq"]
                if label == "words not a string":
                    self.assertEqual(seq, 9)       # a whole-looking line with an int seq is placed: it counts
                else:
                    self.assertEqual(seq, 1)
                self.assertEqual(memory.snapshot_seq(self.p), seq)


    def test_left_line_with_padding_around_json_counts(self):
        """`entries` (so `_last_seq`) strips a line before it parses it; so does the seq read from a left line."""
        for label, pad in [("NBSP", "\u00a0"), ("VT", "\x0b"), ("FF", "\x0c")]:
            with self.subTest(label):
                self.setUp()
                line = pad + json.dumps({"seq": 5, "topic": "t"}) + pad
                self.write_journal(note(1, "first"), line)
                self.assertEqual(memory._last_seq(self.p), 5)       # the number is handed out as taken
                self.assertEqual(self.compact()["seq"], 5)
                self.assertEqual(memory.snapshot_seq(self.p), 5)
                self.assertEqual(self.journal_bytes(), (line + "\n").encode("utf-8"))   # left as written

    def test_left_seq_below_folded_max_changes_nothing(self):
        self.write_journal(note(1, "a"), note(7, "b"), json.dumps({"seq": 3, "topic": "t"}))
        self.assertEqual(self.compact()["seq"], 7)

    def test_several_left_lines_take_the_largest(self):
        self.write_journal(note(1, "a"), json.dumps({"seq": 4, "topic": "t"}), json.dumps({"seq": 12}),
                           json.dumps({"seq": 8, "topic": "t"}), json.dumps({"seq": "99"}))
        self.assertEqual(self.compact()["seq"], 12)
        self.assertEqual(memory.snapshot_seq(self.p), 12)

    def test_second_compact_is_stable(self):
        self.write_journal(note(1, "a"), json.dumps({"seq": 6, "topic": "t"}))
        self.assertEqual(self.compact()["seq"], 6)
        snap, jour = self.p.memory_index.read_bytes(), self.journal_bytes()
        self.compact()                                  # nothing to fold: nothing moves
        self.assertEqual((self.p.memory_index.read_bytes(), self.journal_bytes()), (snap, jour))
        memory.add(self.p, "b", by="codex", topic="t")           # one more note: #7, header never back
        self.assertEqual(self.compact()["seq"], 7)
        self.assertEqual(self.compact()["seq"], 7)

    def test_no_left_lines_bytes_unchanged(self):
        self.write_journal(note(1, "alpha", "x"), note(2, "beta", "y"))
        head = memory.SNAPSHOT_TEMPLATE
        result = self.compact()
        self.assertEqual(result["seq"], 2)
        snap = self.p.memory_index.read_text(encoding="utf-8")
        expected = (head.rstrip() + "\n\n" + "<!-- ccx:notes begin seq=2 -->\n" + memory.NOTES_TITLE
                    + "\n\n### x\n- alpha\n### y\n- beta\n" + memory.NOTES_END + "\n")
        self.assertEqual(snap, expected)
        self.assertEqual(self.journal_bytes(), b"")
        arch = (self.p.memory / "journal.archive.jsonl").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(arch, (note(1, "alpha", "x") + "\n" + note(2, "beta", "y") + "\n").encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
