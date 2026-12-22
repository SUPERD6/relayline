"""#904: `ccx doctor` starts Node once, with no files, to learn whether it can really read zstd (fake Node only)."""
import os
import sys
import time
from pathlib import Path

import pytest

from ccx import context_share, zstdlines

ROOT = Path(__file__).resolve().parents[1]
FAKE_NODE = ROOT / "tests" / "fakes" / "fake_node.py"

HANG = """
import sys, os, time
open(os.environ["PROBE_PID_FILE"] + ".tmp", "w").write(str(os.getpid()))
os.replace(os.environ["PROBE_PID_FILE"] + ".tmp", os.environ["PROBE_PID_FILE"])
time.sleep(600)
"""
GARBLE = """
import sys
sys.stdin.buffer.readline()
sys.stdout.buffer.write(b"this is not the protocol\\n")
sys.stdout.flush()
"""


@pytest.fixture
def node(tmp_path, monkeypatch):
    log = tmp_path / "fake-node.log"
    monkeypatch.setenv("FAKE_NODE_LOG", str(log))
    monkeypatch.delenv("FAKE_NODE_MODE", raising=False)
    monkeypatch.setenv("CCX_ZSTD_DECODER", "auto")
    monkeypatch.setattr(zstdlines, "_py_zstd", lambda: None)
    monkeypatch.setattr(zstdlines, "_BAD_NODES", {})
    monkeypatch.setattr(zstdlines, "_GOOD_NODES", set())
    monkeypatch.setattr(context_share, "_node", lambda: ([sys.executable, str(FAKE_NODE)], {}))

    class Env:
        started = property(lambda self: len(Path(str(log) + ".started").read_text(encoding="utf-8").split())
                           if Path(str(log) + ".started").exists() else 0)
        requests = property(lambda self: log.read_text(encoding="utf-8").splitlines() if log.exists() else [])

        def use(self, source: str):
            script = tmp_path / "other_node.py"
            script.write_text(source, encoding="utf-8", newline="")
            monkeypatch.setattr(context_share, "_node", lambda: ([sys.executable, str(script)], {}))
    return Env()


def test_a_node_that_passes_its_start_up_check_is_reported_and_reads_no_file(node):
    assert zstdlines.probe_node() == ("ok", "")
    assert node.started == 1 and len(node.requests) == 1
    assert '"files": []' in node.requests[0]
    assert "passed its built-in zstd check" in zstdlines.doctor_line()
    assert zstdlines.decoder_available() == "node"


def test_a_node_without_working_zstd_is_found_out_and_remembered_with_the_reason(node, monkeypatch):
    monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")                  # says `@@nozstd selfcheck` at once
    line = zstdlines.doctor_line()
    assert line.startswith("none (Node found, but its zstd reader did not pass ccx's built-in check")
    assert zstdlines.decoder_available() == "none"
    assert node.started == 1
    assert zstdlines.probe_node() == ("skip", "")                   # remembered: no second process
    assert node.started == 1


def test_a_node_that_ends_without_answering_is_said_so_and_not_remembered(node, monkeypatch):
    monkeypatch.setenv("FAKE_NODE_MODE", "silent")
    assert zstdlines.probe_node()[0] == "silent"
    assert "gave no usable answer" in zstdlines.doctor_line() and "Node (" in zstdlines.doctor_line()
    assert zstdlines.decoder_available() == "node"


def test_output_that_is_not_the_protocol_is_silent_too(node):
    node.use(GARBLE)
    assert zstdlines.probe_node()[0] == "silent"


@pytest.mark.serial
def test_a_node_that_does_not_answer_is_cut_off_after_the_limit_and_only_our_process_is_ended(node, tmp_path, monkeypatch):
    node.use(HANG)
    pids = []
    for name, call in (("first", lambda: zstdlines.probe_node(3.0)[0]),
                       ("second", lambda: zstdlines.doctor_line(3.0))):
        pidfile = tmp_path / f"pid-{name}"
        monkeypatch.setenv("PROBE_PID_FILE", str(pidfile))
        t0 = time.monotonic()
        got = call()
        assert time.monotonic() - t0 < 30
        assert got == "timeout" or "did not answer within 3 s" in got
        pid = _read_pid(pidfile)
        if pid is not None:
            pids.append(pid)
    if not pids:
        pytest.skip("the fake Node was ended before it wrote its pid (a very slow machine): nothing to check")
    for pid in pids:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.1)
        assert not _alive(pid)


def _read_pid(pidfile: Path):
    """The pid the fake Node wrote (by rename, so whole once there), or None if it never got that far in 10 s."""
    deadline = time.monotonic() + 10
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    return int(pidfile.read_text()) if pidfile.exists() else None


def test_a_node_that_cannot_be_started_is_a_line_not_a_failure(node, monkeypatch, tmp_path):
    monkeypatch.setattr(context_share, "_node", lambda: ([str(tmp_path / "no-such-node")], {}))
    assert zstdlines.probe_node()[0] == "unstarted"
    assert "failed" in zstdlines.doctor_line()


@pytest.mark.parametrize("setup", ["off", "python"])
def test_nothing_is_started_when_decoding_is_off_or_python_reads_zstd_itself(node, monkeypatch, setup):
    if setup == "off":
        monkeypatch.setenv("CCX_ZSTD_DECODER", "none")
    else:
        monkeypatch.setattr(zstdlines, "_py_zstd", lambda: object())
    assert zstdlines.probe_node() == ("skip", "")
    assert zstdlines.doctor_line() == zstdlines.describe()
    assert node.started == 0


def test_no_node_at_all_starts_nothing(node, monkeypatch):
    monkeypatch.setattr(context_share, "_node", lambda: None)
    assert zstdlines.probe_node() == ("skip", "")
    assert node.started == 0


def test_describe_and_decoder_available_still_start_nothing(node):
    zstdlines.decoder_available()
    zstdlines.describe()
    assert node.started == 0


def test_doctor_row_uses_the_probed_line_and_stays_info():
    # the whole `ccx doctor` run (with the CLIs off PATH) is in tests/test_zstd_rollouts_904.py; here only the wiring
    src = (ROOT / "ccx" / "doctor.py").read_text(encoding="utf-8")
    assert 'add("zstd decoder", "info", zstdlines.doctor_line())' in src


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
