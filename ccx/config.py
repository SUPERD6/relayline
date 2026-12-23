"""Paths and configuration for ccx.

Everything user-specific lives in the *hub*, a folder both Claude Code and Codex
read. The repo only holds generic code, defaults and templates — no personal
paths. Where the hub is comes from (first match wins):
  1. $CCX_HUB
  2. `hub = "..."` in ~/.ccx/config.toml   (written by `ccx init --hub PATH`)
  3. ~/.ccx-hub
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from . import modelswaps

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    raise SystemExit("ccx needs Python 3.11+ (for tomllib).")

REPO_ROOT = Path(__file__).resolve().parent.parent
# A clone (or editable install) has ccx.py next to the package; an installed wheel carries the same folders
# as package data (pyproject: config/ -> ccx/_config, skills/ -> ccx/_skills, hub-seed/ -> ccx/_hubseed).
FROM_SOURCE = (REPO_ROOT / "ccx.py").exists()
_PACKAGED = {"config": "_config", "skills": "_skills", "hub-seed": "_hubseed"}


def data_dir(name: str) -> Path:
    """config / skills / hub-seed, wherever this copy of ccx keeps them."""
    if FROM_SOURCE:
        return REPO_ROOT / name
    from importlib.resources import files
    return Path(str(files("ccx") / _PACKAGED[name]))


def ccx_argv() -> list[str]:
    """How to start this copy of ccx from another process (hooks, background runs)."""
    return [sys.executable, str(REPO_ROOT / "ccx.py")] if FROM_SOURCE else [sys.executable, "-m", "ccx"]


DEFAULT_TIERS = data_dir("config") / "tiers.toml"
RESULT_SCHEMA = data_dir("config") / "result.schema.json"
TIER_ORDER = ["T0", "T1", "T2", "T3", "T4"]
AGENTS = ("codex", "claude")                 # wired for shared memory / skills / MCP / hooks
DELEGATE_AGENTS = ("codex", "claude", "gemini", "dsh", "antigravity")  # can run headless sub-tasks (ccx/agents)
LEAD_ALIASES = {"deepseek": "dsh"}           # a lead named by its vendor: DeepSeek's own agent is dsh


def lead_name(value: str) -> str:
    """A lead tool's name as ccx keeps it: `deepseek` -> `dsh` (ccx handoff --to/--by). Not for `ccx run --to`,
    where `deepseek` is the deepseek provider (Claude Code on DeepSeek's API)."""
    v = str(value).strip()
    return LEAD_ALIASES.get(v.lower(), v)


def _default_providers() -> tuple[str, ...]:
    try:
        with open(DEFAULT_TIERS, "rb") as f:
            return tuple(tomllib.load(f).get("providers") or ())
    except (OSError, tomllib.TOMLDecodeError):
        return ("deepseek",)


PROVIDER_AGENTS = _default_providers()   # [providers.<name>] in config: an agent CLI pointed at another model API

def user_config_file() -> Path:
    env = os.environ.get("CCX_CONFIG")
    return Path(env).expanduser() if env else Path.home() / ".ccx" / "config.toml"


TOML_PATH_HINT = ("Windows paths: write them with / or in single quotes ('C:\\x\\y'); inside double quotes a "
                  "backslash starts an escape (\\n becomes a line break)")
_WARNED: set[str] = set()


def toml_problem(f: Path, e: tomllib.TOMLDecodeError) -> str:
    """One line for a TOML file that does not parse: the file, where (line and column are in the message), a hint."""
    return f"{f} is not valid TOML: {e}. {TOML_PATH_HINT}"


def _warn_once(text: str) -> None:
    if text not in _WARNED:
        _WARNED.add(text)
        print(f"ccx: {text}", file=sys.stderr)


def loads_deep_safe(text):
    """`json.loads` for one line or one file read from outside (a CLI's output, a session log, a cache file) (#1156).
    A document nested so deep that `json.loads` runs out of recursion raises RecursionError, which is not a
    ValueError: the readers that skip a damaged line with `except ValueError` let it through and stopped a whole
    run or read. Here it raises `json.JSONDecodeError` (a ValueError) instead, without the text, so the line is
    skipped like any other damaged line. Anything else raises or returns exactly as `json.loads` does."""
    try:
        return json.loads(text)
    except RecursionError:
        raise json.JSONDecodeError("nested too deep", "", 0) from None


def has_control_chars(value) -> bool:
    """A string (or one inside a list/dict) with a control character: usually "C:\\new" in double quotes."""
    if isinstance(value, str):
        return any(ord(c) < 32 for c in value)
    if isinstance(value, dict):
        return any(has_control_chars(v) for v in value.values())
    if isinstance(value, list):
        return any(has_control_chars(v) for v in value)
    return False


def hub_dir() -> Path:
    env = os.environ.get("CCX_HUB")
    if env:
        return Path(env).expanduser()
    f = user_config_file()
    if f.exists():
        try:
            hub = tomllib.loads(f.read_text(encoding="utf-8")).get("hub")
            if hub:
                return Path(hub).expanduser()
        except tomllib.TOMLDecodeError as e:
            # not silent: ccx would otherwise use the default hub and seem to have forgotten everything
            _warn_once(toml_problem(f, e) + f"; using {Path.home() / '.ccx-hub'} for now (`ccx doctor`, row "
                       "'ccx config')")
    return Path.home() / ".ccx-hub"


def toml_string(s: str) -> str:
    """A TOML literal string ('...': no escapes, so a Windows path stays as it is); a basic string only when the text
    holds a single quote or a control character, which a literal string cannot."""
    return f"'{s}'" if "'" not in s and not has_control_chars(s) else json.dumps(s)


def save_hub(path: Path) -> Path:
    """Remember the hub location for this machine (never inside the repo)."""
    f = user_config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'# written by `ccx init --hub`\nhub = {toml_string(str(path))}\n', encoding="utf-8")
    return f


