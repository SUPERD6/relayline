"""tests/_own_procs.py: a clean-up ends the process the test started, not one that took its number over."""
import os
import subprocess
import sys

import pytest
from _own_procs import end_own, noted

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
