"""Physical queue log record boundaries (#1446). Synthetic tasks only."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx import queue

NL = b"\n"                          # on Windows too: the queue is written as bytes


def journal(root):
    return queue.qdir(root) / "queue.jsonl"


def fresh(root):
    source = Path(__file__).resolve().parents[1]
    cmd = """import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ccx import queue
print(json.dumps(queue.load(Path.cwd())["items"]))
"""
    return json.loads(subprocess.check_output(
        [sys.executable, "-B", "-I", "-S", "-c", cmd, str(source)], cwd=root, timeout=20))


@pytest.mark.parametrize("tail", [b"\n", b"\r\n", b"", b'\n{"ev":"upda'])
def test_next_add_is_readable_without_rewriting_old_bytes(tmp_path, tail):
    queue.add(tmp_path, "One", "Keep me")
    log = journal(tmp_path)
    old = log.read_bytes().rstrip(b"\r\n") + tail
    log.write_bytes(old)
    assert queue.add(tmp_path, "Two", "Keep me too")["id"] == "q2"
    assert [(k, v["title"]) for k, v in fresh(tmp_path).items()] == [("q1", "One"), ("q2", "Two")]
    after = log.read_bytes()
    boundary = old if old.endswith(b"\n") else old + NL
    assert after.startswith(boundary + b"{")
    assert json.loads(after[len(boundary):])["id"] == "q2"


def test_empty_journal_has_no_leading_blank(tmp_path):
    log = journal(tmp_path)
    log.parent.mkdir(parents=True)
    log.touch()
    queue.add(tmp_path, "One", "First")
    assert log.read_bytes().startswith(b"{") and list(fresh(tmp_path)) == ["q1"]


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_text_preserves_physical_records_for_both_readers(tmp_path, separator):
    title = "index" + separator + "end"
    queue.add(tmp_path, title, "First")
    queue.set_budget(tmp_path, 2)
    assert fresh(tmp_path)["q1"]["title"] == title
    assert queue.current_budget(tmp_path) == 2


def test_rejected_batch_does_not_even_append_the_separator(tmp_path):
    queue.add(tmp_path, "One", "First")
    log = journal(tmp_path)
    old = log.read_bytes().rstrip(b"\r\n")
    log.write_bytes(old)

    def refuse():
        raise RuntimeError("refused")

    events = [{"ev": "update", "id": "q1", "status": "doing"},
              {"ev": "update", "id": "q1", "status": "done"}]
    with queue._lock(tmp_path):
        with pytest.raises(RuntimeError, match="refused"):
            queue._append_many(tmp_path, events, check=refuse)
        assert log.read_bytes() == old
        with patch("ccx.queue.os.fsync", wraps=os.fsync) as sync:
            queue._append_many(tmp_path, events)
            assert sync.call_count == 2                                 # one write to each of the two files
    assert log.read_bytes().startswith(old + NL + b"{")
    assert fresh(tmp_path)["q1"]["status"] == "done"


def test_a_malformed_record_still_prevents_a_strict_read(tmp_path):
    queue.set_budget(tmp_path, 2)
    log = queue.journal(tmp_path)
    with log.open("ab") as out:
        out.write(b'{"ev":"meta"\n')
    before = log.read_bytes()
    with pytest.raises(ValueError):
        queue.set_budget(tmp_path, 1, lower_only=True)
    assert log.read_bytes() == before
