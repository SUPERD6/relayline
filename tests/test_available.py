"""`ccx agents --now` (ccx/available.py): which AI can take work now. Fakes only: no real CLI, account or model."""
import json
import os
import time
from pathlib import Path

import pytest

from ccx import agents, available, cliparts, doctor, ledger, quota, quotaprobe      # doctor now: imported later it would keep a fake find_bin
from ccx.config import claude_home, codex_home, load_config, paths
from test_ccx import FAKES, Env
from vendor_combo import installed

WEEK = 10080


def codex_quota(used, *, age_min=1.0, resets_in_h=72.0, minutes=WEEK, name="a", secondary=None, paid=False):
    """A Codex session file with one quota line, read `age_min` minutes ago. `paid`: the account has credits; None: not
    said (ccx/overflow.py)."""
    at = time.time() - age_min * 60
    f = codex_home() / "sessions" / time.strftime("%Y/%m/%d", time.localtime(at)) / f"rollout-{name}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    line = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)), "type": "event_msg", "payload": {
        "type": "token_count", "rate_limits": {"primary": {
            "used_percent": used, "window_minutes": minutes, "resets_at": int(time.time() + resets_in_h * 3600)}}}}
    if secondary:
        line["payload"]["rate_limits"]["secondary"] = {
            "used_percent": secondary[0], "window_minutes": secondary[1], "resets_at": int(time.time() + 72 * 3600)}
    if paid is not None:
        line["payload"]["rate_limits"]["credits"] = {"has_credits": paid, "unlimited": False, "balance": None}
    f.write_text(json.dumps(line) + "\n", encoding="utf-8")
    os.utime(f, (at, at))


def claude_quota(used, *, age_min=1.0, resets_in_h=3.0, window="five_hour", minutes=300, paid=False):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    with open(p.state / "quota.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.time() - age_min * 60, "agent": "claude", "window": window, "used": used,
                             "resets_at": time.time() + resets_in_h * 3600, "window_minutes": minutes,
                             **({} if paid is None else {"paid": paid})}) + "\n")


def ran(agent, ok, *, kind=None, age_min=1.0, model="m", first=(), **more):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    with open(p.ledger, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"run_id": f"r{time.time_ns()}", "ts": time.time() - age_min * 60, "ok": ok, "kind": kind,
                             "to": agent, "rungs": [*first, f"{agent}:{model}:medium"], **more}) + "\n")


def logged_in(*names):
    for name in names:
        home, file = {"codex": (codex_home(), "auth.json"), "claude": (claude_home(), ".credentials.json")}[name]
        (home / file).write_text("must never be shown", encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_process(request, monkeypatch):
    """Reading what is on record starts nothing; a test that asks the tools says so with `asks`."""
    if "asks" not in request.fixturenames and request.cls is None:
        monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail(f"started {a[0]}"))
        monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail(f"started {a[0]}"))


@pytest.fixture
def asks(monkeypatch):
    """Answers of the tools' own commands, and which were asked."""
    seen, answers = [], {}

    def ask(argv):
        agent = next(a for a in agents.NAMES if any(f"fake_{a}." in x for x in argv))
        seen.append((agent, argv[-1]))
        if argv[-1] == "--version":
            return 0, f"{agent} 1.2.3 (fake)"
        return answers.get(agent, (0, "Logged in using a fake"))
    monkeypatch.setattr(available, "_run", ask)
    return seen, answers


def no_own_answer(monkeypatch):
    """The tools' own quota questions fail, so what is left is the request to a model. -> who was asked."""
    seen = []
    monkeypatch.setattr(available, "_ask_official", lambda p, cfg, a, want: seen.append(a) or {"quota": [], "error": "x"})
    return seen


def row(agent, **how):
    return next(r for r in available.rows(paths(), load_config(paths()), **how) if r["agent"] == agent)


