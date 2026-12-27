"""A program that never reads its task: a long one does not fit into the pipe, and the time limit and `ccx stop` count then too."""
import os
import sys
import threading
import time

import pytest

from ccx.cliparts import Invocation
from ccx.runners import execute

LONG = "do the task\n" * 200_000          # more than any system's pipe holds


def run(tmp_path, timeout, code="import time; time.sleep(60)", stop=None):
    got, began = [], time.monotonic()
    inv = Invocation(argv=[sys.executable, "-c", code], stdin=LONG, cwd=tmp_path)
    t = threading.Thread(target=lambda: got.append(execute("claude", inv, timeout, dict(os.environ), stop_file=stop)), daemon=True)
    t.start()
    t.join(30)
    assert got, "still waiting for the program to read its task"
    return got[0], time.monotonic() - began


def test_the_time_limit_counts(tmp_path):
    (oc, _, _), took = run(tmp_path, 2)
    assert (oc.ok, oc.kind) == (False, "timeout"), oc.error
    assert took < 25


def test_stop_counts(tmp_path):
    stop = tmp_path / "stop"
    threading.Timer(1.5, lambda: stop.write_text("", encoding="utf-8")).start()
    (oc, _, _), took = run(tmp_path, 300, stop=stop)
    assert oc.kind == "user_stopped", oc.error
    assert took < 25


def test_a_task_that_cannot_be_written_ends_at_once(tmp_path):
    inv = Invocation(argv=[sys.executable, "-c", "import time; time.sleep(60)"], stdin="\udcff", cwd=tmp_path)
    began = time.monotonic()
    with pytest.raises(UnicodeEncodeError):
        execute("claude", inv, 50, dict(os.environ))
    assert time.monotonic() - began < 25


def test_one_that_answers_before_it_reads_is_read(tmp_path):
    (_, out, _), _ = run(tmp_path, 60, "import sys; print('x' * 300_000); print(len(sys.stdin.read()))")
    first, second = out.split()
    assert (len(first), int(second)) == (300_000, len(LONG))
