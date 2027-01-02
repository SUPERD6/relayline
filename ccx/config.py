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
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import modelswaps, modules, ownwrites
from .inplace import read, rewrite
from .jsonfile import read_json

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


@lru_cache(maxsize=16)
def _toml_once(text: str) -> dict:
    return tomllib.loads(text)


def parsed_toml(text: str | bytes) -> dict:
    """`tomllib.loads`, where the same text is asked for again and again: a command reads the settings up to 14 times, and
    each parse takes longer than the rest of it. The files are read each time all the same. What comes back is the caller's own."""
    return copy.deepcopy(_toml_once(text if isinstance(text, str) else text.decode()))


def _default_providers() -> tuple[str, ...]:
    try:
        return tuple(parsed_toml(DEFAULT_TIERS.read_bytes()).get("providers") or ())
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


def warn_once(text: str) -> None:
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


def user_config() -> dict:
    """What the file that says where the hub is holds; ValueError when it is no TOML. An editor may put a mark at its start."""
    f = user_config_file()
    try:
        text = f.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, NotADirectoryError):
        if any(os.path.lexists(x) and not x.exists() for x in (f, *f.parents)):     # a link to a place that is away now
            raise
        return {}
    return parsed_toml(text)


class HubGone(FileNotFoundError):
    """The folder that the file names as the hub is not there."""


def _hub_in_file() -> Path | None:
    """The hub that the person's own file names; None when it names none, so that the default one is meant."""
    hub = user_config().get("hub")
    if not hub or not isinstance(hub, str):
        return None
    at = Path(hub).expanduser()
    if not os.path.isdir(at):
        from .printed import folder
        raise HubGone(f"{user_config_file()} names {at} as your hub, and that folder is not there. Is it on a drive that is not "
                      f"connected, or was it moved? Put it back, or name another (`ccx init --hub <folder> --force`); `ccx init --hub {folder(at)}` begins an empty one there")
    return at


HUB_FROM = "CCX_HUB_FROM"        # beside a $CCX_HUB that ccx set itself: "file:<hub>", or "guess:<hub>" where nobody knew


def _unreadable(e: OSError | ValueError) -> str:
    f = user_config_file()
    return str(e) if isinstance(e, HubGone) else toml_problem(f, e) if isinstance(e, tomllib.TOMLDecodeError) else f"{f} cannot be read: {e}"


def hub_named() -> bool:
    """$CCX_HUB is somebody's word, not what an earlier ccx passed on."""
    hub = os.environ.get("CCX_HUB")
    return bool(hub) and os.environ.get(HUB_FROM, "").partition(":")[2] != hub


def hub_unknown() -> str | None:
    """Why it cannot be told which hub is meant, so that its caps and settings are not known: nothing may start then."""
    if hub_named():
        return None
    f = user_config_file()
    try:
        hub = user_config().get("hub")
        _hub_in_file()
    except (OSError, ValueError) as e:
        return _unreadable(e)
    if hub is not None and not isinstance(hub, str):
        return f"{f}: `hub` must be a folder in quotes"
    came = os.environ.get(HUB_FROM, "").removeprefix("file:")
    if came == os.environ.get("CCX_HUB") and came and _moved(Path(came)):
        return MOVED.format(f=f)
    return STALE.format(f=f) if os.environ.get(HUB_FROM, "").startswith("guess:") and os.environ.get("CCX_HUB") else None


NO_HUB = "nothing was started: ccx cannot tell which hub is yours. {why}"
STALE = "{f} could not be read, or its hub was not there, when this program was started; that is put right now, so start the program again"


MOVED = "the hub that this program was started with is not there, and {f} no longer names it, so start the program again"


def _moved(at: Path) -> bool:
    """Is the hub that a program began with gone, and does the file name another now? OSError or ValueError as `_hub_in_file`."""
    return not os.path.isdir(at) and at.expanduser().resolve() != (_hub_in_file() or Path.home() / ".ccx-hub").resolve()


