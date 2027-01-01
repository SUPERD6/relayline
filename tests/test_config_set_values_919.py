"""#919: what `ccx config set` does today, key by key: what each accepted value is stored as and what each rejected
value is told. Recorded before the checks moved next to the keys (now in ccx/settings.py), so that move is seen to change
nothing. Some rows record odd behaviour on purpose (some messages are Python's own): changing one is a behaviour change, not a
tidy-up.

Values are compared by repr, so True / 1 / 1.0 / "1" are four different results."""
import json
import sys
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx.agents import NAMES  # noqa: E402
from ccx.config import Paths, paths  # noqa: E402
from ccx.settings import SETTINGS, set_setting  # noqa: E402

INF, NAN = float("inf"), float("nan")


def no_int(key, raw):
    return f"{key} needs a int: invalid literal for int() with base 10: {raw!r}"


def no_float(key, raw):
    return f"{key} needs a float: could not convert string to float: {raw!r}"


def on_off(key):
    """(accepted, rejected) of a true/false key."""
    yes = {v: True for v in ("true", "on", "yes", "1", " TRUE ", "On")}
    no = {v: False for v in ("false", "off", "no", "0", " False ", "OFF")}
    return ({**yes, **no},
            {v: f"{key} needs a true/false: {v!r} is not true or false" for v in ("", "maybe", "2", "t", "none")})


def text():
    return {v: v for v in ("x", "", " x ", "off", "owner/repo", "a b;c", "C:\\x\\y", "中文")}, {}


def choice(key, listed, *allowed):
    bad = ("", "other", allowed[0].upper() if allowed[0].upper() != allowed[0] else allowed[0].lower(),
           f" {allowed[0]}", f"{allowed[0]} ")
    return {v: v for v in allowed}, {v: f"{key} must be {listed}" for v in bad}


def whole(key):
    return ({"3": 3, "0": 0, "-1": -1, " 7 ": 7, "1_000": 1000},
            {v: no_int(key, v) for v in ("", "abc", "1.5", "true")})


def number(key):
    return ({"0.5": 0.5, "2": 2.0, "0": 0.0, "-1": -1.0, " 3 ": 3.0, "inf": INF, "nan": NAN},
            {v: no_float(key, v) for v in ("", "abc", "off")})


def folders():
    return ({"a": ["a"], "a; b ;;c": ["a", "b", "c"], "a\nb": ["a", "b"], "": [], " ; ": [],
             "C:\\x;/y": ["C:\\x", "/y"]}, {})


def skip_max(key):
    """The range check reads int(raw) before the conversion, so a non-number gets Python's bare message."""
    return ({"0": 0, "5": 5, " 7 ": 7},
            {"-1": f"{key} must be 0 or a positive whole number",
             **{v: f"invalid literal for int() with base 10: {v!r}" for v in ("", "abc", "1.5")}})


TRADEOFF_RANGE = "tradeoff knob must be between 0 and 1"
PICKED = "policy.picked must be save, balanced, fast, cheapest or none"
TIERS = ("save", "balanced", "fast", "cheapest")

