"""#2182: test cleanup must restore what a child process inherits, including empty values on Windows."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_empty_values_reach_git_after_test_cleanup(tmp_path):
    # Pass only launch essentials and synthetic data. An empty value has to be inherited at startup:
    # assigning "" through os.environ on Windows removes it from the native process environment.
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "COMSPEC", "PATHEXT") if k in os.environ}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE"), str(tmp_path)))
    # Changing HOME can hide a user install of pytest. Forward its package directory only, not tests/.
    env["PYTHONPATH"] = str(Path(pytest.__file__).resolve().parents[1])
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="ccxtest.optional", GIT_CONFIG_VALUE_0="",
               CCX_RESTORE_TEST="saved", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    probe = Path(__file__).with_name("probe_empty_env_2182.py")
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    collect = subprocess.run([*cmd, "--import-mode=importlib", "--collect-only", "tests/test_ccx.py"],
                             cwd=probe.parents[1], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert collect.returncode == 0, collect.stdout + collect.stderr
    r = subprocess.run([*cmd, str(probe)],
                       cwd=probe.parents[1], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