def no_hub(p: Paths | None = None) -> str | None:
    """`hub_unknown`, also for a program that has kept `p` since it began."""
    if (why := hub_unknown()) or p is None:
        return why
    return (STALE if p.guessed else MOVED).format(f=user_config_file()) if p.guessed or not hub_named() and _moved(p.hub) else None


def hub_away(p: Paths) -> str | None:
    """Why the hub of `p`, which is not there, must not be made: the person's own is somewhere else. None: go on."""
    return None if os.path.isdir(p.hub) else no_hub(p)


def require_hub(p: Paths | None = None) -> None:
    if why := no_hub(p):
        raise ValueError(NO_HUB.format(why=why))


def keep_hub_words(p: Paths | None = None) -> None:
    """Before something is written that says which hub is meant, or a setting goes into it."""
    if why := no_hub(p):
        raise ValueError(f"nothing was changed: ccx cannot tell which hub is yours. {why}. Put that right first")


def hub_env(p: Paths) -> dict[str, str]:
    """The hub of `p` for the environment of what ccx starts, which can then still tell whether anybody named it."""
    return {"CCX_HUB": str(p.hub), HUB_FROM: "" if hub_named() else f"{'guess' if p.guessed else 'file'}:{p.hub}"}


def hub_dir() -> Path:
    env = os.environ.get("CCX_HUB")
    if env:
        return Path(env).expanduser()
    try:
        if hub := _hub_in_file():
            return hub
    except (tomllib.TOMLDecodeError, FileNotFoundError) as e:
        # not silent: ccx would otherwise use the default hub and seem to have forgotten everything
        warn_once(_unreadable(e) + f"; using {Path.home() / '.ccx-hub'} for now, and starting no AI "
                  "until that is put right (`ccx doctor`, row 'ccx config')")
    return Path.home() / ".ccx-hub"


def toml_string(s: str) -> str:
    """A TOML literal string ('...': no escapes, so a Windows path stays as it is); a basic string only when the text
    holds a single quote or a control character, which a literal string cannot."""
    return f"'{s}'" if "'" not in s and not has_control_chars(s) else json.dumps(s)


def save_hub(path: Path) -> Path:
    """Remember the hub location for this machine (never inside the repo)."""
    f = user_config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    data = f'# written by `ccx init --hub`\nhub = {toml_string(str(path))}\n'.encode()
    ownwrites.about(f, data, hub_dir() / "ccx")           # for a job at work with the hub so far
    rewrite(f, data, read(f))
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
            warn_once(toml_problem(f, e))      # stderr too: a caller that swallows the error still leaves a trace
            raise ValueError(toml_problem(f, e)) from e
    return lay


@dataclass(frozen=True)
class Paths:
    hub: Path
    guessed: bool = field(default=False, compare=False, repr=False)       # nobody knew which hub was meant (`paths`)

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
    return Paths(hub_dir(), hub_unknown() is not None)


def module_roots(p: Paths) -> tuple[Path, Path]:
    return data_dir("config") / "modules", p.hub / "modules"


def _names_taken(providers=()) -> set[str]:
    return {*BUILT_IN, *PROVIDER_AGENTS, *LEAD_ALIASES, *providers}


def modules_on(p: Paths | None = None) -> dict[str, dict]:
    """The modules that are on ([modules] on in the hub's own two files), read once per process: the list of agents is
    needed before any command has a configuration. Whatever is wrong with those files or folders, ccx still starts; a file
    that does not parse is reported by load_config."""
    try:
        return _read_modules_on(p or paths())
    except Exception as e:  # noqa: BLE001 — no home folder (RuntimeError), a file nested too deep (RecursionError), ...
        warn_once(f"no module is on: {type(e).__name__}: {e}")
        return {}


