"""#1398: the headless-browser UI tests run in CI. With CCX_TEST_REQUIRE_UI_BROWSER set, a missing browser is a
failure, not a skip (as CCX_TEST_REQUIRE_NODE_ZSTD does for Node), and the workflow has a job that sets it and runs
every browser test file. No browser is started here."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
A_BROWSER_TEST = "tests/test_ui_runs.py::test_headless_run_pages_board_and_two_click_demo_composer"


def _jobs():
    wf = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    wf = re.sub(r"(?m)^\s*#.*\n", "", wf)          # a line that is commented out does nothing
    return {j.split(":", 1)[0].strip(): j for j in re.split(r"\n  (?=[\w-]+:\n)", wf)}


def test_only_conftest_asks_whether_a_browser_is_configured():
    """The job collects tests/ by the marker, however it is written (decorator, class, pytestmark). What it cannot
    see is a browser test that skips by itself when the variable is not set. So a test file only reads the path,
    os.environ["CCX_UI_BROWSER"], which fails without one; asking whether it is set is left to conftest.py."""
    users = [f for f in sorted((REPO / "tests").rglob("test_*.py")) if f.name != Path(__file__).name
             and "HeadlessBrowser(" in f.read_text(encoding="utf-8")]
    assert len(users) >= 4
    for f in users:
        text = f.read_text(encoding="utf-8")
        assert "mark.CCX_UI_BROWSER" in text, f"{f.name}: mark its browser tests with CCX_UI_BROWSER"
        asks = re.search(r"""(?:get|getenv)\(\s*["']CCX_UI_BROWSER|["']CCX_UI_BROWSER["']\s+(?:not\s+)?in\b""", text)
        assert not asks, f"{f.name}: use the marker and os.environ['CCX_UI_BROWSER'], not {asks.group(0)!r}"


def test_required_and_missing_browser_fails_instead_of_skipping(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CCX_UI_BROWSER"}
    env["CCX_TEST_REQUIRE_UI_BROWSER"] = "1"
    first = A_BROWSER_TEST
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", first, "-rs"],
                       cwd=REPO, env=dict(env, PYTHONUTF8="1"), capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "skipped" not in r.stdout.splitlines()[-1] and "failed" in r.stdout.splitlines()[-1]
    assert "CCX_TEST_REQUIRE_UI_BROWSER" in r.stdout


def test_required_and_a_browser_path_that_is_not_there_fails(tmp_path):
    env = dict(os.environ, CCX_TEST_REQUIRE_UI_BROWSER="1", CCX_UI_BROWSER=str(tmp_path / "no-such-chrome"))
    first = A_BROWSER_TEST
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", first],
                       cwd=REPO, env=dict(env, PYTHONUTF8="1"), capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "CCX_UI_BROWSER" in r.stdout and "not there" in r.stdout     # says what is wrong, not a crash


def test_a_wrong_path_without_the_switch_still_fails_as_before(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CCX_TEST_REQUIRE_UI_BROWSER"}
    env.update(CCX_UI_BROWSER=str(tmp_path / "no-such-chrome"), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", A_BROWSER_TEST],
                       cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 1 and "1 failed" in r.stdout, r.stdout + r.stderr


def test_a_command_name_on_path_is_accepted_with_the_switch(monkeypatch):
    import conftest
    from types import SimpleNamespace
    item = SimpleNamespace(get_closest_marker=lambda name: object())
    monkeypatch.setenv("CCX_TEST_REQUIRE_UI_BROWSER", "1")
    monkeypatch.setenv("CCX_UI_BROWSER", "git")             # any program on PATH: only the lookup is tested
    conftest.pytest_runtest_call(item)


def test_a_browser_that_exits_at_once_shows_what_it_said(tmp_path):
    from test_ui_runs import HeadlessBrowser
    if os.name == "nt":
        fake = tmp_path / "fake.cmd"
        fake.write_text("@echo no display here 1>&2\n@exit /b 7\n", encoding="utf-8")
    else:
        fake = tmp_path / "fake"
        fake.write_text("#!/bin/sh\necho no display here >&2\nexit 7\n", encoding="utf-8")
        fake.chmod(0o755)
    start = time.monotonic()
    with pytest.raises(AssertionError, match="did not start.*no display here"):
        HeadlessBrowser(str(fake), tmp_path / "profile")
    assert time.monotonic() - start < 30        # it does not sit out the 60 s it allows a slow start


def test_a_connection_closed_during_the_handshake_ends_at_once():
    import socket
    from test_ui_runs import HeadlessBrowser
    ours, theirs = socket.socketpair()
    with ours, theirs:
        theirs.sendall(b"HTTP/1.1 101 Switching")
        theirs.shutdown(socket.SHUT_WR)
        ours.settimeout(10)
        b = HeadlessBrowser.__new__(HeadlessBrowser)
        b.sock = ours
        with pytest.raises(EOFError):
            b.shake_hands("/devtools/page/1", 1)


def test_the_marker_needs_no_reason(monkeypatch):
    import conftest
    from types import SimpleNamespace
    monkeypatch.delenv("CCX_UI_BROWSER", raising=False)
    monkeypatch.delenv("CCX_TEST_REQUIRE_UI_BROWSER", raising=False)
    item = SimpleNamespace(get_closest_marker=lambda name: pytest.mark.CCX_UI_BROWSER.mark)
    with pytest.raises(pytest.skip.Exception, match="CCX_UI_BROWSER"):
        conftest.pytest_runtest_setup(item)


def test_the_workflow_runs_them_with_a_browser_required():
    job = _jobs()["ui-browser"]
    assert "CCX_TEST_REQUIRE_UI_BROWSER" in job and "ubuntu" in job and "-m CCX_UI_BROWSER" in job
    assert "CCX_UI_BROWSER=" in job
    assert re.search(r"-m pytest [^\n]*\btests -m CCX_UI_BROWSER --maxfail=\d", job)   # all of tests/, no list to forget
    assert "if skipped or len(cases) < 19:" in job          # a pass with fewer cases or a skip is a failure


def test_ci_ok_waits_for_the_browser_job_and_needs_its_success():
    job = _jobs()["ci-ok"]
    assert re.search(r"^ +if: always\(\)", job, re.M)            # else a failed ui-browser would leave ci-ok skipped, which passes
    assert "ui-browser" in re.search(r"needs: \[(.*)\]", job).group(1)
    assert '[ "${{ needs.ui-browser.result }}" = success ]' in job
