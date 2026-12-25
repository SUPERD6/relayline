"""Modules: what ccx only uses once the person has turned it on ([modules] on, shipped: nothing).

A module is a folder with a plugin.json in the open Agent Plugins format (agent-plugins.org); what ccx reads is its own
part of that file, `extensions["io.github.superd6.relayline"]`. Today one kind exists: `agent`, an agent CLI that speaks
ACP. It is data only (which program, how it is started, what makes it read-only): ccx runs no code of a module, and
ccx/agents/declared.py turns the data into an adapter. How to write one: docs/agent-modules.md.

Looked for in this order, so a folder in the hub cannot stand in for one that ccx ships; never in the repository that is
worked on, which could then turn on a module of its own:
  1. config/modules/<name>/plugin.json     shipped with ccx, off until named
  2. <hub>/modules/<name>/plugin.json      the person's own

Data is not harmless: it says which program is started. The program has to be a bare name (never a path), and names that
run whatever their arguments say are refused (RUNS_ANYTHING); that list cannot be complete, so turning a module on also
shows the whole command line (`shown`), and it stays on only while it starts what was shown then
(`fingerprint`): after a change it is left out until it is turned on again."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

EXTENSION = "io.github.superd6.relayline"
PERMISSIONS = "{permissions}"           # in `args`: where the read / write arguments go (default: at the end)
PROJECT = "{project}"                   # in `permissions`: the folder of the run, written for a pattern (glob.escape)
PROOF = {"docs": "written from its documentation, never run",
         "stand-in": "the real program was tried with a made-up model, never with an account",
         "real": "tried with a real account"}
BILLING = {"per_token": "billed per token: at most daily_usd a day ([pay_per_token.<name>]), and only a model with a known price",
           "plan": "on a subscription"}
NAME = re.compile(r"[a-z][a-z0-9]{1,30}")           # no "-": the name is also in CCX_<NAME>_BIN
COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
RESERVED = frozenset({"auto", "any", "user", "other", "all", "none", "off", "on", "default"})
RUNS_ANYTHING = re.compile(
    r"(python[\d.]*w?|pythonw|pypy[\d.]*|py|node|nodejs|deno|bun|ruby|perl|php|lua|java|dotnet|osascript|"
    r"bash|sh|zsh|fish|dash|ksh|csh|tcsh|cmd|powershell|pwsh|wscript|cscript|mshta|rundll32|regsvr32|busybox|"
    r"npx|npm|pnpm|pnpx|yarn|bunx|uvx?|pipx?[\d.]*|conda|cargo|go|docker|podman|wsl|ssh|make|"
    r"env|sudo|doas|su|nohup|xargs|find|awk|start|explorer|curl|wget|git)(\.(exe|cmd|bat|com|ps1))?", re.IGNORECASE)
# what lets a program do everything unasked, and what looks like a key: neither belongs in the file (no such list is complete)
APPROVES_ALL = re.compile(r"(?!-*(no|disable)-).*(yolo|danger|bypass|full-?auto|(always|auto)-?approve|"
                          r"(approve|allow|trust)-?all).*", re.IGNORECASE)
# names of settings, in lower case with `_` between the words
GUARDS = re.compile(r"(^|_)(ask|plan)|confirm|prompt|sandbox|safe|polic|protect|guard|restrict|requir|deny|block|approv|permission|read_?only")
NO_GUARD = re.compile(          # a name that says the guard is gone: off is what is wanted there
    r"(auto|always|full)_?(approv(?!al_)|accept|allow|confirm|run|exec|access)|allow(?!.*(prompt|ask|confirm))|skip|bypass|dangerous|no_|disable|without|"
    r"never|dont|ignore|un(safe|restrict|protect|guard)|(approve|accept)_?(all|every)|.*_(disabled|off)$")
OPENS = re.compile(r"full_?access|allow|approv|trust|bypass|yolo|danger|skip|auto|permission", re.IGNORECASE)       # names of settings
OFF = ("off", "false", "no", "never", "none", "deny", "disabled", "disable", "0")
SECRET = re.compile(r"--?[\w-]*(api[-_]?key|token|secret|password)(=.*)?|\w*(key|token|secret|password)=.+|"
                    r"(sk|pk|xai|gsk|key|ghp|github_pat)[-_][\w-]{12,}|AIza[\w-]{12,}", re.IGNORECASE)
KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS)")
MAX_BYTES = 64_000


def _text(d: dict, key: str, *, needed: bool = True, limit: int = 300) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or len(v) > limit or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError(f"`{key}` must be a text of one line")
    if needed and not v.strip():
        raise ValueError(f"`{key}` is missing")
    return v.strip()


def _words(d: dict, key: str) -> list[str]:
    v = d.get(key)
    if not isinstance(v, list) or not all(isinstance(x, str) and x and not any(ord(c) < 32 for c in x) for x in v):
        raise ValueError(f"`{key}` must be a list of words")
    return list(v)


def _usage_log(d) -> dict | None:
    """Where the program writes down what each request used (acp_client.UsageLog), for one that says less over ACP."""
    if d is None:
        return None
    if not isinstance(d, dict):
        raise ValueError("`usage_log` must be a table")
    out = {k: _text(d, k, needed=k in ("files", "input", "output"))
           for k in ("files", "session", "line_type", "object", "input", "output", "cached", "cache_write", "thinking",
                     "total")}
    if not re.fullmatch(r"~(/[^/\\:]+)+", out["files"]) or ".." in out["files"]:
        raise ValueError("`usage_log.files` must start with ~/ and not hold `..`")
    if "{session}" not in out["files"] and not out["session"]:
        raise ValueError("`usage_log` must say which lines are the session's: {session} in `files`, or `session`")
    return out


def _settings(d) -> dict:
    """Session settings the program must have as given here before it gets the task ({} = none): `allow_all` = `off`."""
    if d is None:
        return {}
    if not isinstance(d, dict) or not all(isinstance(v, str) and re.fullmatch(r"[\w.:/#-]+", f"{k}{v}") and k for k, v in d.items()):
        raise ValueError("`settings` must be a table of short words")
    for k, v in d.items():
        if k.lower() in ("mode", "model", "thought_level"):
            raise ValueError(f"`settings` may not hold {k!r}: the mode belongs in `permissions`, the model is the person's choice")
        name = re.sub(r"(?<=[a-z\d])(?=[A-Z])|[-.]", "_", k).lower()
        off, guard, gone = v.lower() in OFF, GUARDS.search(name), NO_GUARD.match(name)
        if off and guard and not gone:
            raise ValueError(f"`settings.{k}` = {v!r} may turn off what keeps the program from doing things unasked")
        if not off and (OPENS.search(k) or APPROVES_ALL.fullmatch(v) or guard and gone):
            raise ValueError(f"`settings.{k}` = {v!r} may let the program do things unasked; it can only turn such a setting off")
    return dict(d)


def _repo_files(d: dict) -> list[str]:
    """What the program takes from a repository by itself and that can start programs or widen what it may do, in a folder
    the person trusts too. [] = tried, none."""
    if d.get("repo_files") == []:
        return []
    files = _words(d, "repo_files")
    if any(not re.fullmatch(r"[\w.-]+(/[\w.-]+)*", f) or {".", ".."} & {*f.split("/")} for f in files):
        raise ValueError("`repo_files` must hold paths inside the project, like .demo/settings.json")
    return files


def _own_rules(d) -> list[dict]:
    """Where the program keeps what the person allowed it for good (ccx/repofiles.py `opened`): that wins over `permissions`."""
    if d is None:
        return []
    if not isinstance(d, list) or not all(isinstance(x, dict) for x in d):
        raise ValueError("`own_rules` must be a list of tables")
    out = []
    for x in d:
        harmless = x.get("harmless") or {}
        if not isinstance(harmless, dict) or not {*harmless} <= {"read", "write"}:
            raise ValueError("`own_rules.harmless` may hold `read` and `write`")
        out.append({"file": _text(x, "file"), "moved_by": _text(x, "moved_by", needed=False), "keys": _words(x, "keys"),
                    "harmless": {k: [w.lower() for w in _words(harmless, k)] for k in harmless}})
        if not re.fullmatch(r"~(/[\w.-]+)+\.(json|toml)", out[-1]["file"]) or ".." in out[-1]["file"].split("/") or not out[-1]["keys"]:
            raise ValueError("`own_rules.file` must be a .json or .toml below ~/, with `keys` that say where the rules are")
        if out[-1]["moved_by"] and not re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", out[-1]["moved_by"]):
            raise ValueError("`own_rules.moved_by` must be the name of a variable, like DEMO_HOME")
    return out


def _env_off(d: dict) -> list[str]:
    """Variables that would let the program do more than ccx asked for: taken out of its environment."""
    names = _words(d, "env_off") if "env_off" in d else []
    # so never PATH or HOME, and nothing ccx itself counts on in there (CCX_DEPTH)
    if any(not re.fullmatch(r"(?!CCX_)[A-Z][A-Z0-9]*_[A-Z0-9_]+", x) for x in names):
        raise ValueError("`env_off` must hold names of the program's own variables, like DEMO_ALLOW_ALL")
    return names


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def check(data, name: str, taken, version: str) -> dict:
    """The agent a plugin.json declares, every key filled in; ValueError says in one line what is wrong with it."""
    try:
        ours = data["extensions"][EXTENSION]
        agent = ours["agent"]
        needs = ours.get("requires", "")
    except (KeyError, TypeError, AttributeError):
        raise ValueError(f'it has no extensions["{EXTENSION}"]["agent"]') from None
    if not isinstance(agent, dict):
        raise ValueError("`agent` must be a table")
    if needs:
        if not isinstance(needs, str) or not re.fullmatch(r">=\s*\d+(\.\d+){0,2}", needs):
            raise ValueError('`requires` must look like ">=0.9"')
        if _version(version) < _version(needs):
            raise ValueError(f"it needs ccx {needs}, this is {version}")
    if _text(agent, "name") != name:
        raise ValueError(f"its agent is called {agent['name']!r}, but the folder is {name!r}")
    if not NAME.fullmatch(name):
        raise ValueError("the name must be lower-case letters and digits, starting with a letter")
    if name in RESERVED or name in taken:
        raise ValueError(f"the name {name!r} is taken")
    command = _text(agent, "command", limit=80)
    if not COMMAND.fullmatch(command):
        raise ValueError("`command` must be the bare name of a program, not a path or a command line")
    if RUNS_ANYTHING.fullmatch(command):
        raise ValueError(f"`command` {command!r} runs whatever its arguments say; name the agent's own program")
    args = _words(agent, "args")
    if args.count(PERMISSIONS) > 1:
        raise ValueError(f"`args` may hold {PERMISSIONS} once")
    perms = agent.get("permissions")
    if not isinstance(perms, dict):
        raise ValueError("`permissions` must be a table with `read` and `write`")
    read, write = _words(perms, "read"), _words(perms, "write")
    if not read:
        raise ValueError("`permissions.read` is empty: say what keeps this program from changing files")
    if any(PROJECT in w for w in args):
        raise ValueError(f"{PROJECT} belongs in `permissions`; in `args` it is not filled in")
    for w in (*args, *read, *write):
        if APPROVES_ALL.fullmatch(w):
            raise ValueError(f"{w!r} lets the program do everything unasked")
        if SECRET.fullmatch(w):
            raise ValueError("a key or password does not belong in this file; the program reads its own login")
    proof = agent.get("proof") or {}
    if not isinstance(proof, dict) or str(proof.get("level", "docs")) not in PROOF:
        raise ValueError(f"`proof.level` must be one of {', '.join(PROOF)}")
    if str(agent.get("billing")) not in BILLING:
        raise ValueError(f"`billing` must be one of {', '.join(BILLING)}")
    env = _words(agent, "login_env") if "login_env" in agent else []
    if not all(KEY_NAME.fullmatch(x) for x in env):         # no other agent gets these, so never PATH or HOME
        raise ValueError("`login_env` must hold names like DEMO_API_KEY or DEMO_TOKEN, never a key")
    marks = _words(agent, "error_marks") if "error_marks" in agent else []
    return {"name": name, "label": _text(agent, "label", needed=False, limit=60) or name,
            "vendor": _text(agent, "vendor", limit=60).lower(), "command": command, "args": args,
            "permissions": {"read": read, "write": write}, "login": _text(agent, "login"), "login_env": env,
            "error_marks": marks, "usage_log": _usage_log(agent.get("usage_log")),
            "settings": _settings(agent.get("settings")), "repo_files": _repo_files(agent),
            "env_off": _env_off(agent), "own_rules": _own_rules(agent.get("own_rules")),
            "billing": agent["billing"], "terms": _text(agent, "terms", needed=False),
            "proof": {"level": proof.get("level", "docs"), "version": _text(proof, "version", needed=False, limit=60),
                      "date": _text(proof, "date", needed=False, limit=20)}}


def find(name: str, roots) -> tuple[Path, bool] | None:
    """(its plugin.json, whether it is the person's own), the shipped one first."""
    if not isinstance(name, str) or not NAME.fullmatch(name):       # never a path out of the folder
        return None
    return next(((f, i > 0) for i, r in enumerate(roots) if (f := Path(r) / name / "plugin.json").is_file()), None)


def read(name: str, roots, taken, version: str) -> dict:
    found = find(name, roots)
    if found is None:
        have = available(roots)
        raise ValueError(f"no module {name!r}; there is: {', '.join(have) if have else 'none'}")
    f, own = found
    try:
        if f.stat().st_size > MAX_BYTES:
            raise ValueError("the file is too big")
        agent = check(json.loads(f.read_text(encoding="utf-8")), name, taken, version)
    except RecursionError:
        raise ValueError(f"module {name}: {f}: nested too deep") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"module {name}: {f}: {e}") from None
    return {**agent, "own": own, "hides": not own and any((Path(r) / name / "plugin.json").is_file() for r in roots[1:])}


