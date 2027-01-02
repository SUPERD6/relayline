"""`ccx mcp`: connect the AI tools of this machine to the MCP job tools (ccx/mcp_jobs.py), look whether that works, undo it.

What a tool has in its own settings is the only record of a connection: nothing is kept twice, and an entry somebody
took out by hand is simply gone. ccx changes it through that tool's own commands (agents/mcp_entries.py). An entry is
ccx's when it starts this server on this hub's `mcp` folder; every other one is left alone, whatever its name."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import agents, mcp_handoff, nested, synced
from .agents.base import _load
from .agents.mcp_entries import printed
from .config import Paths, hub_away, hub_dir, hub_named
from .handoff_store import DATABASE, Rejected, init, open_db, validate_id
from .mcp_jobs import LONG_WAIT, OURS, SHORT_WAIT
from .plugintag import in_plugin_cache
from .project import git_dirs
from .sync import Plan, comments_above, comments_back, run_mcp

LEVELS = {"look": "see the jobs of this project and leave notes; starts nothing",
          "read": "also start jobs that change no files; each one uses the quota of the AI that does it",
          "write": "also start jobs that change files here; each one uses the quota of the AI that does it"}
LOOK = {"ccx_show", "ccx_note"}
ALL = LOOK | {"ccx_run", "ccx_decide"}


def clients() -> dict:
    """{agent name: its mcp_entries.Client} for every AI tool ccx can connect."""
    return {a.name: _load(a.mcp) for a in agents.all_adapters() if a.mcp}


@dataclass
class Entry:
    """One connection of ccx's own, as it stands in a tool's settings."""
    agent: str
    name: str
    raw: dict
    options: object                   # what its arguments say (mcp_handoff.parser)
    folder: Path | None = None        # for a tool that keeps its entries by folder


class Refused(ValueError):
    """Why nothing was done, in words for the person."""


def state_dir(p: Paths) -> Path:
    return p.state / "mcp"


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _options(entry: dict):
    """The options of an entry that starts mcp_handoff.py with `serve --jobs`, or None."""
    args = entry.get("args")
    if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
        return None
    at = next((i for i, x in enumerate(args) if re.split(r"[/\\]", x)[-1] == "mcp_handoff.py"), None)
    if at is None:
        return None
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            got = mcp_handoff.parser().parse_args(args[at + 1:])
    except SystemExit:
        return None
    return got if got.command == "serve" and got.jobs else None


def ours(p: Paths, agent: str) -> list[Entry]:
    """Every connection ccx made in this tool, of any project. Raises ValueError when its settings cannot be read."""
    out = []
    client = clients()[agent]
    for folder, name, raw in client.entries():
        if client.per_project and folder is None:
            continue                                     # ccx only makes them for one folder there
        o = _options(raw)
        if o and o.actor == agent and _same(o.state, state_dir(p).resolve()):
            out.append(Entry(agent, name, raw, o, folder))
    return out


def project_of(folder: Path | None = None) -> tuple[Path, str | None]:
    """The folder that is connected, and a word on it when it is not the one asked for."""
    asked = (folder or Path.cwd()).expanduser()
    if not asked.is_dir():
        raise Refused(f"{asked} is not a folder")
    git = git_dirs(asked)
    if git.common and git.own != git.common and git.common.name == ".git":
        main = git.common.parent.resolve()
        return main, f"{asked.resolve()} is a git worktree of {main}: connecting that one"
    return (git.top or asked).resolve(), None


def room_of(project: Path) -> str:
    """Names the project in the entry: readable, and another one for another folder of the same name."""
    slug = re.sub(r"[^a-z0-9]+", "-", project.name.lower()).strip("-")[:16].strip("-") or "project"
    if not slug[0].isalpha():
        slug = "p-" + slug[:14].strip("-")
    return f"{slug}-{hashlib.sha256(os.path.normcase(project).encode()).hexdigest()[:6]}"


def _name(agent: str, room: str) -> str:
    return "ccx" if clients()[agent].per_project else f"ccx-{room}"


def _find(p: Paths, agent: str, room: str) -> Entry | None:
    # by the room alone, which names the folder: Claude Code files a worktree of a bare repository under another one
    return next((e for e in ours(p, agent) if e.options.room == room), None)


def passing_copy(pkg: Path | None = None) -> str | None:
    """Why an entry must not name this copy of ccx: it goes away by itself. None for an installed one."""
    pkg = pkg or Path(__file__).resolve().parent
    parts = [x.lower() for x in pkg.parts]
    if in_plugin_cache(pkg):
        return "this ccx is the copy inside a plugin, which the next plugin update replaces"
    if any(re.fullmatch(r"archive-v\d+", x) for x in parts) or "pipx" in parts and "venvs" not in parts:
        return "this ccx runs from a temporary copy (uvx or `pipx run`), which is deleted later"
    return None


def _fit(p: Paths, project: Path, max_usd) -> None:
    """Refuse where no connection may be made from, or for."""
    if why := nested.inside_job(p, lasting=True):
        raise Refused(f"not from here: {why}. The person, or the AI they talk to, connects ccx")
    if why := passing_copy():
        raise Refused(f"{why}. Install ccx first (docs/install.md), then run this again")
    if why := hub_away(p):
        raise Refused(why)
    if max_usd is not None and not 0 < max_usd < 1000:
        raise Refused("--max-usd goes from above 0 to below 1000")
    if state_dir(p).resolve().is_relative_to(project):
        raise Refused(f"ccx's own data lies inside {project}, so that folder is too wide for one project: run this in "
                      "the folder of the project, or name it with --project")


def _room(p: Paths, project: Path, members: list[str]) -> str:
    """The project's room in ccx's own records, with these programs let in."""
    room = room_of(project)
    try:
        init(state_dir(p), room, project, members, grow=True)
    except (Rejected, sqlite3.Error, OSError) as e:
        raise Refused(f"ccx cannot keep its records in {state_dir(p)} ({e})") from e
    return room


def _lost(p: Paths, project: Path) -> bool:
    """Are ccx's own records of this project not there? Entries can outlive them: a backup of ccx does not hold them."""
    db = None
    try:
        if not (state_dir(p) / DATABASE).is_file():
            return True
        db = open_db(state_dir(p), "ro")
        return not db.execute("SELECT 1 FROM rooms WHERE room=?", (room_of(project),)).fetchone()
    except (sqlite3.Error, OSError):                     # there, and unreadable: the server's own words say it
        return False
    finally:
        if db:
            db.close()


