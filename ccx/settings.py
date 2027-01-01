"""What `ccx config set` can change: every key with its check and its help line, and the one place that writes the hub's
settings.toml. Reading the settings is ccx/config.py."""
from __future__ import annotations

import json
import os
import re
import secrets
import time
import tomllib
from functools import partial
from pathlib import Path

from . import modules, overflow
from .agents import NAMES, acp
from .config import (WORKTREE_BASES, WRITE_REACHES, LimitWrong, Paths, check_names, day_usd, keep_hub_words, load_config,
                     modules_agreed, modules_on, read_modules, worktree_fetch_timeout, worktree_location)
from .jsonfile import atomic_json
from .rungs import parse_list


def path_list(raw: str) -> list[str]:
    """`ccx config set` value for a list of folders: separated by ';' (a ':' is part of a Windows path)."""
    return [x.strip() for x in raw.replace("\n", ";").split(";") if x.strip()]


def _absolute(key: str, paths_: list[str]) -> None:
    """An `after` check for a list of folders that must not depend on where ccx is run."""
    for x in paths_:
        if not os.path.isabs(os.path.expanduser(x)):
            raise ValueError(f"{key} takes absolute paths (or ~/...): {x!r} is relative")


def _bool(raw: str) -> bool:
    """`ccx config set` value for an on/off setting."""
    v = raw.strip().lower()
    if v in ("true", "on", "yes", "1"):
        return True
    if v in ("false", "off", "no", "0"):
        return False
    raise ValueError(f"{raw!r} is not true or false")


_bool.__name__ = "true/false"


def _quota_minutes(raw: str) -> float | bool:
    return False if raw.strip().lower() == "false" else float(raw)


def _var_names(raw: str) -> list[str]:
    """`ccx config set` value for security.env_pass: variable names separated by ';'."""
    names = path_list(raw)
    check_names(names)
    return names


_var_names.__name__ = "list of variable names"


def _allowed_models(raw: str) -> list[str]:
    """`ccx config set` value for security.allowed_models: agent:model texts separated by ';'. Only the shape is checked
    here (no [providers] in reach); whether the agent is one ccx knows is checked when the list is read (allowlist.load)."""
    items = path_list(raw)
    parse_list(items)
    return items


_allowed_models.__name__ = "list of agent:model"


def _acp_agents(raw: str) -> list[str]:
    return acp.checked(path_list(raw))


_acp_agents.__name__ = "list of agent names"


def _takeover(raw: str) -> bool | list[str]:
    try:
        return _bool(raw)
    except ValueError:
        names = path_list(raw)
        if not names or any(x not in NAMES for x in names):
            raise ValueError(f"{raw!r} is not true, false or names of {', '.join(NAMES)} separated by ';'") from None
        return names


_takeover.__name__ = "true | false | list of agent names"


def _go_on(raw: str) -> bool | str:
    try:
        return raw if raw == "lists" else _bool(raw)
    except ValueError:
        raise ValueError(f"{raw!r} is not true, lists or false") from None


_go_on.__name__ = "true | lists | false"


def _paid_overflow(raw: str) -> list[str]:
    """`ccx config set` value for quota.paid_overflow: agent=what the person says of it, separated by ';'."""
    items = [x.replace(" ", "") for x in path_list(raw)]
    can = [a for a in NAMES if overflow.subscription({}, a)]
    for item in items:
        agent, _, word = item.partition("=")
        if agent not in can or not overflow.fits(word):
            raise ValueError(f"{item!r} is not AGENT=on, AGENT=off, AGENT=ok or AGENT=YYYY-MM-DD, with AGENT one of "
                             f"{', '.join(can)}")
    return items


_paid_overflow.__name__ = "list of agent=on|off|ok|YYYY-MM-DD"


def _turn_on_modules(p: Paths, names: list[str], before: list[str]) -> dict:
    """The rest of `ccx config set modules.on`: keep what each of them starts, as it was shown, and say what the new list means.
    The list is replaced as a whole, so what it turned off is said as well."""
    if not names and not before and not any(modules_agreed(p).values()):
        return {}
    now = read_modules(names, p)
    agreed = {**dict.fromkeys((*modules_agreed(p), *names), ""), **{m["name"]: modules.fingerprint(m) for m in now}}
    atomic_json(p.state / "modules.json", agreed)
    theirs = load_config(p).get("permissions") or {}      # what the person set for it, and the program they named
    now = [{**m, "permissions": {**m["permissions"], **(theirs.get(m["name"]) or {})},
            "command": os.environ.get(f"CCX_{m['name'].upper()}_BIN") or m["command"]} for m in now]
    return {"turned_on": [n for n in names if n not in before], "turned_off": [n for n in before if n not in names],
            "modules": {m["name"]: modules.shown(m) for m in now}}


