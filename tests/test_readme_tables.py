"""Every table in README.md and README.zh.md has the same number of columns in each row as its header
(a missing or extra `|` once broke the More table, #689)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cells(line: str) -> int:
    body = line.strip()
    # a `|` inside a code span or escaped as \| is not a column separator
    body = re.sub(r"`[^`]*`", "", body)
    body = body.replace(chr(92) + "|", "")
    return len(body.strip("|").split("|"))


class ReadmeTables(unittest.TestCase):
    def check(self, name: str) -> None:
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
        header = None
        in_fence = False
        for i, line in enumerate(lines, 1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
            if in_fence:
                continue
            if line.startswith("|"):
                if header is None:
                    header = (i, cells(line))
                elif cells(line) != header[1]:
                    self.fail(f"{name}:{i} has {cells(line)} columns, header at line {header[0]} has {header[1]}")
            else:
                header = None

    def test_en(self):
        self.check("README.md")

    def test_zh(self):
        self.check("README.zh.md")


if __name__ == "__main__":
    unittest.main()