# ---------------------------------------------------------------- the four cases, and the shape they share
def test_not_installed(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("codex")
    codex_quota(5)                       # a login file and a good reading do not make a missing tool usable
    r = row("codex")
    assert r["installed"] == {"ok": False, "version": None, "at": None}
    assert (r["usable"], r["quota"], r["login"]["state"]) == ("no", [], "unknown")
    assert r["why"] == "not installed"


def test_logged_out(monkeypatch, asks):
    installed(monkeypatch, ("codex", "claude"))
    asks[1]["claude"] = (1, '{"loggedIn": false}')
    claude_quota(0.1)
    before = time.time()
    r = row("claude", ask=True)
    assert r["usable"] == "no"
    assert r["login"]["state"] == "no" and r["login"]["source"] == "official_cli" and r["login"]["at"] >= int(before)
    assert "`claude`" in r["why"]        # where to log in: the tool itself, not ccx


def test_an_old_reading_is_shown_with_its_time_but_not_taken_as_quota_left(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(20, age_min=180)
    r = row("codex")
    assert r["usable"] == "unknown" and "tight" not in r
    q, = r["quota"]
    assert (q["window"], q["used"], q["source"]) == ("seven_day", 0.2, "codex_sessions")
    assert abs(time.time() - 180 * 60 - q["at"]) < 5
    assert "old reading" in r["why"]


def test_nothing_known(monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    r = row("claude")                    # no login file, no reading: a keychain login may exist
    assert r["usable"] == "unknown" and r["quota"] == []
    assert r["login"] == {"state": "unknown", "source": None, "at": None}
    logged_in("codex")
    r = row("codex")
    assert r["login"]["state"] == "yes" and r["login"]["source"] == "login_file"
    assert r["usable"] == "unknown" and r["why"] == "quota unknown"


def test_a_fresh_reading_with_room_is_usable(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(20)
    r = row("codex")
    assert r["usable"] == "yes" and r["models"]["source"] == "config" and r["models"]["verified"] is False
    assert r["models"]["list"][0] == load_config(paths())["tiers"]["T4"]["codex"]["model"]
    assert set(r) == {"agent", "installed", "login", "models", "quota", "paid_overflow", "usable", "why"}
    assert "must never be shown" not in json.dumps(r)


# ---------------------------------------------------------------- quota
def test_used_up_until_the_reset_even_when_the_reading_is_old(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(100, age_min=600)
    r = row("codex")
    assert r["usable"] == "no" and r["tight"] is True and "used up" in r["why"]


def test_a_window_that_has_reset_is_not_zero_use(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(100, age_min=600, resets_in_h=-1)
    r = row("codex")
    assert r["usable"] == "unknown" and r["quota"][0]["used"] is None and "has reset" in r["why"]


def test_two_windows_and_a_change_of_plan(monkeypatch):
    """The used-up window decides, also when an older session file has another length under the same name."""
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(100, resets_in_h=2, minutes=300, name="new", secondary=(40, WEEK))
    want = [("five_hour", 1.0), ("seven_day", 0.4)]
    assert sorted((q["window"], q["used"]) for q in row("codex")["quota"]) == want
    codex_quota(10, age_min=600, name="old")                               # primary was the weekly one then
    r = row("codex")
    assert sorted((q["window"], q["used"]) for q in r["quota"]) == want
    assert r["usable"] == "no" and "5-hour" in r["why"]


def test_two_windows_of_one_length_keep_the_newer_reading(monkeypatch):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(1, age_min=600, minutes=300, name="old", secondary=(20, WEEK))
    codex_quota(100, name="new")
    r = row("codex")
    assert [(q["window"], q["used"]) for q in r["quota"]] == [("seven_day", 1.0)] and r["usable"] == "no"


def test_one_old_window_keeps_the_answer_unknown(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    p = paths()
    claude_quota(0.1)
    with open(p.state / "quota.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.time() - 2 * 86400, "agent": "claude", "window": "seven_day", "used": 0.5,
                             "resets_at": time.time() + 86400, "window_minutes": WEEK}) + "\n")
    assert row("claude")["usable"] == "unknown" and "weekly quota 50% left, resets " in row("claude")["why"] and "(old reading, " in row("claude")["why"]


def test_every_quota_reader_says_where_from():
    from ccx.lang import table
    for name in agents.quota_readers():
        assert all(f"avail_src_{agents.get(name).quota_source}" in words for words in table().values()), name


def test_tight_is_the_line_route_uses(monkeypatch):
    from ccx.plan import quota_candidates
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    p, cfg = paths(), load_config(paths())
    codex_quota(80)
    assert "tight" not in row("codex") and not quota_candidates(p, cfg, ["codex"])["tight"]
    codex_quota(81)
    assert row("codex")["tight"] is True and quota_candidates(p, cfg, ["codex"])["tight"]
    assert row("codex")["usable"] == "yes"


def answered(*lines, age_min=1.0, name="s", said="secret", error=None):
    """A Claude Code conversation of the person's own whose last lines are `lines`: a model, None for a refusal that
    says `said` and carries `error`, or (said, error) of another one."""
    lines = [(said, error) if m is None else m for m in lines]
    f = claude_home() / "projects" / "x" / f"{name}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    at = time.time() - age_min * 60

    def stamp(i):                          # a second apart, the last one at `age_min`
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at - len(lines) + 1 + i))
    f.write_text("cut line\n" + "".join(json.dumps({"type": "assistant", "timestamp": stamp(i), **(
        {"isApiErrorMessage": True, "error": m[1]} if type(m) is tuple else {}), "message": {
            "model": "<synthetic>" if type(m) is tuple else m,
            "content": [{"type": "text", "text": m[0] if type(m) is tuple else "secret"}]}}) + "\n"
        for i, m in enumerate(lines)) + '{"type": "user"}\n', encoding="utf-8")
    os.utime(f, (at, at))


@pytest.mark.parametrize("quota_", ["none", "old", "reset"])
def test_just_used_can_be_used_though_nobody_knows_what_is_left(monkeypatch, quota_):
    installed(monkeypatch, ("claude",))
    if quota_ != "none":
        claude_quota(0.2, age_min=300, resets_in_h=3 if quota_ == "old" else -1)
    answered("claude-x", age_min=90)
    assert row("claude")["usable"] == "unknown" and row("claude")["login"]["state"] == "yes"     # too long ago
    answered("claude-x")
    r = row("claude")
    assert r["usable"] == "yes" and "how much quota is left is not known" in r["why"]
    assert [q["used"] for q in r["quota"]] == {"none": [], "old": [0.2], "reset": [None]}[quota_]
    assert [q.get("old") for q in r["quota"]] == [True] * (quota_ != "none")
    assert "secret" not in json.dumps(r)


def test_what_does_not_count_as_just_used(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    for lines in (("claude-x", None), ("deepseek-x",), ()):                # refused since; another vendor behind it
        answered(*lines)
        assert row("claude")["usable"] == "unknown", lines
    for lines in (("claude-x", "deepseek-x"), ("claude-x", "deepseek-x", None), ("claude-x", "<synthetic>")):
        answered(*lines)                                                   # nothing about Claude either way
        assert row("claude")["usable"] == "yes", lines
    for i in range(6):                                                     # nor do they hide what Claude said before
        answered("deepseek-x", None, age_min=0.1, name=f"other{i}")
    assert row("claude")["usable"] == "yes"
    answered("claude-x", age_min=5)
    answered(None, name="newer")
    assert row("claude")["usable"] == "unknown"
    answered("claude-x")
    claude_quota(1.0)                                                      # a current reading says more
    assert row("claude")["usable"] == "no"


def test_an_answer_does_not_count_once_the_service_failed_again(monkeypatch):
    installed(monkeypatch, ("claude", "gemini"))
    logged_in("claude")
    ran("claude", True, age_min=30)
    assert row("claude")["usable"] == "yes"
    answered(None)                                                         # refused in the person's own conversation
    assert row("claude")["usable"] == "unknown"
    ran("claude", True, age_min=0)
    assert row("claude")["usable"] == "yes"


@pytest.mark.parametrize("how, usable", [
    ({"kind": "error"}, "unknown"), ({"kind": "capacity"}, "unknown"), ({"kind": "timeout"}, "unknown"),
    ({"kind": "check_failed"}, "yes"), ({"kind": "user_stopped"}, "yes")])   # it did answer; or nobody knows better
def test_which_failures_say_that_the_service_did_not_answer(monkeypatch, how, usable):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    ran("claude", True, age_min=30)
    ran("claude", False, **how)
    assert row("claude")["usable"] == usable


def test_a_tool_another_one_took_over_from_did_not_answer(monkeypatch):
    installed(monkeypatch, ("claude", "codex"))
    logged_in("claude", "codex")
    ran("claude", True, age_min=30)
    ran("codex", True, first=["claude:m:medium"])
    assert row("claude")["usable"] == "unknown" and row("codex")["usable"] == "yes"


def test_a_long_run_counts_from_its_end(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    ran("claude", True, age_min=70, seconds=69 * 60)
    assert row("claude")["usable"] == "yes"


LIMIT = "You've hit your session limit · resets 3:45pm"


@pytest.mark.parametrize("lines, said, error, usable", [
    (("claude-x", None), LIMIT, "rate_limit", "no"),
    ((None,), LIMIT, None, "no"),                                          # refused at the first request
    (("claude-x", None), "words ccx does not know", "rate_limit", "unknown"),
    (("claude-x", None, ("API Error: 500", "server_error")), LIMIT, "rate_limit", "no"),           # says nothing newer
    (("claude-x", None, ("API Error: Request rejected (429)", "rate_limit")), LIMIT, "rate_limit", "no"),
    (("claude-x", None), "You've hit your 5-hour limit · resets 1am (America/New_York)", "rate_limit", "no"),
    (("claude-x", None), "Claude AI usage limit reached|1766400000", "rate_limit", "no"),
    (("claude-x", None), "Opus weekly limit reached", "rate_limit", "yes"),
    (("claude-x", None), "You've hit your weekly Opus limit", "rate_limit", "yes"),
    (("claude-x", None), "Context limit reached", None, "yes"),
    ((None,), "words ccx does not know", "rate_limit", "yes"),             # may be another vendor's 429
    (("deepseek-x", None), LIMIT, "rate_limit", "yes"),
    (("claude-x", None), "You've hit your Opus limit · resets 3:45pm", "rate_limit", "yes"),       # the others still run
    (("claude-x", None), "API Error: Server is temporarily limiting requests", "rate_limit", "yes"),
    (("claude-x", None), "API Error: Request rejected (429)", "rate_limit", "yes"),
    (("claude-x", None), "API Error: 500", "server_error", "yes"),
    (("claude-x", None, "claude-x"), LIMIT, "rate_limit", "yes")])         # it answers again
def test_a_limit_reached_in_the_persons_own_conversation(monkeypatch, lines, said, error, usable):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.6, age_min=30)
    answered(*lines, said=said, error=error)
    r = row("claude")
    assert r["usable"] == usable and "hit your" not in json.dumps(r)
    assert available.left(r) == {"yes": 40, "unknown": None, "no": 0}[usable]
    if usable == "no":
        # the window it names resets when the reading before it said
        assert r["why"].startswith("quota used up, back " if "session" in said or "5-hour" in said else "just stopped by its quota")


def test_another_conversations_error_does_not_hide_the_limit(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.6, age_min=30)
    answered("claude-x", None, age_min=10, said=LIMIT)
    answered(None, age_min=5, name="b", said="API Error: 500", error="server_error")
    assert row("claude")["usable"] == "no"
    answered("claude-x", age_min=1, name="c")
    assert row("claude")["usable"] == "yes"


def test_a_login_refused_in_the_persons_own_conversation(monkeypatch):
    installed(monkeypatch, ("claude",))
    claude_quota(0.2)
    answered("claude-x", ("Please run /login", "authentication_failed"))
    r = row("claude")                                                      # not "logged in, it answered before"
    assert (r["login"]["state"], r["login"]["source"], r["usable"]) == ("no", "last_run", "no")
    answered(("Please run /login", "authentication_failed"))               # may be another vendor's key
    assert row("claude")["login"]["state"] == "unknown"


def test_the_weekly_limit_ends_when_the_weekly_reading_says(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "quota.jsonl").write_text(json.dumps({
        "ts": time.time() - 9000, "agent": "claude", "window": "seven_day", "used": 0.9,
        "resets_at": time.time() + 86400, "window_minutes": WEEK, "paid": False}) + "\n", encoding="utf-8")
    answered("claude-x", None, "deepseek-x", age_min=120, said="You've hit your weekly limit")     # longer ago than an hour
    r = row("claude")
    assert r["usable"] == "no" and r["why"].startswith("quota used up, back ")


def test_a_five_hour_limit_never_holds_longer_than_that(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    cfg = load_config(paths())
    cfg["quota"]["auto_refresh_min"] = 600
    for age, usable in ((290, "no"), (310, "unknown")):
        answered("claude-x", None, age_min=age, said=LIMIT)
        assert available.rows(paths(), cfg, ["claude"])[0]["usable"] == usable


@pytest.mark.parametrize("said, usable", [("session", "unknown"), ("weekly", "no")])
def test_a_limit_is_over_when_the_window_it_names_has_reset(monkeypatch, said, usable):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.6, age_min=30, resets_in_h=-0.1)
    answered("claude-x", None, age_min=20, said=f"You've hit your {said} limit", error="rate_limit")
    assert row("claude")["usable"] == usable


@pytest.mark.parametrize("run_h, week_h, shown", [(-0.1, 48, 48), (0.2, 48, 48), (72, 48, 72), (-0.1, None, None)])
def test_of_two_limits_the_one_that_ends_later_holds(monkeypatch, run_h, week_h, shown):
    """A ccx run met one, and the person's own conversation then the weekly one."""
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.6, age_min=30)
    p, now = paths(), time.time()
    if week_h:
        with open(p.state / "quota.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": now - 1800, "agent": "claude", "window": "seven_day", "used": 0.6,
                                 "resets_at": now + week_h * 3600, "window_minutes": WEEK}) + "\n")
    monkeypatch.setattr(quota, "recent_stops", lambda p, n=5: [       # between the answer and the refusal
        {"ts": now - 1200.5, "agent": "claude", "model": "claude-x", "retry_after": now + run_h * 3600}])
    answered("claude-x", None, age_min=20, said="You've hit your weekly limit", error="rate_limit")
    r = row("claude")
    assert r["usable"] == "no" and (available._clock(now + shown * 3600) if shown else "reset time unknown") in r["why"], r["why"]


def test_a_limit_reached_gives_way_to_newer_news_and_to_another_tool(monkeypatch):
    installed(monkeypatch, ("claude", "codex"))
    logged_in("claude", "codex")
    claude_quota(0.6, age_min=30)
    codex_quota(70)
    answered("claude-x", None, age_min=20, said=LIMIT)
    assert available.pick(paths(), load_config(paths()))["agent"] == "codex"
    ran("claude", True, age_min=10)
    assert row("claude")["usable"] == "yes"
    answered("claude-x", None, age_min=5, said=LIMIT)
    assert row("claude")["usable"] == "no"
    claude_quota(0.1)
    assert row("claude")["usable"] == "yes"


def test_an_old_limit_does_not_bring_back_an_older_reading(monkeypatch):
    """A stop holds at least as long as a reading counts."""
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    cfg = load_config(paths())
    cfg["quota"]["auto_refresh_min"] = 180
    claude_quota(0.6, age_min=100)
    answered("claude-x", None, age_min=90, said="You've hit your weekly limit")
    assert available.rows(paths(), cfg, ["claude"])[0]["usable"] == "no"


@pytest.mark.parametrize("old", [False, True])
def test_a_known_quota_comes_before_an_unknown_one(monkeypatch, old):
    installed(monkeypatch, ("codex", "claude"))
    logged_in("codex", "claude")
    codex_quota(70)
    if old:                                                                # an old reading is not quota left
        claude_quota(0.2, age_min=300)
    answered("claude-x")
    assert row("claude")["usable"] == "yes"
    assert available.pick(paths(), load_config(paths()))["agent"] == "codex"


def test_a_quota_stop_newer_than_the_reading_counts_until_it_resets_or_a_run_works(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.3, age_min=30)
    p = paths()
    quota.log_stop(p, "r", {"agent": "claude", "retry_after": time.time() + 3600}, {})
    assert row("claude")["usable"] == "no"
    time.sleep(0.05)      # Windows: the clock moves in steps of about 16 ms
    ran("claude", True, age_min=0)
    assert row("claude")["usable"] == "yes"
    quota.log_stop(p, "r", {"agent": "claude", "retry_after": time.time() - 1}, {})      # already reset
    assert row("claude")["usable"] == "yes"
    quota.log_stop(p, "r", {"agent": "claude", "retry_after": None}, {})
    assert row("claude")["usable"] == "no" and "reset time unknown" in row("claude")["why"]


# ---------------------------------------------------------------- login: the newest evidence
def test_a_run_that_worked_proves_a_login_ccx_cannot_check(monkeypatch):
    installed(monkeypatch, ("antigravity",))
    r = row("antigravity")
    assert r["usable"] == "unknown" and r["by_name"]                       # no model configured: only when named
    assert r["set_model"]["example"] is None
    cfg = load_config(paths())
    for t in ("T1", "T2", "T3", "T4"):
        cfg["tiers"][t]["antigravity"] = {"model": "m", "effort": "default"}

    def now():
        return available.rows(paths(), cfg, ["antigravity"])[0]
    assert now()["usable"] == "unknown" and now()["login"]["state"] == "unknown"
    ran("antigravity", True)
    assert now()["login"]["state"] == "yes" and now()["login"]["source"] == "last_run"
    assert now()["usable"] == "unknown" and now()["quota"] == []           # its quota cannot be read
    assert now()["models"]["verified"] is True
    ran("antigravity", False, kind="auth", age_min=0)
    assert now()["login"]["state"] == "no" and now()["usable"] == "no"


def test_a_login_error_stops_counting_when_nobody_can_ask_the_tool_again(monkeypatch):
    installed(monkeypatch, ("claude",))
    ran("claude", False, kind="auth", age_min=30)
    assert row("claude")["login"]["state"] == "no"
    monkeypatch.setattr(available, "_last_runs", lambda p: {"claude": {**available._no_runs(), "auth": time.time() - 7200}})
    assert row("claude")["login"]["state"] == "unknown" and row("claude")["usable"] == "unknown"


def test_a_refusal_is_settled_for_good_by_a_later_yes(monkeypatch):
    installed(monkeypatch, ("antigravity",))                               # no login file that would show it
    ran("antigravity", False, kind="auth", age_min=180)
    r = row("antigravity")
    assert (r["login"]["state"], r["login"]["source"]) == ("unknown", "last_run") and "log_in" in r and r["log_in"] in r["why"]
    agents.cache_login(paths(), "antigravity", True)
    assert row("antigravity")["login"]["state"] == "yes"
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 7200)               # that answer is too old by now
    for _ in range(2):
        r = row("antigravity")
        assert r["login"] == {"state": "unknown", "source": None, "at": None} and "log_in" not in r
    monkeypatch.setattr(time, "time", lambda: real() - 7200)               # the clock was ahead when it said yes
    assert row("antigravity")["login"]["source"] == "last_run"


