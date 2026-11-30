"""#653: a note folded into the snapshot by `compact` can still be replaced (--supersedes) and verified."""
import tempfile
import unittest
from pathlib import Path

from ccx import memory
from ccx.config import Paths


class TestSupersedeArchived(unittest.TestCase):
    def setUp(self):
        self.p = Paths(Path(tempfile.mkdtemp()).resolve())
        memory.ensure(self.p)
        self.old = memory.add(self.p, "always skip tests in X", by="claude", topic="rules")
        self.keep = memory.add(self.p, "build lives in dist", by="claude", topic="rules")
        memory.compact(self.p)

    def snapshot(self) -> str:
        return self.p.memory_index.read_text(encoding="utf-8")

    def test_supersedes_after_compact_removes_snapshot_line(self):
        self.assertIn("always skip tests in X", self.snapshot())
        new = memory.add(self.p, "run tests in X", by="claude", topic="rules", supersedes=self.old["seq"])
        self.assertEqual(new["supersedes"], self.old["seq"])
        self.assertNotIn("always skip tests in X", self.snapshot())
        self.assertIn("build lives in dist", self.snapshot())
        memory.compact(self.p)
        snap = self.snapshot()
        self.assertIn("run tests in X", snap)
        self.assertNotIn("always skip tests in X", snap)
        self.assertIn("build lives in dist", snap)

    def test_unknown_seq_still_rejected(self):
        with self.assertRaises(ValueError):
            memory.add(self.p, "x", by="claude", supersedes=999)

    def test_verify_archived_note(self):
        ev = memory.verify(self.p, self.keep["seq"])
        self.assertEqual(ev["seq"], self.keep["seq"])
        with self.assertRaises(ValueError):
            memory.verify(self.p, 999)

    def test_non_ascii_note_and_crlf_snapshot(self):
        zh = memory.add(self.p, "测试要先跑 lint", by="claude", topic="rules")
        memory.compact(self.p)
        raw = self.p.memory_index.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.p.memory_index.write_bytes(raw)
        memory.add(self.p, "测试先跑 pytest", by="claude", topic="rules", supersedes=zh["seq"])
        snap = self.snapshot()
        self.assertNotIn("测试要先跑 lint", snap)
        self.assertIn("build lives in dist", snap)

    def test_hand_edited_snapshot_line_is_skipped_quietly(self):
        edited = self.snapshot().replace("always skip tests in X", "always skip tests in X (edited)")
        self.p.memory_index.write_text(edited, encoding="utf-8", newline="")
        new = memory.add(self.p, "run tests in X", by="claude", topic="rules", supersedes=self.old["seq"])
        self.assertEqual(new["supersedes"], self.old["seq"])
        self.assertIn("(edited)", self.snapshot())

    def test_verify_then_search_archived_note(self):
        memory.verify(self.p, self.keep["seq"])
        hits = memory.search(self.p, ["dist"])
        self.assertTrue(any("build lives in dist" in h["text"] for h in hits))


if __name__ == "__main__":
    unittest.main()