CASES = {   # key -> ({raw: stored value}, {raw: whole error message}), in the order of SETTINGS
    "security.env_scrub": on_off("security.env_scrub"),
    "security.env_pass": (
        {"A_B": ["A_B"], "A_B; c2 ;;_d": ["A_B", "c2", "_d"], "": []},
        {v: f"security.env_pass needs a list of variable names: security.env_pass: {bad!r} is not a variable name "
            "(no wildcards)" for v, bad in (("X*", "X*"), ("A;1B", "1B"), ("A B", "A B"), ("A,B", "A,B"))}),
    "security.credential_guard": on_off("security.credential_guard"),
    "codex_subagent.write_reach": choice("codex_subagent.write_reach", "project, network or config", "project", "network",
                                         "config"),
    "security.credential_dirs": folders(),
    "claude_subagent.stay_in_folder": on_off("claude_subagent.stay_in_folder"),
    "security.allowed_models": (
        {"codex:a": ["codex:a"], "codex:a; claude:b ;;": ["codex:a", "claude:b"], "": []},
        {"codex:a:high": "security.allowed_models needs a list of agent:model: security.allowed_models: "
                         "'codex:a:high' has three parts; write agent:model (this list does not limit effort)"}),
    "acp.agents": (
        {"antigravity": ["antigravity"], " antigravity ;;": ["antigravity"], "": []},
        {"codex": "acp.agents needs a list of agent names: [acp] agents must be a list of agents ccx can drive over ACP "
                  "(antigravity) or empty, not ['codex']"}),
    "modules.on": (
        {"": [], " ;; ": []},
        {"nosuch": "modules.on needs a list of module names: no module 'nosuch'; there is: none"}),
    "dispatch.cheap_first": on_off("dispatch.cheap_first"),
    "check.baseline": choice("check.baseline", "off or on_fail", "off", "on_fail"),
    "check.sensitivity": choice("check.sensitivity", "off, warn, escalate or reach", "off", "warn", "escalate", "reach"),
    "check.plan_commands": ({"pytest -q": ["pytest -q"], " pytest -q tests ; ruff check . ;;": ["pytest -q tests", "ruff check ."],
                             "": []}, {}),
    "check.no_cwd_exe": on_off("check.no_cwd_exe"),
    "check.skip_new_programs": on_off("check.skip_new_programs"),
    "review.mode": choice("review.mode", "read, tests, auto, on or off", "read", "tests", "auto", "on", "off"),
    "review.tests_model": text(),
    "review.tests_effort": text(),
    "review.late": on_off("review.late"),
    "review.contract_diag": on_off("review.contract_diag"),
    "review.skip_when_clean": on_off("review.skip_when_clean"),
    "review.skip_max_files": skip_max("review.skip_max_files"),
    "review.skip_max_lines": skip_max("review.skip_max_lines"),
    "delegate.user_words": on_off("delegate.user_words"),
    "delegate.user_words_max_chars": whole("delegate.user_words_max_chars"),
    "quota.auto_refresh_min": (
        {"60": 60.0, "0.5": 0.5, "0": 0.0, "-1": -1.0, "inf": INF, "nan": NAN, "false": False, " FALSE ": False},
        {v: f"quota.auto_refresh_min needs a _quota_minutes: could not convert string to float: {v!r}"
         for v in ("", "off", "no", "true", "abc")}),
    "quota.avoid_above": (
        {"0.5": 0.5, "0": 0.0, "1": 1.0, " 0.8 ": 0.8},
        {**{v: "quota.avoid_above must be a share from 0 to 1 (0.8 = 80%)" for v in ("80", "1.01", "-1", "inf", "nan")},
         **{v: f"could not convert string to float: {v!r}" for v in ("", "abc", "80%")}}),
    "quota.paid_overflow": (
        {"claude=off": ["claude=off"], " claude = ok ; codex=2026-12-31": ["claude=ok", "codex=2026-12-31"]},
        {v: f"quota.paid_overflow needs a list of agent=on|off|ok|YYYY-MM-DD: {v!r} is not AGENT=on, AGENT=off, AGENT=ok or "
            "AGENT=YYYY-MM-DD, with AGENT one of codex, claude, antigravity" for v in ("claude", "claude=maybe", "claude=2026-13-01", "nobody=off", "dsh=ok")}),
    "quota.probe_timeout": (
        {"15": 15.0, "0.5": 0.5, " 3 ": 3.0},
        {**{v: "quota.probe_timeout must be a finite positive number" for v in ("0", "-1", "inf", "nan")},
         **{v: no_float("quota.probe_timeout", v) for v in ("", "abc")}}),
    "quota.routing": choice("quota.routing", "on or off", "on", "off"),
    "billing.mode": choice("billing.mode", "api or subscription", "api", "subscription"),
    "defaults.tradeoff": (
        {v: v for v in (*TIERS, "0", "1", "0.3", " 0.5 ", "1e-1")},
        {**{v: TRADEOFF_RANGE for v in ("-0.1", "1.01", "2", "nan", "inf")},
         **{v: f"could not convert string to float: {v!r}" for v in ("", "slow", "Save", "none")}}),
    "policy.picked": (
        {**{v: v for v in TIERS}, "none": "", "off": "", "": ""},
        {v: PICKED for v in ("NONE", "Save", "slow", " save", "0.5")}),
    "routing.mode": choice("routing.mode", "auto or off", "auto", "off"),
    "routing.default": choice("routing.default", "auto or self_first", "auto", "self_first"),
    "relay.enabled": on_off("relay.enabled"),
    "routing.require_ready": on_off("routing.require_ready"),
    "routing.auto_paid": on_off("routing.auto_paid"),
    "routing.small_self_run": on_off("routing.small_self_run"),
    "routing.strict_escalate": on_off("routing.strict_escalate"),
    "routing.find_models": on_off("routing.find_models"),
    "routing.self_check": on_off("routing.self_check"),
    "routing.cold_start": on_off("routing.cold_start"),
    "routing.small_self": on_off("routing.small_self"),
    "routing.small_self_files": whole("routing.small_self_files"),
    "routing.small_self_by": choice("routing.small_self_by", "cost or files", "cost", "files"),
    "routing.small_self_overhead_usd": number("routing.small_self_overhead_usd"),
    "routing.small_self_quota": number("routing.small_self_quota"),
    "defaults.ab_self_rate": number("defaults.ab_self_rate"),
    "defaults.max_escalations": whole("defaults.max_escalations"),
    "defaults.capacity_fallback": on_off("defaults.capacity_fallback"),
    "defaults.crash_fallback": (
        {**on_off("")[0], "claude": ["claude"], " claude ; antigravity;": ["claude", "antigravity"]},
        {v: f"defaults.crash_fallback needs a true | false | list of agent names: {v!r} is not true, false or names of "
            f"{', '.join(NAMES)} separated by ';'" for v in ("", "maybe", "claude;codx", "claude,antigravity")}),
    "defaults.focused_retry": on_off("defaults.focused_retry"),
    "escalate.on_self_checked": choice("escalate.on_self_checked", "review, rung or off", "review", "rung", "off"),
    "defaults.max_parallel": whole("defaults.max_parallel"),
    "git.auto_stage_resolved": on_off("git.auto_stage_resolved"),
    "snapshots.end": on_off("snapshots.end"),
    "snapshots.no_git": on_off("snapshots.no_git"),
    "worktree.location": choice("worktree.location", "sibling or inside, or the full path of a folder", "sibling", "inside"),
    "worktree.fetch": on_off("worktree.fetch"),
    "worktree.fetch_timeout": (
        {"15": 15, "1": 1, " 7 ": 7},
        {**{v: "worktree.fetch_timeout must be a positive integer (seconds)" for v in ("0", "-1")},
         **{v: no_int("worktree.fetch_timeout", v) for v in ("", "abc", "1.5")}}),
    "worktree.base": choice("worktree.base", "head or upstream", "head", "upstream"),
    "defaults.timeout_sec": whole("defaults.timeout_sec"),
    "defaults.timeout_reminder": on_off("defaults.timeout_reminder"),
    "lanes.default": whole("lanes.default"),
    "lanes.max_tokens": whole("lanes.max_tokens"),
    "lanes.max_blocks": whole("lanes.max_blocks"),
    "lead.claude": text(),
    "lead.codex": text(),
    "lead.slim_small": on_off("lead.slim_small"),
    "lead.route_map": on_off("lead.route_map"),
    "lead.slim_context": on_off("lead.slim_context"),
    "lead.now_inject": on_off("lead.now_inject"),
    "prompt.slim": on_off("prompt.slim"),
    "brief.slim": on_off("brief.slim"),
    "run.stall_minutes": number("run.stall_minutes"),
    "run.offline_stop": on_off("run.offline_stop"),
    "run.min_free_mb": number("run.min_free_mb"),
    "run.go_on": ({**on_off("run.go_on")[0], "lists": "lists"},
                  {v: f"run.go_on needs a true | lists | false: {v!r} is not true, lists or false" for v in ("", "maybe", "2", "t", "list")}),
    "run.keep_awake": on_off("run.keep_awake"),
    "run.max_usd": (
        {"0": 0.0, "2.5": 2.5, " 3 ": 3.0},
        {**{v: "run.max_usd must be 0 (no limit) or a positive amount" for v in ("-1", "nan", "inf", "1e999")},
         # the range check reads float(raw) before the conversion: Python's bare message
         **{v: f"could not convert string to float: {v!r}" for v in ("", "abc")}}),
    "run.paid_daily_usd": (
        {"0": 0.0, "2.5": 2.5, " 3 ": 3.0},
        {**{v: "run.paid_daily_usd must be 0 (no total) or a positive amount" for v in ("-1", "nan", "inf", "1e999")},
         "1e300": "run.paid_daily_usd = 1e300 is not a limit for a day: write a number of USD from 0 to 10000",
         **{v: f"could not convert string to float: {v!r}" for v in ("", "abc")}}),
    "run.max_tokens": (
        {"0": 0, "200000": 200000, " 3 ": 3},
        {"-1": "run.max_tokens must be 0 (no limit) or a positive whole number",
         **{v: f"invalid literal for int() with base 10: {v!r}" for v in ("", "abc", "2.5", "inf")}}),
    "run.preflight_files": on_off("run.preflight_files"),
    "wake.enabled": on_off("wake.enabled"),
    "wake.trust_socket": on_off("wake.trust_socket"),
    "handoff.auto_wake": on_off("handoff.auto_wake"),
    "tidy.auto": on_off("tidy.auto"),
    "output.lead": choice("output.lead", "line or full", "line", "full"),
    "lead.model_by_task": on_off("lead.model_by_task"),
    "sessions.archive": choice("sessions.archive", "after_run, hours or off", "after_run", "hours", "off"),
    "sessions.auto_archive_hours": number("sessions.auto_archive_hours"),
    "report.publish_dir": text(),
    "board.github": text(),
    "intake.github": text(),
    "intake.label": text(),
    "board.max_machine_turns": whole("board.max_machine_turns"),
    "projects.roots": folders(),
    "projects.exclude": ({"~/a; ~/b": ["~/a", "~/b"], "": []},
                         {"a": "projects.exclude takes absolute paths (or ~/...): 'a' is relative"}),
    "autonomy.level": choice("autonomy.level", "L0, L1 or L2", "L0", "L1", "L2"),
    "memory.by_kind": on_off("memory.by_kind"),
    "memory.start_scene": on_off("memory.start_scene"),
    "memory.suggest_expire_days": (
        {"14": 14, "0": 0, " 7 ": 7},
        {"-1": "memory.suggest_expire_days must be a non-negative integer (0 = never expire)",
         **{v: no_int("memory.suggest_expire_days", v) for v in ("", "abc", "1.5")}}),
    "hooks.timeout_s": number("hooks.timeout_s"),
    "hooks.takeover": on_off("hooks.takeover"),
    "hooks.antigravity_start": on_off("hooks.antigravity_start"),
    "skills.antigravity": on_off("skills.antigravity"),
    "backup.before_upgrade": on_off("backup.before_upgrade"),
    "ui.lang": choice("ui.lang", "zh or en", "zh", "en"),
    "ui.agent_friendly": on_off("ui.agent_friendly"),
}