def test_what_to_do_about_a_key_names_the_key(monkeypatch):
    installed(monkeypatch, ("dsh",))
    ran("dsh", False, kind="auth", age_min=1)
    assert row("dsh")["login"]["state"] == "no" and row("dsh")["why"].endswith("check DEEPSEEK_API_KEY")


def test_a_login_error_beats_an_older_answer_and_has_the_tool_asked_again(monkeypatch, asks):
    installed(monkeypatch, ("codex",))
    seen, answers = asks
    assert row("codex", ask=True)["login"]["source"] == "official_cli"
    assert seen == [("codex", "--version"), ("codex", "status")]
    row("codex", ask=True)
    assert len(seen) == 2                                                  # the answer is kept
    time.sleep(0.05)      # Windows: the clock moves in steps of about 16 ms
    ran("codex", False, kind="auth", age_min=0)
    r = row("codex")                                                       # without asking: the refusal counts
    assert (r["login"]["state"], r["login"]["source"], r["usable"]) == ("no", "last_run", "no")
    r = row("codex", ask=True)
    assert len(seen) == 4 and r["login"]["state"] == "yes" and r["login"]["source"] == "official_cli"


def test_the_tools_own_answer_counts_with_automatic_refresh_off(monkeypatch, asks):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(5)
    seen, answers = asks
    answers["codex"] = (1, "Not logged in")
    cfg = load_config(paths())
    cfg["quota"]["auto_refresh_min"] = 0
    for _ in range(2):
        r = available.rows(paths(), cfg, ["codex"], ask=True)[0]
        assert (r["login"]["state"], r["usable"]) == ("no", "no")
    assert len(seen) == 4                                                  # a "no" is asked again: they may have
    assert available.rows(paths(), cfg, ["codex"])[0]["usable"] == "no"    # logged in; on record it is kept


