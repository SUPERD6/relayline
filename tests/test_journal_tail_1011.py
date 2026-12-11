"""#1011: `projects._journal_tail` takes the last n records, not the last n of the file's first part."""
import json
import tempfile
import unittest
from pathlib import Path

from ccx import projects


def rec(i: int, text: str) -> bytes:
    e = {"seq": i, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "api", "text": text}
    return json.dumps(e, ensure_ascii=False).encode("utf-8") + b"\n"


class TestJournalTail(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.f = self.root / ".ccx" / "journal.jsonl"
        self.f.parent.mkdir(parents=True)

    def put(self, data: bytes):
        self.f.write_bytes(data)

    def test_big_log_gives_the_end(self):
        self.put(b"".join(rec(i, f"note {i}") for i in range(1, 201)))
        self.assertGreater(self.f.stat().st_size, 2000)
        self.assertEqual(projects._journal_tail(self.root, 3, limit=2000), ["note 198", "note 199", "note 200"])

    def test_cut_inside_a_multibyte_character(self):
        data = b"".join(rec(i, "记录" * 5 + str(i)) for i in range(1, 101))
        self.put(data)
        want = ["记录" * 5 + str(i) for i in (98, 99, 100)]
        # every cut position, so some land inside a 3-byte character and some on a record start
        for limit in range(len(rec(100, "记录" * 5 + "100")) * 3, len(rec(100, "记录" * 5 + "100")) * 5):
            with self.subTest(limit=limit):
                self.assertEqual(projects._journal_tail(self.root, 3, limit=limit), want)

    def test_cut_right_after_a_newline_keeps_that_record(self):
        last = rec(3, "three")
        self.put(rec(1, "one") + rec(2, "two") + last)
        self.assertEqual(projects._journal_tail(self.root, 5, limit=len(last)), ["three"])

    def test_last_record_longer_than_limit_gives_nothing(self):
        self.put(rec(1, "one") + rec(2, "x" * 500))
        self.assertEqual(projects._journal_tail(self.root, 3, limit=100), [])

    def test_big_file_with_crlf(self):
        self.put(b"".join(rec(i, f"note {i}")[:-1] + b"\r\n" for i in range(1, 201)))
        self.assertEqual(projects._journal_tail(self.root, 3, limit=2000), ["note 198", "note 199", "note 200"])

    def test_small_file_unchanged(self):
        self.put(rec(1, "one") + rec(2, "two") + rec(3, "three") + rec(4, "four"))
        self.assertEqual(projects._journal_tail(self.root, 3), ["two", "three", "four"])
        self.assertEqual(projects._journal_tail(self.root, 3, limit=10 ** 6), ["two", "three", "four"])

    def test_missing_file(self):
        self.f.unlink(missing_ok=True)
        self.assertEqual(projects._journal_tail(self.root), [])
        self.assertEqual(projects._journal_tail(self.root, 3, limit=10), [])


if __name__ == "__main__":
    unittest.main()