def _read_modules_on(p: Paths) -> dict[str, dict]:
    from . import __version__
    on, providers = [], ()
    for f in (p.user_tiers, p.settings):
        try:
            got = parsed_toml(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        providers = (*providers, *(got["providers"] if isinstance(got.get("providers"), dict) else ()))
        on = got["modules"].get("on", on) if isinstance(got.get("modules"), dict) else on
    agreed, why = read_json(p.state / "modules.json") if on else (None, "")
    if why:
        warn_once(f"{p.state / 'modules.json'} cannot be read ({why}): what you agreed to is not known, so no module is on; "
                  "put it right, or set modules.on again (the other agents work as before)")
        return {}
    return modules.load(on, module_roots(p), _names_taken(providers), __version__, agreed or {}, warn_once) if on else {}


def modules_agreed(p: Paths) -> dict[str, str]:
    """What each module started when the person turned it on (modules.fingerprint); "" for one turned off since."""
    return read_json(p.state / "modules.json")[0] or {}


def module_names() -> set[str]:
    """Every module this hub has or had: a setting that still names one that is off or away is no mistake, and must not
    stop the work of the other agents."""
    p = paths()
    return {*MODULES, *modules.available(module_roots(p)), *modules_agreed(p)}


DAILY_USD = 1.0                          # of an agent billed per token whose settings name no daily_usd
MOST_DAILY_USD = 10000.0                 # more is a slip of the pen (or `inf`): it would hold nothing
BUILT_IN = DELEGATE_AGENTS
MODULES = modules_on()
MODULES_HUB = str(paths().hub) if MODULES else ""        # whose they are: another hub's configuration has none of them
DELEGATE_AGENTS = (*BUILT_IN, *MODULES)


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class NoTable(str):
    """In place of the daily total and of the cap of a job where a file's [run] is no table: what is wrong, and in which file.
    It is no number, so nothing it would hold starts by it, and a [run] of a later file hides it only for what that one names."""


def _run_checked(over: dict, f: Path) -> dict:
    """One settings file as read. Its other [run] settings, if it is no table, stay as the files before it have them."""
    if isinstance(over.get("run", {}), dict):
        return over
    return {**over, "run": {key: NoTable(f"[run] in {f.name} must be a table. Repair it there" + (
        "" if f.name == "settings.toml" else f", or `ccx config set run.{key} N`")) for key in ("paid_daily_usd", "max_usd")}}


_DISPLAY = ContextVar("display_config", default=None)


@contextmanager
def display_snapshot(p: Paths, cfg: dict):
    """Nested reads of the same hub see this page's snapshot. Never set for command or write handlers. `ccx doctor` sets
    it while a settings file cannot be read: the settings without that file, for its rows alone."""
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
        warn_once(f"{e}. Until then nothing is replaced")
        return {}


def _read_override(path: Path) -> dict | None:
    # During replacement Windows may deny even the lookup. lexists alone would call that missing.
    windows_settings = os.name == "nt" and path.name == "settings.toml"
    if not windows_settings and not os.path.lexists(path):
        return None
    retries = 3 if windows_settings else 0
    may_be_missing = windows_settings
    while True:
        try:
            fh = open(path, "rb")
        except FileNotFoundError:
            if not may_be_missing:
                raise
            if not os.path.lexists(path):
                return None
            # The first save may have landed since open. Reopen once, immediately, even for a dangling link.
        except PermissionError:
            if not retries:
                raise
            retries -= 1
            time.sleep(0.01)
        else:
            with fh:
                return parsed_toml(fh.read())
        may_be_missing = False  # after any failed open, disappearance is an error


def load_config(p: Paths | None = None, *, documents: dict | None = None, unread: list | None = None) -> dict:
    """`unread`: a file that cannot be read is put into it and left out, where it is an error otherwise."""
    p = p or paths()
    snapshot = current_snapshot(p)
    if snapshot is not None and documents is None:
        return snapshot
    cfg = parsed_toml(DEFAULT_TIERS.read_bytes())
    for name, module in (MODULES if str(p.hub) == MODULES_HUB else {}).items():     # its own read / write arguments; the person's files go over them
        cfg.setdefault("permissions", {})[name] = copy.deepcopy(module["permissions"])
        if module["billing"] == "per_token":
            cfg.setdefault("pay_per_token", {})[name] = {"daily_usd": DAILY_USD}
    if documents is not None:
        documents[DEFAULT_TIERS] = cfg
    for f in (p.user_tiers, p.settings):          # hand-edited overrides, then `ccx config set`
        try:
            over = _read_override(f)
        except (OSError, ValueError):
            if unread is None:
                raise
            unread.append(f)
            continue
        if over is not None:
            if documents is not None:
                documents[f] = over
            cfg = _deep_merge(cfg, _run_checked(over, f))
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
    """Where new worktrees go: beside the project, inside it, or in the folder the person named (its full path). Rejects
    typos before a directory or a branch is made."""
    location = (cfg.get("worktree") or {}).get("location", "sibling")
    if location not in WORKTREE_LOCATIONS and not (isinstance(location, str) and Path(location).is_absolute()):
        raise ValueError("worktree.location must be sibling or inside, or the full path of a folder")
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


WRITE_REACHES = ("project", "network", "config")


def codex_write_reach(cfg: dict) -> str:
    """[codex_subagent] write_reach: what a write-mode Codex run may reach besides reading. "project" (default): it writes
    in the task's folder and the temporary folder, its commands have no network; "network": the same with network;
    "config": what ~/.codex/config.toml opens."""
    reach = (cfg.get("codex_subagent") or {}).get("write_reach", "project")
    if reach not in WRITE_REACHES:
        raise ValueError(f"codex_subagent.write_reach must be one of {', '.join(WRITE_REACHES)}")
    return reach


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def check_names(names) -> None:
    """security.env_pass: a list of variable names, no wildcards."""
    if not isinstance(names, list):
        raise ValueError("security.env_pass must be a list of variable names")
    for name in names:
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError(f"security.env_pass: {name!r} is not a variable name (no wildcards)")


def read_modules(names: list[str], p: Paths | None = None) -> list[dict]:
    """The modules of these names; ValueError when one of them cannot be used."""
    from . import __version__
    p = p or paths()
    taken = _names_taken(load_config(p).get("providers") or ())
    return [modules.read(n, module_roots(p), taken, __version__) for n in names]


ROLE_DEFAULTS = {"mode": ("read", "write"), "review": ("auto", "on", "off"),
                 "worktree": bool, "check": str}  # roles.defaults.<name>; no implicit defaults
# mode = worker read/write; worktree = isolate writes; review = auto/on/off;
# check = host-shell acceptance command, adopted only from global defaults or explicit --check.
# loosest first: a project's own role file, or a backup put back, may only go to the right of your setting, or of
# ROLE_UNSET where you have none. Without a mode the words of the task decide, so neither can make a task that only
# reads one that may write.
ROLE_STRICTNESS = {"mode": ("write", "read"), "review": ("off", "auto", "on"), "worktree": (False, True)}
ROLE_UNSET = {"mode": "read", "review": "auto", "worktree": False}


def check_no_cwd_exe(cfg: dict) -> bool:
    """Windows only: `--check` commands do not find a bare program name in the task directory (#753). Opt-in."""
    enabled = (cfg.get("check") or {}).get("no_cwd_exe", False)
    if not isinstance(enabled, bool):
        raise ValueError("check.no_cwd_exe must be true or false")
    return enabled


def check_skip_new_programs(cfg: dict) -> bool:
    """Windows only (#774): a program file that came in during the run and is named like one on PATH is not the one a
    `--check` finds. On by default."""
    enabled = (cfg.get("check") or {}).get("skip_new_programs", True)
    if not isinstance(enabled, bool):
        raise ValueError("check.skip_new_programs must be true or false")
    return enabled


def provider_of(cfg: dict, agent: str) -> dict | None:
    """The [providers.<agent>] entry when this agent name is a provider (e.g. deepseek), else None."""
    return (cfg.get("providers") or {}).get(agent)


def billing_table(cfg: dict, agent: str) -> dict | None:
    """What the settings say of an agent billed per token; None: no such entry. One that is no table is refused."""
    pv = provider_of(cfg, agent)
    own, table = ((cfg.get("pay_per_token") or {}).get(agent), "pay_per_token") if pv is None else (pv, "providers")
    if own is not None and not isinstance(own, dict):
        raise ValueError(f"[{table}] {agent} = {own!r} is not a table: write [{table}.{agent}] with daily_usd = <USD> under it, or take the line out")
    return own


class LimitWrong(ValueError):
    """A limit of real money in the settings is no amount: nothing it holds starts until that is right."""


def daily_cap(cfg: dict, agent: str) -> float | None:
    """USD a pay-per-token agent may spend per day: [providers.<name>] daily_usd, or [pay_per_token.<agent>]
    daily_usd for an agent billed per token by itself (dsh); DAILY_USD where it is not written. None = no cap
    (subscription agents)."""
    own = billing_table(cfg, agent)
    if own is None:
        return None
    return day_usd(f"{agent}: daily_usd", own.get("daily_usd", DAILY_USD))


def paid_total(cfg: dict) -> float:
    """`[run] paid_daily_usd`: what all agents billed per token may cost together a day; 0 = no total."""
    run = cfg.get("run", {})
    total = run.get("paid_daily_usd", 0.0) if isinstance(run, dict) else NoTable("[run] must be a table to read paid_daily_usd")
    if isinstance(total, NoTable):
        raise LimitWrong(str(total))
    return day_usd("[run] paid_daily_usd", total, number_only=True)


def job_cap(key: str, v) -> float | None:
    """The cap of a job as typed (`--max-usd`, `--max-tokens`) or set (`[run] max_usd`, `max_tokens`): 0 = no limit (None).
    What is no amount (`"$5"`, `[]`, `true`, a negative or an infinite one) is an error: taken for none it would hold nothing."""
    if isinstance(v, NoTable):
        raise LimitWrong(str(v))
    whole = key == "max_tokens"
    try:
        n = float("nan") if isinstance(v, bool) or whole and not isinstance(v, int) else float(v)
    except (TypeError, ValueError, OverflowError):
        n = float("nan")
    if v is not None and not 0 <= n < float("inf"):      # inf is no JSON in the run record either
        raise LimitWrong(f"[run] {key} / --{key.replace('_', '-')} must be 0 (no limit) or a positive "
                         f"{'whole number' if whole else 'amount'}, not {str(v)[:30]!r}: write a plain number")
    return None if v is None else (v if whole else n) or None


def usual_cap(cfg: dict, key: str) -> float | None:
    """`[run] max_usd` or `[run] max_tokens`."""
    return job_cap(key, (cfg.get("run") or {}).get(key))


def day_usd(name: str, value, *, number_only: bool = False) -> float:
    """A limit of real money a day, as it is written in the settings. One that would hold nothing (inf, nan) is an error."""
    try:
        usd = float("nan") if isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        usd = float("nan")
    if not 0 <= usd <= MOST_DAILY_USD or (number_only and not isinstance(value, (int, float))):
        shown = repr(value) if number_only else str(value)
        raise LimitWrong(f"{name} = {shown[:40]} is not a limit for a day: write a number of USD from 0 to {MOST_DAILY_USD:g}")
    return usd


def daily_cap_written(cfg: dict, agent: str) -> bool:
    return "daily_usd" in (billing_table(cfg, agent) or {})


def unknown_run_usd(cfg: dict, agent: str) -> float:
    """What a run of a module counts as when its program did not say what it used: the whole day's cap, unless
    [pay_per_token.<name>] unknown_run_usd says less. Agents that are no module: 0, as ever."""
    cap = daily_cap(cfg, agent)
    if agent not in MODULES or cap is None:
        return 0.0
    usd = ((cfg.get("pay_per_token") or {}).get(agent) or {}).get("unknown_run_usd", cap)
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not 0 <= usd < float("inf"):
        raise LimitWrong(f"[pay_per_token.{agent}] unknown_run_usd = {usd!r} is not an amount: write a number of USD, 0 or more")
    return float(usd)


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


def config_values(argv: list[str]) -> list[str]:
    """The key=value of every config override on a Codex command line: the item after -c / --config, or glued to it
    (all five spellings took effect with codex-cli 0.172.0, `features list`, 2026-12-08). Nothing else on the line."""
    values, items = [], (str(a) for a in argv)
    for arg in items:
        if arg in ("-c", "--config"):
            values.append(next(items, ""))
        elif arg.startswith("--config="):
            values.append(arg.removeprefix("--config="))
        elif arg.startswith("-c"):
            values.append(arg.removeprefix("-c").removeprefix("="))
    return values


def provider_cli(cfg: dict, name: str) -> str:
    """The agent CLI that provider `name` runs on: one of ccx's own. A module is a program with an account of its own, and
    what is asked before it starts (its own rules, its limits, how far it was tried) goes by the module's name."""
    cli = cfg["providers"][name].get("agent", "claude")
    if cli not in BUILT_IN:
        raise ValueError(f"[providers.{name}] agent must be one of {', '.join(BUILT_IN)}, not {cli!r}; a module is used under its own name")
    return cli


def provider_env(cfg: dict, name: str) -> tuple[str, dict]:
    """A provider = an agent CLI pointed at another model API (e.g. DeepSeek through Claude Code).
    Values like "$DEEPSEEK_API_KEY" are read from the environment at run time; keys are never stored."""
    pv = (cfg.get("providers") or {}).get(name)
    if not pv:
        raise ValueError(f"unknown provider {name!r}; configured: {', '.join(cfg.get('providers') or {}) or 'none'}")
    cli, env = provider_cli(cfg, name), {}
    for k, v in (pv.get("env") or {}).items():
        v = str(v)
        val = env_value(v)
        if v.startswith("$") and not val:
            raise ValueError(f"provider {name} needs the environment variable {v[1:]} (your API key); a lead that `ccx "
                             f"relay continue` started may not have it: name it in security.env_pass")
        env[k] = val
    args = [str(x) for x in pv.get("args") or []]
    # #954: a provider is one by its name, with an `env` table or without. What tells its CLI where to go is `env`, or
    # its `args`; for Codex only `args` do. Nothing says so: it stops here, before a run that is not what its name says
    if cli == "codex":
        said = "CODEX_HOME" in env or any(re.match(r"model_provider\s*=(?!\s*[\"']?openai[\"']?\s*$)", x.strip())
                                          for x in config_values(args))
        how = "args = [\"-c\", 'model_provider=\"...\"', ...] as [providers.deepseek-codex] in config/tiers.toml has it"
    else:
        said = env or (any(x.split("=")[0] == "--settings" for x in args) if cli == "claude" else args)
        how = "env = { ... }"
    if not said:
        raise ValueError(f"provider {name} does not say which server and key to use: put them in its table, [providers."
                         f"{name}] {how}, in your tiers.toml (docs/features.md), or use --to {cli} if you mean {cli} "
                         "itself")
    return cli, env


def provider_ready(cfg: dict, name: str) -> bool:
    """Does its table say enough to start it, and is its key in the environment?"""
    try:
        provider_env(cfg, name)
        return True
    except ValueError:
        return False


def next_tier(tier: str) -> str | None:
    i = TIER_ORDER.index(tier)
    return TIER_ORDER[i + 1] if i + 1 < len(TIER_ORDER) else None
