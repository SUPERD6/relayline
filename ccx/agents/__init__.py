"""One module per agent CLI (proposal I1). Adding a tool = adding `ccx/agents/<name>.py` with an ADAPTER and its
name at the end of config.DELEGATE_AGENTS (the one list; NAMES is it); nothing in the core changes. Providers (another model API behind one of these CLIs, e.g. DeepSeek
through Claude Code or Codex) are configured in [providers.<name>] and count as their own vendor (I3). `dsh` is
DeepSeek's own agent (DeepSeek Harness), the same vendor as the deepseek providers."""
from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

from .. import config, modules
from ..config import DELEGATE_AGENTS
from ..jsonfile import atomic_json
from ..osproc import ask, which
from .base import Adapter

# The order breaks ties (others(), official first) and decides who is taken as the lead when several tools' variables
# are set (from the end: the last added is checked first). A new tool goes at the end of DELEGATE_AGENTS.
NAMES = DELEGATE_AGENTS


def get(name: str) -> Adapter:
    if name not in NAMES:
        raise KeyError(f"no adapter for {name!r}; known: {', '.join(NAMES)}")
    if name in config.MODULES:
        return _declared(name)
    return importlib.import_module(f".{name}", __name__).ADAPTER


@lru_cache(maxsize=None)
def _declared(name: str) -> Adapter:
    # by name, like the adapters themselves: they import this package, not the other way round
    return importlib.import_module(".declared", __name__).adapter(config.MODULES[name])


def not_proven(name: str) -> str:
    """"" for an agent that was tried with a real account, else one line for the person who named it: a module that only
    passed with a made-up model stops what it should stop, but how good its work or its review is nobody has seen."""
    m = config.MODULES.get(name)
    if m is None or m["proof"]["level"] == "real":
        return ""
    return f"{name}: {modules.PROOF[m['proof']['level']]}; how good its work is has not been seen"


def note_proof(record: dict, name: str) -> None:
    """Kept with the run: the module may be off or changed when it is read."""
    record.pop("agent_not_proven", None)
    if unseen := not_proven(name):
        record["agent_not_proven"] = unseen


def gone(name: str | None, cfg: dict) -> str:
    """Why an agent of an earlier run cannot be started any more (its module is off or away); "" when it can."""
    if name in (cfg.get("providers") or {}):
        try:
            config.provider_cli(cfg, name)
        except ValueError as e:
            return str(e)
        return ""
    if not name or name in NAMES:
        return ""
    return (f"{name} is not one of ccx's agents now: if it was a module, turn it on again (`ccx config set modules.on "
            f"\"...\"`, the whole list) and repeat this; or give the task to another agent with `ccx run`")


def all_adapters() -> list[Adapter]:
    return [get(n) for n in NAMES]


def leads() -> tuple[str, ...]:
    """Agents that can sit in the lead's chair (`can_lead`: a start hook and memory wiring): the `--as` choices.
    A tool becomes a possible lead by saying so in its adapter, not by an edit to each command."""
    return tuple(a.name for a in all_adapters() if a.can_lead)


def start_notices() -> tuple[str, ...]:
    """Tools that cannot lead but whose session-start hook shows the takeover notice (`start_notice`, #610): also
    `ccx mem delta --as` choices."""
    return tuple(a.name for a in all_adapters() if a.start_notice and not a.can_lead)


def can_ask(name: str, version: str | None) -> bool:
    """Its login, quota and model commands exist in this version (what `--version` printed). An older program can take
    them for something else, e.g. a login-status question for a login."""
    since = get(name).asks_since
    m = re.search(r"\d+(?:\.\d+)+", version or "")
    return not since or bool(m) and tuple(map(int, m.group(0).split("."))) >= since


def quota_readers() -> tuple[str, ...]:
    """Agents whose subscription quota ccx can read (`quota_readable`), in NAMES order. Refreshing, showing and
    weighing quota is about these; nothing else is probed (#1199)."""
    return tuple(a.name for a in all_adapters() if a.quota_readable)