def _module_names(raw: str) -> list[str]:
    names = list(dict.fromkeys(path_list(raw)))
    read_modules(names)
    return names


_module_names.__name__ = "list of module names"


class Setting(tuple):
    """A SETTINGS entry that checks its value. It is still the pair (converter, help) that callers read; a key with
    nothing to check beyond its converter is written as that plain pair. The rest of the declaration:
      choices          the exact texts the key takes ("<key> must be a, b or c" otherwise)
      before(key, raw) looks at the typed text ahead of the converter and returns the text to convert
      after(key, val)  looks at the converted value
    `before` and `after` raise ValueError.
    Equality and hashing are the pair's alone: entries that differ only in their checks compare equal."""

    def __new__(cls, typ, help_text: str, *, choices: tuple[str, ...] = (), before=None, after=None):
        self = super().__new__(cls, (typ, help_text))
        self.choices, self.before, self.after = choices, before, after
        return self

    def __getnewargs__(self):          # copy / pickle call __new__ with the two items, then restore the checks
        return tuple(self)


def _not_negative(number, rule: str, key: str, raw: str) -> str:
    """A `before` check, given its first two arguments with partial(): number(raw) must be 0 or more, and finite. It
    runs ahead of the converter, so a text that is no number gets Python's own message, without the "<key> needs a
    ..." prefix."""
    if not 0 <= number(raw) < float("inf"):
        raise ValueError(f"{key} must be {rule}")
    return raw


def _day_usd(key: str, raw: str) -> str:
    day_usd(key, _not_negative(float, "0 (no total) or a positive amount", key, raw))          # the rule a run reads it with
    return raw


def _location(key: str, val: str) -> None:
    worktree_location({"worktree": {"location": val}})
    if Path(val).is_absolute() and not os.path.isdir(val):
        raise ValueError(f"{key}: there is no folder {val}. Make it first")


def _tradeoff(key: str, raw: str) -> str:
    """A tier name, or a knob 0..1 (kept as typed)."""
    if raw not in ("save", "balanced", "fast", "cheapest") and not 0 <= float(raw) <= 1:
        raise ValueError("tradeoff knob must be between 0 and 1")
    return raw


def _share(key: str, raw: str) -> str:
    if not 0 <= float(raw) <= 1:
        raise ValueError(f"{key} must be a share from 0 to 1 (0.8 = 80%)")
    return raw


def _picked(key: str, raw: str) -> str:
    """A tier name; "none" and "off" are stored as "" (nothing picked)."""
    if raw not in ("save", "balanced", "fast", "cheapest", "none", "off", ""):
        raise ValueError(f"{key} must be save, balanced, fast, cheapest or none")
    return "" if raw in ("none", "off") else raw


def _finite_positive(key: str, val: float) -> None:
    if not 0 < val < float("inf"):
        raise ValueError(f"{key} must be a finite positive number")


def _fetch_timeout(key: str, val: int) -> None:
    worktree_fetch_timeout({"worktree": {"fetch_timeout": val}})     # the rule a run reads it with


def _expire_days(key: str, val: int) -> None:
    if val < 0:
        raise ValueError(f"{key} must be a non-negative integer (0 = never expire)")


