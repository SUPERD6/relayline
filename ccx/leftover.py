"""What is still there after `ccx uninstall`: the hub with the records and the memory, copies of settings, the `.ccx` folders in
projects, the program. ccx deletes none of it: it is the person's, and much of it cannot be made again. It only says what it is,
where, and how to be rid of it. Read-only; what cannot be looked at is said, and keeps nothing else from being listed."""
from __future__ import annotations

import glob
import os
import sys
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from . import firstchange, holds, howinstalled, ledger, projects
from .config import Paths, claude_home, codex_home, no_hub, user_config, user_config_file
from .gitpaths import SIBLING_WORKTREE_DIR
from .osproc import which
from .sync import plugin_tools, tool_files

HUB_PARTS = {"ccx", "memory", "skills", "mcp", "modules"}       # what ccx makes in a hub, or tells the person to put there
UNREADABLE = (OSError, ValueError, RuntimeError)


def left(p: Paths) -> list[str]:
    """One line each. Never raises: what was removed is removed, whatever is wrong with the rest."""
    lines = []
    for part in (lambda: _hub(p), _settings, lambda: _projects(p), _program):
        try:
            lines += part()
        except UNREADABLE as e:
            lines.append(f"there may be more: not everything could be looked at ({e})")
    return [holds.plain(x) for x in lines]


