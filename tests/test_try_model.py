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
    """try_model, its results in tmp_path, a repository that is an empty folder, hidden tests that say `right(m)`."""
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

    def attempt(p, r5_, a, model, task, repo, real=mod.attempt):
        ran.append((task["id"], model))
        return real(p, r5_, a, model, task, repo)
    monkeypatch.setattr(mod, "attempt", attempt)
    monkeypatch.setattr(r5, "make_repo", lambda task, dest, work: dest.mkdir())
    real_run = mod.subprocess.run                           # CI's clone is shallow: the commits count as there
    monkeypatch.setattr(mod.subprocess, "run", lambda argv, **kw: mod.commits if argv[:2] == ["git", "cat-file"]
                        else real_run(argv, **kw))
    mod.commits = SimpleNamespace(returncode=0)
    monkeypatch.setattr(r5, "score", lambda repo, task, work: {
        "ok": mod.right(ran[-1][1]) and [x.name for x in work.iterdir()] == [repo.name]})       # no earlier answer near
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
    assert all((r["usd"] or 0) > 0 for r in rows if r["model"] == "gpt-6-luna")      # what they spent is read
    st = learn.module(paths(), "routing").load_state()
    assert not st.get("counts") and not st.get("outcomes")                           # no pick learns from it


def test_a_worse_one_is_not_offered(trial, capsys):
    trial.right = lambda model: model != "gpt-7-sol" or len(trial.ran) == 1
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert "gpt-7-sol got fewer right: stay with gpt-6-luna" in out and "ccx models use" not in out


def test_none_right_on_either_side_is_no_reason_to_change(trial, capsys):
    trial.right = lambda model: False
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert out.count("| 0/5 |") == 2 and "got none right" in out and "ccx models use" not in out


def test_a_second_try_ccx_makes_itself_counts(trial, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_STATUS", "policy_then_done")
    trial.main([*BOTH, "--budget", "1000"])
    assert capsys.readouterr().out.count("| 5/5 |") == 2


@pytest.mark.parametrize("fake,status", [("quota", "quota"), ("auth", "auth"), ("api_error", "error"),
                                         ("vanish", "error"), ("policy", "policy")])
def test_a_run_that_says_nothing_about_the_model_stops_it(trial, capsys, monkeypatch, fake, status):
    monkeypatch.setenv("FAKE_STATUS", fake)
    trial.right = lambda model: False
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert len(trial.ran) == 1 and f"not counted ({status})" in out and "Not every task was done by both" in out
    assert "ccx models use" not in out


def test_another_model_that_stood_in_does_not_count_for_the_named_one(trial, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_UNSUPPORTED", "gpt-6-luna")               # the account no longer has the old one
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert len(trial.ran) == 2 and "gpt-6-luna: not counted (ran on gpt-6.1-sol" in out and "ccx models use" not in out


def test_no_task_starts_once_the_budget_is_spent(trial, capsys):
    trial.main([*BOTH, "--budget", "0.0002"])                          # a fake run on gpt-6-luna is $0.000123
    out = capsys.readouterr().out
    assert [m for _, m in trial.ran].count("gpt-6-luna") == 2 and "stopped: $0.000246 spent" in out
    assert "ccx models use" not in out


def test_what_cannot_work_is_said_before_anything_is_paid(trial, capsys):
    trial.commits.returncode = 1
    assert trial.main([*BOTH, "--budget", "1000"]) == 1
    assert "git fetch --unshallow" in capsys.readouterr().err
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[security]\nallowed_models = ["codex:gpt-7-sol"]\n', encoding="utf-8")
    assert trial.main([*BOTH, "--budget", "1000"]) == 1
    assert "codex:gpt-6-luna is not in security.allowed_models" in capsys.readouterr().err and trial.ran == []


def test_its_tasks_are_published_ones(trial):
    import r5
    for t in trial.TASKS:
        assert list((ROOT / "bench" / "tasks").glob(f"*/{t}.md")) and not r5.ext_spec(r5.by_id(t))
