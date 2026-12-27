"""What is still there after `ccx uninstall`: the hub with the records and the memory, copies of settings, the `.ccx` folders in
projects, the program. ccx deletes none of it: it is the person's, and much of it cannot be made again. It only says what it is,
where, and how to be rid of it. Read-only; what cannot be looked at is left out or named without a number."""
from __future__ import annotations

import glob
import shutil
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from . import firstchange, howinstalled, ledger, projects
from .config import Paths, claude_home, codex_home, user_config_file
from .gitpaths import SIBLING_WORKTREE_DIR
from .sync import plugin_tools, tool_files

HUB_PARTS = {"ccx", "memory", "skills", "mcp", "modules"}       # what ccx makes in a hub, or tells the person to put there


def left(p: Paths) -> list[str]:
    return [*_hub(p), *_settings(), *_projects(p), *_program()]


def _names(folder: Path) -> list[str]:
    try:
        return sorted(x.name for x in folder.iterdir())
    except OSError:
        return []


def _hub(p: Paths) -> Iterator[str]:
    if p.hub.is_dir():
        jobs = len(_names(p.runs))
        own = p.state / "skill-backups"
        first = f" Skill folders of yours that `skills install --replace` put aside are in {own}: take out what you want first." if _names(own) else ""
        kept = f"the record of {jobs} job{'' if jobs == 1 else 's'} with the copies `ccx undo` needs, and ccx's settings"
        others = [x for x in _names(p.hub) if x not in HUB_PARTS]
        try:
            shared = bool(others or p.snapshot_external or p.layout["external_sync"])
        except (OSError, ValueError):
            shared = True
        if shared:
            yield (f"{p.state}: {kept}. Delete that folder if you want none of it; it cannot be brought back. The folder it is in, {p.hub}, "
                   "holds more than ccx's own things" + (f" ({', '.join(others[:5])}{', ...' if len(others) > 5 else ''})" if others else "")
                   + ": do not delete that one whole." + first)
        else:
            yield (f"{p.hub}: {kept}; also the shared memory, and the skills and MCP servers listed there. Delete the folder if you "
                   "want none of it; it cannot be brought back." + first)
    elif user_config_file().is_file():
        yield f"{p.hub}: ccx's folder with its records, which is not there now (on a drive that is not connected?)"
    if (f := user_config_file()).is_file():
        yield f"{f}: says where that folder is. Delete it with it"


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


def _projects(p: Paths) -> Iterator[str]:
    notes, copies = set(), set()
    for folder in _worked_in(p):
        try:
            top = firstchange.project(folder)
            for d in (folder, *folder.parents):
                if d == Path.home() or not (d == top or d.is_relative_to(top)):
                    break                                   # ~/.ccx is no project's
                if (d / ".ccx").is_dir():
                    notes.add(d / ".ccx")
            for place in (top.parent / SIBLING_WORKTREE_DIR / top.name, top / ".ccx" / "worktrees"):
                if _names(place):
                    copies.add(place)
        except (OSError, ValueError, RuntimeError):
            continue
    if notes:
        yield ("in your projects, ccx's notes, hand-offs and lists, and what an undo moved aside; some of it may be in git. Delete those "
               "you do not want, and the lines with `.ccx/` in the `.gitignore` beside them: " + ", ".join(map(str, sorted(notes))))
    if copies:
        yield ("separate working copies ccx made for jobs, maybe with work you have not taken over yet; look first, then "
               "`git worktree remove` them in their project: " + ", ".join(map(str, sorted(copies))))


def _worked_in(p: Paths) -> set[Path]:
    """The folders of the jobs in the ledger, and the projects ccx has listed."""
    found = set()
    with suppress(OSError, ValueError):
        found |= {r["cwd"] for r in ledger.rows(p) if isinstance(r.get("cwd"), str) and r["cwd"]}
    with suppress(OSError, ValueError):
        found |= {e["path"] for e in projects.load(p).get("projects", []) if isinstance(e, dict) and isinstance(e.get("path"), str)}
    return {Path(x) for x in found}


def _program() -> Iterator[str]:
    """The program, last: what is above it may still need it."""
    for tool in sorted(plugin_tools()):         # both commands seen with Claude Code 2.1.358 and codex-cli 0.180.0
        yield (f"the plugin in {tool}, which brings a ccx of its own: {tool} plugin remove relayline@relayline, then "
               f"{tool} plugin marketplace remove relayline")
    how, clone = howinstalled.undo(), howinstalled.clone()
    if clone and any(clone.is_relative_to(home / "plugins") for home in (claude_home(), codex_home())):
        yield "the ccx of your own terminal, if you installed one: this one is the plugin's. `ccx uninstall` there says how to remove it"
    elif how:
        yield f"the program: {how}" + (f". It runs from {clone}, which stays: delete that folder too if you do not want it" if clone else "")
    else:
        yield (f"the program: it runs from {clone}, nothing is installed. Delete that folder"
               + (f", and what starts it: {found}" if (found := shutil.which("ccx")) else ""))
