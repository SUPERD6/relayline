"""#1398: the headless-browser UI tests run in CI. With CCX_TEST_REQUIRE_UI_BROWSER set, a missing browser is a
failure, not a skip (as CCX_TEST_REQUIRE_NODE_ZSTD does for Node), and the workflow has a job that sets it and runs
every browser test file. No browser is started here."""
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BROWSER_FILES = ("tests/test_ui_runs.py", "tests/test_roles.py", "tests/test_workbench.py")


def _browser_tests():
    """Node ids of the tests that need CCX_UI_BROWSER, found in the files (so a new one is not forgotten)."""
    out = []
    for rel in BROWSER_FILES:
        text = (REPO / rel).read_text(encoding="utf-8")
        for m in re.finditer(r"CCX_UI_BROWSER.*\n(?:@.*\n)*def (test_\w+)", text):
            out.append(f"{rel}::{m.group(1)}")
    return out


def test_the_browser_tests_are_found():
    assert len(_browser_tests()) == 11          # 15 cases with their parameters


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


def test_the_workflow_runs_them_with_a_browser_required():
    wf = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    jobs = re.split(r"\n  (?=[\w-]+:\n)", wf)
    job = [j for j in jobs if "CCX_TEST_REQUIRE_UI_BROWSER" in j]
    assert len(job) == 1, "one job sets CCX_TEST_REQUIRE_UI_BROWSER"
    job = job[0]
    assert "ubuntu" in job and "CCX_UI_BROWSER" in job.replace("CCX_TEST_REQUIRE_UI_BROWSER", "")
    for rel in BROWSER_FILES:
        assert rel in job, rel
