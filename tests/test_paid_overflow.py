"""A subscription that goes on for real money once its plan is used up gets no new work while little is left, unless the
person agreed (ccx/overflow.py). Fake tools only; no real account, settings file or money."""
import io
import json
import subprocess
import sys
import time
from contextlib import redirect_stdout
from unittest import mock

import pytest

from ccx import available, delegate, overflow, plan, quota, quotaprobe, setup
from ccx.agents import antigravity, claude, codex, codex_log
from ccx.cliparts import Outcome
from ccx.config import DEFAULT_TIERS, load_config, paths
from ccx.leadview import receipt_notes
from ccx.receipt import compact
from ccx.settings import set_setting
from test_available import asks, claude_quota, codex_quota, logged_in, row  # noqa: F401
from test_ccx import Env
from vendor_combo import installed

DAY = 86400
REAL = next(json.loads(x)["rate_limit_info"] for x in (DEFAULT_TIERS.parents[1] / "tests/data/real_signals" /
            "claude_rate_limit_20261031.jsonl").read_text(encoding="utf-8").splitlines() if '"rate_limit_info"' in x)


def day(offset):
    return time.strftime("%Y-%m-%d", time.localtime(time.time() + offset * DAY))


def say(text):
    set_setting(paths(), overflow.KEY, text)
    return load_config(paths())


def refused(agent, model="m", cfg=None):
    try:
        plan._within_budget(paths(), cfg or load_config(paths()), [{"agent": agent, "model": model}])
    except plan.NoRungLeft as e:
        return str(e)
    return ""


# ---------------------------------------------------------------- what each tool says of its switch
@pytest.mark.parametrize("info,on", [
    (REAL, False),                                                           # a real run, 2026-10-31
    ({"overageStatus": "allowed"}, True), ({"overageStatus": "allowed_warning"}, True),
    ({"overageStatus": "rejected", "isUsingOverage": True}, True), ({"overageInUse": True}, True),
    ({"overageStatus": "rejected", "overageEnabled": True}, True), ({"overageEnabled": False}, False),
    ({"overageStatus": "rejected", "overageDisabledReason": "out_of_credits"}, True),       # on, and empty just now
    ({"overageStatus": "rejected", "overageDisabledReason": "fetch_error"}, None),
    ({"overageStatus": "rejected", "overageDisabledReason": "a new reason"}, None),
    ({"overageStatus": "rejected"}, None), ({"overageStatus": "rejected", "overageDisabledReason": []}, None), ({}, None)])
def test_claude_event(info, on):
    assert claude.paid_overflow(info) is on


@pytest.mark.parametrize("credits,on", [
    ({"has_credits": True, "unlimited": False}, True), ({"hasCredits": False, "unlimited": True}, True),
    ({"has_credits": False, "unlimited": False, "balance": "0"}, False), ({"hasCredits": False}, False),
    ({"has_credits": "yes"}, None), ({}, None), (None, None), ("x", None)])
def test_codex_credits(credits, on):
    assert codex_log.paid_overflow({"primary": {}, "credits": credits}) is on
    assert codex_log.paid_overflow({"rate_limits": {"credits": credits}}) is on
    assert codex_log.paid_overflow({"rate_limits": None}) is None


@pytest.mark.parametrize("text,on", [
    ('{"useG1Credits": true, "model": "x"}', True), ('{"useG1Credits": false}', False), ('{"model": "x"}', False),
    ('{"useG1Credits": "yes"}', None), ("[1]", None), ("{broken", None), (None, None)])
def test_antigravity_settings(tmp_path, monkeypatch, text, on):
    monkeypatch.setenv("CCX_AGY_HOME", str(tmp_path.parent))
    monkeypatch.setattr(antigravity, "antigravity_home", lambda real=antigravity.antigravity_home: real().parent / tmp_path.name)
    if text is not None:
        (tmp_path / "settings.json").write_text(text, encoding="utf-8")
    assert antigravity.paid_overflow() is on


def test_the_readings_carry_it():
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    quota.save_claude(p, [{"type": "rate_limit_event", "rate_limit_info": REAL}])
    assert [r["paid"] for r in quota.claude_readings(p)] == [False, False]
    codex_quota(10, paid=True)
    assert [r["paid"] for r in quota.codex_readings(p=p)] == [True]
    assert [r["paid"] for r in quota.codex_readings(p=p)] == [True]                # from the cache too


def test_codex_answer_of_its_own(monkeypatch):
    limits = {"primary": {"usedPercent": 50}, "credits": {"hasCredits": True, "unlimited": False, "balance": "5"}}
    monkeypatch.setattr(codex, "_app_server", lambda *a: {"rateLimits": limits})
    assert codex.ask_quota([], {})[0]["paid"] is True
    del limits["credits"]
    assert "paid" not in codex.ask_quota([], {})[0]