def codex_home() -> Path:
    env = os.environ.get("CODEX_HOME")
    return Path(env).expanduser() if env else Path.home() / ".codex"


def claude_home() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".claude"


DEFAULT_LAYOUT = {
    # where the shared snapshot ("1") lives, relative to the hub
    "snapshot": "memory/MEMORY.md",
    # managed  = ccx wires the snapshot into each tool (CLAUDE.md import / AGENTS.md block)
    # external = the tools already load it some other way; ccx never writes into their instruction files
    "snapshot_mode": "managed",
    "skills": "skills",
    "mcp": "mcp/servers.json",
    "mcp_format": "auto",          # auto | ccx ({"servers": ...}) | mcpServers ({"mcpServers": ...})
    "external_sync": "",           # a command that already links skills/MCP into both tools; ccx then defers to it
    # every linked skill's description loads at every session start: link only what you use
    "skills_include": [],          # non-empty = link only these skill names
    "skills_exclude": [],          # never link these
}


def load_layout(hub: Path) -> dict:
    """Hub layout = defaults + <hub>/ccx/layout.toml. Lets ccx plug into an existing personal setup
    instead of creating a second one (that file is personal; the code stays generic)."""
    lay = dict(DEFAULT_LAYOUT)
    f = hub / "ccx" / "layout.toml"
    if f.exists():
        try:
            lay.update(tomllib.loads(f.read_text(encoding="utf-8")).get("layout", {}))
        except tomllib.TOMLDecodeError as e:
            _warn_once(toml_problem(f, e))      # stderr too: a caller that swallows the error still leaves a trace
            raise ValueError(toml_problem(f, e)) from e
    return lay


@dataclass(frozen=True)
class Paths:
    hub: Path

    @property
    def layout(self) -> dict:
        return load_layout(self.hub)

    @property
    def state(self) -> Path:          # ccx private state inside the hub
        return self.hub / "ccx"

    @property
    def runs(self) -> Path:
        return self.state / "runs"

    @property
    def ledger(self) -> Path:
        return self.state / "ledger.jsonl"

    @property
    def user_tiers(self) -> Path:
        return self.state / "tiers.toml"

    @property
    def settings(self) -> Path:       # written by `ccx config set` (no hand comments to lose)
        return self.state / "settings.toml"

    @property
    def memory(self) -> Path:
        return self.hub / "memory"

    @property
    def memory_index(self) -> Path:          # the shared snapshot ("1")
        return self.hub / self.layout["snapshot"]

    @property
    def snapshot_external(self) -> bool:
        return self.layout["snapshot_mode"] == "external"

    @property
    def skills(self) -> Path:
        return self.hub / self.layout["skills"]

    @property
    def mcp_registry(self) -> Path:
        return self.hub / self.layout["mcp"]


