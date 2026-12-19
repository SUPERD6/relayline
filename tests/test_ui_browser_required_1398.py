"""#1398: the headless-browser UI tests run in CI. With CCX_TEST_REQUIRE_UI_BROWSER set, a missing browser is a
failure, not a skip (as CCX_TEST_REQUIRE_NODE_ZSTD does for Node), and the workflow has a job that sets it and runs
every browser test file. No browser is started here."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
MARK = "@pytest.mark.CCX_UI_BROWSER("


def _browser_tests():
    """Node ids of the tests marked as needing a browser, in every test file (so a new file is not forgotten)."""
    out = []
    for f in sorted((REPO / "tests").rglob("test_*.py")):
        if f.name == Path(__file__).name:
            continue
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"^" + re.escape(MARK) + r".*\n(?:@.*\n)*def (test_\w+)", text, re.M):
            out.append(f"{f.relative_to(REPO).as_posix()}::{m.group(1)}")
    return out


def _jobs():
    wf = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    return {j.split(":", 1)[0].strip(): j for j in re.split(r"\n  (?=[\w-]+:\n)", wf)}


def test_the_browser_tests_are_found_and_all_use_the_marker():
    assert len(_browser_tests()) >= 11          # 15 cases with their parameters
    old = [f.name for f in sorted((REPO / "tests").rglob("test_*.py")) if f.name != Path(__file__).name
           and re.search(r"skipif\(.*CCX_UI_BROWSER", f.read_text(encoding="utf-8"))]
    assert not old, f"use {MARK}reason=...) instead of skipif, or the ui-browser job does not run it: {old}"


def test_required_and_missing_browser_fails_instead_of_skipping(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CCX_UI_BROWSER"}
    env["CCX_TEST_REQUIRE_UI_BROWSER"] = "1"
    first = _browser_tests()[0]
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", first, "-rs"],
                       cwd=REPO, env=dict(env, PYTHONUTF8="1"), capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "skipped" not in r.stdout.splitlines()[-1] and "failed" in r.stdout.splitlines()[-1]
    assert "CCX_TEST_REQUIRE_UI_BROWSER" in r.stdout


def test_required_and_a_browser_path_that_is_not_there_fails(tmp_path):
    env = dict(os.environ, CCX_TEST_REQUIRE_UI_BROWSER="1", CCX_UI_BROWSER=str(tmp_path / "no-such-chrome"))
    first = _browser_tests()[0]
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", first],
                       cwd=REPO, env=dict(env, PYTHONUTF8="1"), capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "CCX_UI_BROWSER" in r.stdout and "not there" in r.stdout     # says what is wrong, not a crash


def test_a_wrong_path_without_the_switch_still_fails_as_before(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CCX_TEST_REQUIRE_UI_BROWSER"}
    env.update(CCX_UI_BROWSER=str(tmp_path / "no-such-chrome"), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", _browser_tests()[0]],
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
    with pytest.raises(AssertionError, match="did not start.*no display here"):
        HeadlessBrowser(str(fake), tmp_path / "profile")


def test_the_workflow_runs_them_with_a_browser_required():
    job = _jobs()["ui-browser"]
    assert "CCX_TEST_REQUIRE_UI_BROWSER" in job and "ubuntu" in job and "-m CCX_UI_BROWSER" in job
    assert "CCX_UI_BROWSER=" in job
    command = next(line for line in job.replace(">-\n", " ").splitlines() if "-m pytest" in line)
    named = re.findall(r"tests/\w+\.py", command)
    if named:                                   # files named one by one: every file with such a test is there
        assert {t.split("::")[0] for t in _browser_tests()} <= set(named)
    else:
        assert re.search(r"\btests\b", command)


def test_ci_ok_waits_for_the_browser_job_and_needs_its_success():
    job = _jobs()["ci-ok"]
    assert "ui-browser" in re.search(r"needs: \[(.*)\]", job).group(1)
    assert '[ "${{ needs.ui-browser.result }}" = success ]' in job
