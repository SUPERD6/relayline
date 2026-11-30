"""Engineering checks only: fake CLIs, no paid requests or user tool homes."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
import p4_long_session as P
import p4_receipt as RECEIPT


def tree(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def tasks():
    return [{"id": f"fake-{i}", "repo": "fake", "commit": str(i) * 40,
             "brief": f"Task {i}", "tests": ["tests/test_hidden.py"], "split": "dev"} for i in range(1, 5)]


@pytest.fixture
def fake_engine(tmp_path, monkeypatch):
    ts = tasks()
    fake = ROOT / "tests" / "fakes" / "p4_lead.py"
    log = tmp_path / "calls.jsonl"
    report = {"ok": True, "result": "pass", "commit": "a" * 40}
    monkeypatch.setattr(P.PF, "snapshot", lambda: [])
    monkeypatch.setattr(P.PF, "run_checks", lambda _: report)
    monkeypatch.setattr(P.PF, "between_units", lambda *a, **k: [])
    monkeypatch.setattr(P.PF, "fingerprint", lambda *a, **k: {"commit": "a" * 40})
    monkeypatch.setattr(P.PF, "audit", lambda *a, **k: {"clean": True})
    monkeypatch.setattr(P.PF, "Watch", lambda *a, **k: SimpleNamespace(start=lambda: SimpleNamespace(take=lambda: [], close=lambda: None)))
    monkeypatch.setattr(P.r5.r3, "lead_argv", lambda *a, **k: [sys.executable, str(fake)])
    original_unit = P.PF.Unit
    monkeypatch.setattr(P.PF, "Unit", lambda *a, **k: original_unit(*a, **k, real={"home": tmp_path}))
    monkeypatch.setattr(P.PF, "lead_flags", lambda _: [])

    def prepare(unit):
        unit.tmp.mkdir(parents=True)
        return {**os.environ, "P4_FAKE_LOG": str(log)}

    monkeypatch.setattr(P.PF, "prepare", prepare)
    def cleanup(unit, before, job, sids, keep_repo=False):
        job.close()
        return {"snapshot": True, "unkilled": []}

    monkeypatch.setattr(P.PF, "after_unit", cleanup)
    monkeypatch.setattr(P.r5.r2, "hub_cost", lambda _: {"usd": 0, "review_usd": 0, "run_ids": []})
    material = {t["id"]: {"tar": tree({"source.py": t["id"] + "\n", "tests/test_old.py": "# old"}),
                           "tests": {"tests/test_hidden.py": b"# HIDDEN_GRADE_SENTINEL"}} for t in ts}
    monkeypatch.setattr(P.LC, "material", lambda _, t: material[t["id"]])

    def hidden(repo, names, python, **_):
        assert (repo / "tests/test_hidden.py").read_text() == "# HIDDEN_GRADE_SENTINEL"
        return {"ok": True, "rc": 0, "summary": "HIDDEN_GRADE_SENTINEL", "output": "HIDDEN_GRADE_SENTINEL",
                "environment_error": False}

    monkeypatch.setattr(P, "run_hidden", hidden)
    args = SimpleNamespace(ext_cache=tmp_path / "cache", codex_home=str(tmp_path / "codex"),
                           workdir=tmp_path / "work", out=tmp_path / "results.jsonl", ext_python=sys.executable,
                           wait_quiet=0, budget=5, task_cap=1, timeout=30, pin_commit="", tag="fake",
                           evidence="engineering check")
    return args, ts, log


def test_fake_resume_reset_and_hidden_grade_never_return_to_lead(fake_engine):
    a, ts, log = fake_engine
    assert P.run_experiment(a, ts, P.schedule(ts)) == 0
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(entries) == 8
    assert [x["parent"].strip() for x in entries] == [f"fake-{i}" for i in range(1, 5) for _ in range(2)]
    sessions = {e["session"] for e in entries}
    assert len(sessions) == 2
    for sid in sessions:
        es = [e for e in entries if e["session"] == sid]
        assert [e["turn"] for e in es] == [1, 2, 3, 4]
        assert [e["flag"] for e in es] == ["--session-id", "--resume", "--resume", "--resume"]
    rows = P.read_jsonl(a.out)
    assert len(rows) == 8
    assert all(r["env_clean"] and r["ok"] for r in rows)
    assert all(r["cache_read_tokens"] == r["turn"] * 100 for r in rows)
    assert all(r["context_growth_tokens"] == (r["turn"] - 1) * 100 for r in rows)
    assert all(not (s / "tests/test_hidden.py").exists() for s in a.work.glob("repo-*"))


def test_lead_gets_disable_web_fetch_env(fake_engine, monkeypatch):
    # #510: every lead turn (and, through its environment, every ccx Claude sub-agent) starts with Claude Code's
    # built-in web-fetch agent switched off, so the init event no longer lists it and the audit can pass
    monkeypatch.delenv("CLAUDE_CODE_DISABLE_WEB_FETCH", raising=False)
    a, ts, log = fake_engine
    assert P.run_experiment(a, ts, P.schedule(ts)) == 0
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert entries and all(e["disable_web_fetch"] == "1" for e in entries)
    assert P.CLAUDE_WEB_ENV == {"CLAUDE_CODE_DISABLE_WEB_FETCH": "1"}


def test_budget_reservation_stops_before_next_cli(fake_engine):
    a, ts, log = fake_engine
    a.budget = 1.15
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    assert len(log.read_text().splitlines()) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 2 and sum(r["usd"] for r in rows) == .2
    assert P.summary(rows, 4)["all"]["verdict"] == "Unknown"


def test_unknown_cost_stops_and_keeps_known_child_spend(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    monkeypatch.setattr(P.r5.r3, "last_result", lambda _: {})
    monkeypatch.setattr(P.r5.r2, "hub_cost", lambda _: {"usd": .04, "review_usd": .01, "run_ids": ["r"]})
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 1 and rows[0]["usd"] is None
    assert rows[0]["known_usd"] == .04
    assert P.summary(rows, 4)["all"]["arms"][rows[0]["arm"]]["cost_known_usd"] == .04


def test_summary_requires_paired_complete_denominators_and_reports_both_populations():
    rows = [{"round": 1, "episode": 1, "task": f"t{i}", "arm": arm, "ok": True,
             "usd": 1 if arm == "self" else .5, "wall_s": 2 if arm == "self" else 3,
             "cost_complete": True, "env_clean": i != 0} for i in range(4) for arm in P.ARMS]
    report = P.summary(rows, 4)
    assert report["all"]["verdict"] == "Pass"
    assert report["all"]["ratios"]["cost"] == {"numerator": 2, "denominator": 4, "ratio": .5}
    assert report["env_clean"]["verdict"] == "Unknown"
    assert report["env_clean"]["arms"]["self"]["attempted"] == 3
    assert P.summary(rows[:-1], 4)["all"]["verdict"] == "Unknown"


def test_source_task_rule_and_split():
    assert len(P.TASKS.T) == 12
    assert sum(t["split"] == "dev" for t in P.TASKS.T) == 4
    assert sum(t["split"] == "final" for t in P.TASKS.T) == 8
    assert all(len(t["commit"]) == 40 and t["brief"] for t in P.TASKS.T)
    assert all(t["code_lines"] >= 60 or len(t["code"]) >= 3 for t in P.TASKS.T)
    assert len(P.schedule(P.TASKS.T)) == 24
    import tasks_holdout
    used = {t["commit"] for t in tasks_holdout.T}
    assert not used.intersection(t["commit"] for t in P.TASKS.T)
    assert all(r["parent"]["rc"] == 1 and r["reference"]["rc"] == 0 for r in P.TASKS.SELECTION["accepted"])


def test_success_receipt_never_spills_full_details_even_when_attention_is_needed():
    result = {"ok": True, "run_id": "fake", "status": "done", "summary": "small summary",
              "check": {"passed": True}, "review": {"verdict": "pass", "notes": "PRIVATE_REVIEW"},
              "diff": "PRIVATE_DIFF", "open_questions": ["PRIVATE_QUESTION"]}
    assert not RECEIPT.leadview.clean(result)  # shipped line mode would expand this
    rendered = RECEIPT.render(result)
    assert len(rendered.splitlines()) == 1
    assert all(word not in rendered for word in ("PRIVATE_REVIEW", "PRIVATE_DIFF", "PRIVATE_QUESTION"))
    assert json.loads(rendered)["ok"] is True
    result["ok"] = False
    assert "PRIVATE_DIFF" in RECEIPT.render(result)


def test_scoring_error_preserves_already_observed_cost(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    def broken(*args):
        raise OSError("fake scoring failure")
    monkeypatch.setattr(P, "score", broken)
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    row, = P.read_jsonl(a.out)
    assert row["usd"] == .1
    assert row["error"] == "OSError" and row["env_clean"] is False
    assert row["environment_error"] is True and row["ok"] is None


@pytest.mark.parametrize("action", [[], ["--dry-run"], ["--run"]])
def test_cli_wiring_outside_repo_is_free_and_run_fails_closed(tmp_path, action):
    result = subprocess.run([sys.executable, str(ROOT / "scripts/eval/p4_long_session.py"),
                             "--out", str(tmp_path / "results.jsonl"), *action], cwd=tmp_path,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == (1 if action == ["--run"] else 0), result.stderr
    assert "hard cap" in result.stderr if action == ["--run"] else '"run": false' in result.stdout
    assert not (tmp_path / "results.jsonl").exists()


def test_unknown_budget_and_nonfinite_rejected():
    b = P.Budget(1)
    b.charge(None)
    assert not b.reserve(.01)
    with pytest.raises(SystemExit):
        P.main(["--budget", "nan"])


def test_budget_counts_prior_tags(fake_engine):
    a, ts, log = fake_engine
    P.append_jsonl(a.out, {"tag": "old", "usd": 4.5})
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    assert not log.exists()
    assert len(P.read_jsonl(a.out)) == 1


def test_child_review_repair_cost_is_delta_per_turn(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    calls = {}
    def cost(hub):
        if "ccxlong" not in hub.name:
            return {"usd": 0, "review_usd": 0, "run_ids": []}
        n = calls[hub.name] = calls.get(hub.name, 0) + 1
        return {"usd": n * .05, "review_usd": n * .01,
                "run_ids": [f"run-{i}" for i in range(1, n + 1)]}
    monkeypatch.setattr(P.r5.r2, "hub_cost", cost)
    assert P.run_experiment(a, ts, P.schedule(ts)) == 0
    delegated = [r for r in P.read_jsonl(a.out) if r["arm"] == "ccxlong"]
    assert [r["ccx_run_ids"] for r in delegated] == [[f"run-{i}"] for i in range(1, 5)]
    assert all(r["ccx_review_usd"] == .01 and r["ccx_usd"] == .05 and r["usd"] == .15 for r in delegated)


def test_other_arms_workspaces_and_hubs_are_denied(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    units = []
    prepare = P.PF.prepare
    def capture(unit):
        units.append(unit)
        return prepare(unit)
    monkeypatch.setattr(P.PF, "prepare", capture)
    assert P.run_experiment(a, ts, P.schedule(ts)) == 0
    first, second = units
    assert first.repo in second.hidden and second.repo in first.hidden
    assert first.hub in second.hidden and second.hub in first.hidden
    assert not list(a.work.glob("*.jsonl"))


def test_receipt_wrapper_wiring_from_an_outside_directory(tmp_path):
    # Fake ccx source and tiny leadview module; never import or run a model CLI.
    fake_root = tmp_path / "fake-root"
    (fake_root / "ccx").mkdir(parents=True)
    (fake_root / "ccx/__init__.py").write_text("", encoding="utf-8")
    (fake_root / "ccx/leadview.py").write_text(
        "def line(result):\n    return {k: result[k] for k in ('ok', 'run_id', 'summary')}\n", encoding="utf-8")
    (fake_root / "ccx.py").write_text(
        "import json\nprint(json.dumps({'ok': True, 'run_id': 'fake', 'check': {}, "
        "'summary': 'done', 'diff': 'PRIVATE_DIFF'}, indent=2))\n", encoding="utf-8")
    result = subprocess.run([sys.executable, str(ROOT / "scripts/eval/p4_receipt.py"), "run", "fake"],
                            cwd=tmp_path, env={**os.environ, "CCX_P4_ROOT": str(fake_root)},
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1
    assert json.loads(result.stdout)["run_id"] == "fake"
    assert "PRIVATE_DIFF" not in result.stdout


def test_real_preflight_audit_allows_private_wrapper_and_flags_other_arm(tmp_path):
    real = {key: tmp_path / "person" / key for key in
            ("home", "home_codex", "codex_home", "ccx_home", "hub", "dsh_home", "agents_home",
             "home_claude", "claude_home", "root", "claude_json")}
    real["root_worktrees"] = []
    work = tmp_path / "work"
    other_repo = work / "repo-other"
    u = P.PF.Unit("self", work, work / "repo-self", work / "hub-self", claude="config-dir",
                  real=real, hidden=(other_repo,), flags=P.r5.EXT_FLAGS)
    own_command = f'python "{(u.x / "p4_receipt.py").as_posix()}" run fake'
    assert P.PF.path_hits([own_command], u) == []
    foreign_command = f'cat "{(other_repo / "source.py").as_posix()}"'
    assert P.PF.path_hits([foreign_command], u) == [foreign_command]
    fetch = "curl https://github.com/more-itertools/more-itertools"
    assert P.PF.path_hits([fetch], u) == [fetch]


def _between_hit_at(n, problem="busy: pid 515 python.exe -m pytest"):
    """A fake between-units check that is clean until the n-th call, then reports `problem`."""
    calls = []

    def check(*a, **k):
        calls.append(1)
        return [problem] if len(calls) == n else []
    return check


@pytest.mark.parametrize("episode_size", [4, 1])
def test_interference_marks_only_the_unit_it_overlaps(fake_engine, monkeypatch, episode_size):
    # #515: an outside pytest seen after the 6th unit stops the run (unchanged) and marks that row only; rows that
    # had finished before it, in the same episode or another one, keep env_clean true.
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hit_at(6))
    assert P.run_experiment(a, ts, P.schedule(ts, episode_size=episode_size)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 6
    assert [r["env_clean"] for r in rows] == [True] * 5 + [False]
    assert [r["between_units"] for r in rows] == [[]] * 5 + [["busy: pid 515 python.exe -m pytest"]]
    last = rows[-1]
    same_episode = [r for r in rows[:-1] if (r["round"], r["episode"], r["arm"]) ==
                    (last["round"], last["episode"], last["arm"])]
    assert all(r["env_clean"] for r in same_episode)
    if episode_size == 4:
        assert same_episode        # earlier turns of the interrupted episode are kept clean too
    events = [json.loads(x) for x in a.out.with_suffix(".events.jsonl").read_text().splitlines()]
    assert events[-1]["event"] == "stop" and events[-1]["reason"] == "environment"


def test_a_row_whose_between_check_never_ran_is_not_clean(fake_engine, monkeypatch):
    # #515: the run breaks inside the check after the 3rd unit; that row has no check of its own and is not
    # counted clean, the two rows checked before it stay clean.
    a, ts, log = fake_engine
    calls = []

    def check(*a, **k):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("check broke")
        return []
    monkeypatch.setattr(P.PF, "between_units", check)
    with pytest.raises(RuntimeError):
        P.run_experiment(a, ts, P.schedule(ts))
    rows = P.read_jsonl(a.out)
    assert [r["env_clean"] for r in rows] == [True, True, False]
    assert rows[-1]["between_units"] == [P.BETWEEN_NOT_CHECKED]


def test_round2_mode_failed_step_row_keeps_its_own_check(fake_engine, monkeypatch):
    # #515, round-2 rules (--max-invalid-rows): the 2nd unit's step fails (invalid row, group goes on) and still gets
    # its own, empty check; only the unit the interference overlaps (the 6th) is marked by it.
    a, ts, log = fake_engine
    a.max_invalid_rows = 3
    monkeypatch.setattr(P.PF, "between_units", _between_hit_at(6))
    original, calls = P.Episode.step, []

    def step(self, *args, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("lead broke")
        return original(self, *args, **kw)
    monkeypatch.setattr(P.Episode, "step", step)
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 6 and rows[1]["error"] == "RuntimeError"
    assert [r["between_units"] for r in rows] == [[]] * 5 + [["busy: pid 515 python.exe -m pytest"]]
    # The failed episode's later turns resume a failed session (environment_error, unchanged rule) and are not clean
    # for that reason; the other episode, untouched by the failure and the interference, stays clean throughout.
    assert all(r["env_clean"] is (not r["environment_error"] and not r["between_units"]) for r in rows)
    other = [r for r in rows if r["arm"] != rows[1]["arm"]]
    assert other and all(r["env_clean"] for r in other)


# ---- #603: --interference-policy record (default stop, unchanged) ----------------------------------------------

BUSY = "busy (seen while running): pid 515 python.exe -m pytest"      # seen by the watcher: not carried on
RUNNING = "busy: pid 515 python.exe -m pytest"                                       # running when the unit ended


def _between_hits(calls_hit, problem=BUSY):
    """A fake between-units check that reports `problem` on the calls whose 1-based number is in `calls_hit`."""
    calls = []

    def check(*a, **k):
        calls.append(1)
        return [problem] if len(calls) in calls_hit else []
    return check


def _record(a, share=.5, streak=None):
    a.interference_policy, a.min_clean_share, a.max_consecutive_interfered = "record", share, streak
    return a


def _stop_event(a):
    return [json.loads(x) for x in a.out.with_suffix(".events.jsonl").read_text().splitlines()][-1]


def test_record_mode_marks_the_overlapped_rows_and_goes_on(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({3, 6}))
    assert P.run_experiment(_record(a, .5), ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    assert len(rows) == 8
    # rows (turn, arm): 1 self/1, 2 ccxlong/1, 3 ccxlong/2, 4 self/2, 5 self/3, 6 ccxlong/3, 7 ccxlong/4, 8 self/4;
    # the hits on rows 3 and 6 are the ccxlong lead session, so its 4th turn is marked too, the self session is not
    assert [r["env_clean"] for r in rows] == [True, True, False, True, True, False, False, True]
    assert [bool(r["interference"]) for r in rows] == [False, False, True, False, False, True, True, False]
    assert rows[2]["interference"] == [BUSY] and rows[2]["between_units"] == [BUSY]
    assert all(r["interference_policy"] == "record" and r["min_clean_share"] == .5 for r in rows)
    event = _stop_event(a)
    assert event["event"] == "complete" and event["interference"]["interfered_rows"] == 3
    block = P.interference_block(rows)
    assert (block["rows"], block["interfered_rows"], block["env_clean_rows"], block["clean_share"]) == (8, 3, 5, .625)
    assert BUSY in block["processes_seen"]
    summ = P.summary(rows, 4)
    assert summ["interference"]["clean_share"] == .625
    # #641: the summary carries the primary analysis the block names, whole units (a marked row takes its partner)
    free = summ["outside_free"]["arms"]
    assert free["self"]["attempted"] == free["ccxlong"]["attempted"] == 1   # 4 units, 3 marked
    assert len(P.outside_free_rows(rows)) == 2


def test_record_mode_stops_when_the_clean_share_cannot_be_reached(fake_engine, monkeypatch):
    # 8 planned rows, clean share at least .6: at most 3 rows may be interfered with; the 4th stops the run.
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({1, 2, 3, 4, 5}))
    assert P.run_experiment(_record(a, .6), ts, P.schedule(ts)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 4 and not any(r["env_clean"] for r in rows)
    assert _stop_event(a)["reason"] == "interference_share"


def test_record_mode_share_at_the_limit_does_not_stop(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    # a hit on row 1 marks the whole self lead session (rows 1, 4, 5, 8): 4 of 8 = exactly share .5
    monkeypatch.setattr(P.PF, "between_units", _between_hits({1}))
    assert P.run_experiment(_record(a, .5), ts, P.schedule(ts)) == 0
    assert len(P.read_jsonl(a.out)) == 8


def test_record_mode_stops_after_consecutive_interfered_rows(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({2, 3}))
    assert P.run_experiment(_record(a, .1, streak=2), ts, P.schedule(ts)) == 2
    assert len(P.read_jsonl(a.out)) == 3
    assert _stop_event(a)["reason"] == "interference_streak"


def test_record_mode_still_stops_on_other_environment_problems(fake_engine, monkeypatch):
    # a moved checkout, a changed CLI version or an unlistable machine is not "outside work": the run stops as before
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({2}, "task file changed"))
    assert P.run_experiment(_record(a, .1), ts, P.schedule(ts)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 2 and rows[-1]["interference"] == [] and rows[-1]["env_clean"] is False
    assert _stop_event(a)["reason"] == "environment"
    assert P.split_interference(["busy: cannot list processes"]) == (["busy: cannot list processes"], [])


@pytest.mark.parametrize("policy", [None, "stop"])
def test_default_mode_is_unchanged(fake_engine, monkeypatch, policy):
    # no option (or the explicit default): outside work stops the run at once and rows carry none of the new fields
    a, ts, log = fake_engine
    if policy:
        a.interference_policy = policy
    monkeypatch.setattr(P.PF, "between_units", _between_hits({3}))
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 3 and [r["env_clean"] for r in rows] == [True, True, False]
    assert not any(k in r for r in rows for k in ("interference", "interference_policy", "min_clean_share"))
    event = _stop_event(a)
    assert event["reason"] == "environment" and "interference" not in event
    assert "interference" not in P.summary(rows, 4)


def test_interference_options_are_validated_and_default_off():
    base = ["--run", "--budget", "1"]
    a = P.parser().parse_args(base)
    assert (a.interference_policy, a.min_clean_share, a.max_consecutive_interfered) == ("stop", None, None)
    P.resolve_options(a)
    for argv in (["--interference-policy", "record"],
                 ["--interference-policy", "record", "--min-clean-share", "0"],
                 ["--interference-policy", "record", "--min-clean-share", "1.5"],
                 ["--interference-policy", "record", "--min-clean-share", ".5", "--max-consecutive-interfered", "0"],
                 ["--min-clean-share", ".5"]):
        with pytest.raises(SystemExit):
            P.resolve_options(P.parser().parse_args([*base, *argv]))
    ok = P.parser().parse_args([*base, "--interference-policy", "record", "--min-clean-share", ".7"])
    P.resolve_options(ok)


def test_unified_summary_gives_primary_and_sensitivity_for_a_record_run(fake_engine, monkeypatch):
    import unified_summary as U
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({3}))
    assert P.run_experiment(_record(a, .5), ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    result = U.p4(rows, "fake", ("self", "ccxlong"))
    assert result["interference"]["interfered_rows"] == 3 and result["interference"]["rows"] == 8
    assert sum(s["attempted"] for s in result["all"]["arms"].values()) == 8
    assert sum(s["attempted"] for s in result["env_clean"]["arms"].values()) == 5
    assert "(primary)" in U.text_report(result) and "(sensitivity)" in U.text_report(result)
    plain = U.p4([{k: v for k, v in r.items() if not k.startswith("interference")} for r in rows],
                 "fake", ("self", "ccxlong"))
    assert "interference" not in plain and "(primary)" not in U.text_report(plain)


def test_record_mode_work_still_running_at_unit_end_marks_the_next_row_too(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({3}, RUNNING))
    assert P.run_experiment(_record(a, .1), ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    assert [bool(r["interference"]) for r in rows[:4]] == [False, False, True, True]     # later rows: session marks
    assert [r["env_clean"] for r in rows[:4]] == [True, True, False, False]
    assert "still running when the previous unit ended" in rows[3]["interference"][0]


def test_record_mode_marks_the_later_turns_of_an_interfered_lead_session(fake_engine, monkeypatch):
    # one four-turn session per arm: row 2 is the second arm's first turn; its later turns share that lead session
    a, ts, log = fake_engine
    monkeypatch.setattr(P.PF, "between_units", _between_hits({2}))
    assert P.run_experiment(_record(a, .1), ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    hit = rows[1]
    same = [r for r in rows if (r["round"], r["episode"], r["arm"]) == (hit["round"], hit["episode"], hit["arm"])]
    assert len(same) == 4 and all(r["interference"] for r in same)
    assert all(not r["interference"] for r in rows if r not in same)


def test_record_mode_threshold_edge_and_outside_free_share():
    assert P.interference_stop(1, 1, 10, .9, None) is None            # 1 of 10 flagged keeps .9 reachable
    assert P.interference_stop(2, 1, 10, .9, None) == "interference_share"
    assert P.interference_stop(0, 0, 10, 1.0, None) is None
    rows = [{"interference_policy": "record", "arm": "self", "env_clean": c, "interference": i,
             "min_clean_share": .5} for c, i in ((True, []), (False, []), (False, [BUSY]), (True, []))]
    block = P.interference_block(rows)
    assert block["clean_share"] == .5 and block["outside_free_share"] == .75


START_BUSY = "busy: pid 515 python.exe -m pytest"        # what the start-of-run check sees (#616)


def _start_check(monkeypatch, busy=(START_BUSY,), problems=()):
    """A start-of-run check that sees `busy` on the machine; it honours Options.allow_busy as preflight does."""
    seen = []

    def checks(o):
        seen.append(o.allow_busy)
        probs = list(problems) + ([] if o.allow_busy else list(busy))
        rep = {"ok": not probs, "problems": probs, "result": "pass" if not probs else "fail", "commit": "a" * 40}
        if o.allow_busy:
            rep["busy_seen"] = list(busy)
        return rep
    monkeypatch.setattr(P.PF, "run_checks", checks)
    return seen


def test_record_mode_starts_on_a_busy_machine_and_marks_the_first_unit(fake_engine, monkeypatch):
    # #616: outside work running at the start does not refuse the run; it overlaps the first unit like work seen
    # between units, and is kept in the run's metadata
    a, ts, log = fake_engine
    seen = _start_check(monkeypatch)
    assert P.run_experiment(_record(a, .4), ts, P.schedule(ts)) == 0
    assert seen == [True]
    rows = P.read_jsonl(a.out)
    assert len(rows) == 8
    start = "busy (running when the run started): pid 515 python.exe -m pytest"
    assert rows[0]["interference"] == [start] and rows[0]["between_units"] == [start]
    assert rows[0]["env_clean"] is False and rows[0]["interference_policy"] == "record"
    # only the first unit and the later turns of its lead session (self: rows 1, 4, 5, 8) are marked
    assert [bool(r["interference"]) for r in rows] == [True, False, False, True, True, False, False, True]
    event = _stop_event(a)
    assert event["event"] == "complete" and event["interference"]["busy_at_start"] == [START_BUSY]


def test_record_mode_without_outside_work_at_the_start_records_nothing_extra(fake_engine, monkeypatch):
    a, ts, log = fake_engine
    _start_check(monkeypatch, busy=())
    assert P.run_experiment(_record(a, .5), ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    assert not any(r["interference"] for r in rows) and all(r["env_clean"] for r in rows)
    assert _stop_event(a)["interference"]["busy_at_start"] == []


@pytest.mark.parametrize("policy", [None, "stop"])
def test_stop_mode_still_refuses_to_start_on_a_busy_machine(fake_engine, monkeypatch, capsys, policy):
    # #616: the default is unchanged: busy at the start refuses, no unit runs, nothing is written
    a, ts, log = fake_engine
    if policy:
        a.interference_policy = policy
    seen = _start_check(monkeypatch)
    assert P.run_experiment(a, ts, P.schedule(ts)) == 2
    assert seen == [False]
    assert f"P4 preflight refused: {START_BUSY}" in capsys.readouterr().err
    assert not log.exists() and not a.out.exists() and not a.out.with_suffix(".events.jsonl").exists()


def test_record_mode_still_refuses_to_start_on_any_other_problem(fake_engine, monkeypatch, capsys):
    a, ts, log = fake_engine
    _start_check(monkeypatch, problems=("task file changed",))
    assert P.run_experiment(_record(a, .5), ts, P.schedule(ts)) == 2
    err = capsys.readouterr().err
    assert "P4 preflight refused: task file changed" in err and "refused: busy" not in err
    assert not log.exists() and not a.out.exists()


def test_record_mode_does_not_go_with_wait_quiet():
    a = P.parser().parse_args(["--run", "--budget", "1", "--interference-policy", "record",
                               "--min-clean-share", ".5", "--wait-quiet", "5"])
    with pytest.raises(SystemExit):
        P.resolve_options(a)