def paths() -> Paths:
    return Paths(hub_dir())


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


_DISPLAY = ContextVar("display_config", default=None)


@contextmanager
def display_snapshot(p: Paths, cfg: dict):
    """Nested reads of the same hub see this page's snapshot. Never set for command or write handlers."""
    token = _DISPLAY.set((p, cfg))
    try:
        yield
    finally:
        _DISPLAY.reset(token)


def current_snapshot(p: Paths) -> dict | None:
    snapshot = _DISPLAY.get()
    return snapshot[1] if snapshot is not None and snapshot[0] == p else None


def models_in_use(p) -> dict:
    """{agent: {model a table names: the one that runs}}; {} for a damaged file (`ccx models` and `ccx doctor` say
    so): a run goes on with the tables as they are."""
    try:
        return modelswaps.read(p).get("use") or {}
    except (ValueError, OSError) as e:
        _warn_once(f"{e}. Until then nothing is replaced")
        return {}


def load_config(p: Paths | None = None, *, documents: dict | None = None) -> dict:
    p = p or paths()
    snapshot = current_snapshot(p)
    if snapshot is not None and documents is None:
        return snapshot
    with open(DEFAULT_TIERS, "rb") as f:
        cfg = tomllib.load(f)
    if documents is not None:
        documents[DEFAULT_TIERS] = cfg
    for f in (p.user_tiers, p.settings):          # hand-edited overrides, then `ccx config set`
        if f.exists():
            with open(f, "rb") as fh:
                over = tomllib.load(fh)
            if documents is not None:
                documents[f] = over
            cfg = _deep_merge(cfg, over)
    return modelswaps.apply(cfg, models_in_use(p))      # `ccx models use`


def notify_settings(cfg: dict) -> dict:
    """Only the user's TOML can opt in. Never treat e.g. the string 'false' as enabled."""
    opts = cfg.get("notify", {})
    if not isinstance(opts, dict) or type(opts.get("enabled", False)) is not bool:
        raise ValueError("notify.enabled must be true or false")
    hold = opts.get("hold_seconds", 300)
    programs = opts.get("hold_programs", [])
    hook = opts.get("hook_file", "")
    if type(hold) is not int or hold <= 0:
        raise ValueError("notify.hold_seconds must be a positive integer")
    if not isinstance(programs, list) or not all(isinstance(x, str) and x.strip() for x in programs):
        raise ValueError("notify.hold_programs must be a list of program names")
    if not isinstance(hook, str) or (hook and not Path(hook).expanduser().is_absolute()):
        raise ValueError("notify.hook_file must be empty or an absolute path")
    return dict(enabled=opts.get("enabled", False), hold_seconds=hold, hook_file=hook,
                hold_programs={x.strip().casefold() for x in programs})


def relay_enabled(cfg: dict) -> bool:
    """Experimental quota handoff is disabled unless explicitly enabled with a boolean."""
    enabled = (cfg.get("relay") or {}).get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("relay.enabled must be true or false")
    return enabled


def git_auto_stage(cfg: dict) -> bool:
    """Experimental host-side conflict staging is opt-in and never commits."""
    enabled = (cfg.get("git") or {}).get("auto_stage_resolved", False)
    if not isinstance(enabled, bool):
        raise ValueError("git.auto_stage_resolved must be true or false")
    return enabled


WORKTREE_LOCATIONS = ("sibling", "inside")


def worktree_location(cfg: dict) -> str:
    """Where new worktrees go; reject typos before creating a directory or a branch."""
    location = (cfg.get("worktree") or {}).get("location", "sibling")
    if location not in WORKTREE_LOCATIONS:
        raise ValueError("worktree.location must be sibling or inside")
    return location


def worktree_fetch(cfg: dict) -> bool:
    """Refresh the current upstream before a new worktree, unless explicitly disabled."""
    fetch = (cfg.get("worktree") or {}).get("fetch", True)
    if not isinstance(fetch, bool):
        raise ValueError("worktree.fetch must be true or false")
    return fetch


WORKTREE_BASES = ("head", "upstream")


def worktree_base(cfg: dict) -> str:
    """What a new worktree starts from: head = the local HEAD (default), upstream = the current branch's @{upstream}."""
    base = (cfg.get("worktree") or {}).get("base", "head")
    if base not in WORKTREE_BASES:
        raise ValueError("worktree.base must be head or upstream")
    return base


