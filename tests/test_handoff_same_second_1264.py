"""#1264: two handoffs written in the same second keep the order they were written in. Their names carry whole seconds,
so `claude-to-codex` used to sort before an earlier `codex-to-claude`, and "the previous handoff" was the wrong one."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _own_sleep import own_sleep  # noqa: E402
from ccx import project  # noqa: E402


class Clock:
    """time.strftime and time.sleep of ccx.project: a second passes only by sleeping (`runs=False`: never)."""
    def __init__(self, runs=True):
        self.at, self.runs = 10.0, runs

    def strftime(self, fmt, *a):
        return f"2026-12-17T01:00:{int(self.at):02d}" if "T" in fmt else "2026-12-17"

    def sleep(self, seconds):
        if self.runs:
            self.at += seconds


class SameSecond(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        project.init(self.root)

    def write(self, clock, *pairs):
        with mock.patch.object(project.time, "strftime", clock.strftime), \
                mock.patch.object(project.time, "sleep", own_sleep(clock.sleep)):
            return [Path(project.handoff(self.root, by, to, f"- note {n}")["handoff"]).name
                    for n, (by, to) in enumerate(pairs)]

    def in_order(self):
        return [f.name for f in sorted((self.root / ".ccx" / "handoffs").glob("*.md"), key=project._order)]

    def test_there_and_back_in_one_second(self):
        names = self.write(Clock(), ("codex", "claude"), ("claude", "codex"), ("codex", "claude"))
        self.assertEqual(self.in_order(), names)

    def test_the_same_pair_does_not_wait(self):
        clock = Clock()
        names = self.write(clock, ("codex", "claude"), ("codex", "claude"))
        self.assertEqual(clock.at, 10.0)
        self.assertEqual(self.in_order(), names)
        self.assertTrue(names[1].endswith("-2.md"), names)

    def test_a_clock_that_stands_still_does_not_hold_it_back(self):
        names = self.write(Clock(runs=False), ("codex", "claude"), ("claude", "codex"))
        self.assertEqual(len(set(names)), 2)


if __name__ == "__main__":
    unittest.main()
