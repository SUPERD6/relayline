"""bench/try_model.py: a new model next to the one it would replace. Fake CLIs; no task repository is built here."""
import importlib.util
import io
import json
import sys
import tarfile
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

    def attempt(p, r5_, a, model, task, repo, left, real=mod.attempt):
        ran.append((task["id"], model))
        return real(p, r5_, a, model, task, repo, left)
    monkeypatch.setattr(mod, "attempt", attempt)
    monkeypatch.setattr(r5, "make_repo", lambda task, dest, work: dest.mkdir())
    real_run = mod.subprocess.run                           # CI's clone is shallow: the commits count as there
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        t.addfile(tarfile.TarInfo("KNOWN_ANSWER"))
    monkeypatch.setattr(mod.subprocess, "run", lambda argv, **kw: mod.commits if argv[:2] == ["git", "cat-file"]
                        else SimpleNamespace(stdout=tar.getvalue()) if argv[:2] == ["git", "archive"]
                        else real_run(argv, **kw))
    mod.commits, mod.judged = SimpleNamespace(returncode=0), lambda task: True
    monkeypatch.setattr(r5, "score", lambda repo, task, work: {
        "ok": mod.judged(task["id"]), "output": "No module named pytest"} if (repo / "KNOWN_ANSWER").exists() else {
        "ok": mod.right(ran[-1][1]) and [x.name for x in work.iterdir()] == [repo.name]})       # no earlier answer near
    monkeypatch.setattr(mod, "OUT", tmp_path / "runs")
    mod.ran = ran
    return mod


def test_without_a_budget_nothing_runs(trial, capsys):
    assert trial.main(BOTH) == 0
    out = capsys.readouterr().out
    assert "Nothing ran" in out and "counted at gpt-6-luna's, it may really cost more" in out
    assert "codex gpt-6-luna low: roughly $0.08 (at list price)" in out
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
    assert len({r["usd"] for r in rows}) == 1 and rows[0]["usd"] > 0        # no price yet: counted at the old one's
    assert "\ngpt-7-sol: no price known: counted at gpt-6-luna's" in out                # said under the table too
    st = learn.module(paths(), "routing").load_state()
    assert not st.get("counts") and not st.get("outcomes")                           # no pick learns from it


def test_a_worse_one_is_not_offered(trial, capsys):
    trial.right = lambda model: model != "gpt-7-sol" or len(trial.ran) > 4
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert "gpt-7-sol got fewer right: stay with gpt-6-luna" in out and "ccx models use" not in out


def test_none_right_on_either_side_is_no_reason_to_change(trial, capsys):
    trial.right = lambda model: False
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert out.count("| 0/5 |") == 2 and "got 0 of 5 right" in out and "ccx models use" not in out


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
    row = json.loads(next(trial.OUT.glob("*.jsonl")).read_text(encoding="utf-8"))
    assert "ccx models use" not in out and f"ccx show {row['run_id']}" in out


