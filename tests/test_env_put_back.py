"""tests/conftest.py puts os.environ back after every test, whatever the test did to it."""
import shutil
import subprocess
import sys
from pathlib import Path

PROBE = """\
import os
KEEP = lambda: {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
def pytest_sessionstart():          # after conftest.py was read: what that sets is for the whole run
    global START
    START = KEEP()
def pytest_runtest_logfinish(nodeid):
    now = KEEP()
    left = sorted(k for k in START.keys() | now.keys() if START.get(k) != now.get(k))
    print(f"LEFT {nodeid.split('::')[1]} {left}")
"""
TESTS = """\
import os
def test_added(): os.environ["LEFT_BEHIND"] = "1"
def test_changed(): os.environ["PROBE_VAR"] = "other"
def test_removed(): del os.environ["PROBE_VAR"]
def test_undone_early(monkeypatch): monkeypatch.undo()
def test_changed_a_patched_one(): os.environ["CCX_HUB"] = "elsewhere"
"""


def test_no_test_leaves_a_variable_behind(tmp_path, monkeypatch):
    shutil.copy(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    (tmp_path / "env_probe.py").write_text(PROBE, encoding="utf-8")
    (tmp_path / "test_x.py").write_text(TESTS, encoding="utf-8")
    monkeypatch.setenv("PROBE_VAR", "as it was")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not a real key")          # one that conftest takes away for each test
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    cmd = [sys.executable, "-m", "pytest", "-q", "-s", "-p", "env_probe", "-p", "no:cacheprovider", "test_x.py"]
    out = subprocess.run(cmd,
                         cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    left = [line[line.index("LEFT"):] for line in out.stdout.splitlines() if "LEFT" in line]
    assert left == [f"LEFT {name} []" for name in
                    ("test_added", "test_changed", "test_removed", "test_undone_early", "test_changed_a_patched_one")]