def auto_routed() -> tuple[str, ...]:
    """Agents `--to auto` and quota pressure may pick by themselves: they can work, ccx reads their quota, and they
    are on a subscription, not billed per token. Another installed agent is used when the person names it (--to,
    a role), or when none of these is installed (pickable.auto_pool), #1199."""
    return tuple(a.name for a in all_adapters() if a.can_work and a.quota_readable and not a.pay_per_token)


def reads_lead(name: str) -> bool:
    """ccx can read this lead's own usage and context (its adapter's `sessions` reader, #1199 step 4): the A/B
    self-run, the lead's quota."""
    return name in NAMES and get(name).sessions is not None


def unavailable(name: str) -> list[str]:
    """What this tool cannot do in ccx, from its adapter: "lead" (no start hook or memory wiring: it does not sit in
    the lead's chair, ccx runs from a terminal or another lead), "quota" (ccx cannot read its subscription: --to auto
    and quota fallback do not pick it by themselves), "work" (no headless sub-task). [] for a tool that does all."""
    ad = get(name)
    return [k for k, ok in (("lead", ad.can_lead), ("quota", ad.quota_readable), ("work", ad.can_work)) if not ok]


UNAVAILABLE_SAYS = {
    "lead": "can't lead (no session-start memory or hooks; start ccx from a terminal)",
    "quota": "ccx can't read its quota (--to auto does not pick it by itself; name it with --to)",
    "work": "can't take sub-tasks",
}


def vendor(name: str, cfg: dict | None = None) -> str:
    """Who makes the model behind this agent name. A provider is its own vendor unless its config says
    otherwise (`vendor = "..."`), so DeepSeek through Claude Code is not "the same as Claude"."""
    pv = ((cfg or {}).get("providers") or {}).get(name)
    if pv is not None:
        return str(pv.get("vendor") or name)
    return get(name).vendor if name in NAMES else name


def same_vendor(a: str, b: str, cfg: dict | None = None) -> bool:
    return vendor(a, cfg) == vendor(b, cfg)


# ---- where a tool's program is: its adapter gives the name, CCX_<NAME>_BIN another place
def _adapter(agent: str):
    try:
        return get(agent) if agent in NAMES else None
    except Exception:  # noqa: BLE001
        return None


def command_name(agent: str) -> str:
    ad = _adapter(agent)
    return (ad.command if ad else "") or agent


def path_bin(agent: str) -> str | None:
    """The agent's program on PATH, by the name its adapter gives."""
    name = command_name(agent)
    return which(name) or (which(name + ".cmd") if os.name == "nt" else None)


def find_bin(agent: str) -> str | None:
    override = os.environ.get(f"CCX_{agent.upper()}_BIN")
    if override == "none":                    # as if it were not installed (practice.py), whatever is on PATH
        return None
    if override:
        return _named_program(override)
    found = path_bin(agent)
    if found or os.environ.get("CCX_NO_LOCATE"):     # tests set it: never find a real CLI by itself
        return found
    ad = _adapter(agent)                  # not on PATH: the adapter may know where its app keeps it
    return ad.locate() if ad and ad.locate else None


def _named_program(said: str) -> str | None:
    """The program a CCX_<NAME>_BIN names, or None when there is none. A folder is no program. On Windows a bare name is
    looked up on PATH, never in the current directory, and a path without an ending means the .exe or .cmd beside it: npm
    also puts a shell script of that name there, which Windows cannot start."""
    if os.name != "nt":
        return said if os.path.isfile(said) or which(said) else None
    if not os.path.isabs(said) and not any(c in said for c in "/\\:"):
        return which(said)
    if found := next((said + end for end in (".exe", ".cmd", ".bat", ".com") if os.path.isfile(said + end)), None):
        return found
    return said if os.path.splitext(said)[1] and os.path.isfile(said) else None


