"""#1589: `ui-actions.jsonl` has one writer. A line is plain ASCII (a lone surrogate from a damaged name can be written
too) and reads back as what was given."""
import json
import tempfile
import unittest
from pathlib import Path

from ccx import uiactions
from ccx.config import Paths


class TestNote(unittest.TestCase):
    def test_a_line_is_ascii_and_reads_back(self):
        with tempfile.TemporaryDirectory() as hub:
            p, rows = Paths(Path(hub)), [{"thread": "登录页"}, {"thread": "\udc80"}]
            for row in rows:
                uiactions.note(p, row)
            lines = (p.state / "ui-actions.jsonl").read_bytes().splitlines()
            self.assertTrue(all(line.isascii() for line in lines), lines)
            self.assertEqual([json.loads(line) for line in lines], rows)


if __name__ == "__main__":
    unittest.main()