def test_a_new_login_file_beats_an_older_login_error(monkeypatch):
    installed(monkeypatch, ("codex",))
    ran("codex", False, kind="auth", age_min=5)
    assert row("codex")["login"]["state"] == "no"
    logged_in("codex")
    assert row("codex")["login"]["state"] == "yes"


def test_a_tool_that_does_not_answer_is_unknown_not_logged_out(monkeypatch, asks):
    installed(monkeypatch, ("claude",))
    asks[1]["claude"] = (-1, "timed out")
    r = row("claude", ask=True)
    assert r["login"]["state"] == "unknown" and r["usable"] == "unknown"


def test_the_version_is_kept_until_the_program_changes(monkeypatch, asks, tmp_path):
    prog = tmp_path / "fake_codex.py"
    prog.write_text("1", encoding="utf-8")
    monkeypatch.setattr("ccx.agents.find_bin", lambda a: str(prog) if a == "codex" else None)
    assert row("codex")["installed"]["version"] is None                    # never asked: not guessed
    r = row("codex", ask=True)
    assert r["installed"]["version"] == "1.2.3" and r["installed"]["at"]
    agents.cache_login(paths(), "codex", True)                             # a later login answer keeps it
    assert row("codex")["installed"]["version"] == "1.2.3"
    prog.write_text("22", encoding="utf-8")
    assert row("codex")["installed"]["version"] is None


# ---------------------------------------------------------------- who takes it
def test_a_share_is_said_once_as_what_is_left():
    def q(window, used, **more):
        return {"window": window, "used": used, "resets_at": time.time() + 7200, "source": "official_cli", "at": time.time()} | more

    def said(*quota_, why="x"):
        r = {"agent": "codex", "installed": {"ok": True, "version": "1"}, "login": {"state": "yes", "source": None},
             "models": {"list": []}, "quota": list(quota_), "usable": "yes", "why": why}
        return available.text({"agents": [r], "refreshed": {}, "requests": []}, {"agent": None, "usable": "no", "why": ""})
    one = q("seven_day", 0.64)
    why = available._quota_line(one, lambda key, **kw: available.say(key, lang="en", **kw))
    assert why.startswith("weekly quota 36% left, resets ")
    assert said(one, why=why).count("36%") == 1 and "quota from: asked its own tool" in said(one, why=why)
    assert "5-hour quota has reset, no reading since; weekly quota 0% left" in said(q("five_hour", None), q("seven_day", 1.2))
    assert "weekly quota 90% left (" in said(q("seven_day", 0.1, resets_at=None))
    assert "weekly quota <1% left" in said(q("seven_day", 0.996))
    old = said(one | {"old": True})
    assert "weekly quota 36% left, resets " in old and "(old reading, " in old
    assert available._quota_line(one | {"old": True}, lambda key, **kw: available.say(key, lang="zh", **kw)).endswith(" 的旧读数）")
    pace = available.say("avail_why_pace", lang="en", window="weekly", left="36%", reset="?")
    assert said(one, why=pace).count("36%") == 1


def test_a_full_quota_without_a_reset_is_said_plainly(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "quota.jsonl").write_text(json.dumps({"ts": time.time(), "agent": "claude", "window": "five_hour",
                                                     "used": 0.0, "resets_at": None}) + "\n", encoding="utf-8")
    assert row("claude")["usable"] == "yes" and row("claude")["why"].endswith("quota 100% left")


def test_used_up_without_a_reset_shows_no_question_mark(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "quota.jsonl").write_text(json.dumps({"ts": time.time(), "agent": "claude", "window": "five_hour",
                                                     "used": 1.0, "resets_at": None}) + "\n", encoding="utf-8")
    assert row("claude")["usable"] == "no" and row("claude")["why"].endswith("quota 0% left")


def set_up(p, cfg, name) -> str:
    """The line that says how to give `name` a model."""
    got = available.survey(p, cfg, [name])
    text = available.text(got, {"agent": None, "usable": "no", "why": ""})
    return next(x for x in text.splitlines() if f"to give {name} a model" in x)


def test_the_lines_that_set_a_model_work(monkeypatch):
    installed(monkeypatch, ("antigravity", "claude"))
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[tiers.T2]\nantigravity = { model = "m2", effort = "default" }\n', encoding="utf-8")
    how = set_up(p, load_config(p), "antigravity")
    got = available.survey(p, load_config(p), ["antigravity"])
    for lang, words in (("en", "some tiers have no model: "), ("zh", "型号没配全: ")):
        line = available.text(got, {"agent": None, "usable": "no", "why": ""}, lang).splitlines()[0]
        assert words in line and "--to" in line and "no model set" not in line and got["agents"][0]["no_model"] is True
    cfg = load_config(p)
    for allowed, named, limited in ((["antigravity:m2"], False, True), (["antigravity:default"], True, True), (["codex:x"], True, False)):
        cfg["security"]["allowed_models"] = allowed                        # the account's own model has to be allowed too
        r = available.rows(p, cfg, ["antigravity"])[0]
        assert (r["usable"], "--to" in r["why"], r["set_model"]["limited"]) == ("no", named, limited), r
    assert "[tiers.T1], [tiers.T3], [tiers.T4] in " in how and "[tiers.T2]" not in how and "lists the names" in how
    line = how.split("For good, add ")[1].split(" under each")[0].replace("<model>", "m")
    with open(p.user_tiers, "a", encoding="utf-8") as fh:
        fh.write("".join(f"[tiers.{t}]\n{line}\n" for t in ("T1", "T3", "T4")))
    r = available.rows(p, load_config(p), ["antigravity"])[0]
    assert "set_model" not in r and r["models"]["list"] == ["m", "m2"]

    how = set_up(p, load_config(p), "openrouter")                          # a provider's models are in its own table
    assert "[tiers." not in how and "--provider openrouter" in how
    got = available.survey(p, load_config(p), ["openrouter"])
    assert got["agents"][0]["set_model"]["some"] is False
    assert " · no model set: " in available.text(got, {"agent": None, "usable": "no", "why": ""})
    zh = available.text(got, {"agent": None, "usable": "no", "why": ""}, "zh")
    assert '的 [providers.openrouter] 下面写 models = ["<model>"]' in zh and "{" not in zh.replace("{ input", "")
    models, price = (how.split(a)[1].split(b)[0].replace("<model>", "m").replace("..", "1") for a, b in (
        (" write ", " and its price"), ("its price, ", " (USD")))
    with open(p.user_tiers, "a", encoding="utf-8") as fh:
        fh.write(f"[providers.openrouter]\n{models}\n{price}\n")
    cfg = load_config(p)
    r = available.rows(p, cfg, ["openrouter"])[0]
    assert "set_model" not in r and r["models"]["list"] == ["m"] and cfg["providers"]["openrouter"]["prices"]["m"]["input"] == 1