def wrong_bin(agent: str) -> str | None:
    """What CCX_<NAME>_BIN says when no such program is there, else None. It is then not installed for every command
    alike: setup called it installed, doctor could not start it, and a run stopped halfway (#1586)."""
    said = os.environ.get(f"CCX_{agent.upper()}_BIN")
    return said if said and said != "none" and not _named_program(said) else None


def how_to_get(agent: str) -> dict:
    """For a tool that was not found, what the person can do: `command` and `page` (its maker's install command for this
    system, "" where ccx knows none), `set` (the variable that names a program ccx did not find), `wrong` (what that
    variable says now, when no such program is there), `hidden` (the variable is `none`: ccx was told not to see it).
    One answer for setup, doctor, `ccx agents --now` and a refused run (#1586)."""
    ad = _adapter(agent)
    unix, windows, page = (ad.install_how if ad else ()) or ("", "", "")
    var = f"CCX_{agent.upper()}_BIN"
    return {"command": windows if os.name == "nt" else unix, "page": page, "set": var, "wrong": wrong_bin(agent) or "",
            "hidden": os.environ.get(var) == "none", "powershell": os.name == "nt"}


def get_it(agent: str, it: str = "it") -> str:
    """how_to_get as one line to follow, starting with a verb. `it`: what the text calls the tool."""
    how = how_to_get(agent)
    if how["hidden"]:
        return f"unset {how['set']}: it says `none`, which hides {command_name(agent)} from ccx"
    if how["wrong"]:
        return f"correct {how['set']} or unset it: it says {how['wrong']}, and there is no such program"
    there = f"set {how['set']} to the full path of its program"
    if not how["command"]:
        return f"install {it}, or {there}"
    where = " in PowerShell" if how["powershell"] else ""
    return f"install {it}{where}: {how['command']}  (from {how['page']}). Already installed? Open a new terminal, or {there}"


def missing(agent: str) -> str | None:
    """What to tell the person when this agent's program is not on this machine, else None. delegate.check_listed
    asks here before a run writes, claims or starts anything (#1658)."""
    if find_bin(agent):
        return None
    how, tell = how_to_get(agent), get_it(agent)
    if '"' in how["command"] and how["command"] in tell:         # this text is printed inside JSON, where a command with
        tell = (f"`ccx setup` shows how to install it (or see {how['page']}). Already installed? Open a new terminal, or "     # quotes cannot be copied
                f"set {how['set']} to the full path of its program")
    return f"{command_name(agent)} CLI not found{'' if how['wrong'] else ' on PATH'}. {tell[0].upper()}{tell[1:]}."


def bin_argv(agent: str) -> list[str]:
    """argv prefix for the agent; a .py override is started with this Python. A path is given whole: the program is not
    started in the folder ccx was called in."""
    b = find_bin(agent)
    if not b:
        raise FileNotFoundError(missing(agent))
    if b.endswith(".py") or os.path.dirname(b):
        b = os.path.abspath(b)
    if b.endswith(".py"):
        return [sys.executable, b]
    return [b]


@lru_cache(maxsize=None)
def cli_version(agent: str) -> str:
    """First line of `<agent> --version`, "" when unknown. Cached per process."""
    from ..childenv import for_questions
    try:
        r = ask([*bin_argv(agent), "--version"], env=for_questions(agent))
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout.strip().splitlines() or [""])[0] if r.returncode == 0 else ""


def installed(names=None) -> list[str]:
    return [n for n in (names or NAMES) if find_bin(n)]


def has_model(name: str, cfg: dict, tier: str | None = None) -> bool:
    """Whether ccx may pick `name` on its own. An adapter that ships no model (needs_tier_model) needs the tiers
    table to give it one: for `tier` when the caller only uses that one, else for every tier that delegates."""
    if not_proven(name):
        return False
    if name not in NAMES or not get(name).needs_tier_model:
        return True
    tiers = cfg.get("tiers") or {}
    wanted = [tier] if tier else [t for t, row in tiers.items() if row.get("delegate") is not False]
    return bool(wanted) and all(((tiers.get(t) or {}).get(name) or {}).get("model") for t in wanted)


