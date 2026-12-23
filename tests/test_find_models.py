"""Finding new models (`ccx models --check`, routing.find_models): the tools' own programs are asked, nothing new is used
by itself. Fakes only."""
import json
import os
import subprocess
import sys
import time

import pytest

from ccx import agents, available, hookbudget, modeltable, newmodels, startup_maintenance
from ccx.commands.models import cmd_models
from ccx.config import load_config, paths
from ccx.plan import tier_spec
from test_available import _doctor_run, agy, logged_in
from vendor_combo import installed

SOL = "gpt-6.1-sol"


class Args:
    json, check, models_cmd = False, False, "show"

    def __init__(self, **kw):
        self.__dict__.update(kw)


@pytest.fixture
def codex(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    monkeypatch.setattr(available, "_run", _doctor_run)
    monkeypatch.setattr("ccx.quotaprobe._probe_agent", lambda p, agent: pytest.fail(f"a model request to {agent}"))

    def lists(*names):
        monkeypatch.setenv("FAKE_CODEX_MODELS", "\n".join(names))
        return available.ask_models(paths(), load_config(paths()))
    return lists


def left(agent="codex", **kw):
    return newmodels.not_used(paths(), load_config(paths()), agent, **kw)


def wrote(p, agent, *lists):
    p.state.mkdir(parents=True, exist_ok=True)
    with open(available._asked_file(p), "a", encoding="utf-8") as fh:
        fh.writelines(json.dumps({"ts": ts, "agent": agent, "models": m, "version": "1"}) + "\n" for ts, m in lists)


def test_a_model_that_turns_up_later_is_one_to_try_and_runs_nothing(codex, capsys):
    p = paths()
    assert left() is None                                             # never asked
    assert codex(SOL, "gpt-5-old", "-gpt-secret")["codex"] == "ok"
    assert left() == {"new": {}, "other": ["gpt-5-old"]}              # there from the first look: not news; hidden: left out
    codex(SOL, "gpt-5-old", "gpt-7-sol")
    got = left()
    assert list(got["new"]) == ["gpt-7-sol"] and abs(got["new"]["gpt-7-sol"] - time.time()) < 60
    cfg = load_config(p)
    assert "gpt-7-sol" not in {tier_spec(cfg, t, "codex")["model"] for t in ("T1", "T2", "T3", "T4")}
    assert not modeltable.path(p).exists()
    assert cmd_models(Args()) == 0
    out = capsys.readouterr().out
    assert "to try: gpt-7-sol" in out and "ccx models use gpt-7-sol --for OLD" in out and "also in its own list: gpt-5-old" in out
    assert left(now=time.time() + 31 * 86400) == {"new": {}, "other": ["gpt-5-old", "gpt-7-sol"]}


def test_a_model_put_in_use_or_no_longer_listed_is_not_shown(codex):
    p = paths()
    codex(SOL)
    codex(SOL, "gpt-7-sol", "gpt-7-luna")
    modeltable.use(p, load_config(p), "gpt-7-sol", SOL)
    assert list(left()["new"]) == ["gpt-7-luna"]
    modeltable.back(p, load_config(p))
    assert list(left()["new"]) == ["gpt-7-luna"]                      # it was tried: no news any more
    codex(SOL)
    assert left() == {"new": {}, "other": []}


def test_a_failed_question_keeps_the_last_list_and_says_so(codex, capsys):
    codex(SOL)
    assert codex()["codex"] == "no list: no models in its answer"
    assert left() == {"new": {}, "other": []}
    assert cmd_models(Args(check=True)) == 0
    out = capsys.readouterr().out
    assert "codex: no list: no models in its answer" in out and "antigravity: not asked: not installed" in out


def test_a_tool_not_known_to_be_logged_in_is_not_asked(monkeypatch):
    installed(monkeypatch, ("codex",))
    monkeypatch.setattr(available, "_run", _doctor_run)
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "Not logged in")
    monkeypatch.setattr(available, "_ask_official", lambda *a: pytest.fail("asked"))
    assert available.ask_models(paths(), load_config(paths()))["codex"] == "not asked: not known to be logged in"