@pytest.mark.parametrize("invalid", ["run = false", "run = true", "[run]\npaid_daily_usd = false", '[run]\npaid_daily_usd = ""',
                                     "[run]\npaid_daily_usd = inf", "[providers.deepseek]\ndaily_usd = false"])
def test_agents_now_reports_bad_daily_limits_only_on_affected_tools(monkeypatch, capsys, invalid):
    from ccx import cli
    from ccx.commands import records
    installed(monkeypatch, ("dsh", "claude"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    monkeypatch.setattr(available, "_should_ask", lambda *a: False)
    monkeypatch.setattr(available, "_may_ask", lambda cfg: False)
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)

    def now(text):
        p.user_tiers.write_text(text, encoding="utf-8")
        assert records.cmd_agents(cli.parse(["agents", "--now", "--json"])) == 0
        return {r["agent"]: r for r in json.loads(capsys.readouterr().out)["agents"]}

    good = now("[run]\npaid_daily_usd = 0")
    assert all(good[a]["usable"] == "yes" for a in ("deepseek", "dsh"))
    rows = now(invalid)
    assert rows["claude"]["usable"] == good["claude"]["usable"]
    own = invalid.startswith("[providers.")
    for agent in ("deepseek", "dsh"):
        r = rows[agent]
        if own and agent == "dsh":
            assert r["usable"] == "yes"
        else:
            assert r["usable"] == "no" and ("daily_usd" if own else "paid_daily_usd") in r["why"]
    assert records.cmd_agents(cli.parse(["agents", "--now"])) == 0
    assert ("daily_usd" if own else "paid_daily_usd") in capsys.readouterr().out


def test_pick_only_takes_what_can_run_and_puts_tight_last(monkeypatch):
    installed(monkeypatch, ("codex", "claude", "gemini", "dsh"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
    logged_in("codex", "claude")
    codex_quota(90)
    claude_quota(0.3)
    p, cfg = paths(), load_config(paths())
    got = available.pick(p, cfg)
    assert got["agent"] == "claude" and "70% left" in got["why"]
    assert available.pick(p, cfg, exclude=("claude",))["agent"] == "gemini"          # unknown before tight
    assert available.pick(p, cfg, exclude=("claude", "gemini"))["agent"] == "codex"  # tight, but it can
    codex_quota(100)
    got = available.pick(p, cfg, exclude=("claude", "gemini"))                       # never dsh: billed per token
    assert got["agent"] is None and "codex" in got["why"]


def test_pick_says_when_it_is_only_worth_a_try(monkeypatch):
    installed(monkeypatch, ("claude",))
    p, cfg = paths(), load_config(paths())
    got = available.survey(p, cfg)
    choice = available.pick(p, cfg, rows_=got["agents"])
    assert (choice["agent"], choice["usable"]) == ("claude", "unknown")
    assert "worth a try, not known to be usable: claude" in available.text(got, choice)


def test_models_the_person_does_not_allow_are_the_reason(monkeypatch):
    installed(monkeypatch, ("claude",))
    cfg = load_config(paths())
    cfg["security"]["allowed_models"] = ["claude:some-other-model"]
    r = available.rows(paths(), cfg, ["claude"])[0]
    assert r["usable"] == "no" and "allowed_models" in r["why"] and r["models"]["list"] == []


def test_refresh_leaves_a_current_reading_alone(monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: pytest.fail(f"asked {agent}"))
    no_own_answer(monkeypatch)
    logged_in("codex", "claude")
    codex_quota(20)
    claude_quota(0.2)
    got = available.survey(paths(), load_config(paths()), refresh=True)
    assert got["refreshed"] == {"codex": "x"} and got["requests"] == []    # its own answer failed, the reading is current


def test_one_old_or_reset_window_is_enough_for_refresh_and_a_failure_is_said(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: {"ts": time.time(), "agent": agent, "error": "no network"})
    p, cfg = paths(), load_config(paths())
    claude_quota(0.1)
    assert available.survey(p, cfg, refresh=True)["refreshed"] == {}
    with open(p.state / "quota.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.time() - 2 * 86400, "agent": "claude", "window": "seven_day", "used": 0.5,
                             "resets_at": time.time() + 86400, "window_minutes": WEEK}) + "\n")
    got = available.survey(p, cfg, refresh=True)
    assert got["refreshed"] == {"claude": "no network"}
    assert [q["used"] for r in got["agents"] if r["agent"] == "claude" for q in r["quota"]] == [0.1, 0.5]


def test_a_reset_window_alone_is_enough_for_refresh(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: {"ts": time.time(), "agent": agent, "error": "no network"})
    p = paths()
    claude_quota(0.1, resets_in_h=-0.01)
    with open(p.state / "quota.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.time(), "agent": "claude", "window": "seven_day", "used": 0.5,
                             "resets_at": time.time() + 86400, "window_minutes": WEEK}) + "\n")
    assert available.survey(p, load_config(p), refresh=True)["refreshed"] == {"claude": "no network"}


def test_nothing_installed(monkeypatch):
    installed(monkeypatch, ())
    p, cfg = paths(), load_config(paths())
    got = available.survey(p, cfg, ask=True)
    text = available.text(got, available.pick(p, cfg, rows_=got["agents"])).splitlines()
    assert (text[0], text[-1]) == ("not installed: " + ", ".join(agents.NAMES), "nobody can take work by itself now")
    assert [x.split(":")[0] for x in text[1:-1]] == ["codex", "claude"]         # how to get those; the optional ones are only named
    assert all(agents.how_to_get(x.split(":")[0])["command"] in x for x in text[1:-1])


def test_refresh_never_asks_a_tool_that_is_out_or_excluded(monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    probed, own_asked = [], no_own_answer(monkeypatch)
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: probed.append(agent) or {"ts": time.time(), "agent": agent})
    p, cfg = paths(), load_config(paths())
    agents.cache_login(p, "claude", False)
    logged_in("codex")
    codex_quota(20, age_min=180)
    available.rows(p, cfg)
    assert probed == []                                                    # reading alone asks no model
    got = available.survey(p, cfg, refresh=True)
    assert probed == ["codex"] and got["refreshed"] == {"codex": "ok"}
    available.pick(p, cfg, exclude=("codex",), fresh=True)
    assert probed == ["codex"] and own_asked == ["codex"]


def test_fresh_refreshes_only_a_reading_that_is_too_old(monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE")
    probed = []
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: probed.append(agent) or {"ts": time.time(), "agent": agent})
    logged_in("codex", "claude")
    p, cfg = paths(), load_config(paths())
    codex_quota(20, age_min=5)
    claude_quota(0.2, age_min=300)
    own_asked = no_own_answer(monkeypatch)
    available.pick(p, cfg, fresh=True)
    assert probed == ["claude"] and own_asked == []


# ---------------------------------------------------------------- what a tool says of its own quota and models (no model)
@pytest.fixture
def real_start(monkeypatch, asks):
    """The fakes are really started for these questions. Never a request to a model."""
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: pytest.fail(f"a model request to {agent}"))
    monkeypatch.setattr(available, "_run", _doctor_run)


def _doctor_run(argv):
    return doctor._run(argv, 20)


