"""A JSON value is not necessarily a queue event (#1447). The damage is in the file whose lines count (queue.journal)."""
import json

import pytest

from ccx import queue
from test_adapters import AdapterEnv


@pytest.mark.parametrize("row", [[], None, True, 1, "keep this text private"])
def test_non_object_is_not_replayed_or_skipped(tmp_path, row):
    queue.set_budget(tmp_path, 3)
    log = queue.journal(tmp_path)
    before = log.read_bytes() + b"\n" + json.dumps(row).encode() + b"\n"
    log.write_bytes(before)
    with pytest.raises(ValueError, match=r"\.jsonl line 4: expected"):
        queue.load(tmp_path)
    with pytest.raises(ValueError):
        queue.set_budget(tmp_path, 2, lower_only=True)
    assert log.read_bytes() == before


def test_damaged_json_is_skipped_for_display_but_not_for_lower_only(tmp_path):
    queue.set_budget(tmp_path, 3)
    log = queue.journal(tmp_path)
    before = log.read_bytes() + b'{"ev":\n{"ev":"meta","budget_usd":2}\n'
    log.write_bytes(before)
    assert queue.load(tmp_path)["budget_usd"] == 2
    with pytest.raises(ValueError):
        queue.set_budget(tmp_path, 1, lower_only=True)
    assert log.read_bytes() == before


class TestQueueShape(AdapterEnv):
    def setUp(self):
        super().setUp()
        # Keep CLI project discovery inside the fixture even when TEMP is in a linked worktree.
        project = self.work / ".ccx"
        project.mkdir(exist_ok=True)
        (project / "context.md").touch()

    def test_valid_non_objects_cannot_hide_from_lists_or_writers(self):
        queue.set_budget(self.work, 3)
        log = queue.journal(self.work)
        prefix = log.read_bytes() + b"\n"
        # Use raw JSON so the test process never has to build the integer or the nested list.
        for row, marker in (("7" * 4301, "77777777"),
                            ("[" * 1100 + '"private"' + "]" * 1100, "private"),
                            ('"private\u2028text"', "private")):
            before = prefix + row.encode() + b'\n{"ev":"meta","budget_usd":2}\n'
            for args in (("ls",), ("ls", "--long"), ("add", "new"), ("budget", "1", "--lower-only")):
                with self.subTest(kind=row[0], args=args):
                    log.write_bytes(before)
                    result = self.ccx("q", *args, env={"PYTHONINTMAXSTRDIGITS": "4300"})
                    self.assertEqual(log.read_bytes(), before)
                    self.assertEqual(result.returncode, 3)
                    self.assertNotIn(marker, result.stdout + result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    reply = json.loads(result.stdout)
                    self.assertFalse(reply["ok"])
                    self.assertIn(f"{log} line 4", reply["error"])
        self.assertEqual(self.calls(), [])

    def test_short_and_long_list_preserve_the_journal_and_omit_the_record(self):
        for title in ("First", "Second"):
            self.j("q", "add", title, "--mode", "read", "--minutes", "2")
        log = queue.journal(self.work)
        head, first, second = log.read_bytes().splitlines(keepends=True)
        before = head + first + b'["private marker"]\n' + second
        log.write_bytes(before)
        for flags in ((), ("--long",)):
            result = self.ccx("q", "ls", *flags)
            self.assertEqual(log.read_bytes(), before)
            self.assertNotIn("private marker", result.stdout + result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.returncode, 3)
            reply = json.loads(result.stdout)
            self.assertFalse(reply["ok"])
            self.assertIn(f"{log} line 3", reply["error"])
            self.assertIn("object", reply["error"])
        log.write_bytes(head + first + second)
        short = self.ccx("q", "ls")
        self.assertEqual(short.returncode, 0, short.stderr)
        self.assertIn("First", short.stdout)
        self.assertIn("Second", short.stdout)
        self.assertLess(short.stdout.index("First"), short.stdout.index("Second"))
        self.assertEqual([it["title"] for it in self.j("q", "ls", "--long")["items"]], ["First", "Second"])
        self.assertEqual(self.calls(), [])