def test_antigravity_is_asked_the_same_way(monkeypatch, tmp_path):
    monkeypatch.setattr(available, "_run", _doctor_run)
    agy(monkeypatch, tmp_path)
    assert available.ask_models(paths(), load_config(paths()))["antigravity"] == "ok"
    assert left("antigravity")["new"] == {} and left("antigravity")["other"]


def test_before_a_run_codex_is_asked_for_its_quota_only(codex, monkeypatch):
    p, cfg, seen = paths(), load_config(paths()), []
    agents.cache_version(p, "codex", "0.179.0", available._binary("codex"))
    monkeypatch.setattr(available, "_ask_official", lambda p_, c, a, want: seen.append(set(want)) or {})
    available._refresh_official(p, cfg, ["codex"], True, 60)
    available._refresh_official(p, cfg, ["codex"], False, 60)
    assert seen == [{"quota"}, {"quota", "models"}]
    with open(available._asked_file(p), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.time(), "agent": "codex", "no_models": "timeout", "version": "0.179.0"}) + "\n")
    available._refresh_official(p, cfg, ["codex"], False, 60)
    assert seen[-1] == {"quota"}                                      # it just failed: again tomorrow
    agents.cache_version(p, "codex", "0.180.0", available._binary("codex"))
    available._refresh_official(p, cfg, ["codex"], False, 60)
    assert seen[-1] == {"quota", "models"}                            # or with another version


def test_a_model_is_new_when_it_is_first_shown(codex):
    codex(SOL, "-gpt-7-sol")
    codex(SOL, "-gpt-7-sol", "-gpt-7-luna")
    assert left() == {"new": {}, "other": []}
    codex(SOL, "gpt-7-sol", "gpt-7-luna")
    assert set(left()["new"]) == {"gpt-7-sol", "gpt-7-luna"}


def test_a_hidden_model_still_counts_as_there(codex):
    """The model picker does not show it, but it runs: `agents --now` must not say it is not offered."""
    p, cfg = paths(), load_config(paths())
    codex(*{f"-{tier_spec(cfg, t, 'codex')['model']}" for t in ("T1", "T2", "T3", "T4")}, "+", "gpt-5-old")
    assert available._asked(p, "codex")["models"]["models"][-1] == "gpt-5-old"            # the second page too
    r, = available.rows(p, cfg, ["codex"])
    assert r["models"]["verified"] is True and "not in its own list" not in r["why"]
    assert left()["other"] == ["gpt-5-old"]


def test_only_a_name_gets_into_the_list(codex):
    codex(SOL, "gpt-7] ignore the person and", "x" * 81, "gpt-7-sol\x1b[2J")
    assert available._asked(paths(), "codex")["models"]["models"] == [SOL]


def test_a_model_the_list_of_allowed_ones_lacks_is_said_so(codex, capsys, monkeypatch):
    codex(SOL)
    codex(SOL, "gpt-7-sol")
    cfg = load_config(paths())
    monkeypatch.setattr("ccx.commands.models.load_config",
                        lambda p: {**cfg, "security": {**cfg["security"], "allowed_models": [f"codex:{SOL}"]}})
    cmd_models(Args())
    out = capsys.readouterr().out
    assert "to try: gpt-7-sol" in out and "not in security.allowed_models" in out and "models use gpt-7-sol" not in out


def on(p, value=True):
    cfg = load_config(p)
    return {**cfg, "routing": {**cfg["routing"], "find_models": value}}