def _names(folder: Path) -> list[str] | None:
    """None: it is there and cannot be looked at."""
    try:
        return sorted(x.name for x in folder.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        return None


def _few(paths: set[Path]) -> str:
    names = sorted(map(str, paths))
    return ", ".join(names[:holds.SHOWN]) + (f" and {len(names) - holds.SHOWN} more" if len(names) > holds.SHOWN else "")


def _hub(p: Paths) -> Iterator[str]:
    f, hub = user_config_file(), Path(os.path.abspath(p.hub))
    try:
        named = user_config().get("hub")
    except UNREADABLE:
        named = None
    if no_hub(p):                       # `p` is only the default one then
        yield (f"{named or f'the folder {f} names'}: your hub, with the record of every job. ccx cannot reach it now (on a drive that is not "
               f"connected?), so it cannot say what is in it. Keep {f} until you have looked: it says where that folder is")
        if hub.is_dir():
            yield f"{hub}: another folder of this kind, not the one meant. Look what is in it before you delete it"
        return
    if hub.is_dir():
        yield _records(p, hub)
    if f.is_file():
        other = named and Path(os.path.abspath(Path(str(named)).expanduser())) != hub
        yield f"{f}: " + (f"names another hub, {named}, with records of its own; both stay" if other else
                          "says where your hub is. Delete it when that folder is gone")


def _records(p: Paths, hub: Path) -> str:
    jobs, there = _names(p.runs), _names(hub)
    others = [x for x in there or () if x not in HUB_PARTS]
    try:
        shared = there is None or bool(others or p.snapshot_external or p.layout["external_sync"])
    except (OSError, ValueError):
        shared = True
    state = hub / "ccx"
    own = [state / "skill-backups"] if _names(state / "skill-backups") != [] else []
    if not shared:
        here = hub.resolve() / "skills"
        own += [hub / "skills" / x for x in _names(here) or () if (here / x).resolve() == here / x]      # no link
        own += [hub / "modules"] if _names(hub / "modules") != [] else []
    kept = ("the record of " + ("every job" if jobs is None else f"{len(jobs)} job{'' if len(jobs) == 1 else 's'}")
            + " with the copies `ccx undo` needs, and ccx's settings")
    first = f"Skills or modules of your own are in {_few(set(own))}: take out what you want to keep. Then delete" if own else "Delete"
    if shared:
        return (f"{state}: {kept}. {first} that folder if you want none of it; it cannot be brought back. The folder it is in, {hub}, "
                + (f"holds more than ccx's own things ({', '.join(others[:5])}{', ...' if len(others) > 5 else ''})" if others else
                   "may hold more than ccx's own things") + ": do not delete that one whole")
    return (f"{hub}{f' (a link to {hub.resolve()}, where the data is)' if hub.is_symlink() else ''}: {kept}; also the shared memory, and the "
            f"skills and MCP servers listed there. {first} the folder if you want none of it; it cannot be brought back")


def _settings() -> Iterator[str]:
    copies, empty = {}, []
    for f in sorted(tool_files()):
        if n := len(glob.glob(glob.escape(str(f)) + ".ccx-backup-*")):
            copies[f.parent] = copies.get(f.parent, 0) + n
        with suppress(OSError, ValueError):
            if f.read_text(encoding="utf-8").strip() in ("", "{}"):
                empty.append(str(f))
    if copies:
        yield ("copies of your settings from before ccx changed them, with `.ccx-backup-` and the date in their names: "
               + ", ".join(f"{n} in {d}" for d, n in copies.items()) + ". Delete them once your settings are as you want them")
    if empty:
        yield "nothing is in these files now; delete those you did not have before ccx: " + ", ".join(empty)
    if sys.platform == "win32":
        yield "the icon `relayline` on your desktop, if you had `ccx ui --chat --icon` put one there: delete it as any icon"


def _projects(p: Paths) -> Iterator[str]:
    notes, copies = set(), set()
    for folder in _worked_in(p):
        with suppress(*UNREADABLE):
            top = firstchange.project(folder)
            within = [d for d in (folder, *folder.parents) if d.is_relative_to(top)]
            for d in {top, *within} - {Path.home()}:                    # ~/.ccx is no project's
                if (d / ".ccx").is_dir():
                    notes.add(d / ".ccx")
            for place in (top.parent / SIBLING_WORKTREE_DIR / top.name, top / ".ccx" / "worktrees"):
                if _names(place) != []:
                    copies.add(place)
    if copies:
        yield ("separate working copies ccx made for jobs, maybe with work you have not taken over yet. Look first, then `git worktree "
               'remove` them in their project; their branches (`git branch --list "ccx/*"`) stay there until you delete them: ' + _few(copies))
    if notes:
        inside = " (after what is said above: working copies are in some of them)" if any(c.parent in notes for c in copies) else ""
        yield (f"in the projects ccx knows of, its notes, hand-offs and lists, and what an undo moved aside; some of it may be in git. Delete "
               f"those you do not want{inside}, and the lines with `.ccx/` in the `.gitignore` beside them: " + _few(notes))


def _worked_in(p: Paths) -> set[Path]:
    """The folders of the jobs in the ledger, the projects ccx has listed, and those the person let an AI change."""
    found = set()
    with suppress(*UNREADABLE):
        found |= {r.get("cwd") for r in ledger.rows(p)}
    with suppress(*UNREADABLE):
        found |= {e.get("path") for e in projects.load(p).get("projects", []) if isinstance(e, dict)}
    with suppress(*UNREADABLE):
        found |= firstchange.agreed(p.hub)
    return {Path(x) for x in found if x and isinstance(x, str)}


def _program() -> Iterator[str]:
    """The program, last: what is above it may still need it."""
    for tool in sorted(plugin_tools(off=True)):     # both commands seen with Claude Code 2.1.358 and codex-cli 0.180.0
        yield (f"the plugin in {tool}, which brings a ccx of its own: {tool} plugin remove relayline@relayline, then "
               f"{tool} plugin marketplace remove relayline")
    how, clone = howinstalled.undo(), howinstalled.clone()
    if clone and any(clone.is_relative_to((home / "plugins").resolve()) for home in (claude_home(), codex_home())):
        yield "the ccx of your own terminal, if you installed one: this one is the plugin's. `ccx uninstall` there says how to remove it"
    elif how:
        yield (f"the program: {how}" + (f". It runs from {clone}, which stays: delete that folder too once nothing of yours is in it"
                                        if clone else ""))
    else:
        yield (f"the program: it runs from {clone}, nothing is installed. Delete that folder once nothing of yours is in it"
               + (f", and what starts it: {start}" if (start := _starts(clone)) else ""))


def _starts(clone: Path) -> str | None:
    """The `ccx` on the PATH when it is this one: another program may have that name."""
    if not (found := which("ccx")):
        return None
    at = Path(found)
    with suppress(*UNREADABLE):
        if at.resolve().is_relative_to(clone) or at.stat().st_size < 10_000 and str(clone) in at.read_text(encoding="utf-8", errors="replace"):
            return found
    return None