# ---------------------------------------------------------------- the exam: on, off, not known
def both(monkeypatch, **kw):
    installed(monkeypatch, ("codex", "claude"))
    logged_in("codex", "claude")
    claude_quota(0.85, **kw)
    codex_quota(10)


def test_on_with_little_left_goes_to_another(monkeypatch):
    both(monkeypatch, paid=True)
    r = row("claude")
    assert r["usable"] == "no" and "10%" not in r["why"] and "15% left, then it costs real money" in r["why"]
    assert r["paid_overflow"]["on"] is True and r["paid_overflow"]["source"] == "read"
    cfg = load_config(paths())
    assert available.pick(paths(), cfg)["agent"] == "codex"
    ranked = plan.quota_candidates(paths(), cfg, ["claude", "codex"])
    assert ranked["eligible"] == ["codex"] and not ranked["all_tight"]
    why = refused("claude")
    assert "could cost real money" in why and "Give the work to codex" in why
    assert f'ccx config set quota.paid_overflow "claude={day(3 / 24)}"' in why and "claude=off" not in why
    assert refused("codex") == ""


def test_off_is_used_to_the_end(monkeypatch):
    both(monkeypatch, paid=False)
    r = row("claude")
    assert r["usable"] == "yes" and r["tight"] is True and r["paid_overflow"]["on"] is False
    assert refused("claude") == ""


def test_not_known_counts_as_on_until_the_person_looked(monkeypatch):
    both(monkeypatch, paid=None)
    assert row("claude")["usable"] == "no" and row("claude")["paid_overflow"]["source"] == "assumed"
    why = refused("claude")
    assert "ccx cannot tell" in why and "claude.ai, Settings > Usage" in why and '"claude=off"' in why
    say("claude=off")
    assert row("claude")["usable"] == "yes" and refused("claude") == ""
    say("claude=on")
    assert row("claude")["paid_overflow"]["source"] == "person" and refused("claude")


def test_the_strict_one_holds_when_the_reading_and_the_person_differ(monkeypatch):
    both(monkeypatch, paid=True)
    say("claude=off")
    assert "could cost real money" in refused("claude")
    claude_quota(0.86, age_min=0, paid=False)
    assert refused("claude") == ""
    say("claude=on")                                    # switched on since: the reading is from before
    assert '"claude=off"' in refused("claude")


def test_used_up_counts_whatever_the_line_is(monkeypatch):
    both(monkeypatch, paid=True)
    cfg = load_config(paths())
    cfg["quota"]["avoid_above"] = 1
    assert refused("claude", cfg=cfg) == ""
    claude_quota(1.0, age_min=0, paid=True)
    assert "0% left" in refused("claude", cfg=cfg)


def test_with_room_nothing_changes(monkeypatch):
    installed(monkeypatch, ("claude",))
    logged_in("claude")
    claude_quota(0.8, paid=True)                       # at the line, not over it
    assert row("claude")["usable"] == "yes" and refused("claude") == ""


def test_the_yes_and_its_end(monkeypatch):
    both(monkeypatch, paid=True)
    claude_quota(1.0, age_min=0, paid=True)             # used up: it goes on, for money
    assert row("claude")["usable"] == "no"
    for word, may in (("ok", True), (day(0), True), (day(2), True), (day(-1), False)):
        cfg = say(f"claude={word}")
        assert bool(refused("claude", cfg=cfg)) is not may, word
        assert row("claude")["usable"] == ("yes" if may else "no"), word
    cfg = say("claude=ok")
    codex_quota(95)
    ranked = plan.quota_candidates(paths(), cfg, ["claude", "codex"])
    assert ranked["eligible"] == ["claude"] and not ranked["all_tight"]


def test_routing_off_does_not_open_it(monkeypatch):
    both(monkeypatch, paid=True)
    cfg = load_config(paths())
    cfg["quota"]["routing"] = "off"
    assert plan.quota_candidates(paths(), cfg, ["claude", "codex"])["eligible"] == ["codex"]
    assert refused("claude", cfg=cfg)
    codex_quota(95, paid=True)                          # nor for whoever takes a job over
    _, can = plan._own_quotas(paths(), cfg, ["claude", "codex"], None)
    assert not can("claude", "m") and not can("codex", "m")


