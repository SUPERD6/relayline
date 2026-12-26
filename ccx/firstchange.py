"""May AIs change files in this project? The person is asked once, before the first job that writes there; after a yes that
project is not asked about again. Every way a job starts ends in `delegate.run`, which calls `free`; the ways that can ask or
answer sooner do (`onlyperson.first_change` at a terminal, a plan on a page, `stop` for an AI that is connected or a list). Only the person says
yes: in the Windows Hello window where it is switched on, else at a terminal (`ccx held FOLDER --kind first --ok`) or by
starting a plan on their page that says so. `--approved` and the project's level are no such yes.

Projects in use before ccx asked count as agreed: those where a run that could write is in the ledger when ccx looks for the
first time. A project is a repository with its worktrees; outside git, a folder with what is below it."""
from __future__ import annotations

import hashlib
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import holds
from .config import hub_dir
from .gitpaths import worktree_repo
from .jsonfile import atomic_json

KIND = "first"
DAYS = 3                    # as long as the other things only the person decides are listed (onlyperson.DAYS)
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


def _count_earlier() -> None:
    """Once, before anything is asked: a project that AIs changed before is no new one."""
    if (since := _yes() / SINCE).is_file():
        return
    from . import ledger
    from .config import paths
    with suppress(OSError):         # cannot be read, or not be written: then those are asked about, too
        found = {r["cwd"] for r in ledger.rows(paths()) if not r.get("type") and r.get("mode") == "write" and isinstance(r.get("cwd"), str)}
        for cwd in found:
            with suppress(ValueError, RuntimeError):
                if Path(worktree_repo(cwd) or cwd).is_dir():         # of one that is gone, what is above it may be another
                    agree(cwd, "in use before ccx asked")
        atomic_json(since, {"at": time.time(), "projects": len(found)})


def needed(cwd: Path | str) -> bool:
    """Has nobody agreed yet that AIs change files there?"""
    _count_earlier()
    top = project(cwd)
    names = _names(top)
    return not any(_file(x).is_file() for x in (names if len(names) > 1 else (top, *top.parents)))


def about(why: str) -> bool:
    """Is this reason, as `stop` gave it, about a first change?"""
    return why.startswith("held: ") and f" --kind {KIND} --ok" in why


def stop(cwd: Path | str) -> str:
    """Write down that this waits for the person (`ccx now`, the pages), and say so."""
    top = project(cwd)
    why = "ccx has not let an AI change files in this project before"
    with suppress(OSError):
        holds.hold(KIND, top, look_at=top, names=[], why=why)
    return (f"held: {why} ({holds.plain(str(top))}), so the person is asked, once for this project; nobody else can say yes. "
            f"If they agree, they type `{line(top)}` in a terminal")


def line(top: Path | str) -> str:
    return f'ccx held "{holds.plain(str(top))}" --kind {KIND} --ok'


def free(cwd: Path | str, mode: str) -> None:
    """May a job in this mode start there? Raises holds.Held, with what to tell the person: also where they have to look at the
    repository's git settings first (#1656)."""
    holds.free(cwd, "git")
    if mode == "write" and needed(cwd):
        raise holds.Held(stop(cwd))


def window(cwd: Path | str) -> str | None:
    """Ask in the Windows Hello window. None: it is not switched on. "": they agreed. Else why that is no yes."""
    from . import personcheck
    top = str(project(cwd))
    answer, why = personcheck.check("write", ["held", top, "--kind", KIND, "--ok"], top)
    return None if answer == "off" else "" if answer == "ok" else why or answer


def yes_typed(cwd: Path | str) -> bool:
    from .lang import say
    print(say("first_confirm", folder=holds.plain(str(project(cwd)))), end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def settle(cwd: Path | str) -> None:
    """The person agreed: remember it, and what waited for it is over."""
    agree(cwd)
    top = str(project(cwd))
    for h in holds.holds(KIND):
        if h["kind"] == KIND and h["cwd"] == top:
            with suppress(ValueError):
                holds.let_go(h)


def old(h: dict) -> bool:
    """No answer is a no: after so long it is not listed any more (and is again when another job asks)."""
    try:
        return h["kind"] == KIND and time.time() - Path(h["file"]).stat().st_mtime > DAYS * 86400
    except OSError:
        return False
