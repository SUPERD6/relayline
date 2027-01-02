"""What is still there after `ccx uninstall`: the hub with the records and the memory, copies of settings that hold something the
settings do not hold now, the `.ccx` folders in projects, the program. ccx deletes none of it: it is the person's, and much of it cannot
be made again. It only says what it is, where, and how to be rid of it. Read-only; what cannot be looked at is said, and keeps
nothing else from being listed."""
from __future__ import annotations

import glob
import os
import re
import shlex
import sys
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from . import archive, firstchange, holds, howinstalled, ledger, projects, runners, stop
from .config import Paths, claude_home, codex_home, hub_named, no_hub, user_config, user_config_file
from .gitpaths import PROJECT_NOTE, SIBLING_WORKTREE_DIR, is_link_or_reparse
from .printed import branch_run
from .osproc import which
from .sync import plugin_tools, tool_files

HUB_PARTS = {"ccx", "memory", "skills", "mcp", "modules"}       # what ccx makes in a hub, or tells the person to put there
MEMORY = re.compile(r"MEMORY\.md|scenes\.md|journal(\.archive|-meta)?\.jsonl(\.\d+\.tmp)?")      # what ccx writes in hub/memory
MADE_BY_THE_SYSTEM = {".DS_Store", "Thumbs.db", "desktop.ini"}
UNREADABLE = (OSError, ValueError, RuntimeError)


def left(p: Paths, checked: bool = True) -> list[str]:
    """One line each. `checked`: ccx's own look at the AI tools is not at work. Never raises: what was removed is removed,
    whatever is wrong with the rest."""
    lines = [] if checked else ["ccx still looks whether your AI tools work with it. Wait some minutes before you delete anything named below"]
    for part in (lambda: _at_work(p), _conversations, _dsh, lambda: _hub(p), _settings, lambda: _projects(p), _program):
        try:
            lines += part()
        except Exception as e:                      # also a damaged record with a list where a name should be
            lines.append(f"there may be more: not everything could be looked at ({e})")
    return [holds.plain(x) for x in lines]


def _at_work(p: Paths) -> Iterator[str]:
    """What still writes in the hub: first, for it makes again what the person deletes."""
    jobs = [f.parent.name for f in ledger.record_files(p) for rec in [ledger.look_record(f, 0)[0]]
            if rec and rec.get("state") == "running" and (runners.ccx_alive(rec) or runners.starting(rec))]
    if jobs:
        yield f"at work now: {holds.listed(jobs)}. Let it end, or `ccx stop` with that name, before you delete anything named below"
    if lists := stop.queue_runners(p):
        yield (f"lists (`ccx q`) at work now: {', '.join(f'{x} in {at}' for x, at in lists.items())}. Let them end, or `ccx stop` with that "
               "name, before you delete anything named below")


def _conversations() -> Iterator[str]:
    """Before the hub: `ccx archive --restore` needs its record."""
    at, live, there, old = archive.shelf(), claude_home() / "projects", archive.shelved(), archive.kept_originals()
    if there is None:
        yield f"{at}: conversations of jobs Claude Code did, which ccx moved out of its list; not all of it can be looked at now"
    elif n := sum(x.suffix == ".jsonl" for x in there):
        yield (f"{at}: {n} conversation{'' if n == 1 else 's'} of jobs Claude Code did, which ccx moved out of its list. To have one back, `ccx archive "
               f"--restore` with the name of its job, before you delete the hub or the program; later, move its file by hand into the folder "
               f"of the same name in {live} (make that folder if it is gone). Delete {at} if you want none of them")
    elif more := set(there) - set(old):
        yield f"{at}: no conversations any more, but something else: {_all(more)}. Look at it, then delete that folder"
    if old:
        yield (f"conversations from which ccx made a copy when it moved them; they may say more than the copy if something was still writing in them. "
               f"Look, then delete them: {_all(set(old))}")


def _dsh() -> Iterator[str]:
    copy, waiting = archive.dsh_left()
    if waiting:
        yield (f"{waiting}: conversations ccx wanted to hide or show in the DeepSeek app, and could not write down there yet. Without ccx it does "
               "nothing: delete it, and hide or show them in the app itself")
    if copy:
        yield f"{copy}: the DeepSeek app's own file as it was before ccx last changed its list of hidden conversations. Delete it once the app is as you want it"