# Only these keys can be set with `ccx config set`: key -> (converter, help), or Setting(...) when the value is checked.
# A new key is one entry here. Outside the code it also needs its default in config/tiers.toml, its line on
# docs/advanced.md and .zh.md, and a row of example values in CASES of tests/test_config_set_values_919.py (that test
# fails without it).
SETTINGS = {
    "security.env_scrub": (_bool, "withhold other vendors' login variables from sub-agents, and every AI login "
                                  "from acceptance commands (default true); "
                                  "false = inherit them as before"),
    "security.env_pass": (_var_names, "variable names sub-agents and acceptance commands get although that list would withhold them, "
                                      "separated by ';' (replaces the whole list; a provider run never gets a Claude "
                                      "or OpenAI login this way)"),
    "security.credential_guard": (_bool, "experimental credential directory tool denies; default false"),
    "codex_subagent.write_reach": Setting(str, "project | network | config: what a write-mode Codex run may reach: its own "
                                          "folder without network (default), with network (to install or download), "
                                          "or all that your own Codex config.toml opens", choices=WRITE_REACHES),
    "security.credential_dirs": (path_list, "additional credential directories, separated by ';'"),
    "claude_subagent.stay_in_folder": (_bool, "experimental: a Claude sub-agent's file tools keep to the repository; default false. "
                                      "also_read, folders that stay readable, is set in tiers.toml only"),
    "security.allowed_models": (_allowed_models, "agent:model texts separated by ';' (replaces the whole list); an agent "
                                                 "named here may only be started with its listed models, an agent not "
                                                 "named is not limited; empty (default) = no limit; no effort part; "
                                                 "enforced for sub-agents started by ccx run / resume / ask / batch / "
                                                 "way / q run / discuss, the quota probe and `relay continue`; "
                                                 "not for a sub-agent's own sub-agents (#1059); also reads "
                                                 "model arguments written by hand in [permissions] and "
                                                 "[providers].args: an unlisted one means the attempt is not "
                                                 "started (#1081)"),
    "acp.agents": (_acp_agents, "agents driven over ACP instead of their own headless flags, separated by ';' (only "
                                "antigravity can be; experimental); empty = none (docs/acp.md)"),
    "modules.on": (_module_names, "modules that are on, separated by ';' (replaces the whole list): more agents, each "
                                  "used only when you name it; empty (default) = none (docs/agent-modules.md)"),
    "dispatch.cheap_first": (_bool, "experimental: cheap first attempt with independent --check; default false"),
    "check.baseline": Setting(str, "off (default) | on_fail: experimental clean-dispatch-tree failure comparison",
                              choices=("off", "on_fail")),
    "check.sensitivity": Setting(str, "off (default) | warn | escalate: experimental dispatch-tree check sensitivity | reach: "
                                      "experimental, after a check that passed: does it still pass with the change taken out "
                                      "(ccx/check_reach.py)", choices=("off", "warn", "escalate", "reach")),
    "check.plan_commands": (path_list, "commands a check written into a plan or by an agent may run, separated by ';' "
                                       "(replaces the whole list; compared exactly; a command that holds ';' goes "
                                       "into tiers.toml by hand); empty (default) = none: such a check only looks at "
                                       "files; a --check you type is not limited (ccx/plan_check.py)"),
    "check.no_cwd_exe": (_bool, "true | false: Windows only, for untrusted repos: a --check run by cmd.exe no longer "
                                "finds a bare program name (git, ruff) in the task directory before PATH; a program "
                                "in the repo root then needs .\\name (default false)"),
    "check.skip_new_programs": (_bool, "true (default) | false: Windows only: a program file that came in during the run "
                                       "and is named like one on PATH is not the one a --check finds (false: it is "
                                       "found first, as cmd.exe does, and only labelled)"),
    "review.mode": Setting(str, "read (default) | tests (experimental task-derived tests); legacy auto/on/off remain "
                                "valid", choices=("read", "tests", "auto", "on", "off")),
    "review.tests_model": (str, "test reviewer model or vendor:model[:effort]; empty keeps the cross-vendor candidate"),
    "review.tests_effort": (str, "task-derived test reviewer effort; empty keeps the selected candidate's effort"),
    "review.late": (_bool, "experimental: when nobody from another company can review now, say 'not reviewed yet' and "
                           "review later, once their quota is back (`ccx owed`); default false"),
    "review.contract_diag": (_bool, "experimental offline contract diagnostic; default false; never changes verdicts"),
    "review.skip_when_clean": (_bool, "experimental (#427, effect Unknown): skip an automatic review when the run is "
                                      "clean (check passed and sensitive, small, no edited tests); default false"),
    "review.skip_max_files": Setting(int, "skip_when_clean: at most this many changed files (default 3)",
                                     before=partial(_not_negative, int, "0 or a positive whole number")),
    "review.skip_max_lines": Setting(int, "skip_when_clean: at most this many changed lines, added + removed (default 49)",
                                     before=partial(_not_negative, int, "0 or a positive whole number")),
    "delegate.user_words": (_bool, "experimental: attach the Claude lead's latest real user message (default false)"),
    "delegate.user_words_max_chars": (int, "maximum retained original-wording characters (default 8000)"),
    # Arbitrary roles.<name> and roles.defaults.<name> mode/worktree/review/check use ccx.roles
    # (ccx roles set/unset), outside this scalar-key allowlist. Default role table: {}.
    "quota.auto_refresh_min": (_quota_minutes, "refresh existing readings older than N minutes (default 60); "
                                              "0/false disables"),
    "quota.avoid_above": Setting(float, "used share above which quota routing prefers another subscription, 0 to 1 (default 0.8)",
                                 before=_share),
    "quota.paid_overflow": (_paid_overflow, "agent=word separated by ';', what YOU say of a subscription's paid use past the "
                            "plan (extra usage, credits): off or on = you looked at the switch (off holds unless ccx "
                            "reads that it is on; not known counts as on); ok, or a day as YYYY-MM-DD = it may go on for real money, "
                            "always or until that day. Without a yes, a tool with that switch on gets no new work once a "
                            "window is over quota.avoid_above (default empty)"),
    "quota.probe_timeout": Setting(float, "quota probe timeout in seconds (default 15; must be positive)",
                                   after=_finite_positive),
    "quota.routing": Setting(str, "on | off: prefer subscriptions with available quota (default on)",
                             choices=("on", "off")),
    "billing.mode": Setting(str, "api | subscription: API-equivalent USD first (default), or quota units first",
                            choices=("api", "subscription")),
    "defaults.tradeoff": Setting(str, "tier: save | balanced | fast | cheapest, or a knob 0..1 (0 = cheapest, "
                                      "1 = fastest)", before=_tradeoff),
    "policy.picked": Setting(str, "save | balanced | fast | cheapest | none: the tier YOU pick for all work in this "
                                  "hub. It pre-authorises what that tier delegates (`ccx propose` says authorized: "
                                  "true; project autonomy L0/L1 still asks before edits). none (shipped) = offer "
                                  "first, as before", before=_picked),
    "routing.mode": Setting(str, "auto | off: auto (shipped) = ccx route / ccx run delegate as before; off = ccx "
                                 "delegates no new work (route and propose say do it yourself; run, batch, q run / "
                                 "resume and way refuse without --force); cross-vendor review and talk work as before: "
                                 "ccx ask, ccx discuss, ccx run --mode read, mem, board", choices=("auto", "off")),
    "routing.default": Setting(str, "auto | self_first: experimental self-first delegation gate; auto keeps existing "
                                    "behavior", choices=("auto", "self_first")),
    "relay.enabled": (_bool, "true | false: not recommended (use `ccx run --carry-on`): experimental quota capture and explicit "
                             "continuation (default false)"),
    "routing.require_ready": (_bool, "true | false: prefer installed CLIs with local login evidence (default true)"),
    "routing.auto_paid": (_bool, "true | false: `--to auto` may also pick an agent that costs money per token, when its key "
                                 "is set (default false: such an agent works only when you name it, or as a "
                                 "reviewer you wrote in [review])"),
    "routing.small_self_run": (_bool, "true | false: experimental small-task run refusal for leads; --force bypasses (default false)"),
    "routing.strict_escalate": (_bool, "true | false: experimental cheapest-rung guard for unchecked writes or strict interfaces (default false)"),
    "routing.find_models": (_bool, "true | false: experimental: once a day, at session start, ask each tool's own program "
                                   "which models the account has (no model is asked); a new one is said once and shown "
                                   "by `ccx models`, never used by itself (default false)"),
    "routing.self_check": (_bool, "true | false: experimental: after Claude Code or Codex was updated, run it against a pretend "
                                  "service on this computer (no login, no quota), in the background; one that ccx can no "
                                  "longer work with gets no new work until it passes (default true)"),
    "routing.cold_start": (_bool, "true | false: experimental: with no learned outcome yet for the candidate "
                                  "vendors, task-routing's first rung takes its tier from the [cold_start] table "
                                  "(kind, difficulty b); a person's --to/--model/--tier/--provider (--effort with "
                                  "--model) or a role is left alone (default false)"),
    "routing.small_self": (_bool, "true | false: `ccx route` / `ccx propose` advise doing a small task yourself "
                                  "instead of delegating it, sized by routing.small_self_by, whatever tier is picked; "
                                  "`ccx run` still delegates (default true)"),
    "routing.small_self_files": (int, "routing.small_self: the most source files a task may touch to count as small"),
    "routing.small_self_by": Setting(str, "files | cost: what routing.small_self sizes a task by: files (default) = at "
                                          "most routing.small_self_files source files by your --files; cost "
                                          "(experimental) = what doing it yourself costs (requests x your "
                                          "conversation's size, plus the files read) below "
                                          "routing.small_self_overhead_usd, scaled to your conversation",
                                     choices=("cost", "files")),
    "routing.small_self_overhead_usd": (float, "routing.small_self by cost: delegating's fixed cost on the lead's "
                                               "side (brief, wait, acceptance; default 0.035, the pg1 ledger median)"),
    "routing.small_self_quota": (float, "routing.small_self: from this share of your own quota used (0..1), small "
                                        "tasks are delegated as before"),
    "defaults.ab_self_rate": (float, "share of routed tasks the lead does itself to measure savings (0 = off)"),
    "defaults.max_escalations": (int, "stronger rungs to try after a verified failure"),
    "defaults.capacity_fallback": (_bool, "true | false: skip models at capacity: at most two switches of its own, then another vendor (default true)"),
    "defaults.crash_fallback": (_takeover, "true | false | agents separated by ';': when an agent's program ends without a "
                                           "result and it has no rung of its own left, another vendor's agent goes on from its "
                                           "files, each of them once a job; also when a review's fix round stops, on its quota too. With "
                                           "names, only from and to those after a sudden stop; after a quota stop those named are "
                                           "asked as well as claude and codex (default "
                                           "claude;antigravity). An agent needs a model in tiers.toml to go on"),
    "defaults.focused_retry": (_bool, "true | false: when ccx's --check fails after the sub-agent said done, the next "
                                      "attempt on the same agent continues its session with the failing command and "
                                      "~2000 characters of its output, told to fix only that (default false: the "
                                      "escalation note with 400 characters, as before)"),
    "escalate.on_self_checked": Setting(str, "review | rung | off: when ccx's check passed only on tests the sub-agent "
                                             "wrote or changed in the run (kind ok_self_checked, always labelled): "
                                             "review = always reviewed against the task text (default); rung = one "
                                             "stronger rung redoes it first while one is left; off = the label only",
                                        choices=("review", "rung", "off")),
    "defaults.max_parallel": (int, "parallel sub-agents in ccx batch"),
    "git.auto_stage_resolved": (_bool, "experimental: host stages resolved conflict paths after write runs; "
                                      "never commit (default false)"),
    "snapshots.end": (_bool, "true | false: also keep a copy of the files as a write run left them, and which it changed "
                             "(default false; the copy from before the run, which `ccx undo` goes by, is always kept)"),
    "snapshots.no_git": (_bool, "true | false: in a folder that is not in git, copy it before a write run, so that `ccx undo` "
                                "works there too; without the copy the run does not start (`--no-copy` starts it; default "
                                "false: such a run cannot be undone)"),
    "worktree.location": Setting(str, "sibling | inside | the full path of a folder: new git worktrees beside the repository "
                                      "(default), in <repo>/.ccx/worktrees/<run_id> (ignore .ccx/ in .gitignore), or (experimental) "
                                      "in <folder>/.ccx-worktrees/<repo>-<8 characters>/<run_id>",
                                 after=_location),
    "worktree.fetch": (_bool, "true | false: fetch the current upstream before a new worktree (default true; "
                              "warn only, never pull or change the local base)"),
    "worktree.fetch_timeout": Setting(int, "positive seconds to wait for the upstream fetch (default 15)",
                                      after=_fetch_timeout),
    "worktree.base": Setting(str, "head | upstream: a new worktree starts from the local HEAD (default) or from the "
                                  "current branch's upstream (falls back to HEAD with a note when there is none; ccx "
                                  "run --base)", choices=WORKTREE_BASES),
    "defaults.timeout_sec": (int, "per-attempt timeout in seconds (default 1800; run/resume)"),
    "defaults.timeout_reminder": (_bool, "experimental: include the time limit and a partial-result reminder "
                                         "in every attempt's prompt (default false; no runtime injection)"),
    "lanes.default": (int, "warm lanes for ccx batch / q run: small pieces for the same project and agent share at "
                           "most N sub-sessions, one after another (0 = off: every piece its own session)"),
    "lanes.max_tokens": (int, "a warm lane starts a new session after a piece that used this many tokens (the session has grown long)"),
    "lanes.max_blocks": (int, "a warm lane starts a new session after this many pieces"),
    "lead.claude": (str, "model the Claude lead runs on (for savings estimates; with lead.model_by_task also the "
                           "strong lead's name, which passes no --model), e.g. opus"),
    "lead.codex": (str, "model the Codex lead runs on, e.g. gpt-6.1-sol"),
    "lead.slim_small": (_bool, "experimental: do clearly small tasks without a routing call or brief (default false)"),
    "lead.route_map": (_bool, "experimental: inject the trade-off map's split rule (v0: do everything yourself; "
                              "proven cells empty until #544) (default false)"),
    "lead.slim_context": (_bool, "experimental: minimal managed context and on-demand hook details (default false)"),
    "lead.now_inject": (_bool, "experimental: offline ccx now at start and changes each turn (default false)"),
    "prompt.slim": (_bool, "true | false: a run given --mode write and no --check is not told what to do when the "
                           "task only asks for an answer (that sentence is left out); false = the text as before "
                           "(default true)"),
    "brief.slim": (_bool, "experimental, effect Unknown: the sub-agent's first message keeps only the task, scope and "
                          "read/write boundary, acceptance command and receipt format; the rest goes in the run's "
                          "guidance.md, named in one line (default false; not lead.slim_context, which is the lead's own context)"),
    "run.stall_minutes": (float, "experimental: stop an attempt whose CLI printed no event (stdout line) for this "
                                 "many minutes, as a timeout marked stalled; once all of it is over for certain, another "
                                 "agent of defaults.crash_fallback goes on (default 0 = off; keep it above the longest "
                                 "quiet stretch: a long model step or a long tool command prints nothing)"),
    "run.offline_stop": (_bool, "true | false: experimental: when an attempt lost its connection and ccx can reach no AI "
                                "tool's service, stop and keep the work instead of trying another tool, which would fail "
                                "the same way (default true)"),
    "run.min_free_mb": (float, "experimental: start no run while fewer MB than this are free on the disk of ccx's folder, "
                               "the project or the temp folder (default 100; 0 = do not look)"),
    "run.go_on": (_go_on, "true | lists | false: experimental: work that a usage limit stopped goes on by itself when the "
                          "limit is back, and work that a restart or a power cut ended goes on when you sign in to Windows; "
                          "plugged in, ccx has Windows wake the computer for it. lists: only a queue whose whole list you said yes "
                          "to (`ccx q nod`), also when a conversation begins or ccx's page is open (all systems). false removes "
                          "ccx's alarm at once (default false)"),
    "run.keep_awake": (_bool, "true | false: experimental: while a run is at work and the computer is plugged in, it does not "
                              "go to sleep by itself (Windows, macOS; default false)"),
    "run.max_usd": Setting(float, "default --max-usd of every job, whichever command starts it: stop the job (its attempts, review and fix "
                                  "rounds, whoever goes on with it) once its tokens come to this many $ at API prices, which a "
                                  "subscription does not charge (0 = no limit, the default; for `ccx way --preset` the whole "
                                  "pipeline is the job)",
                           before=partial(_not_negative, float, "0 (no limit) or a positive amount")),
    "run.paid_daily_usd": Setting(float, "real money: what all agents billed per token ([providers.*], dsh, such modules) may cost together "
                                         "per day; they are stopped at three quarters of it, their work kept: the rest is for the request on its way (0 = no total, the default; "
                                         "each account's own daily_usd holds as well)",
                                  before=_day_usd),
    "run.max_tokens": Setting(int, "default --max-tokens of ccx run / resume: the same cap counted in tokens (fresh input, cache "
                                   "writes, cache reads and output), so it also holds for a model without a price (0 = no "
                                   "limit, the default; ccx way, batch, q run and task resume do not read it)",
                              before=partial(_not_negative, int, "0 (no limit) or a positive whole number")),
    "run.preflight_files": (_bool, "true | false: ccx run stops before any agent starts when a file the brief "
                                   "(Read/Inspect/Open/Summarise...) or a git pathspec in --check names does not exist "
                                   "(default false; --no-preflight-files skips it for one run)"),
    "wake.enabled": (_bool, "true | false: a --bg run or `q run --bg` that finishes sends the lead one line (Claude Code's inbox, "
                            "else the next turn's hook) instead of the lead polling (default true)"),
    "wake.trust_socket": (_bool, "true | false: a line delivered to Claude Code's inbox is not also left for the "
                                 "next turn's hook (default true; false: a held or expired line still arrives)"),
    "handoff.auto_wake": (_bool, "true | false: opt-in directed next-turn hook wake on `ccx handoff` "
                                 "(default false; never wakes broadcast `--to any`, sender's own session, or receipts)"),
    "tidy.auto": (_bool, "true | false: once a day, in the background after a session start, put old handoffs, reports and "
                         "printed output of the project into packs (default false; nothing is deleted, docs/tidy.md)"),
    "output.lead": Setting(str, "line | full: what `ccx run` / `resume` / `show --wait` hand the lead when the check "
                                "passed, the review passed or none ran, and nothing needs a look: one JSON line (default) "
                                "or the whole result as before (`ccx show <id>` always gives the whole one)",
                           choices=("line", "full")),
    "lead.model_by_task": (_bool, "true | false: when ccx starts or recommends a NEW lead conversation (ccx fresh, "
                                  "ccx handoff, route/propose `new_lead`), pick its model from the task's difficulty: "
                                  "[lead_by_task] easy model up to easy_max_b, else the lead's own (default false; a "
                                  "running conversation never switches model)"),
    "sessions.archive": Setting(str, "after_run | hours | off: archive a sub-agent session as soon as its result is "
                                     "final (default), only after auto_archive_hours, or never by itself",
                                choices=("after_run", "hours", "off")),
    "sessions.auto_archive_hours": (float, "archive finished sub-agent sessions after N hours (0 = off)"),
    "report.publish_dir": (str, "local clone of your private usage repo; `ccx report --publish` commits there. Not on "
                                 "GitHub: `<clone>#private=<address>`, your word that this address is private"),
    "board.github": (str, "owner/repo of a PRIVATE repository of yours: the board's fallback between computers "
                          "(empty = off, no network)"),
    "intake.github": (str, "owner/repo of a PRIVATE repository of yours whose labelled issues are tasks for "
                           "`ccx intake pull` (empty = off, no network)"),
    "intake.label": (str, "the label that makes an issue there a task (default ccx-task)"),
    "board.max_machine_turns": (int, "machine messages in a row in one board thread before a person must speak"),
    "projects.roots": (path_list, "folders `ccx projects scan` looks for your projects in, separated by ';' "
                                  "(the catalog stays in the hub, on this machine)"),
    "projects.exclude": Setting(path_list, "folders `ccx projects scan` leaves out, with everything under them: "
                                           "absolute paths or ~/..., separated by ';' (temp folders are skipped "
                                           "without being listed)",
                                after=_absolute),
    "autonomy.level": Setting(str, "L0 | L1 | L2: how much the project manager does without asking (default L1; "
                                   "per project: `ccx autonomy set`)", choices=("L0", "L1", "L2")),
    "memory.by_kind": (_bool, "true | false: kinds decide what a session start and a brief carry (preferences and "
                              "constraints at start, events by search only) and briefs pick notes by BM25 (default "
                              "false; to be decided by measurement, the confirmation run — the H11 trial was voided "
                              "on 2026-10-26)"),
    "memory.start_scene": (_bool, "true | false: a session start also carries this project's block from "
                                  "`ccx mem compact --by project` (default false)"),
    "memory.suggest_expire_days": Setting(int, "days before an unhandled suggestion is marked expired when read "
                                               "(default 14; 0 = never expire; records are kept)", after=_expire_days),
    "hooks.timeout_s": (float, "seconds a session hook (ccx mem delta / turn) may run before it keeps completed hints and "
                               "exits 0; logged, shown by `ccx doctor` (at least 1; 0 = no limit)"),
    "hooks.takeover": (_bool, "true | false: at session start, tell the lead once when the other tool's newest "
                              "session in this folder, or its own earlier conversation, stopped mid-task, with the "
                              "read-only command to take it over (default true)"),
    "hooks.antigravity_start": (_bool, "true | false: `ccx sync` puts ccx's SessionStart group into Antigravity's "
                                       "~/.gemini/config/hooks.json, so Antigravity is told where another tool "
                                       "stopped mid-task (experimental, default false; false takes it out again)"),
    "skills.antigravity": (_bool, "true | false: `ccx sync` links the agent-delegate skill into Antigravity's "
                                  "~/.gemini/config/skills, so that it gives work out with ccx when you say so "
                                  "(experimental, default false; false takes the link out again)"),
    "backup.before_upgrade": (_bool, "true | false: the first command of another ccx version packs ccx's own data before "
                                     "it does anything (default true; docs/backup.md)"),
    "ui.lang": Setting(str, "zh | en: language of `ccx ui` and of the lines ccx writes into conversations (unset: the "
                            "page follows the browser, the lines stay English)", choices=("zh", "en")),
    "ui.agent_friendly": (_bool, "on | off: experimental: `ccx ui` opens the overview in a fixed layout for desktop agents (default off)"),
}


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_toml_key(k)} = {toml_value(x)}" for k, x in v.items()) + "}"
    return json.dumps(str(v), ensure_ascii=False)