def _wanted(p: Paths, agent: str, room: str, old: Entry | None, jobs, checks, max_usd) -> dict:
    """The entry as it should be: what was asked for now, else what it says already, else the careful defaults."""
    had = old.options if old else None
    argv = ["serve", "--state", str(state_dir(p)), "--room", room, "--actor", agent, "--jobs", jobs or (had.jobs if had else "look")]
    args = mcp_handoff.parser().parse_args(argv)
    args.max_usd = max_usd if max_usd is not None else had.max_usd if had else args.max_usd
    args.check = list(dict(checks or (had.check if had else ())).items())
    args.rules_ok = bool(had and had.rules_ok)           # only the person adds it, by hand; kept, never offered
    args.tasks = bool(had and had.tasks)                 # added by hand as long as it is experimental; kept
    # a long wait only where the tool needs nothing extra for it: `mcp add` cannot write a time limit of its own
    usual = LONG_WAIT if agent in agents.NAMES and agents.get(agent).long_wait == {} else SHORT_WAIT
    for args.wait_limit in ([had.wait_limit] if had and had.wait_limit is not None else []) + [usual]:
        entry = {"command": sys.executable, "args": mcp_handoff.entry_args(args)}
        if hub_named():                    # Codex hands a server only what its entry names
            entry["env"] = {"CCX_HUB": str(hub_dir().resolve())}
        if old and _equal(old.raw, entry):               # nothing to write: a time limit set by hand stays as well
            break
    return entry


def _equal(raw: dict, want: dict) -> bool:
    return (raw.get("command"), raw.get("args"), raw.get("env") or {}) == (want["command"], want["args"], want.get("env", {}))


def _off(raw: dict) -> bool:
    return raw.get("disabled") is True or raw.get("enabled") is False


def _extra(raw: dict) -> list[str]:
    """What the person added to an entry of ccx's by hand."""
    return sorted(set(raw) - {"command", "args", "env", "type", "disabled", "enabled"})