def worktree_fetch_timeout(cfg: dict) -> int:
    """Bound the optional network request without changing the local worktree base."""
    timeout = (cfg.get("worktree") or {}).get("fetch_timeout", 15)
    if type(timeout) is not int or timeout <= 0:
        raise ValueError("worktree.fetch_timeout must be a positive integer (seconds)")
    return timeout


# [subagent] (config/tiers.toml): experimental switches for what a sub-agent loads, each at today's behaviour until a
# before / after measurement passes (scripts/eval/r5.py, arms ccx2daily*). Not [subagents]: that one caps the
# sub-agent's own sub-agents.
SUBAGENT_SWITCHES = {"codex_memories": True, "clean": False, "codex_lean_tools": False}


def subagent_switches(cfg: dict) -> dict:
    """The [subagent] switches a run uses (a missing or non-boolean key: its default)."""
    c = cfg.get("subagent") or {}
    return {k: (c[k] if isinstance(c.get(k), bool) else d) for k, d in SUBAGENT_SWITCHES.items()}


def codex_repo_settings_off(cfg: dict) -> bool:
    """Whether a read-mode Codex run leaves out the task repository's own `.codex/` (default on)."""
    return (cfg.get("codex_subagent") or {}).get("read_ignore_repo_settings", True) is not False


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


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def check_names(names) -> None:
    """security.env_pass: a list of variable names, no wildcards."""
    if not isinstance(names, list):
        raise ValueError("security.env_pass must be a list of variable names")
    for name in names:
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError(f"security.env_pass: {name!r} is not a variable name (no wildcards)")


def _var_names(raw: str) -> list[str]:
    """`ccx config set` value for security.env_pass: variable names separated by ';'."""
    names = path_list(raw)
    check_names(names)
    return names


_var_names.__name__ = "list of variable names"


def _allowed_models(raw: str) -> list[str]:
    """`ccx config set` value for security.allowed_models: agent:model texts separated by ';'. Only the shape is checked
    here (no [providers] in reach); whether the agent is one ccx knows is checked when the list is read (allowlist.load)."""
    from .rungs import parse_list
    items = path_list(raw)
    parse_list(items)
    return items


_allowed_models.__name__ = "list of agent:model"


def _acp_agents(raw: str) -> list[str]:
    from .agents import acp
    return acp.checked(path_list(raw))


_acp_agents.__name__ = "list of agent names"


ROLE_DEFAULTS = {"mode": ("read", "write"), "review": ("auto", "on", "off"),
                 "worktree": bool, "check": str}  # roles.defaults.<name>; no implicit defaults
# mode = worker read/write; worktree = isolate writes; review = auto/on/off;
# check = host-shell acceptance command, adopted only from global defaults or explicit --check.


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


