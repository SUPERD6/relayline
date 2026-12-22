"""bench/try_model.py: a new model next to the one it would replace. Fake CLIs; no task repository is built here."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import learn, ledger
from ccx.config import paths
from vendor_combo import installed

ROOT = Path(__file__).resolve().parents[1]
BOTH = ["--to", "codex", "--model", "gpt-7-sol", "--for", "gpt-6-luna"]


@pytest.fixture
def trial(monkeypatch, tmp_path):
    """try_model, its results in tmp_path, a repository that is an empty folder and hidden tests that say `right(model)`."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("bench_try_model", ROOT / "bench" / "try_model.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    installed(monkeypatch, ("codex",))                       # here, and for the `ccx run` it starts:
    monkeypatch.setenv("CCX_CODEX_BIN", str(ROOT / "tests" / "fakes" / "fake_codex.py"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log.jsonl"))
    import r5
    mod.right = lambda model: True
    ran = []

    def attempt(r5_, a, model, task, work, real=mod.attempt):
        ran.append((task["id"], model))
        return real(r5_, a, model, task, work)
    monkeypatch.setattr(mod, "attempt", attempt)
    monkeypatch.setattr(r5, "make_repo", lambda task, dest, work: dest.mkdir(exist_ok=True))
    monkeypatch.setattr(r5, "score", lambda repo, task, work: {"ok": mod.right(ran[-1][1])})
    monkeypatch.setattr(mod, "OUT", tmp_path / "runs")
    mod.ran = ran
    return mod


def test_without_a_budget_nothing_runs(trial, capsys):
    assert trial.main(BOTH) == 0
    out = capsys.readouterr().out
    assert "Nothing ran" in out and "codex gpt-7-sol low: no price known" in out
    assert "codex gpt-6-luna low: roughly $0.08 at list price" in out
    assert trial.ran == [] and not trial.OUT.exists() and ledger.rows(paths()) == []


def test_both_do_every_task_and_the_new_one_is_offered(trial, capsys, tmp_path):
    assert trial.main([*BOTH, "--budget", "1000"]) == 0
    out = capsys.readouterr().out
    assert sorted(trial.ran) == sorted((t, m) for t in trial.TASKS for m in ("gpt-7-sol", "gpt-6-luna"))
    assert [m for _, m in trial.ran[:4]] == ["gpt-7-sol", "gpt-6-luna", "gpt-6-luna", "gpt-7-sol"]
    assert "ccx models use gpt-7-sol --for gpt-6-luna --agent codex" in out and out.count("| 5/5 |") == 2
    rows = [json.loads(x) for x in next(trial.OUT.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 10 and all(r["ok"] and r["run_id"] for r in rows)
    runs = [r for r in ledger.rows(paths()) if not r.get("type")]
    assert len(runs) == 10 and all(ledger.is_eval(r) for r in runs)                  # not counted as the person's work
    asked = [json.loads(x)["argv"] for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum("gpt-7-sol" in " ".join(x) for x in asked) == 5                     # really the model that was named
    tr = learn.module(paths(), "routing")
    assert not tr.load_state().get("rungs")


def test_a_worse_one_is_not_offered(trial, capsys):
    trial.right = lambda model: model != "gpt-7-sol"
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert "gpt-7-sol got fewer right: stay with gpt-6-luna" in out and "ccx models use" not in out


@pytest.mark.parametrize("status", ["quota", "auth"])
def test_a_run_that_says_nothing_about_the_model_stops_it(trial, capsys, monkeypatch, status):
    monkeypatch.setenv("FAKE_STATUS", status)
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert len(trial.ran) == 1 and f"not counted ({status})" in out and "Not every task was done by both" in out
    assert "ccx models use" not in out


def test_no_task_starts_once_the_budget_is_spent(trial, capsys, monkeypatch):
    monkeypatch.setattr(trial, "attempt", lambda *a: {"tag": "try", "arm": "x", "ok": True, "usd": 0.4, "wall_s": 1})
    trial.main([*BOTH, "--budget", "1"])
    out = capsys.readouterr().out
    assert out.count(": right") == 3 and "stopped: $1.20 spent" in out and "ccx models use" not in out


def test_a_model_the_person_does_not_allow_is_refused(trial, capsys):
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[security]\nallowed_models = ["codex:gpt-6-luna"]\n', encoding="utf-8")
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert len(trial.ran) == 1 and "not counted" in out and "allowed_models" in out


def test_its_tasks_are_published_ones(trial):
    import r5
    for t in trial.TASKS:
        assert list((ROOT / "bench" / "tasks").glob(f"*/{t}.md")) and not r5.ext_spec(r5.by_id(t))