def test_every_key_is_recorded_and_in_the_same_order():
    assert list(SETTINGS) == list(CASES)


@pytest.mark.parametrize("key", list(CASES))
def test_accepted_values_are_stored_as_before(key, tmp_path):
    section, name = key.split(".", 1)
    for i, (raw, stored) in enumerate(CASES[key][0].items()):
        p = Paths(tmp_path / str(i))
        out = set_setting(p, key, raw)
        assert list(out) == [key], raw
        assert repr(out[key]) == repr(stored), raw
        written = tomllib.loads(p.settings.read_text(encoding="utf-8"))
        assert repr(written[section][name]) == repr(stored), raw


@pytest.mark.parametrize("key", [k for k, (_, rejected) in CASES.items() if rejected])
def test_rejected_values_get_the_same_message_and_write_nothing(key, tmp_path):
    p = Paths(tmp_path)
    for raw, message in CASES[key][1].items():
        with pytest.raises(ValueError) as e:
            set_setting(p, key, raw)
        assert str(e.value) == message, raw
        assert not p.settings.exists(), raw


@pytest.mark.parametrize("text", ["run = false", "run = true", "[run]\npaid_daily_usd = false",
                                  '[run]\npaid_daily_usd = ""', "[run]\npaid_daily_usd = nan"])