def has_any_model(name: str, cfg: dict) -> bool:
    """Like has_model, for one pick made in a pinch (a takeover): one filled tier is enough."""
    return (name in NAMES and not get(name).needs_tier_model) or any(
        has_model(name, cfg, t) for t, row in (cfg.get("tiers") or {}).items() if row.get("delegate") is not False)


def model_hint(name: str, tier: str | None = None) -> str:
    """What to add to a "no model configured" message for an adapter that ships none; "" for the others. `tier`: the one
    that lets it take over the job at hand."""
    if name not in NAMES and name in config.module_names():
        return f": {gone(name, {})}"
    if name not in NAMES or not get(name).needs_tier_model:
        return ""
    if not_proven(name):
        return f": it was never tried with an account, so only you pick it, by name (--to {name})"
    if tier:
        return (f': add {name} = {{ model = "<model>", effort = "default" }} under [tiers.{tier}] in tiers.toml (the ccx folder '
                "of your hub) and it can take over")
    return (f': add {name} = {{ model = "<model>", effort = "default" }} under [tiers.T1] .. [tiers.T4] in '
            "tiers.toml (the ccx folder of your hub), or give --model")


def own_model(name: str) -> dict | None:
    """The tier row of an agent the person named without a model, when its CLI can use the account's own (the adapter's
    `account_model`); None: a model has to be given. The word `default` is the model everywhere a name is shown or
    checked: security.allowed_models lets it through only as "<agent>:default". Never used to pick an agent."""
    return {"model": "default", "effort": "default"} if name in NAMES and get(name).account_model else None


def require_ready(cfg: dict | None = None) -> bool:
    return str(((cfg or {}).get("routing") or {}).get("require_ready", True)).lower() not in (
        "false", "off", "0")