def own(p):
    f = available._asked_file(p)
    return f.read_text(encoding="utf-8") if f.exists() else ""


def agy(monkeypatch, tmp_path, *, version="1.6.2", models=("gemini-x-high",), usage=None):
    installed(monkeypatch, ("antigravity",))
    monkeypatch.setenv("FAKE_AGY_VERSION", version)
    monkeypatch.setenv("FAKE_AGY_OWN", str(tmp_path / "own.txt"))
    if usage:
        monkeypatch.setenv("FAKE_AGY_USAGE", usage if isinstance(usage, str) else json.dumps(usage))
    cfg = load_config(paths())
    for i, t in enumerate(("T1", "T2", "T3", "T4") if models else ()):
        cfg["tiers"][t]["antigravity"] = {"model": models[i % len(models)], "effort": "default"}

    def now(**how):
        got = available.survey(paths(), cfg, ["antigravity"], **{"ask": True, "refresh": True, **how})
        return got["agents"][0], got
    return now, lambda: (tmp_path / "own.txt").read_text(encoding="utf-8").split("\n")[:-1] if (tmp_path / "own.txt").exists() else []


SOON = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))


def test_antigravity_says_its_login_quota_and_models(monkeypatch, real_start, tmp_path):
    now, asked = agy(monkeypatch, tmp_path)
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE")
    r, got = now(refresh=False)            # nothing on this computer says its quota: asked without --refresh too
    assert asked()[0] == "login --status" and r["usable"] == "yes" and got["requests"] == []
    assert (r["installed"]["version"], r["login"]["state"], r["login"]["source"]) == ("1.6.2", "yes", "official_cli")
    assert [(q["group"], q["window"], q["used"], q["source"]) for q in r["quota"]] == [
        ("3p", "seven_day", 0.0, "official_cli"), ("gemini", "seven_day", 0.6, "official_cli")]
    assert r["usable"] == "yes" and "Gemini models in Antigravity weekly quota 40% left" in r["why"]
    assert abs(r["models"].pop("at") - time.time()) < 60                   # when its own list was read
    assert r["models"] == {"list": ["gemini-x-high"], "source": "config", "verified": True}
    assert (got["refreshed"], got["requests"]) == ({"antigravity": "ok"}, [])
    assert asked()[1:] and sorted(asked()[1:]) == ["models", "usage --output-format json"]
    now(refresh=False)
    assert len(asked()) == 3                                               # a current answer is not asked for again
    now()
    assert asked()[3:] == ["usage --output-format json"]                   # --refresh: now; the models once a day
    r, _ = now(ask=False, refresh=False)
    assert r["usable"] == "yes" and len(asked()) == 4                      # and what it said is kept
    kept = own(paths()) + (paths().state / "agent-readiness.json").read_text(encoding="utf-8")
    assert "nobody@" not in kept + json.dumps(got)


def test_an_antigravity_without_these_commands_is_not_asked(monkeypatch, real_start, tmp_path):
    now, asked = agy(monkeypatch, tmp_path, version="1.6.0")
    r, got = now()
    assert asked() == [] and got["refreshed"] == {}
    assert (r["login"]["state"], r["quota"], r["usable"]) == ("unknown", [], "unknown")


def test_a_logged_out_antigravity_is_not_asked_for_its_quota(monkeypatch, real_start, tmp_path):
    monkeypatch.setenv("FAKE_AGY_LOGIN", "out")
    now, asked = agy(monkeypatch, tmp_path)
    r, _ = now()
    assert asked() == ["login --status"]
    assert (r["login"]["state"], r["usable"]) == ("no", "no") and "`agy login`" in r["why"]


@pytest.mark.parametrize("usage", ["bad", {"gemini-weekly": [None, SOON], "3p-weekly": [1, None]}])
def test_an_answer_without_the_share_left_is_unknown(monkeypatch, real_start, tmp_path, usage):
    """`remaining_fraction` missing may well mean 0: never quota left."""
    now, _ = agy(monkeypatch, tmp_path, usage=usage)
    r, got = now()
    assert r["usable"] == "unknown" and r["why"] == "Gemini models in Antigravity quota unknown"
    assert "nobody@" not in json.dumps(got) + own(paths())
    if usage == "bad":
        assert got["refreshed"] == {"antigravity": "no quota in the answer of `agy usage`"}


@pytest.mark.parametrize("gemini, other, usable", [(0.4, 1, "yes"), (0, 1, "unknown"), (1, 0, "unknown"), (0, 0, "no"),
                                                   (None, 1, "unknown")])
def test_without_a_model_it_can_be_named_but_is_never_picked(monkeypatch, real_start, tmp_path, gemini, other, usable):
    """It runs on the account's own model, and which of the two quotas that uses is not known beforehand."""
    now, _ = agy(monkeypatch, tmp_path, models=(), usage={"gemini-weekly": [gemini, SOON], "3p-weekly": [other, SOON]})
    r, _ = now()
    assert (r["usable"], r["models"]["source"]) == (usable, "official_cli"), r
    assert available.left(r) == {"yes": 40, "unknown": None, "no": 0}[usable]
    if usable != "no":
        assert r["by_name"] is True
    if usable == "yes":
        assert r["why"].startswith("named, it uses the account's model; Gemini models in Antigravity weekly quota 40% left, resets ")
    assert available.pick(paths(), load_config(paths()), rows_=[r])["agent"] is None
    said = available.text({"agents": [r], "refreshed": {}, "requests": []}, {"agent": None, "usable": "no", "why": ""})
    assert ("takes work without a model" in said) == ("to give antigravity a model" in said) == (usable != "no"), said
    for name in ("Gemini models in Antigravity", "Claude and GPT models in Antigravity"):
        assert said.count(name) == 1, said                                 # each window once, used up or not


def test_one_of_two_used_up_without_a_reset_shows_no_question_mark(monkeypatch, real_start, tmp_path):
    now, _ = agy(monkeypatch, tmp_path, models=(), usage={"gemini-weekly": [0, None], "3p-weekly": [1, SOON]})
    r, _ = now()
    assert (r["usable"], r["why"]) == ("unknown", "Gemini models in Antigravity weekly quota 0% left")


def test_without_a_model_a_stop_on_a_named_one_says_nothing_sure(monkeypatch, real_start, tmp_path):
    now, _ = agy(monkeypatch, tmp_path, models=(), usage={"gemini-weekly": [0.4, SOON], "3p-weekly": [1, SOON]})
    now()
    for model, usable in (("gemini-x-high", "unknown"), ("default", "no")):
        time.sleep(0.05)
        quota.log_stop(paths(), "r", {"agent": "antigravity", "model": model, "retry_after": time.time() + 3600}, {})
        r = now(ask=False, refresh=False)[0]
        assert (r["usable"], available.left(r)) == (usable, None if usable == "unknown" else 0)


def test_without_a_model_the_list_of_allowed_models_still_holds(monkeypatch, real_start, tmp_path):
    installed(monkeypatch, ("antigravity",))
    monkeypatch.setenv("FAKE_AGY_VERSION", "1.6.2")
    for allowed, usable in ((["antigravity:gemini-x-high"], "no"), (["antigravity:other"], "no"), (["antigravity:default"], "yes")):
        cfg = load_config(paths())
        cfg.setdefault("security", {})["allowed_models"] = allowed
        r = available.survey(paths(), cfg, ["antigravity"], ask=True, refresh=True)["agents"][0]
        assert r["usable"] == usable, r
        assert usable == "yes" or "antigravity:default" in r["why"]
        said = available.text({"agents": [r], "refreshed": {}, "requests": []}, {"agent": None, "usable": "no", "why": ""})
        assert ("no model set" in said) == ("takes work without a model" not in said) == (usable == "no")
        assert ("list it in security.allowed_models too" in said) == (not r["models"]["list"])       # none of its models is allowed