def _tradeoff(key: str, raw: str) -> str:
    """A tier name, or a knob 0..1 (kept as typed)."""
    if raw not in ("save", "balanced", "fast", "cheapest") and not 0 <= float(raw) <= 1:
        raise ValueError("tradeoff knob must be between 0 and 1")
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
    "security.env_scrub": (_bool, "withhold other vendors' login variables from sub-agents (default true); "
                                  "false = inherit them as before"),
    "security.env_pass": (_var_names, "variable names sub-agents get although that list would withhold them, "
                                      "separated by ';' (replaces the whole list; a provider run never gets a Claude "
                                      "or OpenAI login this way)"),
    "security.credential_guard": (_bool, "experimental credential directory tool denies; default false"),
    "security.credential_dirs": (path_list, "additional credential directories, separated by ';'"),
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
    "dispatch.cheap_first": (_bool, "experimental: cheap first attempt with independent --check; default false"),
    "check.baseline": Setting(str, "off (default) | on_fail: experimental clean-dispatch-tree failure comparison",
                              choices=("off", "on_fail")),
    "check.sensitivity": Setting(str, "off (default) | warn | escalate: experimental dispatch-tree check sensitivity",
                                 choices=("off", "warn", "escalate")),
    "check.plan_commands": (path_list, "commands a check written into a plan or by an agent may run, separated by ';' "
                                       "(replaces the whole list; compared exactly; a command that holds ';' goes "
                                       "into tiers.toml by hand); empty (default) = none: such a check only looks at "
                                       "files; a --check you type is not limited (ccx/plan_check.py)"),
    "check.no_cwd_exe": (_bool, "true | false: Windows only, for untrusted repos: a --check run by cmd.exe no longer "
                                "finds a bare program name (git, ruff) in the task directory before PATH; a program "
                                "in the repo root then needs .\\name (default false)"),
    "review.mode": Setting(str, "read (default) | tests (experimental task-derived tests); legacy auto/on/off remain "
                                "valid", choices=("read", "tests", "auto", "on", "off")),
    "review.tests_model": (str, "test reviewer model or vendor:model[:effort]; empty keeps the cross-vendor candidate"),
    "review.tests_effort": (str, "task-derived test reviewer effort; empty keeps the selected candidate's effort"),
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
    "quota.avoid_above": (float, "used share above which quota routing prefers another subscription (default 0.8)"),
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
    "relay.enabled": (_bool, "true | false: experimental quota capture and explicit continuation (default false)"),
    "routing.require_ready": (_bool, "true | false: prefer installed CLIs with local login evidence (default true)"),
    "routing.small_self_run": (_bool, "true | false: experimental small-task run refusal for leads; --force bypasses (default false)"),
    "routing.strict_escalate": (_bool, "true | false: experimental cheapest-rung guard for unchecked writes or strict interfaces (default false)"),
    "routing.find_models": (_bool, "true | false: experimental: once a day, at session start, ask each tool's own program "
                                   "which models the account has (no model is asked); a new one is said once and shown "
                                   "by `ccx models`, never used by itself (default false)"),
    "routing.cold_start": (_bool, "true | false: experimental: with no learned outcome yet for the candidate "
                                  "vendors, task-routing's first rung takes its tier from the [cold_start] table "
                                  "(kind, difficulty b); a person's --to/--model/--tier/--provider (--effort with "
                                  "--model) or a role is left alone (default false)"),
    "routing.small_self": (_bool, "true | false: `ccx route` / `ccx propose` advise doing a small task yourself "
                                  "instead of delegating it, sized by routing.small_self_by; `ccx run` still "
                                  "delegates (default false until a measured round backs it)"),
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
    "defaults.capacity_fallback": (_bool, "true | false: skip models at capacity, at most two switches (default true)"),
    "defaults.crash_fallback": (_bool, "true | false: when an agent's program ends without a result and it has no rung of "
                                       "its own left, another vendor's agent goes on from its files, once; also when a "
                                       "review's fix round stops, on its quota too (default false)"),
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
    "worktree.location": Setting(str, "sibling | inside: new git worktrees beside the repository (default) or in "
                                      "<repo>/.ccx/worktrees/<run_id> (ignore .ccx/ in .gitignore)",
                                 choices=WORKTREE_LOCATIONS),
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
                                 "many minutes, as a timeout marked stalled (default 0 = off; keep it above the longest "
                                 "quiet stretch: a long model step or a long tool command prints nothing)"),
    "run.max_usd": Setting(float, "default --max-usd of ccx run / resume / way --preset: stop the delegation (its attempts, review "
                                  "and fix round together) once it has spent this many API-equivalent $ (0 = no limit, "
                                  "the default; `ccx way --preset` reads it as the whole pipeline's cap, which its own --max-usd "
                                  "overrides; batch, q run, way without --preset and task resume do not read it)",
                           before=partial(_not_negative, float, "0 (no limit) or a positive amount")),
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
    "report.publish_dir": (str, "local clone of your private usage repo; `ccx report --publish` commits there"),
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
                               "exits 0; logged, shown by `ccx doctor` (0 = no limit)"),
    "hooks.takeover": (_bool, "true | false: at session start, tell the lead once when the other tool's newest "
                              "session in this folder, or its own earlier conversation, stopped mid-task, with the "
                              "read-only command to take it over (default true)"),
    "hooks.antigravity_start": (_bool, "true | false: `ccx sync` puts ccx's SessionStart group into Antigravity's "
                                       "~/.gemini/config/hooks.json, so Antigravity is told where another tool "
                                       "stopped mid-task (experimental, default false; false takes it out again)"),
    "ui.lang": Setting(str, "zh | en: language of `ccx ui` and of the lines ccx writes into conversations (unset: the "
                            "page follows the browser, the lines stay English)", choices=("zh", "en")),
    "ui.agent_friendly": (_bool, "on | off: experimental fixed-layout ccx ui for desktop agents (default off)"),
}