def _toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _write_settings(path: Path, text: str) -> None:
    """Readers in other processes must see either the old settings or the complete new file."""
    path = path.resolve()  # Replace the target, keeping a settings symlink intact.
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = None
    # Let the OS apply the current umask to new settings without changing it for other threads.
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(12)}")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666 if mode is None else 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            if mode is not None:
                os.chmod(tmp, mode)
            os.fsync(stream.fileno())
        for attempt in range(11):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows readers can briefly prevent replacement.
                if os.name != "nt" or attempt == 10:
                    raise
                time.sleep(0.05)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except PermissionError:  # Windows cannot remove a temp file that inherited a read-only mode.
            os.chmod(tmp, 0o600)
            tmp.unlink(missing_ok=True)


LOCK_WAIT_S = 10.0


def set_setting(p: Paths, key: str, raw: str) -> dict:
    if key not in SETTINGS:
        raise ValueError(f"unknown setting {key!r}; known: {', '.join(SETTINGS)}")
    spec = SETTINGS[key]
    spec = spec if isinstance(spec, Setting) else Setting(*spec)
    typ = spec[0]
    if spec.choices and raw not in spec.choices:
        raise ValueError(f"{key} must be {', '.join(spec.choices[:-1])} or {spec.choices[-1]}")
    if spec.before:
        raw = spec.before(key, raw)
    try:
        val = typ(raw)
    except ValueError as e:
        raise ValueError(f"{key} needs a {typ.__name__}: {e}") from e
    if spec.after:
        spec.after(key, val)
    from . import oslock
    keep_hub_words(p)
    # #1401: the file is read, changed and written whole; a second `ccx config set` (or the web page) in between would
    # put this change back. Busy after the wait: nothing written.
    with oslock.hold(p.state / "settings.lock", LOCK_WAIT_S, "ccx's settings"):
        before = list(modules_on(p)) if key == "modules.on" else []
        write_value(p.settings, key, val)
        return {key: val, **(_turn_on_modules(p, val, before) if key == "modules.on" else {})}


def write_value(path: Path, key: str | tuple[str, ...], val) -> None:
    """One value in a settings file, the rest as it is. The caller holds its lock and has looked at the value. `key`:
    "section.name", or its parts where it lies deeper."""
    cur = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    *at, name = key.split(".", 1) if isinstance(key, str) else key
    if at and at[0] == "run" and not isinstance(cur.get("run", {}), dict):
        raise LimitWrong(f"Nothing was written. Repair [run] in {path.name} with the intended paid_daily_usd")
    into = cur
    for part in at:
        into = into.setdefault(part, {})
    into[name] = val
    lines = ["# written by `ccx config set`; edit with that command"]
    lines += [f"{_toml_key(k)} = {toml_value(v)}" for k, v in cur.items() if not isinstance(v, dict)]     # in no section
    for s, vals in cur.items():
        if not isinstance(vals, dict):
            continue
        lines.append(f"\n[{_toml_key(s)}]")
        lines += [f"{_toml_key(k)} = {toml_value(v)}" for k, v in vals.items()]
    _write_settings(path, "\n".join(lines) + "\n")