def _names(folder: Path) -> list[str] | None:
    """None: it is there and cannot be looked at."""
    try:
        return sorted(x.name for x in folder.iterdir() if x.name not in MADE_BY_THE_SYSTEM)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        return None


def _all(paths: set[Path]) -> str:
    """Every one: the hub is the only place that knows them, and it may go first."""
    return ", ".join(sorted(map(str, paths)))


def _hub(p: Paths) -> Iterator[str]:
    f, hub = user_config_file(), Path(os.path.abspath(p.hub))
    try:
        named = user_config().get("hub")
    except UNREADABLE:
        named = None
    at = Path(os.path.abspath(Path(named).expanduser())) if named and isinstance(named, str) else None
    same = at is not None and at.resolve() == hub.resolve()
    away = "ccx cannot reach it now (on a drive that is not connected?), so it cannot say what is in it"
    keep = "until you have looked: it says where that folder is"
    if no_hub(p) and not (same and hub.is_dir()):                           # `p` is only the default one then
        if at:
            yield f"{at}: your hub, with the record of every job" + ("" if at.is_dir() else f". {away}") + f". Keep {f} {keep}"
        else:
            yield (f"your hub, the folder with the record of every job: {f} says where it is, and ccx cannot read that file. Look in it "
                   "before you delete anything")
        if hub.is_dir():
            yield f"{hub}: " + ("another folder of this kind, not the one meant" if at else "it may be that hub") + ". Look what is in it before you delete it"
        return
    pointer = None
    if hub.is_dir():
        yield _records(p, hub)
    elif hub_named():
        yield f"{hub}: the hub that CCX_HUB names, with the record of every job, if it was not deleted. {away}"
    if f.is_file():
        if at and not same:
            yield f"{f}: names another hub, {named}, with records of its own; both stay"
        elif at and not hub.is_dir():
            yield f"{f}: keep it {keep}"
        elif at:
            yield f"{f}: says where your hub is. Delete it when that folder is gone, and {f.parent} too if nothing else is in it"
            pointer = f
        else:
            yield f"{f}: ccx cannot read a hub from it. It may name another one, with records of its own: look in it before you delete it"
    if hub.is_dir() and not is_link_or_reparse(hub) and not _shared(p, hub) and not _own(hub):
        yield from _in_one_command(hub, pointer)


def _in_one_command(hub: Path, pointer: Path | None) -> Iterator[str]:
    """For the person to type once they want none of it; not where a name could not be typed as it is shown. On Windows `rmdir`:
    it takes a link in there away, where PowerShell's own command may empty the folder the link leads to. The file that says where
    the hub is goes only when the hub is gone."""
    names = [str(x) for x in (hub, pointer) if x]
    if sys.platform == "win32":
        line = f'cmd /c rmdir /s /q "{hub}"'
        if pointer:                 # only once it was there and is gone: it may be on a drive that is not connected
            line = f'if (Test-Path "{hub}") {{ {line}; if (-not (Test-Path "{hub}")) {{ del "{pointer}" }} }}'
        safe = all(re.fullmatch(r"[\w .:\\-]+", x) for x in names)
    else:
        at, *more = map(shlex.quote, names)
        line = f"[ -d {at} ] && rm -rf -- {at} && rm -f -- {more[0]}" if more else f"rm -rf -- {at}"
        safe = holds.plain(line) == line
    if safe:
        yield (f"{'both' if pointer else 'that folder'} in one command{', in PowerShell' if sys.platform == 'win32' else ''}, once you want none of "
               f"your records, the shared memory, ccx's settings and its list of MCP servers (they cannot be brought back; close `ccx ui` "
               f"and your conversations with the AI tools first): {line}")


def _shared(p: Paths, hub: Path) -> bool:
    """Is there more in the hub than ccx's own things, or may there be?"""
    there = _names(hub)
    try:
        return there is None or bool(set(there) - HUB_PARTS or p.snapshot_external or p.layout["external_sync"])
    except (OSError, ValueError):
        return True


