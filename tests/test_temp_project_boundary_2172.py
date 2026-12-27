"""#2172: a scratch project must never become part of a project above the test temp folder."""
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from ccx import project, queue, queuecopy
from ccx.config import paths
from test_ccx import Env


@pytest.mark.parametrize("marker", ["git", "context", "both"])
def test_scratch_queue_stays_out_of_the_surrounding_project(tmp_path, monkeypatch, marker):
    outer = tmp_path / "outer"
    scratch = outer / "temp"
    scratch.mkdir(parents=True)
    if marker != "context":
        subprocess.run(["git", "init", "-q"], cwd=outer, check=True)
    if marker != "git":
        project.init(outer)
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(scratch))
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))  # Python may already have cached it

    case = Env()
    case.setUp()
    try:
        queue.add(outer, "keep", "keep")
        files = queuecopy.in_project(outer), queuecopy.file_for(paths(), outer)
        before = [f.read_bytes() for f in files]
        result = case.ccx("q", "add", "scratch", "--mode", "read")
        assert result.returncode == 0, result.stdout + result.stderr
        assert [f.read_bytes() for f in files] == before
        assert queue.load(case.work)["items"]["q1"]["title"] == "scratch"
        git = project.git_dirs(case.work)
        assert git.error is None and git.top is None
        assert all(Path(case.env[k]).resolve() == Path(tempfile.gettempdir()).resolve() for k in ("TMPDIR", "TEMP", "TMP"))
    finally:
        case.tearDown()


def test_pytest_refuses_an_explicit_base_in_a_project_before_clearing_it(tmp_path):
    project.init(tmp_path)
    base = tmp_path / "scratch"
    base.mkdir()
    keep = base / "keep"
    keep.write_bytes(b"untouched")
    probe = "tests/test_one_account_day.py::TestNoLimitWritten::test_a_piece_of_a_queue_has_not_failed_by_it"
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp", str(base), probe],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, result.stdout + result.stderr
    assert "outside any checkout or ccx project" in result.stderr
    assert keep.read_bytes() == b"untouched"
