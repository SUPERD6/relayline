"""scripts/compare_ways.py: one small task through both ways, on a fake. What it prints for a real agent is not here."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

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
    r = compare("timeout", "--yes", "--only", "stop", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = json.loads(r.stdout)
    assert [(x["way"], x["stopped"], x["left"]) for x in rows] == [("headless", True, []), ("acp", True, [])]
    assert all(x["processes"] >= 2 and x["back_after_s"] < 20 for x in rows)      # the agent and what it had started
    assert set(Path(tempfile.gettempdir()).glob("ccx-compare-*")) <= before, r.stderr


def test_on_windows_only_what_began_after_its_parent_is_the_runs(monkeypatch):
    """#2071: 20 has the number of one that ended long ago and had started 5 (and with it half of the system)."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import compare_ways
    table = {10: (1, "ccx"), 20: (10, "agent"), 30: (20, "shell"), 31: (30, "tool"), 5: (20, "services"), 6: (5, "svchost"),
             7: (20, "not readable"), 8: (7, "below that"), 1: (0, "pytest"), 2: (1, "other")}
    began = {10: 100, 20: 110, 30: 110, 31: 130, 5: 3, 6: 120, 8: 140, 1: 50, 2: 105}
    monkeypatch.setattr(compare_ways.os, "name", "nt")
    monkeypatch.setattr(compare_ways.runners, "_win_table", lambda: table)
    monkeypatch.setattr(compare_ways.runners, "_win_start_int", began.get)
    monkeypatch.setattr(compare_ways.runners, "proc_start", lambda p: f"nt:{began.get(p)}")
    got = compare_ways.family(10)
    began.pop(10)                                             # gone before it could be asked: nothing is known to be below it
    alone = compare_ways.family(10)
    monkeypatch.undo()
    assert got == {10: "nt:100", 20: "nt:110", 30: "nt:110", 31: "nt:130"} and alone == {10: "nt:None"}


def test_a_process_seen_gone_is_not_looked_at_again(monkeypatch):
    """One look can take a process for running that is just being reaped (seen in 9 of 1500 tries on Linux)."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import compare_ways
    looks = [[7], [], [7]]
    monkeypatch.setattr(compare_ways, "still_there", lambda procs: looks.pop(0))
    monkeypatch.setattr(compare_ways.runners, "BUILDERS", {"antigravity": lambda **k: mock.Mock(argv=["x"], stdin="")})
    monkeypatch.setattr(compare_ways.delegate, "_child_env", lambda *a, **k: {})
    monkeypatch.setattr(compare_ways.runners, "execute", lambda *a, **k: [mock.Mock(kind="user_stopped", error="")])
    row = compare_ways.one("antigravity", "headless", "", "", {"permissions": {"antigravity": {"write": []}}}, True, 5)
    assert row["left"] == [] and looks == [[7]]


def test_a_folder_still_in_use_is_tried_again_and_then_named(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import compare_ways

    class Busy(tempfile.TemporaryDirectory):
        times = 2

        def cleanup(self):
            self.times -= 1
            if self.times < 0:
                super().cleanup()
    folder = Busy()
    assert compare_ways.cleared(folder) and folder.times == -1 and not Path(folder.name).exists()
    monkeypatch.setattr(compare_ways, "SETTLE_S", 0.3)
    folder = Busy()
    folder.times = 10 ** 6
    assert not compare_ways.cleared(folder)
    folder.times = 0
    folder.cleanup()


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