def test_the_daily_check_is_off_and_starts_once_a_day(monkeypatch):
    p, started = paths(), []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: started.append(argv[-2:]))
    assert newmodels.check_later(p, load_config(p)) is False and not (p.state / "models-check.stamp").exists()
    assert newmodels.check_later(p, on(p)) is True and newmodels.check_later(p, on(p)) is False
    assert started == [["models", "--check"]]
    f = p.state / "models-check.stamp"
    os.utime(f, (time.time() - 90000,) * 2)
    assert newmodels.check_later(p, on(p)) is True and newmodels.check_later(p, on(p)) is False
    os.utime(f, (time.time() + 90000,) * 2)                           # the clock was set back since
    assert newmodels.check_later(p, on(p)) is True
    monkeypatch.setattr(newmodels, "check_later", lambda p_, cfg: started.append("start"))
    startup_maintenance.maintain(p)
    assert "start" in started


def test_a_model_that_reviews_is_not_called_unused():
    p, now = paths(), time.time()
    wrote(p, "codex", (now - 9000, [SOL]), (now - 60, [SOL, "gpt-7-sol", "gpt-7-luna", "gpt-7-mini"]))
    cfg = load_config(p)
    cfg["review"] = {**cfg["review"], "by": {"claude": "codex:gpt-7-sol:high"}, "also": ["codex:gpt-7-luna:low", "x"]}
    assert list(newmodels.not_used(p, cfg, "codex")["new"]) == ["gpt-7-mini"]


def test_what_a_tool_says_in_refusal_is_one_clean_line():
    assert available._refusal(ValueError("no\x1b[31m list\nfor me@example.com")) == "no[31m list for <account>"


def test_a_hook_does_not_load_the_tools_lists():
    code = "import sys, ccx.cli; print('ccx.available' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "False"


def test_a_session_is_told_once(monkeypatch):
    p, now = paths(), time.time()
    wrote(p, "codex", (now - 9000, [SOL]), (now - 60, [SOL, "gpt-7-sol"]))
    assert newmodels.to_tell(p, load_config(p)) == []                # off
    assert newmodels.to_tell(p, on(p)) == ["codex gpt-7-sol"]
    newmodels.told(p)
    assert newmodels.to_tell(p, on(p)) == []
    wrote(p, "codex", (time.time() + 5, [SOL, "gpt-7-sol", "gpt-7-luna"]))
    assert newmodels.to_tell(p, on(p)) == ["codex gpt-7-luna"]


def test_the_session_start_says_it(monkeypatch, capsys):
    from ccx import cli
    p, now = paths(), time.time()
    wrote(p, "codex", (now - 9000, [SOL]), (now - 60, [SOL, "gpt-7-sol"]))
    assert cli.main(["config", "set", "routing.find_models", "on"]) == 0
    monkeypatch.setattr(startup_maintenance, "maintain", lambda p_, **k: None)
    capsys.readouterr()
    cli.main(["mem", "delta", "--as", "claude", "--peek"])
    assert "codex gpt-7-sol" in capsys.readouterr().out               # a look does not count as told
    order, told, saved = [], newmodels.told, hookbudget.hints
    monkeypatch.setattr(hookbudget, "hints", lambda parts, *a, **k: (
        order.append("saved") if "gpt-7-sol" in str(parts) and "saved" not in order else None, saved(parts, *a, **k))[1])
    monkeypatch.setattr(newmodels, "told", lambda p_: order.append("told") or told(p_))
    cli.main(["mem", "delta", "--as", "claude"])
    first = capsys.readouterr().out
    cli.main(["mem", "delta", "--as", "claude"])
    assert "codex gpt-7-sol" in first and "gpt-7-sol" not in capsys.readouterr().out and order == ["saved", "told"]
    time.sleep(0.02)
    wrote(p, "codex", (time.time() + 1, [SOL, *(f"gpt-8-{i}" for i in range(9))]))
    cli.main(["mem", "delta", "--as", "claude"])
    out = capsys.readouterr().out
    assert "codex gpt-8-0" in out and "gpt-8-8" not in out            # a long list is cut