def _not_from_ccx(e: Entry, noted: dict) -> list[str]:
    """What an entry says that ccx may not have put there; nothing when it is word for word what ccx noted."""
    o = e.options
    if synced.mark(["mcp", e.raw]) in noted:
        return []
    found = [*_extra(e.raw), *sorted(set(e.raw.get("env") or {}) - {"CCX_HUB"}), *(["--tasks"] if o.tasks else []),
            *(["--rules-ok"] if o.rules_ok else []), *(["--write"] if o.write else []),
            *([f"--wait-limit {o.wait_limit}"] if o.wait_limit not in (None, LONG_WAIT, SHORT_WAIT) else []),
            *([f"--max-usd {o.max_usd:g}"] if o.max_usd is not None else []), *(f"--check {name}={command}" for name, command in o.check),
            *([f"the program {e.raw.get('command')}"] if e.raw.get("command") != sys.executable else []),
            *(["that it is switched off"] if _off(e.raw) else [])]
    return found or ["something in it that is not as ccx noted it, unless an older ccx wrote it"]


def _run(agent: str, args: list[str], cwd: Path, name: str) -> None:
    """Its own command, on the server `name`. Codex takes the person's comments above an entry along with it: put back."""
    f = clients()[agent].file()
    above = comments_above(f, name) if f.suffix == ".toml" else ("", "")
    try:
        run_mcp([*agents.bin_argv(agent), *args], f"{agents.get(agent).command or agent} {' '.join(args[:2])} ...", cwd)
    finally:
        try:
            comments_back(f, above)
        except (OSError, ValueError) as e:
            raise RuntimeError(f"your comments above {name} in {f} went with it and could not be put back ({e})") from e


def _known(only: list[str] | None) -> list[str]:
    known = clients()
    if bad := [n for n in only or () if n not in known]:
        raise Refused(f"ccx cannot connect {', '.join(bad)} by itself; it can: {', '.join(known)}. For "
                      f"another program: ccx mcp config {bad[0]}")
    return only or list(known)


def _not_here(agent: str) -> str:
    """Why its own command cannot be run. A mistyped CCX_<NAME>_BIN is named: the tool may well be installed (#1586)."""
    return f"not found ({agents.get_it(agent)})" if agents.wrong_bin(agent) else "not installed"


def chosen(only: list[str] | None) -> list[str]:
    known = _known(only)
    if only:
        if gone := [n for n in only if not agents.find_bin(n)]:
            raise Refused("; ".join(f"{n} is {_not_here(n)}" for n in gone))
        return only
    return [n for n in known if agents.find_bin(n)]


def add(p: Paths, project: Path, only: list[str] | None = None, *, jobs: str | None = None, checks=(),
        max_usd: float | None = None, apply: bool = False) -> Plan:
    """Connect. Without `apply` it only says what would change."""
    _fit(p, project, max_usd)
    names = chosen(only)
    wrong = [f"{agents.get(n).display()} is {_not_here(n)}" for n in clients() if not only and agents.wrong_bin(n)]
    if not names:
        raise Refused(f"none of the AI tools ccx can connect is installed here ({', '.join(clients())})"
                      + "".join(f"; {x}" for x in wrong))
    room, plan = room_of(project), Changes(apply=apply)
    plan.warnings += [f"{x}; nothing was changed there" for x in wrong]
    lost = _lost(p, project)
    if apply:                                            # also when the entries are right already: this file may be gone
        _room(p, project, list(clients()))
    for agent in names:
        client, label = clients()[agent], agents.get(agent).display()
        try:
            old, there = _find(p, agent, room), client.entries()
        except ValueError as e:
            plan.warnings.append(f"{label}: {e}; left alone")
            continue
        if old and lost:
            lost = False                                 # said once
            plan.do(f"make ccx's own records of this project anew in {state_dir(p)}: they are missing", lambda: None)
        name = old.name if old else _name(agent, room)
        if not old and any(n == name and (w is None or _same(w, project)) for w, n, _ in there):
            plan.warnings.append(f"{label}: it already has an MCP server named {name} that ccx did not make here; left alone")
            continue
        want = _wanted(p, agent, room, old, jobs, checks, max_usd)
        if old and _equal(old.raw, want):
            continue
        extra = _extra(old.raw) if old else []
        if (off := bool(old) and _off(old.raw)) or extra:       # by the person: what they turned off, or allow, is theirs
            theirs = " and ".join([*(["is switched off there"] if off else []), *(
                [f"has what was added to it by hand ({', '.join(extra)})"] if extra else [])])
            if not jobs:
                plan.warnings.append(f"{label}: this connection {theirs}, which writing it anew undoes; left alone. To write it anew all "
                                     "the same, say how far it may go: --jobs look, read or write")
                continue
            plan.notes.append(f"{label}: this connection {theirs}; written anew, that is undone")

        def write(agent=agent, client=client, name=name, old=old, want=want):
            if not old or client.replaces:               # when this fails, what was there is there still
                return _run(agent, client.add(name, want), project, name)
            _run(agent, client.remove(name), project, name)
            try:
                _run(agent, client.add(name, want), project, name)
            except RuntimeError as e:                    # its own command took the new one badly: the old one again
                try:
                    _run(agent, client.add(name, old.raw), project, name)
                except RuntimeError as again:
                    raise RuntimeError(f"{e}. The old connection is gone as well ({again}). Look at {client.file()}, then "
                                       "run `ccx mcp add --apply` again") from again
                raise
        o = _options(want)
        does = f"--jobs {o.jobs}{' --tasks' if o.tasks else ''}{' --rules-ok' if o.rules_ok else ''}"
        try:
            plan.do(f"{label}: {'change' if old else 'add'} the MCP server {name} in {client.file()}, {does} ("
                    + ("only in this folder" if client.per_project else
                       "every conversation there sees it, in any folder; it works on this project only") + ")", write)
            with contextlib.suppress(ValueError):                # not to be read just now: not noted, an old copy of it stays
                new = _find(p, agent, room) if apply and not o.tasks and not o.rules_ok else None
                if new and not _off(new.raw) and all(want.get(k) == v or k not in want and (k == "type" or not v) for k, v in new.raw.items()):     # as the tool wrote it down
                    synced.note_parts(p, ["mcp", new.raw])
            plan.levels.add(o.jobs)
            plan.wrote.add(agent)
        except RuntimeError as e:
            plan.actions.pop()
            plan.warnings.append(f"{label}: {'the change failed' if old else 'not connected'}: {e}")
    return plan