def _login_cache(p) -> dict:
    try:
        data = json.loads((p.state / "agent-readiness.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_readiness(p, data: dict) -> None:
    # A read-only/sandboxed hub must not prevent routing or doctor from returning a result.
    if config.hub_away(p):
        return
    try:
        atomic_json(p.state / "agent-readiness.json", data, cache=True)
    except OSError:
        pass


def cache_login(p, agent: str, logged_in: bool) -> None:
    """Keep only doctor's boolean result, never its output, tokens or credential contents."""
    from ..gitpaths import canonical
    data = _login_cache(p)
    data[agent] = {"ts": time.time(), "home": str(canonical(get(agent).home())),
                   "logged_in": logged_in, "source": "doctor", **_kept_version(data.get(agent))}
    _save_readiness(p, data)


def _kept_version(entry) -> dict:
    """The version part of a saved entry, carried over when the login part is written again."""
    cli = entry.get("cli") if isinstance(entry, dict) else None
    return {"cli": cli} if isinstance(cli, dict) else {}


def cache_version(p, agent: str, version: str, binary: list) -> None:
    """The version the CLI gave, with the program it was asked of (ccx/available.py)."""
    data = _login_cache(p)
    old = data.get(agent)
    data[agent] = {**(old if isinstance(old, dict) else {}),
                   "cli": {"version": version, "at": time.time(), "binary": binary}}
    _save_readiness(p, data)


def cached_version(p, agent: str, binary: list) -> dict | None:
    """{"version", "at"} when it was asked of this same program, else None."""
    cli = _kept_version(_login_cache(p).get(agent)).get("cli") or {}
    ok = cli.get("binary") == binary and isinstance(cli.get("version"), str) and isinstance(cli.get("at"), (int, float))
    return {"version": cli["version"], "at": cli["at"]} if ok else None


def stand_in(agent: str):
    """The adapter's side of a self-check (standin.StandIn), None without one."""
    module, _, name = (get(agent).stand_in or "").partition(":")
    return getattr(importlib.import_module(module), name) if module else None


def program(agent: str) -> list:
    """The installed program as found now: another path, time or size means that what was kept about it may be wrong."""
    found = str(find_bin(agent))
    try:
        st = Path(found).stat()
        return [found, st.st_mtime, st.st_size]
    except OSError:
        return [found]


SELF_CHECK_FMT = 1
BROKEN = {"args": "it does not accept the options ccx starts it with", "output": "ccx cannot read its answers",
          "reads": "in read-only work it cannot read files", "readonly": "its read-only limit does not hold"}


def self_check_on(cfg: dict | None) -> bool:
    """On as shipped, so only a word for off is off; no setting at all is a caller that has none."""
    said = ((cfg or {}).get("routing") or {}).get("self_check", False)
    return str(said).strip().lower() not in ("false", "off", "no", "0")


def self_checks_kept(p) -> dict:
    """{agent: {path of a program: what its last self-check found}}, written by ccx/selfcheck.py; {} for none, or a file
    this ccx cannot read."""
    try:
        data = json.loads((p.state / "cli-check.json").read_text(encoding="utf-8"))
        return {a: {path: row for path, row in rows.items() if isinstance(row, dict)}
                for a, rows in (data["agents"] if data["fmt"] == SELF_CHECK_FMT else {}).items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def self_checks(p) -> dict:
    """{agent: what the last self-check found of the program that is on the path now}"""
    return {a: rows[path] for a, rows in self_checks_kept(p).items() if a in NAMES and (path := program(a)[0]) in rows}


def found_broken(row: dict | None, agent: str) -> str | None:
    what = row.get("what") if row and row.get("result") == "broken" and row.get("program") == program(agent) else None
    return what if what in BROKEN else None


def broken(p, cfg: dict, agent: str, checks: dict | None = None) -> str | None:
    """What the self-check found wrong with this tool (a key of BROKEN); None: nothing, not checked, another program
    since then, or routing.self_check is off."""
    if not self_check_on(cfg):
        return None
    return found_broken((self_checks(p) if checks is None else checks).get(agent), agent)


def unsafe_to_read(p, cfg: dict, agent: str) -> str | None:
    """Why this agent may get no read-only work: its self-check could write a file in it; None: nothing known. Also with
    routing.self_check off, when somebody ran the check by hand."""
    from ..config import provider_of
    pv = provider_of(cfg, agent)
    cli = pv.get("agent", "claude") if pv else agent
    return broken_line(cli, "readonly") if found_broken(self_checks(p).get(cli), cli) == "readonly" else None


def broken_line(agent: str, what: str) -> str:
    return f"{agent}: {BROKEN[what]} (self-check; `ccx doctor --self-check {agent}` looks again)"


def readiness(p, cfg: dict, names=None, *, max_age_min: float | None = None) -> dict[str, dict]:
    """Installed + local login evidence. Only doctor results use quota.auto_refresh_min caching (max_age_min instead,
    when given: with auto_refresh_min = 0 routing uses no kept answer, `ccx agents --now` still has to).

    Credential paths are stat'ed on every file-based check, never read. No CLI or network calls.
    A fresh doctor result also covers OS keychains. A newer login file invalidates that result; for a tool without one,
    "logged out" counts 5 minutes at most.
    Missing files mean Unknown: a keychain or environment login may exist. Presence is not token validity.
    """
    from ..config import provider_of, provider_ready
    from ..gitpaths import canonical
    if max_age_min is None:
        max_age_min = float((cfg.get("quota") or {}).get("auto_refresh_min", 60) or 0)
    interval = max(0, max_age_min) * 60
    data, out, now = _login_cache(p), {}, time.time()
    checks = self_checks(p) if self_check_on(cfg) else {}
    for agent in names if names is not None else NAMES:
        pv = provider_of(cfg, agent)
        cli = pv.get("agent", "claude") if pv else agent
        found = find_bin(cli)
        ad = get(cli) if cli in NAMES else None
        home = canonical(ad.home()) if ad and ad.home else None
        key = str(home) if home is not None else ""
        cached = data.get(agent)
        cached = cached if isinstance(cached, dict) else {}
        try:
            # "logged out" goes stale when the person logs in. With a login file that shows; without one it holds briefly
            told_no = cached.get("logged_in") is False and ad is not None and not ad.login_files
            fresh = 0 <= now - float(cached.get("ts", 0)) < (min(interval, 300) if told_no else interval)
        except (TypeError, ValueError):
            fresh = False
        login_mtime = None
        for filename in (ad.login_files if ad and home is not None else ()):
            file = home / filename
            try:
                if file.is_file():
                    stamp = file.stat().st_mtime
                    login_mtime = stamp if login_mtime is None else max(login_mtime, stamp)
            except OSError:
                pass
        if fresh and login_mtime is not None and login_mtime > float(cached["ts"]):
            fresh = False
        if pv:
            logged = True if provider_ready(cfg, agent) else None
            source = "provider environment"
        elif ad and ad.login_env and not ad.login_files:
            # a tool that logs in by a variable and has no login file or status command (dsh: DEEPSEEK_API_KEY)
            logged = True if any(os.environ.get(k) for k in ad.login_env) else None
            source = "provider environment"
        elif fresh and cached.get("home") == key and cached.get("source") == "doctor":
            logged, source = cached.get("logged_in") is True, "doctor"
        else:
            logged = True if login_mtime is not None else None
            source = "file existence"
        row = {"ts": cached["ts"] if source == "doctor" else now,
               "home": key, "binary": str(found), "installed": bool(found), "logged_in": logged,
               "login_state": "unknown" if logged is None else "logged_in" if logged else "not_logged_in",
               "ready": bool(found and logged), "source": source, "login_file_at": login_mtime}
        said = cached.get("ts") if cached.get("source") == "doctor" and cached.get("logged_in") is True else cached.get("said_yes_at")
        if type(said) in (int, float) and 0 < said <= now and cached.get("home") == key:       # too old to say yes now, but a refusal before it is settled
            row["said_yes_at"] = said
        row["why"] = (f"{agent}: not installed" if not found else
                      f"{agent}: no login file found; keychain or env login possible" if logged is None else
                      f"{agent}: installed, {'logged in' if logged else 'not logged in'}")
        data[agent] = {**row, **_kept_version(cached)}
        out[agent] = {**row, "broken": broken(p, cfg, cli, checks)}
        if found and out[agent]["broken"]:
            out[agent].update(ready=False, why=broken_line(cli, out[agent]["broken"]))
    _save_readiness(p, data)
    return out


def ready(agent: str, cfg: dict | None = None, *, p=None) -> bool:
    from ..config import load_config, paths
    p = p or paths()
    return readiness(p, cfg if cfg is not None else load_config(p), [agent])[agent]["ready"]


def others(agent: str, cfg: dict | None = None, *, need: str = "can_work", only_installed: bool = True,
           tier: str | None = None, model=None) -> list[str]:
    """Agents of a different vendor that can do `need`, official ones first (I3/I4). Routing then picks among
    them by total cost; this list never decides on its own which one is cheapest. Pay-per-token agents (dsh) are
    left out, like the providers: real money is spent only when the person or routing's cash rule asks for it.
    `model`: (name, cfg) -> bool instead of has_model."""
    if cfg is None:
        from ..config import load_config, paths
        cfg = load_config(paths())
    out = [a for a in all_adapters() if getattr(a, need) and not same_vendor(a.name, agent, cfg)
           and not a.pay_per_token and (model(a.name, cfg) if model else has_model(a.name, cfg, tier)) and (not only_installed or find_bin(a.name))]
    out.sort(key=lambda a: (a.support != "official", NAMES.index(a.name)))
    if require_ready(cfg):
        from ..config import paths
        p = paths()
        states = readiness(p, cfg, [a.name for a in out])
        out.sort(key=lambda a: not states[a.name]["installed"] or states[a.name]["logged_in"] is False
                 or bool(states[a.name].get("broken")))
    return [a.name for a in out]
