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
    return {j.split(":", 1)[0].strip(): j for j in re.split(r"\n  (?=[\w-]+:\n)", wf)}


def test_every_file_that_starts_the_browser_uses_the_marker():
    """The job collects tests/ by the marker, however it is written (decorator, class, pytestmark). What it cannot
    see is a browser test without the marker, such as one with its own skipif: it would be skipped everywhere."""
    users = [f for f in sorted((REPO / "tests").rglob("test_*.py")) if f.name != Path(__file__).name
             and "HeadlessBrowser(" in f.read_text(encoding="utf-8")]
    assert len(users) >= 4
    for f in users:
        text = f.read_text(encoding="utf-8")
        assert "mark.CCX_UI_BROWSER" in text, f"{f.name}: mark its browser tests with CCX_UI_BROWSER"
        assert not re.search(r"skipif\((?:[^()]|\([^()]*\))*BROWSER", text), f"{f.name}: use the marker, not skipif"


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


def test_the_workflow_runs_them_with_a_browser_required():
    job = _jobs()["ui-browser"]
    assert "CCX_TEST_REQUIRE_UI_BROWSER" in job and "ubuntu" in job and "-m CCX_UI_BROWSER" in job
    assert "CCX_UI_BROWSER=" in job
    assert re.search(r"-m pytest [^\n]*\btests -m CCX_UI_BROWSER", job)      # all of tests/, no list to forget


def test_ci_ok_waits_for_the_browser_job_and_needs_its_success():
    job = _jobs()["ci-ok"]
    assert "if: always()" in job                # else a failed ui-browser would leave ci-ok skipped, which passes
    assert "ui-browser" in re.search(r"needs: \[(.*)\]", job).group(1)
    assert '[ "${{ needs.ui-browser.result }}" = success ]' in job
