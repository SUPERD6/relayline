"""May AIs change files in this project? The person is asked once, before the first job that writes there; after a yes that
project is not asked about again. Every way a job starts ends in `delegate.run`, which calls `free`; the ways that can ask or
answer sooner do (`onlyperson.first_change` at a terminal, a plan on a page, `stop` for an AI that is connected or a list). Only the person says
yes: in the Windows Hello window where it is switched on, else at a terminal (`ccx held FOLDER --kind first --ok`) or by
starting a plan on their page that says so. `--approved` and the project's level are no such yes.

Projects in use before ccx asked count as agreed: those where a run that could write is in the ledger when ccx looks for the
first time. A project is a repository with its worktrees; outside git, a folder with what is below it, but of the home folder, a
drive or the folder for temporary files only that folder itself."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from . import holds, printed
from .config import hub_dir
from .gitpaths import worktree_repo
from .jsonfile import atomic_json

KIND = "first"
DAYS = 3                    # as long as the other things only the person decides are listed (onlyperson.DAYS)
PUSHING = ("AIs that change files are told not to push; where it can, ccx also keeps an ordinary `git push` to this project's remotes from working, and it looks "
           "afterwards whether the main branch there moved. That is no wall")
SINCE = "since.json"        # below `_yes`: the earlier runs were looked at


def _yes(hub: Path | None = None) -> Path:
    return (hub or hub_dir()) / "ccx" / "may-change"


def project(cwd: Path | str) -> Path:
    """The folder the person knows: the repository's, not that of a copy ccx made of it."""
    at = Path(worktree_repo(cwd) or cwd).resolve()
    found = holds.repo_dirs(at)
    return found[0] if found else at


def _names(top: Path) -> tuple[Path, ...]:
    """What a yes is kept under. The folder too: it may become a repository only after its first job."""
    found = holds.repo_dirs(top)
    return (found[1], top) if found else (top,)


def _file(name: Path, hub: Path | None = None) -> Path:
    return _yes(hub) / (hashlib.sha256(holds.key_of(name).encode("utf-8", "surrogatepass")).hexdigest()[:24] + ".json")


def agree(cwd: Path | str, how: str = "asked", hub: Path | None = None) -> None:
    """The person said yes, or ccx made this folder itself (`how`)."""
    top = project(cwd)
    for name in _names(top):
        atomic_json(_file(name, hub), {"folder": str(top), "how": how, "at": time.time()})


def agreed(hub: Path | None = None) -> set[str]:
    """The folders somebody said yes for; a file that cannot be read names none."""
    found = set()
    for f in _yes(hub).glob("*.json"):
        with suppress(OSError, ValueError, AttributeError, RecursionError):
            if isinstance(top := json.loads(f.read_text(encoding="utf-8")).get("folder"), str):
                found.add(top)
    return found


def _there(cwd: str) -> bool:
    """Of a folder that is gone, what is above it may be another project. One that cannot be looked at keeps no other from counting."""
    try:
        return Path(worktree_repo(cwd) or cwd).is_dir() and bool(_names(project(cwd)))
    except (OSError, ValueError, RuntimeError):
        return False


def _count_earlier() -> None:
    """Once, before anything is asked: a project that AIs changed before is no new one."""
    if (since := _yes() / SINCE).is_file():
        return
    from . import ledger
    from .config import paths
    with suppress(OSError):         # cannot be read, or not be written: then those are asked about, too
        found = {r["cwd"] for r in ledger.rows(paths()) if not r.get("type") and r.get("mode") == "write" and isinstance(r.get("cwd"), str)}
        for cwd in found:
            if _there(cwd):
                agree(cwd, "in use before ccx asked")
        atomic_json(since, {"at": time.time(), "projects": len(found)})


def _wide(folder: Path) -> bool:
    """Too much lies below it for one yes to cover: the home folder, the one for temporary files, and what they are in."""
    ends = set()
    for end in (Path.home, tempfile.gettempdir, lambda: "/tmp"):
        with suppress(OSError, RuntimeError):
            at = Path(end()).resolve()
            ends |= {holds.key_of(x) for x in (at, *at.parents)}
    return folder.parent == folder or holds.key_of(folder) in ends


def below(cwd: Path | str) -> bool:
    """Does a yes for this folder count for the folders below it, too?"""
    top = project(cwd)
    return len(_names(top)) == 1 and not _wide(top)


def needed(cwd: Path | str) -> bool:
    """Has nobody agreed yet that AIs change files there?"""
    _count_earlier()
    top = project(cwd)
    names = _names(top)
    return not any(_file(x).is_file() for x in (names if len(names) > 1 else (top, *(x for x in top.parents if not _wide(x)))))


def about(why: str) -> bool:
    """Is this reason, as `stop` gave it, about a first change?"""
    return why.startswith("held: ") and f" --kind {KIND} --ok" in why


def stop(cwd: Path | str) -> str:
    """Write down that this waits for the person (`ccx now`, the pages), and say so."""
    top = project(cwd)
    why = "ccx has not let an AI change files in this project before"
    with suppress(OSError):
        holds.hold(KIND, top, look_at=top, names=[], why=why)
    wide = " and the folders below it" if below(top) else ""
    return (f"held: {why} ({holds.plain(str(top))}{wide}), so the person is asked, once for this project; nobody else can say yes. "
            f"If they agree, they type `{line(top)}` in a terminal" + (f". Tell them too: {PUSHING}" if holds.repo_dirs(top) else ""))


def line(top: Path | str) -> str:
    return f'ccx held {printed.folder(top)} --kind {KIND} --ok'


def free(cwd: Path | str, mode: str, own: bool = False) -> None:
    """May a job in this mode start there? `own`: ccx made the folder for this run (Request.own_folder). Raises holds.Held, with what to tell the person: also where they have to look at the
    repository's git settings first (#1656)."""
    holds.free(cwd, "git")
    if mode == "write" and not own and needed(cwd):
        raise holds.Held(stop(cwd))


def window(cwd: Path | str) -> str | None:
    """Ask in the Windows Hello window. None: it is not switched on. "": they agreed. Else why that is no yes."""
    from . import personcheck
    top = str(project(cwd))
    answer, why = personcheck.check("write", ["held", top, "--kind", KIND, "--ok"], top)
    return None if answer == "off" else "" if answer == "ok" else why or answer


def yes_typed(cwd: Path | str) -> bool | None:
    """None: there is nothing to read an answer from, as with NUL on Windows, which looks like a terminal."""
    from .lang import say
    print(say("first_confirm_below" if below(cwd) else "first_confirm", folder=holds.plain(str(project(cwd)))), end="", file=sys.stderr, flush=True)
    answer = sys.stdin.readline()
    return answer.strip().lower() in ("y", "yes") if answer else None


def settle(cwd: Path | str) -> None:
    """The person agreed: remember it, and what waited for it is over."""
    agree(cwd)
    for h in holds.holds(KIND):         # also what waited for a folder below it, or for a copy of it
        with suppress(OSError, RuntimeError, ValueError):
            if h["kind"] == KIND and h["cwd"] and not needed(h["cwd"]):
                holds.drop(h)


def old(h: dict) -> bool:
    """No answer is a no: after so long it is not listed any more (and is again when another job asks)."""
    try:
        return h["kind"] == KIND and time.time() - Path(h["file"]).stat().st_mtime > DAYS * 86400
    except OSError:
        return False