def fingerprint(agent: dict) -> str:
    """Changes with anything that decides what is started, what it may do or spend, whether ccx may pick it, and
    the terms the person was shown."""
    what = [agent[k] for k in ("command", "args", "permissions", "vendor", "billing", "login", "login_env", "terms",
                               "usage_log", "settings", "repo_files", "env_off", "own_rules")] + [agent["proof"]["level"]]
    return hashlib.sha256(json.dumps(what, ensure_ascii=True).encode("ascii")).hexdigest()[:16]


def available(roots) -> list[str]:
    out = set()
    for r in roots:
        try:
            out |= {f.parent.name for f in Path(r).glob("*/plugin.json") if NAME.fullmatch(f.parent.name)}
        except OSError:
            pass
    return sorted(out)


def load(on, roots, taken, version: str, agreed: dict, warn) -> dict[str, dict]:
    """{name: agent} of the modules that are on. One that cannot be used is left out with a line; the rest go on.
    `agreed`: {name: fingerprint} as they were when the person turned them on; the ones ccx ships too, which a new ccx may change."""
    out: dict[str, dict] = {}
    if not isinstance(on, list):
        warn(f"[modules] on must be a list of names, not {on!r}; no module is on")
        return out
    for name in on:
        try:
            agent = read(name, roots, taken, version)
            if agreed.get(name) != fingerprint(agent):
                raise ValueError(f"module {name}: " + (("its file changed since it was turned on" if agent["own"] else
                                 "the one ccx ships is not what you turned on (this ccx brings another, or it was your own then)")
                                 if agreed.get(name) else "it was never turned on with `ccx config set`, which shows what it "
                                 "starts") + f": `{command_line(agent, 'write')}`; to agree, set modules.on again")
            out[name] = agent
        except (ValueError, TypeError, OSError) as e:       # OSError: a folder that may not be read
            warn(f"{e} (left out; the other agents work as before)")
    return out