def by_hand(p: Paths, project: Path, name: str, *, jobs: str | None = None, checks=(),
            max_usd: float | None = None) -> tuple[dict, str]:
    """(the entry another program needs, what it did when it was started once). ccx writes into nobody's settings here."""
    _fit(p, project, max_usd)
    if name in clients():
        raise Refused(f"ccx connects {agents.get(name).display()} itself: ccx mcp add --only {name} --apply")
    try:
        validate_id(name)
        if name in OURS:
            raise Rejected("taken")
    except Rejected as e:
        raise Refused(f"{name!r} cannot be a name here: small letters, digits and -, such as cursor or my-app; {', '.join(OURS)} are "
                      "taken") from e
    room = _room(p, project, [*clients(), name])
    want = _wanted(p, name, room, None, jobs, checks, max_usd)
    return printed(name, f"ccx-{room}", want), _works(want, project, _options(want).jobs)


@dataclass
class Changes(Plan):
    levels: set = field(default_factory=set)             # of the entries it writes, to say what they mean
    wrote: set = field(default_factory=set)              # the tools it wrote one in
    notes: list[str] = field(default_factory=list)       # left behind and harmless: said, no failure


def remove(p: Paths, project: Path | None, only: list[str] | None = None, *, apply: bool = False) -> Plan:
    """Take ccx's own entries out: of one project, or of all when `project` is None. The hub's records stay. One that a
    tool does not let go of is a warning: the others, and what `ccx uninstall` does after this, go on."""
    plan, known, noted = Changes(apply=apply), clients(), synced.record(p)[0]["parts"]
    for agent in _known(only):
        client, label = known[agent], agents.get(agent).display()
        try:
            found = ours(p, agent)
        except ValueError as e:
            plan.warnings.append(f"{label}: {e}; look there yourself for a server named ccx")
            continue
        for e in found:
            if project and e.options.room != room_of(project):
                continue
            where = f" for {e.folder}" if e.folder else ""
            if not agents.find_bin(agent):
                plan.warnings.append(f"{label} is {_not_here(agent)}, so its own command cannot remove the MCP server {e.name}"
                                     f"{where}; it stays in {client.file()}")
            elif e.folder and not e.folder.is_dir():
                plan.notes.append(f"{label}: the folder {e.folder} is not there, so its command cannot remove the MCP server "
                                  f"{e.name} of it; the entry stays in {client.file()}. It does nothing while the folder is "
                                  "gone; if it is on a drive that comes back, connect the drive and run this again")
            else:
                if extra := _not_from_ccx(e, noted):
                    plan.notes.append(f"{label}: what you may have added or changed by hand in the MCP server {e.name}{where} goes with it: {', '.join(extra)}")
                try:
                    plan.do(f"{label}: remove the MCP server {e.name}{where} from {client.file()}",
                            lambda agent=agent, client=client, e=e: _run(agent, client.remove(e.name), e.folder or Path.cwd(), e.name))
                except RuntimeError as why:
                    plan.actions.pop()
                    plan.warnings.append(f"{label}: the MCP server {e.name}{where} is still in {client.file()}: {why}")
    return plan