def test_with_nobody_there_the_yes_does_not_count(monkeypatch):
    installed(monkeypatch, ("claude", "codex"))
    claude_quota(0.95, paid=True)
    codex_quota(85)
    cfg = say("claude=ok")
    assert "claude" in plan.quota_candidates(paths(), cfg, ["claude", "codex"])["eligible"] and not refused("claude")
    monkeypatch.setenv(overflow.ALONE, "1")
    assert "claude" not in plan.quota_candidates(paths(), cfg, ["claude", "codex"])["eligible"]
    assert "nobody is there" in refused("claude")


def test_a_yes_is_not_spent_on_a_tier_whose_model_has_little_left(monkeypatch, tmp_path):
    from ccx.cli import main
    from ccx.commands import delegation
    from ccx.settings import set_setting
    agy(monkeypatch, tmp_path, 0.9, 0.1)                 # its other quota has plenty
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text('[tiers.T2.antigravity]\nmodel = "gemini-3-pro-high"\neffort = "high"\n', encoding="utf-8")
    set_setting(p, "autonomy.level", "L0")
    spent = []
    monkeypatch.setattr(delegation, "require_installed", lambda *a: None)
    monkeypatch.setattr(delegation, "dispatch_grant", lambda *a: spent.append(a) or {"why": "stop here"})
    args = ["run", "--from", "user", "--to", "antigravity", "--tier", "T2", "--approved", "--mode", "read", "--cwd", str(tmp_path), "x"]
    assert main(args) != 0 and spent == []
    agy(monkeypatch, tmp_path, 0.1, 0.9)
    main(args)
    assert len(spent) == 1
    agy(monkeypatch, tmp_path, 0.9, 0.1)                 # the next tier's model uses the other one: the run goes on there
    with p.user_tiers.open("a", encoding="utf-8") as f:
        f.write('[tiers.T3.antigravity]\nmodel = "claude-opus-5-high"\neffort = "high"\n')
    main(args)
    assert len(spent) == 2
    assert main([*args[:-1], "--no-escalate", "x"]) != 0 and len(spent) == 2


def test_no_request_to_a_model_where_it_would_cost_money(monkeypatch):
    installed(monkeypatch, ("claude",))
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    sent = []
    monkeypatch.setattr(quotaprobe, "_probe_agent", lambda p, agent: sent.append(agent) or {"ts": time.time(), "readings": 1})
    cfg = load_config(paths())
    claude_quota(1.0, age_min=300, paid=True)
    assert quotaprobe.maybe_refresh(paths(), cfg, ["claude"]) == {} and not sent
    claude_quota(1.0, age_min=290, paid=False)
    assert quotaprobe.maybe_refresh(paths(), cfg, ["claude"]) and sent == ["claude"]


def test_an_old_reading_without_a_reset_time_says_nothing(monkeypatch):
    installed(monkeypatch, ("claude",))
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "quota.jsonl").write_text(json.dumps({"ts": time.time() - 3 * DAY, "agent": "claude", "window": "x",
                                                     "used": 0.9, "resets_at": None, "paid": True}) + "\n", encoding="utf-8")
    assert refused("claude") == ""


# ---------------------------------------------------------------- a tool with two quotas, that says them only when asked
def agy(monkeypatch, tmp_path, gemini, third, *, on=True):
    installed(monkeypatch, ("antigravity",))
    monkeypatch.setattr(antigravity, "antigravity_home", lambda: tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({"useG1Credits": on}), encoding="utf-8")
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    rows = [{"window": f"{g}-weekly", "group": g, "used": u, "resets_at": time.time() + DAY, "window_minutes": 10080}
            for g, u in (("gemini", gemini), ("3p", third))]
    available._asked_file(p).write_text(json.dumps({"ts": time.time(), "agent": "antigravity", "quota": rows}) + "\n",
                                        encoding="utf-8")


def test_only_the_quota_the_model_uses_counts(monkeypatch, tmp_path):
    agy(monkeypatch, tmp_path, 0.9, 0.1)
    assert "gemini" in refused("antigravity", "gemini-3-pro-high").lower()
    assert refused("antigravity", "claude-opus-5-high") == ""
    assert refused("antigravity", "default")                      # the account's own model may be on either
    assert not available.over_plan(paths(), load_config(paths()), "antigravity")          # it can still work, with the other
    agy(monkeypatch, tmp_path, 0.9, 0.1, on=False)
    assert refused("antigravity", "gemini-3-pro-high") == ""