def split_mode(permissions) -> tuple[str | None, list[str]]:
    """(the session's mode, the rest) of a [permissions] list: `--mode X` is said over ACP, not on the command line."""
    mode, rest, given = None, [], iter(permissions)
    for w in given:
        if w == "--mode":
            mode = next(given, None)
        elif w.startswith("--mode="):
            mode = w.partition("=")[2]
        else:
            rest.append(w)
    return mode, rest


def command_line(agent: dict, mode: str) -> str:
    """What is started for one mode, as one line for a person."""
    words = [agent["command"]]
    session, perm = split_mode(agent["permissions"][mode])
    args = agent["args"] if PERMISSIONS in agent["args"] else [*agent["args"], PERMISSIONS]
    for w in args:
        words += perm if w == PERMISSIONS else [w]
    return " ".join(json.dumps(w) if re.search(r"[\s\"'()*$&|<>;]", w) else w for w in words) \
        + (f"  (in its mode {session})" if session else "")


def _signed_in_with(agent: dict) -> str:
    """How the program itself is signed in is in its own files, which ccx leaves alone (they hold the key), and a key in the
    environment may be a plan's too. So it says what it cannot see: a subscription may not allow this, and the daily cap
    would mean nothing."""
    keys = [k for k in agent["login_env"] if os.environ.get(k)]
    return ((f"the key in {', '.join(keys)}, unless the program prefers its own sign-in" if keys else "not known")
            + "; ccx cannot see whether that is pay-as-you-go or a subscription: look before you use it")