def check_no_cwd_exe(cfg: dict) -> bool:
    """Windows only: `--check` commands do not find a bare program name in the task directory (#753). Opt-in."""
    enabled = (cfg.get("check") or {}).get("no_cwd_exe", False)
    if not isinstance(enabled, bool):
        raise ValueError("check.no_cwd_exe must be true or false")
    return enabled


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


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
    cur = {}
    if p.settings.exists():
        cur = tomllib.loads(p.settings.read_text(encoding="utf-8"))
    sec, name = key.split(".", 1)
    cur.setdefault(sec, {})[name] = val
    lines = ["# written by `ccx config set`; edit with that command"]
    for s, vals in cur.items():
        lines.append(f"\n[{s}]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in vals.items()]
    _write_settings(p.settings, "\n".join(lines) + "\n")
    return {key: val}


def provider_of(cfg: dict, agent: str) -> dict | None:
    """The [providers.<agent>] entry when this agent name is a provider (e.g. deepseek), else None."""
    return (cfg.get("providers") or {}).get(agent)


def daily_cap(cfg: dict, agent: str) -> float | None:
    """USD a pay-per-token agent may spend per day: [providers.<name>] daily_usd, or [pay_per_token.<agent>]
    daily_usd for an agent billed per token by itself (dsh). None = no cap (subscription agents)."""
    pv = provider_of(cfg, agent) or ((cfg.get("pay_per_token") or {}).get(agent)) or {}
    cap = pv.get("daily_usd")
    return None if cap is None else float(cap)


def env_value(value, env=None) -> str:
    """A [providers] env value at run time: "$NAME" is read from `env` (default: this process's), "" when unset."""
    value = str(value)
    if not value.startswith("$"):
        return value
    name, env = value[1:], os.environ if env is None else env
    if name not in env and os.name == "nt":
        # names ignore case on Windows, and os.environ follows that; a plain dict of it (a child's env) does not
        name = next((k for k in env if k.upper() == name.upper()), name)
    return env.get(name) or ""


def provider_has_url(pv: dict, url: str | None, env=None) -> bool:
    """Is `url` this provider's ANTHROPIC_BASE_URL? A "$NAME" one is expanded first; an empty one matches nothing."""
    have = env_value((pv.get("env") or {}).get("ANTHROPIC_BASE_URL") or "", env).rstrip("/")
    return bool(have) and have == (url or "").rstrip("/")


def provider_env(cfg: dict, name: str) -> tuple[str, dict]:
    """A provider = an agent CLI pointed at another model API (e.g. DeepSeek through Claude Code).
    Values like "$DEEPSEEK_API_KEY" are read from the environment at run time; keys are never stored."""
    pv = (cfg.get("providers") or {}).get(name)
    if not pv:
        raise ValueError(f"unknown provider {name!r}; configured: {', '.join(cfg.get('providers') or {}) or 'none'}")
    env = {}
    for k, v in (pv.get("env") or {}).items():
        v = str(v)
        val = env_value(v)
        if v.startswith("$") and not val:
            raise ValueError(f"provider {name} needs the environment variable {v[1:]} (your API key)")
        env[k] = val
    return pv.get("agent", "claude"), env


def tier_spec(cfg: dict, tier: str, agent: str) -> dict:
    t = cfg["tiers"].get(tier)
    if t is None:
        raise ValueError(f"unknown tier {tier!r}; use one of {TIER_ORDER}")
    if t.get("delegate") is False:
        raise ValueError(f"{tier} ({t.get('label')}) means: do it yourself, don't delegate.")
    spec = t.get(agent)
    if not spec:
        from .agents import model_hint
        raise ValueError(f"tier {tier} has no model configured for {agent}{model_hint(agent)}")
    return spec


def tier_spec_safe(cfg: dict, tier: str, agent: str) -> dict | None:
    try:
        return tier_spec(cfg, tier, agent)
    except ValueError:
        return None


def next_tier(tier: str) -> str | None:
    i = TIER_ORDER.index(tier)
    return TIER_ORDER[i + 1] if i + 1 < len(TIER_ORDER) else None
