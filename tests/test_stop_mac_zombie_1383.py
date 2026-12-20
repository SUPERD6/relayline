"""#1383: on macOS a sub-agent that ended but was not yet reaped by its parent must count as exited for `ccx stop`.

libproc only hands back the record of such a zombie when proc_pidinfo is asked for PROC_PIDTBSDINFO with a non-zero
arg (XNU bsd/kern/proc_info.c, proc_pidinfo(): `if (arg) findzomb = 1`); with arg 0 it answers ESRCH, the same
as for a process that cannot be read, and #1342's exit proof never came. The fake libproc below answers as XNU does.
"""
import os
import signal
import struct
import subprocess
import sys
import time
import unittest
from unittest import mock

from ccx import runners
from ccx import stop as stop_mod

SZOMB, SRUN = 5, 2


def _fake_libproc(pid, status, says=None):
    """A libproc whose only process is `pid` in state `status`; a zombie is found only when arg asks for it."""
    calls = []

    def proc_pidinfo(number, flavor, arg, buf, length):
        calls.append((number, flavor, arg, length))
        if number != pid or flavor != 3 or length < 136:
            return 0
        if status == SZOMB and not arg:          # proc_find() misses a zombie; proc_find_zombref() only with findzomb
            return 0
        record = bytearray(136)
        struct.pack_into("=II", record, 4, status, 0)
        struct.pack_into("=I", record, 12, pid if says is None else says)
        buf[:136] = bytes(record)
        return 136
    return mock.Mock(proc_pidinfo=mock.Mock(side_effect=proc_pidinfo)), calls


class TestMacExitProof(unittest.TestCase):
    def exited_on_mac(self, status, says=None):
        pid = 4242
        lib, calls = _fake_libproc(pid, status, says)
        with mock.patch.object(stop_mod.os, "name", "posix"), mock.patch.object(stop_mod.sys, "platform", "darwin"), \
                mock.patch.object(stop_mod.os, "kill", return_value=None), \
                mock.patch.object(stop_mod, "same_process", return_value=True), \
                mock.patch.object(runners, "_mac_lib", return_value=lib):
            return stop_mod._exited(pid, None), calls

    def test_an_unreaped_child_is_proof_of_exit(self):
        got, calls = self.exited_on_mac(SZOMB)
        self.assertTrue(got, calls)
        self.assertTrue(calls and all(arg for _, _, arg, _ in calls), "asks libproc to find zombies too")

    def test_a_running_process_is_not(self):
        self.assertFalse(self.exited_on_mac(SRUN)[0])

    def test_a_record_naming_another_process_is_not(self):
        self.assertFalse(self.exited_on_mac(SZOMB, says=4243)[0])


@unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "darwin",
                     "a zombie is read on Linux and macOS only")
class TestRealUnreapedChild(unittest.TestCase):
    def test_a_killed_child_not_yet_waited_for_has_exited(self):
        # The test process is the parent and does not wait: the child stays a zombie (Linux, macOS) until reaped below
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            os.kill(child.pid, signal.SIGKILL)
            end = time.monotonic() + 10
            while not stop_mod._exited(child.pid, None) and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(stop_mod._exited(child.pid, None))
        finally:
            child.kill()
            child.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
