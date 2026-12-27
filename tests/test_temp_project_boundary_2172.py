"""#2172: a scratch project must never become part of a project above the test temp folder."""
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import project, queue, queuecopy
from ccx.config import paths

Env = runpy.run_path(str(Path(__file__).with_name("test_ccx.py")))["Env"]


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


@pytest.fixture
def configure(pytestconfig):
    # Use the loaded plugin, including under --import-mode=importlib. Never clear a base under test.
    plugin = pytestconfig.pluginmanager.get_plugin(str(Path(__file__).with_name("conftest.py").resolve()))

    def check(base):
        config = SimpleNamespace(option=SimpleNamespace(basetemp=base), addinivalue_line=lambda *args: None)
        plugin.pytest_configure(config)

    return check


@pytest.mark.parametrize("mode", [[], ["--import-mode=importlib"]], ids=["default", "importlib"])
def test_pytest_entry_refuses_a_project_base_during_collection(tmp_path, mode):
    # Collect the actual fixture, not an empty probe: it needs the same helper without tests/ on sys.path.
    root = Path(__file__).resolve().parents[1]
    project.init(tmp_path / "project")
    base = tmp_path / "project" / "scratch"
    base.mkdir()
    keep = base / "keep"
    keep.write_bytes(b"untouched")
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "COMSPEC", "PATHEXT") if k in os.environ}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE"), str(tmp_path)))
    # Changing HOME can hide a user install of pytest. Forward its package directory only, not tests/.
    env["PYTHONPATH"] = str(Path(pytest.__file__).resolve().parents[1])
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONUTF8="1")

    def collect(folder):
        args = [sys.executable, "-B", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *mode,
                "--basetemp", str(folder), "tests/test_ccx.py"]
        return subprocess.run(args, env=env, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)

    safe = collect(tmp_path / "safe")
    assert safe.returncode == 0, safe.stdout + safe.stderr
    result = collect(base)
    assert keep.read_bytes() == b"untouched"
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, result.stdout + result.stderr
    assert "outside any checkout or ccx project" in result.stderr


def test_pytest_refuses_an_explicit_base_in_a_project_before_clearing_it(tmp_path, monkeypatch, configure):
    project.init(tmp_path)
    base = tmp_path / "scratch"
    base.mkdir()
    keep = base / "keep"
    keep.write_bytes(b"untouched")
    with pytest.raises(pytest.UsageError, match="outside any checkout or ccx project"):
        configure(str(base))
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(base))
    with pytest.raises(pytest.UsageError, match="outside any checkout or ccx project"):
        configure(None)
    assert keep.read_bytes() == b"untouched"


def test_explicit_base_collapses_dotdot_before_following_links(tmp_path, monkeypatch, configure):
    checkout, outside = tmp_path / "project", tmp_path / "outside"
    base, target = checkout / "scratch", outside / "child"
    base.mkdir(parents=True)
    target.mkdir(parents=True)
    project.init(checkout)
    keep = base / "keep"
    keep.write_bytes(b"untouched")
    link = checkout / "link"
    raw = link / ".." / "scratch"
    if os.name == "nt":
        # Model POSIX resolution: Windows already folds '..' before following the link.
        resolve = Path.resolve
        monkeypatch.setattr(Path, "resolve", lambda p, *a, **kw: outside / "scratch" if p == raw else resolve(p, *a, **kw))
    else:
        link.symlink_to(target, target_is_directory=True)
    assert raw.resolve() == outside / "scratch"
    assert Path(os.path.abspath(raw)) == base
    with pytest.raises(pytest.UsageError, match="outside any checkout or ccx project"):
        configure(str(raw))
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(raw))
    configure(None)  # pytest resolves this option directly instead
    assert keep.read_bytes() == b"untouched"