def test_another_model_that_stood_in_does_not_count_for_the_named_one(trial, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_UNSUPPORTED", "gpt-6-luna")               # the account no longer has the old one
    trial.main([*BOTH, "--budget", "1000"])
    out = capsys.readouterr().out
    assert len(trial.ran) == 2 and "gpt-6-luna: not counted (ran on gpt-6.1-sol" in out and "ccx models use" not in out


def test_no_task_starts_once_the_budget_is_spent(trial, capsys):
    assert trial.main([*BOTH, "--budget", "0.0002"]) == 1              # a fake run on gpt-6-luna is $0.000123
    out = capsys.readouterr().out
    assert [m for _, m in trial.ran] == ["gpt-7-sol", "gpt-6-luna"] and "stopped: $0.000246 spent" in out
    assert "ccx models use" not in out


def test_a_new_model_counts_at_its_published_price(trial, capsys, monkeypatch):
    tr = learn.module(paths(), "routing")
    monkeypatch.setattr(tr, "published_prices", lambda: {"gpt-7-sol": {"input": 10.0, "cached": 1.0, "output": 60.0}})
    monkeypatch.setattr(learn, "module", lambda p, name, real=learn.module: tr if name == "routing" else real(p, name))
    a = SimpleNamespace(to="codex", model="gpt-7-sol", old="gpt-6-luna")
    usage = {"input_tokens": 1_000_000, "cache_write_tokens": 200_000, "cache_write_1h_tokens": 100_000,
             "cached_input_tokens": 1_000_000, "output_tokens": 100_000}
    usd, why = trial.cost(paths(), a, "gpt-7-sol", usage)
    assert usd == pytest.approx(10 + 1.25 + 2 + 1 + 6) and "models.dev" in why
    trial.main(BOTH)
    assert "codex gpt-7-sol low: roughly $8.20 (at the price models.dev publishes)" in capsys.readouterr().out
    trial.main([*BOTH, "--budget", "0.0002"])                          # one run of it is over that
    assert trial.ran == [("batch-review-risk", "gpt-7-sol")]


def test_a_new_model_of_a_family_is_not_silently_priced_as_that(trial, capsys, monkeypatch):
    new, p = SimpleNamespace(to="claude", model="claude-opus-6", old="opus"), paths()
    million = {"input_tokens": 1_000_000}
    opus = trial.cost(p, new, "opus", million)[0]
    assert trial.cost(p, new, "claude-opus-6", million) == (
        opus, "no price of its own known: counted at a similar name's, it may really cost more")
    tr = learn.module(p, "routing")
    monkeypatch.setattr(tr, "published_prices", lambda: {"claude-opus-6": {"input": 99.0, "cached": 1, "output": 1}})
    monkeypatch.setattr(learn, "module", lambda p, name, real=learn.module: tr if name == "routing" else real(p, name))
    assert trial.cost(p, new, "claude-opus-6", million)[0] == 99
    one = {"model": "claude-opus-6", "ae_usd": opus, "usage": million}       # ccx's own figure is the family's
    assert trial.spent(p, new, "claude-opus-6", "waiting-evals", one) == 99
    assert trial.spent(p, new, "opus", "waiting-evals", {"model": "opus", "ae_usd": 7, "usage": million}) == 7


def test_a_longer_name_is_not_silently_priced_as_the_one_in_it(trial):
    a, p = SimpleNamespace(to="codex", model="gpt-6.1-sol-pro", old="gpt-6.1-sol"), paths()
    assert "similar name" in trial.cost(p, a, a.model, {"input_tokens": 1})[1]
    assert trial.cost(p, a, a.old, {"input_tokens": 1})[1] == ""


def test_a_price_the_person_wrote_comes_first(trial):
    a, p = SimpleNamespace(to="deepseek", model="deepseek-flash-2", old="deepseek-flash"), paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[providers.deepseek]\nprices."deepseek-flash-2" = { input = 77, cached = 1, output = 1}\n',
                            encoding="utf-8")
    assert trial.cost(p, a, a.model, {"input_tokens": 1_000_000}) == (77, "at the price in tiers.toml")


def test_a_model_put_in_use_still_goes_by_the_old_ones_price(trial):
    from ccx import modeltable
    a, p = SimpleNamespace(to="claude", model="claude-opus-6", old="opus"), paths()
    modeltable.use(p, trial.load_config(p), "claude-opus-6", "opus")
    assert "similar name" in trial.cost(p, a, a.model, {"input_tokens": 1})[1]
    modeltable.back(p, trial.load_config(p))
    assert "similar name" in trial.cost(p, a, a.model, {"input_tokens": 1})[1]
    modeltable.use(p, trial.load_config(p), "gpt-6.3-astra", "gpt-6-luna")          # ccx has a price of its own for it
    assert trial.cost(p, SimpleNamespace(to="codex"), "gpt-6.3-astra", {"input_tokens": 1})[1] == ""