def test_a_reviewer_named_without_a_model_is_waited_for(monkeypatch, tmp_path):
    """The model ccx took for it is what counts, not that another quota of the tool has room; one that is no longer
    installed, or whose model is not allowed, is not waited for."""
    from ccx import review
    from ccx.paidreview import NotPayable, not_today
    from ccx.writers import Writer
    agy(monkeypatch, tmp_path, 0.9, 0.1)
    cfg = {**load_config(paths()), "tiers": {"T1": {"antigravity": {"model": "gemini-3.6-flash", "effort": "low"}}}}
    with pytest.raises(NotPayable) as no:
        review.named_reviewer(cfg, "antigravity", lambda a: True)
    told, by = {no.value.rung: str(no.value)}, (Writer("codex", "openai"),)
    got = not_today(paths(), cfg, told, by, named=True)
    assert [x["who"] for x in got] == ["antigravity"] and got[0]["until"] > time.time()
    assert not not_today(paths(), {**cfg, "security": {"allowed_models": ["antigravity:other"]}}, told, by, named=True)
    installed(monkeypatch, ("codex",))
    assert not not_today(paths(), cfg, told, by, named=True)


def test_it_is_asked_before_it_gets_work(monkeypatch, tmp_path):
    agy(monkeypatch, tmp_path, 0.1, 0.1)
    p = paths()
    f = available._asked_file(p)
    f.write_text(f.read_text(encoding="utf-8").replace('{"ts": 1', '{"ts": 0'), encoding="utf-8")    # long ago
    asked = []
    monkeypatch.setattr(available, "_login", lambda *a: {"state": "yes"})
    monkeypatch.setattr(available, "_refresh_official", lambda p, cfg, names, *a: asked.append(names)
                        or agy(monkeypatch, tmp_path, 0.95, 0.1) or ({}, set()))
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    assert refused("antigravity", "gemini-3-pro-high") and asked == [["antigravity"]]
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    f.write_text("", encoding="utf-8")
    assert refused("antigravity", "gemini-3-pro-high") == "" and len(asked) == 1


def test_it_is_asked_also_when_its_version_is_not_on_record(monkeypatch, tmp_path, asks):
    agy(monkeypatch, tmp_path, 0.1, 0.1)
    p = paths()
    available._asked_file(p).write_text("", encoding="utf-8")
    monkeypatch.setattr(available, "_run", lambda argv: (0, "1.6.2") if argv[-1] == "--version" else (0, "Logged in"))
    monkeypatch.setattr(available, "_ask_official", lambda p, cfg, a, want: {"quota": [
        {"window": "gemini-weekly", "group": "gemini", "used": 0.95, "resets_at": time.time() + DAY}]})
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    assert "5% left" in refused("antigravity", "gemini-3-pro-high")


def test_the_receipt_goes_by_what_it_says_after_the_run(monkeypatch, tmp_path):
    agy(monkeypatch, tmp_path, 0.1, 0.1)
    ran, cfg = [{"agent": "antigravity", "model": "gemini-3-pro-high"}], load_config(paths())
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE", raising=False)
    monkeypatch.setattr(available, "_refresh_official", lambda *a: agy(monkeypatch, tmp_path, 0.85, 0.1))
    note = available.paid_note(paths(), cfg, ran)
    assert "15% left" in note and "have cost" not in note
    monkeypatch.delenv("CCX_NO_QUOTA_PROBE")            # set by `installed`
    monkeypatch.setattr(available, "_refresh_official", lambda *a: agy(monkeypatch, tmp_path, 1.0, 0.1))
    assert "may have cost real money" in available.paid_note(paths(), cfg, ran)


# ---------------------------------------------------------------- the setting, and a tool without a plan
def test_the_setting():
    assert say(" claude = off ; codex=2026-12-31")["quota"]["paid_overflow"] == ["claude=off", "codex=2026-12-31"]
    for bad in ("claude", "claude=maybe", "claude=2026-13-01", "nobody=off", "dsh=ok", "claude=2026-1-1"):
        with pytest.raises(ValueError):
            say(bad)
    assert overflow.said({"quota": {"paid_overflow": ["claude=perhaps", 3, "codex=ok"]}}) == {"codex": "ok"}
    assert overflow.said({"quota": {"paid_overflow": "claude=ok"}}) == {}
    assert load_config(paths())["quota"]["paid_overflow"] == ["claude=off", "codex=2026-12-31"]


def test_the_command_keeps_what_was_said_of_others():
    cfg = say("codex=off")
    assert overflow.command(cfg, "claude", "ok") == 'ccx config set quota.paid_overflow "codex=off;claude=ok"'


def test_a_tool_billed_per_token_is_not_asked_about(monkeypatch):
    installed(monkeypatch, ("dsh",))
    assert available.paid_state(paths(), load_config(paths()), "dsh") is None
    assert "paid_overflow" not in row("dsh")


