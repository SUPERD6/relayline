"""tests/_own_procs.py: a clean-up ends the process the test started, not one that took its number over."""
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from _own_procs import end_own, noted, still_runs, written

from ccx.runners import group_flags, proc_start


@pytest.fixture
def child():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **group_flags())
    yield proc
    proc.kill()                                  # by its Popen handle
    proc.wait(20)


def test_only_the_process_with_the_noted_start_is_ended(child):
    start = proc_start(child.pid)
    assert start, "no start can be read here"
    end_own(child.pid, start[:-1] + str((int(start[-1]) + 1) % 10))        # the number's owner before this one
    if os.name == "nt":
        end_own(child.pid, None)                                           # nobody noted who it was
    with pytest.raises(subprocess.TimeoutExpired):
        child.wait(1)
    end_own(child.pid, start)
    child.wait(20)


def test_a_number_someone_else_has_now_is_not_the_process_that_had_it(child):
    """#2365: `ccx stop` was right that the agent had ended; the test asked for the number, which was in use again."""
    start = proc_start(child.pid)
    other = start[:-1] + str((int(start[-1]) + 1) % 10)
    assert still_runs(child.pid, start)
    assert still_runs(child.pid, None) and still_runs(child.pid, "")        # not known who it was: it counts as still there
    assert not still_runs(child.pid, other)
    assert not still_runs(None, start)
    child.kill()
    child.wait(20)
    assert not still_runs(child.pid, start)


@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_a_process_that_does_not_lead_its_group_is_ended_too():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])      # in this test run's own group
    try:
        end_own(proc.pid, proc_start(proc.pid))
        proc.wait(20)
    finally:
        proc.kill()
        proc.wait(20)


def test_a_number_written_before_its_process_began_is_not_ours(child, tmp_path):
    file = tmp_path / "pids"
    assert noted(file) == []
    file.write_text(str(child.pid), encoding="utf-8")
    assert noted(file) == [child.pid]
    os.utime(file, (1_000_000_000, 1_000_000_000))
    assert noted(file) == ([] if os.name == "nt" else [child.pid])


def test_a_file_that_cannot_be_read_yet_is_looked_at_again(tmp_path):
    """#2365: on Windows the file a new process writes its number to can be there and still refuse to be opened."""
    f = tmp_path / "pid"
    assert written(f) == ""
    f.write_text("", encoding="utf-8")
    assert written(f) == ""
    f.write_text("123\n", encoding="utf-8")
    with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "in use")):
        assert written(f) == ""
    assert written(f) == "123"
    with mock.patch.object(Path, "read_text", side_effect=OSError(5, "disk")), pytest.raises(OSError):
        written(f)
