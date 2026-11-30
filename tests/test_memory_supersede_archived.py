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


if __name__ == "__main__":
    unittest.main()