def _own(hub: Path) -> set[Path]:
    """Skills, modules, programs and notes of the person's own in the hub."""
    aside, here = hub / "ccx" / "skill-backups", hub.resolve() / "skills"
    return ({x for x in (aside, hub / "modules", *([hub / "skills"] if _names(here) is None else [])) if _names(x) != []}
            | {hub / "mcp" / x for x in _names(hub / "mcp") or () if not x.startswith("servers.json")}
            | {hub / "memory" / x for x in _names(hub / "memory") or () if not MEMORY.fullmatch(x)}
            | {hub / "skills" / x for x in _names(here) or () if (here / x).resolve() == here / x})      # no link


def _records(p: Paths, hub: Path) -> str:
    jobs, state, shared = _names(p.runs), hub / "ccx", _shared(p, hub)
    others = [x for x in _names(hub) or () if x not in HUB_PARTS]
    own = _own(hub) if not shared else {x for x in _own(hub) if x.is_relative_to(state)}
    kept = ("the record of " + ("every job" if jobs is None else f"{len(jobs)} job{'' if len(jobs) == 1 else 's'}")
            + " with the copies `ccx undo` needs, and ccx's settings")
    first = f"Skills, modules or other things of your own are in {_all(own)}: take out what you want to keep. Then delete" if own else "Delete"
    if shared:
        return (f"{state}: {kept}. {first} that folder if you want none of it, with your conversations with the AI tools closed; it cannot be brought back. The folder it is in, {hub}, "
                + (f"holds more than ccx's own things ({', '.join(others[:5])}{', ...' if len(others) > 5 else ''})" if others else
                   "may hold more than ccx's own things") + ": do not delete that one whole")
    return (f"{hub}{f' (a link to {hub.resolve()}, where the data is)' if is_link_or_reparse(hub) else ''}: {kept}; also the shared memory, and the "
            f"skills and MCP servers listed there. {first} the folder if you want none of it, with your conversations with the AI tools closed; it cannot be brought back")


def _settings() -> Iterator[str]:
    copies, empty = {}, []
    for f in sorted(tool_files()):
        if n := len(glob.glob(glob.escape(str(f)) + ".ccx-backup-*")):
            copies[f.parent] = copies.get(f.parent, 0) + n
        with suppress(OSError, ValueError):
            if f.read_text(encoding="utf-8").strip() in ("", "{}"):
                empty.append(str(f))
    if copies:
        yield ("copies ccx made of your settings before it changed them, which may hold something the settings do not hold now, with "
               "`.ccx-backup-` and the date in their names: "
               + ", ".join(f"{n} in {d}" for d, n in copies.items()) + ". Delete them once your settings are as you want them")
    if empty:
        yield "nothing is in these files now; delete those you did not have before ccx: " + ", ".join(empty)
    if sys.platform == "win32":
        yield "the icon `relayline` on your desktop, if you had `ccx ui --icon` put one there: delete it as any icon"


def _projects(p: Paths) -> Iterator[str]:
    notes, copies, branches = set(), set(), set()
    worked_in, unread = _worked_in(p)
    for folder in worked_in:
        with suppress(*UNREADABLE):
            top = firstchange.project(folder)
            within = [d for d in (folder, *folder.parents) if d.is_relative_to(top)]
            for d in {top, *within} - {Path.home()}:                    # ~/.ccx is no project's
                if (d / ".ccx").is_dir():
                    notes.add(d / ".ccx")
            for place in (top.parent / SIBLING_WORKTREE_DIR / top.name, top / ".ccx" / "worktrees"):
                if _names(place) != []:
                    copies.add(place)
            for place in folder.parents:                             # in the folder that worktree.location names, or named
                if place.parent.name == SIBLING_WORKTREE_DIR and (
                        _names(place) not in ([], [PROJECT_NOTE])
                        or re.search(r"-[0-9a-f]{8}\Z", place.name) and not place.parent.parent.is_dir()):         # its drive is not there now
                    copies.add(place)
            if _branches(holds.follow(top / ".git")[0]):
                branches.add(top)
    if copies:
        yield ("separate working copies ccx made for jobs, maybe with work you have not taken over yet. Look first, then `git worktree "
               "remove` them in their project: " + _all(copies))
    if branches:
        yield ('branches `ccx/...` that ccx made for jobs with a working copy of their own, maybe with work you have not taken over yet. Look '
               'first (`git branch --list "ccx/*"`, or with what you had them start with), then `git branch -D NAME` deletes one, in: '
               + _all(branches))
    if notes:
        inside = " (after what is said above: working copies are in some of them)" if any(c.parent in notes for c in copies) else ""
        yield (f"in the projects ccx knows of, its notes, hand-offs and lists, and what an undo moved aside; some of it may be in git. Delete "
               f"those you do not want{inside}, and the lines with `.ccx/` in the `.gitignore` beside them: " + _all(notes))
    if unread:
        yield f"there may be projects ccx cannot name now: {'; '.join(unread)}"