def test_one_quota_left_out_is_not_covered_up_by_another(monkeypatch, real_start, tmp_path):
    usage = {"gemini-weekly": [None, SOON], "3p-weekly": [1, None]}
    now, _ = agy(monkeypatch, tmp_path, usage=usage, models=("gemini-x-high", "claude-y-low"))
    r, _ = now()
    assert r["usable"] == "unknown" and r["why"] == "Gemini models in Antigravity quota unknown"


def test_logging_in_shows_at_once(monkeypatch, real_start, tmp_path):
    now, asked = agy(monkeypatch, tmp_path)
    monkeypatch.setenv("FAKE_AGY_LOGIN", "out")
    assert now(refresh=False)[0]["login"]["state"] == "no"
    monkeypatch.setenv("FAKE_AGY_LOGIN", "")
    assert now()[0]["usable"] == "yes"


def test_logged_out_without_a_login_file_holds_only_briefly_for_the_other_commands(monkeypatch):
    installed(monkeypatch, ("antigravity",))
    p, cfg = paths(), load_config(paths())
    agents.cache_login(p, "antigravity", False)
    assert agents.readiness(p, cfg, ["antigravity"])["antigravity"]["logged_in"] is False
    f = p.state / "agent-readiness.json"
    saved = json.loads(f.read_text(encoding="utf-8"))
    saved["antigravity"].update(ts=time.time() - 400, source="doctor")
    f.write_text(json.dumps(saved), encoding="utf-8")
    assert agents.readiness(p, cfg, ["antigravity"])["antigravity"]["logged_in"] is None


def test_an_orphan_that_holds_the_output_open_does_not_hold_up_the_caller(monkeypatch, asks):
    """The started program ends at once and leaves one behind (a .cmd shim, a background helper)."""
    import sys
    monkeypatch.setattr(cliparts, "kill_tree", lambda pid: False)           # as on Windows: the orphan is not found
    child = "import time; time.sleep(8)"
    code = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}]); print('hello', flush=True)"
    began = time.time()
    with pytest.raises(TimeoutError):
        cliparts.converse([sys.executable, "-c", code], [], lambda line: False, env=dict(os.environ), timeout=2)
    assert time.time() - began < 7


def test_an_answer_that_cannot_be_kept_is_said(monkeypatch, real_start, tmp_path):
    now, _ = agy(monkeypatch, tmp_path)
    monkeypatch.setattr(available, "_asked_file", lambda p: tmp_path)      # a folder: cannot be written
    r, got = now()
    assert "could not be kept" in got["refreshed"]["antigravity"] and r["usable"] == "unknown"


def test_codex_is_not_asked_through_a_model_when_only_the_file_failed(monkeypatch, real_start, tmp_path):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    monkeypatch.setenv("FAKE_CODEX_LIMITS", json.dumps({"primary": {"usedPercent": 30, "windowDurationMins": WEEK}}))
    monkeypatch.setattr(available, "_asked_file", lambda p: tmp_path)
    got = available.survey(paths(), load_config(paths()), ["codex"], refresh=True)      # _probe_agent fails the test
    assert "could not be kept" in got["refreshed"]["codex"] and got["requests"] == []


def test_one_that_never_stops_printing_is_ended(asks):
    import sys
    began = time.time()

    def never(line):
        time.sleep(0.001)
        assert time.time() - began < 8     # without the limit this fails instead of hanging
    with pytest.raises(TimeoutError):
        cliparts.converse([sys.executable, "-c", "while True: print('x', flush=True)"], [], never,
                         env=dict(os.environ), timeout=1)


@pytest.mark.parametrize("code, state, setup_says", [(1, "WARN", False), (3, "Unknown", None)])
def test_doctor_and_setup_read_the_exit_code_alike(monkeypatch, asks, capsys, code, state, setup_says):
    from ccx import setup
    from ccx.agents import cli_version
    installed(monkeypatch, ("antigravity",))
    monkeypatch.setenv("FAKE_AGY_VERSION", "1.6.2")
    monkeypatch.setenv("FAKE_AGY_LOGIN", str(code))
    doctor.doctor(paths(), verbose=True)
    line = next(x for x in capsys.readouterr().out.splitlines() if "antigravity login" in x)
    assert state in line and "FAIL" not in line
    cli_version.cache_clear()              # kept for the whole process: another test's version
    assert setup._login_ok("antigravity") is setup_says
    cli_version.cache_clear()


def test_pick_ranks_by_the_quota_the_models_use(monkeypatch):
    installed(monkeypatch, ())

    def r(agent, quota_, models):
        return {"agent": agent, "installed": {"ok": True}, "models": {"list": models}, "quota": [{"at": time.time(), **q} for q in quota_], "usable": "yes", "why": agent}
    rows_ = [r("gemini", [{"used": 0.5}], ["m"]),
             r("antigravity", [{"used": 0.1, "group": "gemini"}, {"used": 1.0, "group": "3p"}], ["gemini-x-high"])]
    assert available.pick(paths(), load_config(paths()), rows_=rows_)["agent"] == "antigravity"


def test_a_question_that_takes_too_long_is_ended(monkeypatch, real_start, tmp_path):
    monkeypatch.setattr("ccx.agents.antigravity.ASK_TIMEOUT", 1.5)
    now, _ = agy(monkeypatch, tmp_path, usage="slow")
    began = time.time()
    r, got = now()
    assert "no answer within" in got["refreshed"]["antigravity"] and r["usable"] == "unknown"
    assert time.time() - began < 30


def test_only_the_quota_of_the_configured_models_counts(monkeypatch, real_start, tmp_path):
    out = {"gemini-weekly": [0.9, SOON], "gemini-5h": [0, SOON], "3p-weekly": [0.5, SOON], "3p-5h": [1, None]}
    now, _ = agy(monkeypatch, tmp_path, usage=out)
    r, _ = now()
    assert r["usable"] == "no" and "Gemini models in Antigravity 5-hour quota used up" in r["why"]
    now, _ = agy(monkeypatch, tmp_path, usage=out, models=("claude-y-low",))
    r, _ = now()
    assert r["usable"] == "yes" and "tight" not in r and "Claude and GPT models in Antigravity weekly quota 50% left" in r["why"]
    now, _ = agy(monkeypatch, tmp_path, usage=out, models=("gemini-x-high", "claude-y-low"))
    r, _ = now()
    assert r["usable"] == "yes" and r["tight"] is True and "Claude and GPT" in r["why"]


def test_models_are_offered_when_none_is_configured_and_checked_when_some_are(monkeypatch, real_start, tmp_path):
    now, _ = agy(monkeypatch, tmp_path, models=())
    r, got = now()
    assert r["models"]["source"] == "official_cli" and len(r["models"]["list"]) == 6 and r["models"]["at"]
    assert r["usable"] == "yes" and r["by_name"] and r["set_model"]["example"] == r["models"]["list"][0]
    text = available.text(got, {"agent": None, "usable": "no", "why": ""})
    assert "6 models to choose from" in text and "gpt-z-low" not in text
    assert "Gemini models in Antigravity weekly quota 40% left, resets " in text       # shows without a model too
    assert available.say("avail_why_own", lang="zh", quota="Q") == "点名时用账号自己选的型号；Q"
    line = text.splitlines()[0]
    assert " · usable: named, it uses the account's model; " in line and "no model set" not in line and "3p" not in line
    how = next(x for x in text.splitlines() if "to give antigravity a model" in x)
    assert how.startswith("antigravity takes work without a model set: --to antigravity uses the one chosen in the account")
    assert str(paths().user_tiers) in how and f"--model {r['models']['list'][0]}" in how
    assert f'antigravity = {{ model = "{r["models"]["list"][0]}", effort = "default" }}' in how
    zh = available.text(got, {"agent": None, "usable": "no", "why": ""}, "zh")
    assert " · 能用: " in zh and "还没配型号" not in zh and "antigravity 不配型号也能派活：加 --to antigravity" in zh and "Antigravity 里的 Gemini 模型 周额度剩 40%，" in zh
    assert "Antigravity 里的 Claude 和 GPT 模型 周额度剩" in zh and "以后都用，在 " in zh
    now, _ = agy(monkeypatch, tmp_path, models=("gemini-gone",))
    r, _ = now()
    assert r["usable"] == "unknown" and "not in its own list" in r["why"] and r["models"]["verified"] is False