def shown(agent: dict) -> dict:
    """What a person should see when a module is turned on: what it starts, how far it was tried, its maker's terms."""
    p = agent["proof"]
    tried = PROOF[p["level"]] + "".join(f", {x}" for x in (p["version"], p["date"]) if x)
    return {"agent": agent["label"], "made_by": agent["vendor"], "starts_read": command_line(agent, "read"),
            "starts_write": command_line(agent, "write"), "sign_in": agent["login"],
            "billing": BILLING[agent["billing"]].replace("<name>", agent["name"]), "tried": tried,
            **({"signed_in_with": _signed_in_with(agent)} if agent["billing"] == "per_token" else {}),
            **({"starts_only_with": agent["settings"]} if agent["settings"] else {}),
            **({"does_not_get": agent["env_off"]} if agent["env_off"] else {}),
            **({"not_started_when_you_allowed_it_things_in": [x["file"] for x in agent["own_rules"]]} if agent["own_rules"] else {}),
            **({"asks_first_in_a_repository_with": agent["repo_files"]} if agent["repo_files"] else {}),
            **({"it_gets": agent["login_env"]} if agent["login_env"] else {}),
            **({"terms": agent["terms"]} if agent["terms"] else {}),
            **({"hides": "a module of this name in your hub is not used: the one ccx ships comes first"}
               if agent.get("hides") else {}),
            "note": "ccx starts this program as you, also to ask for its --version; read-only is its own promise"}