def _branches(git: Path) -> bool:
    """Has the project branches ccx made for a run? Read from git's files: no program is started for this."""
    heads = git / "refs" / "heads"
    if _names(heads / "ccx") or any(branch_run(f.relative_to(heads).as_posix()) for f in heads.rglob("*-*-*")):
        return True
    with suppress(*UNREADABLE):
        said = (git / "packed-refs").read_text(encoding="utf-8", errors="replace")
        return any(branch_run(line.partition(" refs/heads/")[2]) for line in said.splitlines())
    return False


def _worked_in(p: Paths) -> tuple[set[Path], list[str]]:
    """The folders of the jobs in the ledger, the projects ccx has listed, and those the person let an AI change; what could not be read."""
    found, unread = set(), []
    for source in (lambda: (r.get("cwd") for r in ledger.rows(p)),
                   lambda: (e.get("path") for e in projects.load(p).get("projects", []) if isinstance(e, dict)),
                   lambda: firstchange.agreed(p.hub)):
        try:
            found |= {x for x in source() if x and isinstance(x, str)}
        except FileNotFoundError:
            continue
        except UNREADABLE as e:
            unread.append(str(e))
    return {Path(x) for x in found}, unread


def _program() -> Iterator[str]:
    """The program, last: what is above it may still need it."""
    for tool in sorted(plugin_tools(off=True)):     # both commands seen with Claude Code 2.1.358 and codex-cli 0.180.0
        yield (f"the plugin in {tool}, which brings a ccx of its own: {tool} plugin remove relayline@relayline, then "
               f"{tool} plugin marketplace remove relayline")
    how, clone = howinstalled.undo(), howinstalled.clone()
    env = Path(sys.prefix) if how and sys.prefix != sys.base_prefix else None         # not one this ccx is not installed in
    start = ", ".join(_starts([x for x in (env, clone) if x]))
    if clone and any(clone.is_relative_to((home / "plugins").resolve()) for home in (claude_home(), codex_home())):
        yield "the ccx of your own terminal, if you installed one: this one is the plugin's. `ccx uninstall` there says how to remove it"
    elif how:
        yield (f"the program: {how}" + (f". It runs from {clone}, which stays: delete that folder too once nothing of yours is in it"
                                        if clone else "")
               + (f". Delete also what starts it, which works no longer then: {start}" if start and how.startswith("python") else ""))
    else:
        yield (f"the program: it runs from {clone}, nothing is installed. Delete that folder once nothing of yours is in it"
               + (f", and what starts it: {start}" if start else ""))


def _starts(tops: list[Path]) -> list[str]:
    """Each `ccx` outside these folders that starts the one in them: a link or a small script the person put on the PATH, or in the
    usual place for one when this terminal does not look there. Another program may have that name. pipx and uv take their own away."""
    tops, found = [Path(os.path.abspath(x)) for x in tops], []
    usual = str(Path.home() / ".local" / "bin")
    for folder in dict.fromkeys([*os.environ.get("PATH", "").split(os.pathsep), usual]):
        if not folder or not (at := which("ccx", path=folder)):
            continue
        with suppress(*UNREADABLE):
            at = Path(os.path.abspath(at))
            if str(at) in found or any(at.is_relative_to(x) for t in tops for x in (t, t.resolve())):
                continue
            text = at.read_text(encoding="utf-8", errors="replace") if at.stat().st_size < 10_000 else ""
            text = os.path.normcase(os.path.expandvars(text))                         # "$HOME/...", "%USERPROFILE%\..."
            if any(at.resolve().is_relative_to(t.resolve()) for t in tops) or any(os.path.normcase(f"{t}{os.sep}") in text for t in tops):
                found.append(str(at))
    return found
