"""A JSON value is not necessarily a queue event (#1447)."""
import json

import pytest

from ccx import queue
from test_adapters import AdapterEnv


@pytest.mark.parametrize("row", [[], None, True, 1, "keep this text private"])
def test_non_object_is_not_replayed_or_skipped(tmp_path, row):
    queue.set_budget(tmp_path, 3)
    log = queue.qdir(tmp_path) / "queue.jsonl"
    before = log.read_bytes() + b"\n" + json.dumps(row).encode() + b"\n"
    log.write_bytes(before)
    with pytest.raises(ValueError, match=r"queue\.jsonl line 3"):
        queue.load(tmp_path)
    with pytest.raises(ValueError):
        queue.set_budget(tmp_path, 2, lower_only=True)
    assert log.read_bytes() == before


class TestQueueShape(AdapterEnv):
    def test_short_and_long_list_preserve_the_journal_and_omit_the_record(self):
        for title in ("First", "Second"):
            self.j("q", "add", title, "--mode", "read", "--minutes", "2")
        log = queue.qdir(self.work) / "queue.jsonl"
        first, second = log.read_bytes().splitlines(keepends=True)
        before = first + b'["private marker"]\n' + second
        log.write_bytes(before)
        for flags in ((), ("--long",)):
            result = self.ccx("q", "ls", *flags)
            self.assertEqual(log.read_bytes(), before)
            self.assertNotIn("private marker", result.stdout + result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.returncode, 3)
            reply = json.loads(result.stdout)
            self.assertFalse(reply["ok"])
            self.assertIn("queue.jsonl line 2", reply["error"])
            self.assertIn("object", reply["error"])
        log.write_bytes(first + second)
        self.assertIn("First", self.ccx("q", "ls").stdout)
        self.assertEqual([it["title"] for it in self.j("q", "ls", "--long")["items"]], ["First", "Second"])
        self.assertEqual(self.calls(), [])