def test_a_routing_skill_from_before_ccx_models_is_named(trial, capsys, monkeypatch):
    monkeypatch.setattr(learn, "module", lambda p, name: SimpleNamespace())
    assert trial.main([*BOTH, "--budget", "5"]) == 1
    assert "ccx skills install --replace --apply" in capsys.readouterr().err and trial.ran == []


def test_the_advice_names_what_ccx_really_runs(trial):
    rows = [{"model": m, "ok": i < n} for m, n in (("claude-opus-6", 3), ("claude-opus-5-5", 5)) for i in range(5)]
    a = SimpleNamespace(model="claude-opus-6", old="claude-opus-5-5", to="claude")
    assert "ccx models use claude-opus-5-5 --for opus --agent claude" in trial.advice(rows, a, "opus")
    assert "ccx models use" not in trial.advice(rows, a, "claude-opus-5-5")
    assert "to stay" in trial.advice([{**r, "ok": r["ok"] and r["model"] == a.old} for r in rows], a, "opus")
    old = SimpleNamespace(model="claude-opus-6", old="opus[1m]", to="claude")
    assert "to stay" not in trial.advice([{**r, "model": {a.old: old.old}.get(r["model"], r["model"])} for r in rows],
                                         old, "opus")
    for r in rows:
        r["ok"] = True
    assert "did no worse" in trial.advice(rows, a, None) and "ccx models" not in trial.advice(rows, a, None)
    assert "ccx models" not in trial.advice(rows, a, a.model)                 # ccx runs the new one already
    for r in rows:
        r["ok"] = r["model"] == a.old
    assert "`ccx models` says how to undo that" in trial.advice(rows, a, a.model)
    short = SimpleNamespace(model="opus", old="claude-opus-5-5", to="claude")
    assert "ccx models use claude-opus-5-5 --for opus" in trial.advice(rows, short, "opus")
    assert trial.newest("opus[1m]") and not trial.newest("claude-opus-6")


def test_what_the_plan_says_about_the_names(trial, capsys):
    p = paths()
    cfg = trial.load_config(p)
    use, notes = trial.names(p, cfg, SimpleNamespace(to="claude", model="claude-opus-6", old="claude-opus-5-5"))
    assert (use, notes) == ("opus", [])                        # the name `ccx models use` knows it by
    use, notes = trial.names(p, cfg, SimpleNamespace(to="claude", model="claude-opus-6", old="opus"))
    assert use == "opus" and "both may be one model" in notes[0]
    use, notes = trial.names(p, cfg, SimpleNamespace(to="claude", model="opus", old="claude-opus-5-5"))
    assert use == "opus" and "already name opus" in notes[0] and "both may be one model" in notes[1]
    both = SimpleNamespace(to="codex", model="gpt-7-sol", old="gpt-6.1-sol")
    trial.modeltable.use(p, cfg, both.model, both.old, agent="codex")
    use, notes = trial.names(p, trial.load_config(p), both)
    assert use == both.model and "already runs gpt-7-sol in place of gpt-6.1-sol" in notes[0] and len(notes) == 1
    assert notes[0].endswith("ccx models back --agent codex")
    trial.modeltable.back(p, cfg, agent="codex")
    trial.modeltable.use(p, cfg, "claude-opus-6", "opus", agent="claude")
    full = SimpleNamespace(to="claude", model="claude-opus-6", old="claude-opus-5-5")
    assert "already runs claude-opus-6 in place of opus" in trial.names(p, trial.load_config(p), full)[1][0]
    trial.modeltable.back(p, cfg, agent="claude")
    assert trial.main(["--to", "codex", "--model", "gpt-7-sol", "--for", "gpt-6-lunna", "--budget", "1"]) == 1
    trial.main(["--to", "codex", "--model", "gpt-6-luna", "--for", "gpt-6-lunna"])
    assert "note: no table of ccx names gpt-6-lunna for codex" in capsys.readouterr().out and trial.ran == []