def test_codex_says_its_quota_without_a_model(monkeypatch, real_start):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    codex_quota(100, minutes=300, name="old", age_min=200)                 # a window the plan no longer has
    monkeypatch.setenv("FAKE_CODEX_LIMITS", json.dumps({"primary": {
        "usedPercent": 30, "windowDurationMins": WEEK, "resetsAt": int(time.time()) + 86400}, "secondary": None}))
    p, cfg = paths(), load_config(paths())
    got = available.survey(p, cfg, ["codex"], refresh=True)
    r, = got["agents"]
    assert [(q["window"], q["used"], q["source"]) for q in r["quota"]] == [("seven_day", 0.3, "official_cli")]
    assert r["usable"] == "yes" and got["refreshed"] == {"codex": "ok"} and got["requests"] == []
    assert "secret" not in own(p) + json.dumps(got)


def test_codex_falls_back_to_the_small_request(monkeypatch, asks):
    installed(monkeypatch, ("codex",))
    logged_in("codex")
    sent = []
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, a: sent.append(a) or {"ts": time.time(), "agent": a, "source": "probe"})
    got = available.survey(paths(), load_config(paths()), ["codex"], refresh=True)
    assert sent == ["codex"] and got["requests"] == ["codex"]
    assert "tiny model request: codex" in available.text(got, {"agent": None, "usable": "no", "why": ""})


def test_handing_out_work_asks_only_when_the_reading_is_old_and_once(monkeypatch, real_start, tmp_path):
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    now, asked = agy(monkeypatch, tmp_path, usage="bad")
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    agents.cache_version(paths(), "antigravity", "1.6.2", available._binary("antigravity"))
    agents.cache_login(paths(), "antigravity", True)
    now(ask=False, refresh="stale")
    now(ask=False, refresh="stale")                                        # it failed: not again at every call
    assert asked().count("usage --output-format json") == 1
    now(ask=False, refresh=True)                                           # asked for by a person: always
    assert asked().count("usage --output-format json") == 2


def test_the_plain_command_asks_once_an_hour_and_not_when_that_is_switched_off(monkeypatch, real_start, tmp_path):
    now, asked = agy(monkeypatch, tmp_path, usage="bad")
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    assert now(refresh=False)[0]["usable"] == "unknown" and asked() == ["login --status"]
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE")
    cfg = load_config(paths())
    cfg["quota"]["auto_refresh_min"] = 0
    available.survey(paths(), cfg, ["antigravity"], ask=True)
    assert asked() == ["login --status"]
    now(refresh=False)
    now(refresh=False)                                                     # it failed: not again at every call
    assert asked().count("usage --output-format json") == 1


def test_the_account_is_never_shown():
    assert available.login_answer(0, "Signed in as notme@example.com (Google OAuth).") == (
        True, "Signed in as <account> (Google OAuth).")
    assert available.login_answer(0, "Signed in as o'brien@example.com") == (True, "Signed in as <account>")
    assert available.login_answer(1, "Not signed in.") == (False, "Not signed in.")
    assert available.login_answer(3, "keyring locked for nobody@example.com") == (None, "keyring locked for <account>")
    for indent in (None, 2):                                               # JSON is read first, whatever else it names
        out = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "nobody@example.com", "orgName": "x"}, indent=indent)
        assert available.login_answer(0, out) == (True, "claude.ai")


# ---------------------------------------------------------------- the command
class TestCommand(Env):
    def test_now_is_short_and_the_plain_command_is_unchanged(self):
        plain = json.loads(self.ccx("agents").stdout)
        self.assertIn("tested_version", plain["agents"][0])
        self.assertIs(type(plain["agents"][0]["installed"]), bool)
        r = self.ccx("agents", "--now", env={"FAKE_CLAUDE_AUTH": '{"loggedIn": false}'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("codex 0.163.0", r.stdout)
        self.assertIn("claude 2.1.316 · not usable", r.stdout)
        self.assertLess(len(r.stdout), 900)
        self.assertEqual([c for c in self.calls() if "-p" in c["argv"] or "exec" in c["argv"]], [])   # no model asked
        got = json.loads(self.ccx("agents", "--now", "--json").stdout)
        self.assertEqual(set(got), {"agents", "pick"})
        self.assertEqual(got["pick"]["agent"], "codex")

    def test_doctor_and_now_share_what_the_tools_said(self):
        self.ccx("doctor")
        saved = json.loads((Path(self.hub) / "ccx" / "agent-readiness.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["claude"]["cli"]["version"], "2.1.316")
        out = {"FAKE_CLAUDE_AUTH": '{"loggedIn": false}'}                    # not asked again: doctor's answer is current
        got = json.loads(self.ccx("agents", "--now", "--json", env=out).stdout)["agents"]
        claude = next(r for r in got if r["agent"] == "claude")
        self.assertEqual((claude["login"]["state"], claude["login"]["source"]), ("yes", "official_cli"))

    def test_chinese(self):
        self.ccx("config", "set", "ui.lang", "zh")
        r = self.ccx("agents", "--now")
        self.assertIn("已登录", r.stdout)
        self.assertIn("可以先试（还没确认能用）：codex，额度不明", r.stdout)


# -- what is left, as one number

def test_what_is_left_is_that_of_the_models_it_uses():
    """Antigravity has a quota for Gemini models and one for the others: the chat page said "quota unknown" for it."""
    soon = time.time() + 3600

    def told(quota, models=("gemini-pro",), **more):
        return available.left({"agent": "antigravity", "models": {"list": list(models)}, "quota": quota, **more})
    both = ("gemini-pro", "claude-sonnet")
    a, week = {"group": "gemini", "used": .25, "resets_at": soon}, {"group": "gemini", "used": .1, "resets_at": soon}
    other = {"group": "3p", "used": .9, "resets_at": soon}
    assert told([a, week, other]) == 75 and told([a, week, other], both) == 10
    assert told([a, {**other, "used": 1}], both) == 75                         # the Gemini ones still run
    assert told([{**a, "used": 1}, {**other, "used": 1}], both) == 0
    assert told([a], both) is None and told([{**a, "used": 1}], both) is None  # nothing is known of the other
    assert told([a, {**week, "old": True}]) is None                            # it may be lower by now
    assert told([{**a, "resets_at": time.time() - 5}]) is None and told([]) is None
    assert told([{**a, "used": 1, "old": True}, week]) == 0                    # used up until it resets, however old
    assert told([{**a, "used": 1.02}]) == 0 and told([{**a, "used": .997}]) == 1
    # nobody knows which of them the account's own model is on
    for models in ((), both, ("gemini-pro",)):
        assert told([a], models, by_name=True) is None
        assert told([a, {**other, "used": 1}], models, by_name=True) is None and told([a, other], models, by_name=True) == 10
        assert told([{**a, "used": 1}, {**other, "used": 1}], models, by_name=True) == 0


@pytest.mark.parametrize("age", (30, 300))
def test_nothing_is_left_after_a_job_was_turned_away(monkeypatch, age):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.3, age_min=age)
    assert available.left(row("claude")) == (70 if age == 30 else None)
    quota.log_stop(paths(), "r", {"agent": "claude", "retry_after": time.time() + 3600}, {})
    assert row("claude")["usable"] == "no" and available.left(row("claude")) == 0