def test_get_and_list_explain_a_broken_daily_total(tmp_path, monkeypatch, capsys, text):
    from ccx import cli
    monkeypatch.chdir(tmp_path)
    p, key = paths(), "run.paid_daily_usd"
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(text, encoding="utf-8")
    assert cli.main(["config", "get", key]) == 3
    error = json.loads(capsys.readouterr().out)["error"]
    assert "[run]" in error and "paid_daily_usd" in error
    assert cli.main(["config", "list"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got[key] == {"value": None, "help": SETTINGS[key][1], "error": error}
    assert "error" not in got["ui.lang"]


@pytest.mark.parametrize("total", [0, 0.0, 2, 2.5])
def test_get_and_list_keep_the_written_daily_amount(tmp_path, monkeypatch, capsys, total):
    from ccx import cli
    monkeypatch.chdir(tmp_path)
    p, key = paths(), "run.paid_daily_usd"
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(f"[run]\npaid_daily_usd = {total}", encoding="utf-8")
    assert cli.main(["config", "get", key]) == 0
    assert repr(json.loads(capsys.readouterr().out)) == repr({key: total})
    assert cli.main(["config", "list"]) == 0
    got = json.loads(capsys.readouterr().out)[key]
    assert got == {"value": total, "help": SETTINGS[key][1]} and type(got["value"]) is type(total)


def test_unknown_key_message_lists_every_key_in_order(tmp_path):
    with pytest.raises(ValueError) as e:
        set_setting(Paths(tmp_path), "no.such", "1")
    assert str(e.value) == f"unknown setting 'no.such'; known: {', '.join(CASES)}"


def test_the_settings_file_keeps_earlier_values_and_its_form(tmp_path):
    p = Paths(tmp_path)
    for key, raw in (("ui.lang", "zh"), ("run.max_usd", "2"), ("ui.lang", "en"), ("projects.roots", "a;b"),
                     ("wake.enabled", "off")):
        set_setting(p, key, raw)
    assert p.settings.read_text(encoding="utf-8") == (
        '# written by `ccx config set`; edit with that command\n\n[ui]\nlang = "en"\n\n[run]\nmax_usd = 2.0\n'
        '\n[projects]\nroots = ["a", "b"]\n\n[wake]\nenabled = false\n')