def test_an_answer_that_stays_behind_stops_it(trial, capsys, monkeypatch):
    import r5
    monkeypatch.setattr(r5.PF, "rmtree", lambda path: False)
    assert trial.main([*BOTH, "--budget", "1000"]) == 1
    assert "a model could read it" in capsys.readouterr().err and trial.ran == []


def test_a_try_that_told_no_tokens_counts_as_estimated(trial):
    a, p = SimpleNamespace(to="codex", model="gpt-7-sol", old="gpt-6-luna"), paths()
    for m in (a.model, a.old):
        assert trial.spent(p, a, m, "waiting-evals", {"model": m, "usage": {}}) == pytest.approx(0.011)


def test_the_plan_says_when_the_budget_will_not_do(trial, capsys):
    trial.main([*BOTH, "--budget", "0.1"])
    assert "That is more than --budget" in capsys.readouterr().out
    trial.main([*BOTH, "--budget", "1"])
    assert "That is more than --budget" not in capsys.readouterr().out


def test_the_budget_that_ends_a_run_is_named(trial, capsys, monkeypatch):
    monkeypatch.setattr(trial, "attempt", lambda p, r5, a, m, *_: {
        "model": m, "task": "x", "arm": m, "ok": None, "why": "max_usd", "usd": 1, "wall_s": 1})
    trial.main([*BOTH, "--budget", "1"])
    assert "stopped: the budget ran out during that run" in capsys.readouterr().out


def test_tests_that_cannot_judge_stop_it_before_anything_is_paid(trial, capsys):
    trial.judged = lambda task: task != "undo-not-verdict"
    assert trial.main([*BOTH, "--budget", "1000"]) == 1
    err = capsys.readouterr().err
    assert "undo-not-verdict do not pass here even with the right answer" in err and "No module named pytest" in err
    assert trial.ran == []


def test_each_run_may_spend_only_what_is_left(trial, monkeypatch):
    capped, real = [], trial.subprocess.run
    monkeypatch.setattr(trial.subprocess, "run", lambda argv, **kw: (
        capped.append(float(argv[argv.index("--max-usd") + 1])) if "--max-usd" in argv else None, real(argv, **kw))[1])
    trial.main([*BOTH, "--budget", "0.0003"])
    assert capped == pytest.approx([0.0003, 0.000177, 0.000054])


@pytest.mark.parametrize("new,old,says", [(5, 5, "ccx models use"), (4, 5, "one task can be chance"),
                                          (3, 5, "stay with OLD."), (2, 2, "nothing speaks for using it"),
                                          (2, 0, "nothing speaks for using it"), (3, 2, "ccx models use")])
def test_what_it_advises(trial, new, old, says):
    rows = [{"model": m, "ok": i < n} for m, n in (("NEW", new), ("OLD", old)) for i in range(5)]
    assert says in trial.advice(rows, SimpleNamespace(model="NEW", old="OLD", to="codex"), "OLD")


@pytest.mark.parametrize("budget", ["nan", "inf", "0", "-1"])
def test_a_budget_that_would_stop_nothing_is_refused(trial, budget):
    with pytest.raises(SystemExit):
        trial.main([*BOTH, "--budget", budget])
    assert trial.ran == []


def test_the_new_one_s_price_does_for_an_old_one_without(trial, capsys):
    assert trial.main(["--to", "codex", "--model", "gpt-6-luna", "--for", "gpt-7-sol"]) == 0
    assert "counted at gpt-6-luna's" in capsys.readouterr().out


def test_without_any_price_it_does_not_start(trial, capsys):
    assert trial.main(["--to", "codex", "--model", "gpt-7-sol", "--for", "gpt-7-luna", "--budget", "5"]) == 1
    assert "no price is known for codex:gpt-7-sol" in capsys.readouterr().err and trial.ran == []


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