# ---------------------------------------------------------------- a whole run, and setup
class Run(Env):
    def quota(self, used, paid):
        claude_quota(used, paid=paid)

    def test_named_run_starts_nothing_and_says_how_to_agree(self):
        self.quota(0.9, True)
        args = ("run", "--from", "user", "--to", "claude", "--model", "haiku", "--effort", "low", "--review", "off", "x")
        r = self.ccx(*args)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could cost real money", r.stdout + r.stderr)
        r = self.ccx(*args, "--force")                                     # not the person's yes
        self.assertIn("could cost real money", r.stdout + r.stderr)
        self.assertFalse([c for c in self.calls() if "-p" in c["argv"]])
        self.assertEqual(self.ccx("config", "set", overflow.KEY, "claude=ok").returncode, 0)
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("paid_overflow", json.loads(r.stdout))             # agreed, and the plan is not used up yet
        self.quota(1.0, True)
        out = json.loads(self.ccx(*args).stdout)
        self.assertIn("may have cost real money", out["paid_overflow"])
        out = json.loads(self.ccx("ask", "--to", "claude", "--from", "user", "x?").stdout)
        self.assertIn("may have cost real money", out["paid_overflow"])

    def repo(self):
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "T"],
                     ["commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.work, check=True)

    def started(self, tool):
        return [c for c in self.calls() if c.get("agent", "codex") == tool and {"-p", "exec", "queue"} & set(c["argv"])]

    def test_a_quota_stop_does_not_go_on_with_one_that_costs_money(self):
        self.quota(0.1, False)
        codex_quota(90, paid=True)
        self.env["FAKE_STATUS_CLAUDE"] = "quota"
        for routing in ("on", "off"):
            self.assertEqual(self.ccx("config", "set", "quota.routing", routing).returncode, 0)
            r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--review", "off", "x")
            out = json.loads(r.stdout)
            self.assertEqual(out["kind"], "quota", r.stdout + r.stderr)
            self.assertIn("costs real money" if routing == "on" else "goes on for money", out["quota_no_switch"]["why"])
        self.assertFalse(self.started("codex"))

    def test_the_next_agent_of_a_ladder_is_looked_at_when_its_turn_comes(self):
        p, rec = paths(), {"attempts": [{"agent": "deepseek"}]}
        spec, later = {"agent": "claude", "model": "opus"}, [{"agent": "claude"}, {"agent": "codex"}]
        self.quota(0.1, True)
        self.assertIsNone(delegate._past_plan(p, load_config(p), spec, rec, later))
        self.quota(0.9, True)
        _, no = delegate._past_plan(p, load_config(p), spec, rec, later)
        self.assertEqual((no["skip"], no["kind"], len(rec["passed_over"]), "not_started" in rec), (1, "error", 1, False))
        self.assertNotIn("config set", rec["passed_over"][0])
        delegate._past_plan(p, load_config(p), spec, rec, later)
        self.assertEqual(len(rec.pop("passed_over")), 1)                             # said once
        self.assertIn("could cost real money", no["why"])
        rec["attempts"][-1]["kind"] = "timeout"                                     # how the run ends if nobody else goes on
        _, no = delegate._past_plan(p, load_config(p), spec, rec, later[:1])
        self.assertEqual((no["kind"], no["skip"], rec["not_started"]), ("timeout", None, {"agent": "claude", "why": no["why"]}))
        ended = delegate._unpaid_stop(Outcome(ok=False, kind="timeout", stalled=True, error="hung"), no)
        self.assertEqual((ended.kind, ended.stalled, ended.ok), ("timeout", True, False))
        self.assertIsNone(delegate._past_plan(p, load_config(p), spec, {"attempts": []}, later))       # the plan has looked at the first one
        _, no = delegate._past_plan(p, load_config(p), spec, {"attempts": [{"agent": "claude"}]}, later)      # the same one once more
        self.assertEqual(no["skip"], 1)

    def test_why_nobody_took_over_says_the_money(self):
        for age, paid, says in ((2, True, "goes on for money once the plan is used up"), (1, False, "little quota left")):
            with self.subTest(paid=paid):
                claude_quota(0.95, paid=paid, age_min=age)
                self.assertIn(says, plan._little(paths(), load_config(paths()), "claude"))

    def test_a_file_that_is_held_does_not_end_the_run(self):
        self.quota(0.1, True)
        row = {"ts": 1, "agent": "claude", "source": "probe"}
        with mock.patch.object(quotaprobe, "_probe_agent", return_value=row), mock.patch("builtins.open", side_effect=PermissionError("held")), \
                mock.patch("ccx.agents.find_bin", return_value="claude"), mock.patch.object(quota, "_readings", return_value=[]):
            self.assertEqual(quotaprobe.refresh(paths(), ["claude"], max_age_min=1), {"claude": row})

    def test_one_passed_over_is_said_and_asks_nothing_of_the_lead(self):
        rec = {"run_id": "r1", "ok": True, "to": "codex", "tier": "T1", "model": "m", "effort": "low", "cwd": str(self.work), "attempts": [{"agent": "codex", "ok": True}],
               "result": {"status": "done", "summary": "s"}, "passed_over": ["claude: no"]}
        out = compact(rec)
        self.assertEqual((out["passed_over"], out.get("needs_lead")), (["claude: no"], None))
        self.assertIn("claude: no", receipt_notes(out))

    def test_a_check_that_failed_does_not_go_on_for_money_and_the_receipt_says_so(self):
        """While the first one worked, other windows used up the plan of the next one."""
        self.repo()
        self.quota(0.1, True)
        used = json.loads((paths().state / "quota.jsonl").read_text(encoding="utf-8")) | {"used": 0.95}
        (self.work / "check.py").write_text(
            f"import time\nr = {used!r}\nr['ts'] = time.time()\nimport json\n"
            f"open({str(paths().state / 'quota.jsonl')!r}, 'a').write(json.dumps(r) + '\\n')\nraise SystemExit(1)\n", encoding="utf-8")
        with paths().user_tiers.open("a", encoding="utf-8") as f:
            f.write("[defaults]\nmax_escalations = 3\n")
        self.env["DEEPSEEK_API_KEY"] = "sk-test"
        r = self.ccx("run", "--from", "user", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low", "--mode", "write",
                     "--force", "--review", "off", "--check", f"{sys.executable} check.py", "x")
        out = json.loads(r.stdout)
        rec = json.loads((paths().runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"deepseek"}, r.stderr)
        self.assertEqual(rec["not_started"]["agent"], "claude")
        self.assertIn("could cost real money", r.stdout)

    def test_the_same_one_is_not_started_again_once_it_would_cost_money(self):
        self.repo()
        self.quota(0.1, True)
        used = json.loads((paths().state / "quota.jsonl").read_text(encoding="utf-8")) | {"used": 0.95}
        (self.work / "check.py").write_text(
            f"import json, time\nopen({str(paths().state / 'quota.jsonl')!r}, 'a').write(json.dumps({used!r} | {{'ts': time.time()}}) + '\\n')\n"
            "raise SystemExit(1)\n", encoding="utf-8")
        r = self.ccx("run", "--from", "user", "--to", "claude", "--model", "haiku", "--effort", "low", "--mode", "write", "--force", "--review", "off",
                     "--check", f"{sys.executable} check.py", "x")
        out = json.loads(r.stdout)
        rec = json.loads((paths().runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((len(rec["attempts"]), out["kind"]), (1, "check_failed"), r.stderr)      # there was a stronger model to go on with
        self.assertEqual(rec["not_started"]["agent"], "claude")
        self.assertIn("could cost real money", r.stdout)

    def test_a_way_starts_nothing_when_a_later_step_would_go_on_for_money(self):
        from ccx import plan, ways
        self.quota(0.9, True)
        choice = {"way": "plan_build", "roles": {"planner": "codex", "builder": "claude"}}
        with mock.patch.object(delegate, "check_listed"), self.assertRaises(plan.NoRungLeft) as e:
            ways.check_listed(paths(), load_config(paths()), choice, self.work, "user")
        self.assertIn("nothing was started: the build step", str(e.exception))

    def test_a_reading_that_came_in_just_before_counts(self):
        from ccx import delegate
        self.quota(0.1, True)
        req = delegate.Request(to="claude", tier="T1", brief="x", cwd=self.work, caller="user", review="off")
        with mock.patch.dict("os.environ", self.env), mock.patch.object(
                quotaprobe, "maybe_refresh", lambda *a, **k: self.quota(0.95, True) or quota._READINGS.set(None)):
            with self.assertRaisesRegex(plan.NoRungLeft, "could cost real money"):
                delegate.run(req, paths())
        self.assertFalse(self.started("claude"))

    def test_one_of_a_batch_is_left_out_and_the_others_run(self):
        self.quota(0.9, True)
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": [{"id": "a", "to": "claude", "tier": "T1", "brief": "read a", "review": "off"},
                                           {"id": "b", "to": "codex", "tier": "T1", "brief": "read b", "review": "off"}]}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "user")
        a, b = json.loads(r.stdout)["results"]
        self.assertIn("could cost real money", a["skipped"])
        self.assertTrue(b["ok"], r.stdout + r.stderr)
        self.assertEqual(r.returncode, 2)

    def test_a_piece_of_the_queue_waits_and_is_no_failure(self):
        self.quota(0.9, True)
        codex_quota(10)
        for to, brief in (("claude", "read a"), ("codex", "read b")):
            r = self.ccx("q", "add", "--to", to, brief)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.ccx("q", "run", "--max", "5", "--from", "user")
        waits, done = json.loads(r.stdout)["results"]
        self.assertIn("could cost real money", waits["skipped"])
        self.assertEqual((waits["status"], waits["refused"], done["status"]), ("todo", "no_quota", "done"))
        r = self.ccx("q", "run", "--max", "5", "--from", "user")          # as often as it is tried
        self.assertEqual(json.loads(r.stdout)["results"][0]["status"], "todo", r.stdout)
        self.assertTrue(self.started("codex"), r.stdout + r.stderr)
        self.assertFalse(self.started("claude"))

    def test_a_message_into_a_codex_conversation_starts_no_turn(self):
        codex_quota(90, paid=True)
        r = self.ccx("send", "--thread", "t", "--force", "hi")
        self.assertEqual(r.returncode, 2)
        self.assertIn("could cost real money", r.stdout)
        self.assertFalse(self.started("codex"))

    def test_ask_takes_the_other_and_discuss_begins_nothing(self):
        codex_quota(90, paid=True)
        self.quota(0.1, False)
        out = json.loads(self.ccx("ask", "--from", "user", "--to", "auto", "x?").stdout)
        self.assertEqual(out["agent"], "claude", out)
        out = json.loads(self.ccx("ask", "--from", "claude", "--to", "auto", "x?").stdout)
        self.assertIn("codex: not started, because it could cost real money", out["note"])
        self.assertIn("claude's own, not another vendor's", out["note"])
        before = len(self.calls())
        r = self.ccx("discuss", "--with", "claude,codex", "x?")
        self.assertIn("no turn was begun", r.stdout + r.stderr)
        self.assertEqual(len(self.calls()), before)

    def test_the_receipt_says_which_reviewer_was_left_out(self):
        self.repo()
        self.quota(0.9, True)
        codex_quota(10)
        self.env["FAKE_WRITE"] = "a.py"
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "on", "x")
        review = json.loads(r.stdout)["review"]
        self.assertFalse(self.started("claude"))
        self.assertIn("could cost real money", " ".join(review["passed_over"]), r.stdout)

    def test_the_next_reviewer_is_asked_when_the_first_is_over_the_line_by_then(self):
        from ccx import paidreview
        self.quota(0.1, True)
        fresh = lambda *a, **k: self.quota(0.95, True)              # noqa: E731 — what the automatic refresh brings in
        with mock.patch.object(quotaprobe, "maybe_refresh", fresh), quota.reading_scope():
            quota._readings(paths(), "claude")                      # the reading of when the work began
            _, why = paidreview.limits(paths(), load_config(paths()), "claude", "haiku", None, {}, 0)
        self.assertIn("could cost real money", why)

    def test_the_one_who_did_the_work_is_not_offered_as_a_reviewer(self):
        from ccx.review import reviewers
        codex_quota(90, paid=True)
        self.quota(0.9, True)
        cfg, told = load_config(paths()), {}
        with mock.patch.dict("os.environ", self.env):
            self.assertEqual(reviewers(cfg, "codex", lambda a: a in ("claude", "codex"), paths(), unusable=told), [])
        self.assertEqual({x.split(":")[0] for x in told}, {"claude"}, told)

    def test_a_refusal_leaves_nothing_behind(self):
        self.repo()
        self.quota(0.9, True)
        r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T1", "--mode", "write", "--worktree", "x")
        self.assertIn("could cost real money", r.stdout + r.stderr)
        left = subprocess.run(["git", "worktree", "list"], cwd=self.work, capture_output=True, text=True).stdout
        self.assertEqual(len(left.splitlines()), 1, left)
        self.assertEqual([x.name for x in (self.hub / "ccx" / "runs").glob("*")], [])

    def test_a_refusal_uses_up_no_yes(self):
        from ccx import proposals
        self.assertEqual(self.ccx("config", "set", "policy.picked", "cheapest").returncode, 0)
        task = ("--minutes", "30", "--files", "2", "add a parser")
        r = self.ccx("propose", "--to", "codex", "--lead", "claude:opus:high", "--lead-ctx", "0", *task)
        prop = json.loads(r.stdout)["proposal"]
        codex_quota(90, paid=True)
        args = ("run", "--from", "claude", "--to", "codex", "--tradeoff", "save", "--review", "off", "--proposal", prop,
                "--kind", "code", *task)
        r = self.ccx(*args)
        self.assertIn("could cost real money", r.stdout + r.stderr)
        self.assertFalse(proposals.claimed(paths(), prop))
        self.assertEqual(self.ccx("config", "set", overflow.KEY, "codex=ok").returncode, 0)
        r = self.ccx(*args)
        self.assertEqual(json.loads(r.stdout)["status"], "done", r.stdout + r.stderr)

    def test_a_sub_agent_cannot_give_the_yes(self):
        from ccx import waiting
        p = paths()
        d = p.runs / "20261224-080000-ab12"
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({"run_id": d.name, "agent": "codex", "state": "ok"}), encoding="utf-8")
        self.env.update(CCX_DEPTH="1", CCX_PARENT_RUN=d.name)
        r = self.ccx("config", "set", overflow.KEY, "codex=ok")
        self.assertEqual((r.returncode, json.loads(r.stdout)["refused"]), (2, "only the person"))
        self.assertFalse(load_config(p)["quota"].get("paid_overflow"))
        self.assertEqual([x["need"] for x in waiting.asks(p)[0]], ["big_other"])       # it waits for the person

    def test_a_missing_key_uses_up_no_yes_either(self):
        from ccx import proposals
        self.env.pop("DEEPSEEK_API_KEY", None)
        self.assertEqual(self.ccx("config", "set", "policy.picked", "cheapest").returncode, 0)
        task = ("--minutes", "30", "--files", "2", "add a parser")
        r = self.ccx("propose", "--to", "deepseek", "--lead", "claude:opus:high", "--lead-ctx", "0", *task)
        prop = json.loads(r.stdout)["proposal"]
        args = ("run", "--from", "claude", "--provider", "deepseek", "--model", "deepseek-flash", "--tradeoff", "save", "--review", "off",
                "--proposal", prop, "--kind", "code", *task)
        r = self.ccx(*args)
        self.assertIn("DEEPSEEK_API_KEY", r.stdout + r.stderr)
        self.assertFalse(proposals.claimed(paths(), prop))
        p = paths()                                                        # nor with an agent that has no daily_usd at all
        p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        with p.user_tiers.open("a", encoding="utf-8") as f:
            f.write('\n[providers.mine]\nagent = "claude"\nenv = { ANTHROPIC_API_KEY = "$MINE_KEY" }\n')
        first = delegate.Request(brief="x", to="claude", provider="mine", model="m", mode="read", cwd=self.work)
        delegate.check_left(first, p, load_config(p))                          # run() says it
        with self.assertRaisesRegex(ValueError, "MINE_KEY"):
            delegate.check_left(first, p, load_config(p), spends_yes=True)

    def test_relay_starts_nothing(self):
        self.repo()
        self.assertEqual(self.ccx("config", "set", "relay.enabled", "true").returncode, 0)
        r = self.ccx("relay", "capture", "--goal", "g", "--progress", "p", "--next-step", "n", "--session-id", "s",
                     "--source", "claude")
        packet = json.loads(r.stdout)["packet"]
        codex_quota(90, paid=True)
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped", "--launch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could cost real money", r.stdout + r.stderr)
        self.assertFalse(self.started("codex"))

    def test_auto_takes_the_other(self):
        self.quota(0.9, True)
        codex_quota(10)
        r = self.ccx("run", "--from", "user", "--tier", "T2", "--review", "off", "x")
        self.assertEqual(json.loads(r.stdout)["agent"], "codex", r.stdout + r.stderr)

    def test_setup_says_where_to_look_and_advanced_asks(self):
        w = setup.Wizard(False, True, True)
        out = io.StringIO()
        with redirect_stdout(out):
            setup._finish(w, ["claude", "codex"], [])
        self.assertIn("claude.ai, Settings > Usage", out.getvalue())
        self.assertIn('ccx config set quota.paid_overflow "claude=on/off;codex=on/off"', out.getvalue())
        answers = iter(["off", ""])
        with mock.patch("builtins.input", lambda q: next(answers)), redirect_stdout(io.StringIO()):
            setup.ask_paid(setup.Wizard(False, True), ["claude", "codex"])
        self.assertEqual(load_config(paths())["quota"]["paid_overflow"], ["claude=off"])
        self.assertIn("claude=off;codex=on/off", "\n".join(setup.paid_todo(["claude", "codex"])))
        with self.assertRaisesRegex(ValueError, "'codex=on/off' is not AGENT=on, AGENT=off"):        # copied without looking
            set_setting(paths(), "quota.paid_overflow", "claude=off;codex=on/off")
        set_setting(paths(), "ui.lang", "zh")
        self.assertIn("请看一眼", setup.paid_todo(["claude", "codex"])[0])
        claude_quota(0.1, paid=False)
        codex_quota(10)
        self.assertEqual(setup.paid_todo(["claude", "codex"]), [])         # ccx can read both: nothing to look at
