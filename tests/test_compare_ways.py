"""scripts/compare_ways.py: one small task through both ways, on a fake. What it prints for a real agent is not here."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def compare(tmp_path):
    def go(status, *args):
        env = {**os.environ, "CCX_HUB": str(tmp_path / "hub"), "FAKE_STATUS_ANTIGRAVITY": status,
               "FAKE_PIDS": str(tmp_path / "pids"), "FAKE_LOG": str(tmp_path / "log"),
               "CCX_ANTIGRAVITY_BIN": str(ROOT / "tests" / "fakes" / "fake_antigravity.py")}
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "compare_ways.py"), *args], env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
    go.log = tmp_path / "log"
    return go


def test_both_ways_do_the_same_task_and_the_same_cut(compare):
    before = set(Path(tempfile.gettempdir()).glob("ccx-compare-*"))
    r = compare("done", "--yes", "--only", "task", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = json.loads(r.stdout)
    assert [(x["way"], x["ok"], x["file_right"], x["tokens"]["output_tokens"]) for x in rows] == \
        [("headless", True, True, 300), ("acp", True, True, 300)]
    said = r.stderr
    r = compare("timeout", "--yes", "--only", "stop", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = json.loads(r.stdout)
    assert [(x["way"], x["stopped"], x["left"]) for x in rows] == [("headless", True, []), ("acp", True, [])]
    assert all(x["processes"] >= 2 and x["back_after_s"] < 20 for x in rows)      # the agent and what it had started
    assert set(Path(tempfile.gettempdir()).glob("ccx-compare-*")) <= before, said + r.stderr


@pytest.mark.parametrize("refusals, left", [(2, False), (10 ** 6, True)])
def test_a_folder_windows_still_holds_is_tried_again_and_named_when_it_stays(monkeypatch, capsys, refusals, left):
    spec = importlib.util.spec_from_file_location("compare_ways_1761", ROOT / "scripts" / "compare_ways.py")
    cw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cw)
    real, asked = tempfile.TemporaryDirectory._rmtree, []

    def held(cls, name, *args, **kw):
        asked.append(name)
        if len(asked) <= refusals:
            raise PermissionError(13, "in use", name)
        real(name, *args, **kw)
    monkeypatch.setattr(tempfile.TemporaryDirectory, "_rmtree", classmethod(held))
    monkeypatch.setattr(cw, "SETTLE_S", 0.3 if left else 5)
    with cw.folder() as d:
        Path(d, "story.txt").write_text("x", encoding="utf-8")
    assert (Path(d).exists(), d in capsys.readouterr().err) == (left, left)
    shutil.rmtree(d, ignore_errors=True)


def test_a_failure_shows_in_the_table_and_the_exit_code(compare):
    r = compare("quota", "--yes", "--only", "task")
    assert r.returncode == 1
    assert "0/1" in r.stdout and "headless: quota:" in r.stdout and "acp: quota:" in r.stdout


def test_nothing_starts_without_yes_or_off_the_model_list(compare, tmp_path):
    r = compare("done")
    assert (r.returncode, "start antigravity 4 times" in r.stdout) == (2, True), r.stdout + r.stderr
    (tmp_path / "hub" / "ccx").mkdir(parents=True)
    (tmp_path / "hub" / "ccx" / "tiers.toml").write_text(
        '[security]\nallowed_models = ["antigravity:some-model"]\n', encoding="utf-8", newline="")
    r = compare("done", "--yes")
    assert (r.returncode, "allowed_models" in r.stdout) == (3, True), r.stdout + r.stderr
    (tmp_path / "hub" / "ccx" / "tiers.toml").write_text(
        '[security]\nallowed_models = ["antigravity:default"]\n[permissions.antigravity]\n'
        'write = ["--mode", "auto", "--model", "other"]\n', encoding="utf-8", newline="")
    r = compare("done", "--yes")
    assert (r.returncode, "[permissions].antigravity.write" in r.stdout) == (3, True), r.stdout + r.stderr
    assert not compare.log.exists()