def try_entry(raw: dict, cwd: Path, seconds: float = 30) -> tuple[set[str], str]:
    """Start the server just as the entry says, ask which tools it has, end it. No model is asked and no job started.
    -> (their names, what it says about itself). Raises Refused with the reason when it does not answer."""
    more = raw.get("env") or {}
    if not isinstance(raw.get("command"), str) or not isinstance(more, dict) or not all(isinstance(v, str) for v in more.values()):
        raise Refused("its entry is damaged; `ccx mcp add --apply` writes it anew")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CCX_")} | more
    ask = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                                        "clientInfo": {"name": "ccx-mcp-status", "version": "1"}}},
           {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"}]
    try:
        proc = subprocess.Popen([raw["command"], *raw["args"]], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError) as e:
        raise Refused(f"its program does not start ({type(e).__name__}): {raw.get('command')}") from e
    lines, errors = queue.Queue(), []

    def out():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)
    threading.Thread(target=out, daemon=True).start()
    err = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
    err.start()
    got, until = {}, time.monotonic() + seconds
    try:
        with contextlib.suppress(OSError):                 # it ended at once: its last words are read below
            for m in ask:
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n")
            proc.stdin.flush()
        while 2 not in got:
            line = lines.get(timeout=max(0.01, until - time.monotonic()))
            if line is None:
                err.join(2)
                said = b"".join(errors).decode("utf-8", "replace").split("\n")
                raise Refused("it ended at once: " + (next((x.strip() for x in reversed(said) if x.strip()), "no message")))
            with contextlib.suppress(ValueError, AttributeError):
                msg = json.loads(line)
                got[msg.get("id")] = msg.get("result") or {}
        return {t["name"] for t in got[2].get("tools", [])}, str(got.get(1, {}).get("instructions", ""))
    except queue.Empty:
        raise Refused(f"no answer within {seconds:.0f} seconds") from None
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _works(raw: dict, project: Path, level: str) -> str:
    """Which tools it offers when it is started; Refused with the reason when they are not those of this level."""
    tools, says = try_entry(raw, project)
    if tools != (LOOK if level == "look" else ALL):
        held = re.search(r"No jobs can be started from here: .*", says)
        raise Refused(held[0] if held else f"it offers {', '.join(sorted(tools)) or 'no tools'}")
    return f"works, {len(tools)} tools ({', '.join(sorted(tools))}), --jobs {level}"


def status(p: Paths, project: Path, only: list[str] | None = None, *, written: set = frozenset()) -> tuple[list[str], bool]:
    """(lines for the person, is every connection of this project working?). Each one is started and asked. `written`:
    the tools whose own command just said it was added: one that is not there is a fault then."""
    lines, fine, room = [], True, room_of(project)
    for agent in _known(only):
        label = agents.get(agent).display()
        try:
            e = _find(p, agent, room)
            others = sum(1 for x in ours(p, agent) if x.options.room != room)
        except ValueError as why:
            lines.append(f"{label}: unknown, {why}")
            fine = False
            continue
        more = f" ({others} other project{'s' if others > 1 else ''} connected)" if others else ""
        if not e:
            lines.append(f"{label}: not connected{'' if agents.find_bin(agent) else ', ' + _not_here(agent)}{more}"
                         + (f". Its command said it was added, and it is not in {clients()[agent].file()}" if agent in written else ""))
            fine = fine and agent not in written
            continue
        level = e.options.jobs
        try:
            if _off(e.raw):
                raise Refused(f"it is switched off in {clients()[agent].file()}")
            lines.append(f"{label}: {_works(e.raw, project, level)}{more}")
        except Refused as why:
            fine = False
            lines.append(f"{label}: connected with --jobs {level}, but {why}{more}" + (
                ". ccx's own records of this project are missing: `ccx mcp add --apply` makes them anew" if _lost(p, project) else ""))
    return lines, fine
