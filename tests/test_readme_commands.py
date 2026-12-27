"""The README teaches one path: it names at most nine ccx commands (setup, doctor, run, show, resume, stop, undo, ui, and
demo for a look before installing). The others are in docs/advanced.md and docs/daily-use.md."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIRST_NINE = {"setup", "doctor", "run", "show", "resume", "stop", "undo", "ui", "demo"}
COMMANDS = {k.split()[0] for k in json.loads((ROOT / "tests/data/cli_surface.json").read_text(encoding="utf-8")) if k.strip()}


def named(text: str) -> set[str]:
    """The ccx commands `text` names: `ccx` and then a word that is one of them, also over a line break."""
    return set(re.findall(r"\bccx(?:\.py)?\s+([a-z][a-z-]*)", text)) & COMMANDS


class TestReadmeCommands(unittest.TestCase):
    def test_the_readme_names_the_first_nine_and_no_other(self):
        for name in ("README.md", "README.zh.md"):
            with self.subTest(name):
                self.assertEqual(named((ROOT / name).read_text(encoding="utf-8")), FIRST_NINE)

    def test_what_left_the_readme_is_still_explained(self):
        for name in ("docs/daily-use.md", "docs/daily-use.zh.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for word in ("ccx sync", "ccx uninstall", "ccx mcp add", "ccx advanced", "ccx dev", "ccx autonomy set", "ccx handoff",
                         "ccx q ls --long", "--brief-file", "chain_gap", "NOT UNDONE", "scripts/demo/joint_check.py"):
                with self.subTest(name, word=word):
                    self.assertIn(word, text)

    def test_the_finder_sees_a_command_over_a_line_break(self):
        self.assertEqual(named("`ccx\nsync` and python -m ccx run; ccx itself, ccx way"), {"sync", "run", "way"})


if __name__ == "__main__":
    unittest.main()
