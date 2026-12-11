"""#987: a board / memory log whose last line was cut off (no newline) must not swallow the next record.

Every place that appends to such a JSON-lines log first makes sure the file ends a line; the cut-off line itself stays
exactly as it was (the readers already skip it, #989). Fake data in temporary directories only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ccx import board, memory
from ccx.config import Paths

HALF = '{"id": 1, "te'                       # a record cut off while it was being written
GOOD = {"id": 1, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": "good"}
NOTE = {"seq": 1, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "api", "text": "good"}
NL = os.linesep.encode()                     # what a text-mode "a" handle writes for "\n"


def put(f: Path, data: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def line(rec: dict) -> bytes:
    return json.dumps(rec, ensure_ascii=False).encode("utf-8") + NL


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)


class TestBoardAppends(Base):
    def setUp(self):
        super().setUp()
        self.f = self.root / ".ccx" / "board.jsonl"

    def check_after(self, before: bytes, ids):
        """The cut-off line is still the first thing in the file, byte for byte; the new records are readable."""
        data = self.f.read_bytes()
        self.assertTrue(data.startswith(before))
        self.assertEqual([e["id"] for e in board.entries(self.root)][-len(ids):], ids)

    def test_post_after_a_cut_off_line(self):
        put(self.f, HALF.encode())
        e = board.post(self.root, "claude", "codex", "hello", via="claude")
        self.assertEqual(e["id"], 1)                       # the cut-off line has no id: nothing to count
        self.check_after(HALF.encode(), [1])
        self.assertEqual(board.entries(self.root)[0]["text"], "hello")
        self.assertEqual(self.f.read_bytes(), HALF.encode() + NL + line(e))     # exactly one newline added

    def test_post_after_a_lone_carriage_return(self):
        before = line(GOOD) + b"\r"
        put(self.f, before)
        e = board.post(self.root, "claude", "codex", "next")
        self.assertEqual(e["id"], 2)
        self.assertEqual([x["id"] for x in board.entries(self.root)], [1, 2])
        self.assertTrue(self.f.read_bytes().startswith(before))

    def test_post_after_a_good_record_then_a_cut_off_line(self):
        before = line(GOOD) + HALF.encode()
        put(self.f, before)
        e = board.post(self.root, "claude", "codex", "second")
        self.assertEqual(e["id"], 2)
        self.check_after(before, [1, 2])

    def test_post_run_after_a_cut_off_line(self):
        before = line(GOOD) + HALF.encode()
        put(self.f, before)
        e = board.post_run(self.root, {"run_id": "r1", "caller": "claude", "to": "codex", "label": "x"}, "started")
        self.assertEqual(e["id"], 2)
        self.check_after(before, [1, 2])
        self.assertEqual(board.entries(self.root)[-1]["run_id"], "r1")

    def test_sync_pull_after_a_cut_off_line(self):
        before = line(GOOD) + HALF.encode()
        put(self.f, before)
        remote = {"ts": "2026-01-02T00:00:00", "from": "codex", "via": "codex", "to": "all", "thread": "t9",
                  "text": "from afar"}
        body = "<!-- ccx:board host=other id=7 -->\n" + json.dumps(remote)

        def gh(args, **kw):
            out = {"issue list": "[]", "issue create": "https://example.test/o/r/issues/5"}
            for k, v in out.items():
                if args[:2] == k.split():
                    return mock.Mock(returncode=0, stdout=v, stderr="")
            return mock.Mock(returncode=0, stdout=body, stderr="")          # the issue's comments

        with mock.patch.object(board, "check_repo"), mock.patch.object(board.ghpriv, "gh", gh), \
                mock.patch.object(board.ghpriv, "comment"):
            r = board.sync(self.root, "o/r", "me", force=True)
        self.assertEqual(r["pulled"], 1)
        self.check_after(before, [1, 2])
        self.assertEqual(board.entries(self.root)[-1]["text"], "from afar")

    def test_plain_cases_write_exactly_one_line(self):
        for name, before in (("missing", None), ("empty", b""), ("newline", line(GOOD)),
                             ("crlf", json.dumps(GOOD).encode() + b"\r\n")):
            with self.subTest(name):
                if self.f.exists():
                    self.f.unlink()
                if before is not None:
                    put(self.f, before)
                e = board.post(self.root, "claude", "codex", "next")
                self.assertEqual(self.f.read_bytes(), (before or b"") + line(e))


class TestMemoryAppends(Base):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.root)
        memory.ensure(self.p)
        self.j = memory._journal(self.p)

    def test_add_after_a_cut_off_line(self):
        put(self.j, b'{"seq": 1, "ts')
        e = memory.add(self.p, "new note", by="claude")
        self.assertEqual(e["seq"], 1)
        self.assertEqual([x["text"] for x in memory.entries(self.p)], ["new note"])
        self.assertEqual(self.j.read_bytes(), b'{"seq": 1, "ts' + NL + line(e))     # exactly one newline added

    def test_add_after_a_lone_carriage_return(self):
        before = line(NOTE) + b"\r"
        put(self.j, before)
        e = memory.add(self.p, "new note", by="claude")
        self.assertEqual(e["seq"], 2)
        self.assertEqual([x["seq"] for x in memory.entries(self.p)], [1, 2])
        self.assertTrue(self.j.read_bytes().startswith(before))

    def test_add_after_a_good_record_then_a_cut_off_line(self):
        before = line(NOTE) + b'{"seq": 2, "t'
        put(self.j, before)
        e = memory.add(self.p, "new note", by="claude")
        self.assertEqual(e["seq"], 2)
        self.assertEqual([x["seq"] for x in memory.entries(self.p)], [1, 2])
        self.assertTrue(self.j.read_bytes().startswith(before))

    def test_verify_and_mark_used_after_a_cut_off_line(self):
        a = memory.add(self.p, "a note", by="claude")["seq"]
        meta = memory._meta(self.p)
        put(meta, b'{"ev": "verify", "se')
        memory.verify(self.p, a, by="claude")
        memory.mark_used(self.p, [a], by="claude")
        data = meta.read_bytes()
        self.assertTrue(data.startswith(b'{"ev": "verify", "se'))
        self.assertEqual([ev["ev"] for ev in memory._meta_events(self.p)], ["verify", "used"])

    def test_compact_into_an_archive_with_a_cut_off_line(self):
        arch = self.p.memory / "journal.archive.jsonl"
        put(arch, line(NOTE) + b'{"seq": 2, "t')
        memory.add(self.p, "later note", by="claude")
        memory.compact(self.p)
        self.assertTrue(arch.read_bytes().startswith(line(NOTE) + b'{"seq": 2, "t'))
        self.assertEqual([e["text"] for e in memory.archived_entries(self.p)], ["good", "later note"])

    def test_plain_cases_write_exactly_one_line(self):
        for name, before in (("missing", None), ("empty", b""), ("newline", line(NOTE)),
                             ("crlf", json.dumps(NOTE).encode() + b"\r\n")):
            with self.subTest(name):
                if before is None:
                    self.j.unlink()
                else:
                    put(self.j, before)
                e = memory.add(self.p, f"note {name}", by="claude")
                self.assertEqual(self.j.read_bytes(), (before or b"") + line(e))


if __name__ == "__main__":
    unittest.main()
