"""Run only by test_empty_env_2182.py, with synthetic settings in a fresh process."""
import os
import subprocess
import tempfile
from unittest import mock

import b3_capture
from test_ccx import Env


def check_child():
    # No env= here: the native environment, not Python's cached dictionary, is what went missing.
    git = subprocess.run(["git", "config", "--get", "ccxtest.optional"], cwd=tempfile.gettempdir(),
                         capture_output=True, text=True)
    assert git.returncode == 0 and git.stdout == "\n"
    assert os.environ["CCX_RESTORE_TEST"] == "saved"
    assert "TEST_ADDED" not in os.environ


def test_full_disk_setup():
    from test_full_disk_1876 import ANSWER, TestFullDisk
    case = TestFullDisk()
    case.setUp()
    try:
        check_child()  # before teardown has a chance to restore the empty setting
        assert os.environ["FAKE_SUMMARY"] == ANSWER
        assert os.environ["FAKE_WRITE"] == "b.py=y = 1\n"
    finally:
        case.tearDown()


def test_env_teardown():
    check_child()
    case = Env()
    case.setUp()
    try:
        del os.environ["GIT_CONFIG_VALUE_0"]
        del os.environ["CCX_RESTORE_TEST"]
        os.environ["TEST_ADDED"] = "remove me"
    finally:
        case.tearDown()
    check_child()


def test_capture_cleanup():
    b3_capture.capture("codex", "read", env_extra={"TEST_ADDED": "remove me"})
    check_child()


_patch_finished = False


def test_change_then_put_back():
    global _patch_finished
    # The next test's check exercises pytest's cleanup between two tests in this private probe.
    with mock.patch.dict(os.environ, {"TEST_ADDED": "remove me"}):
        pass  # patch.dict restores the dictionary by clearing and updating it
    _patch_finished = True


def test_after_pytest_cleanup():
    assert _patch_finished, "test_change_then_put_back must run before the cleanup check"
    check_child()
