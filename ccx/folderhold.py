"""One AI at a time goes on with work that stopped in a folder (`ccx run --carry-on`).

Two parts, both needed. `hold`: an OS lock per working tree, kept by the ccx process until its run has ended; the system
lets go of it however that process ends. `at_work`: the lock of a killed ccx is free while the AI it started may still be
writing, so the run records are asked as well. What cannot be told counts as somebody at work: two in one folder undo
each other's edits, a refusal costs a look.

Only for carrying on, and for `ccx resume` of a run that did. Ordinary runs do not take the lock (several in one folder
are the lead's own choice), and the person's own windows are not known here: `whereabouts.stands` answers for the one that
is carried on. A folder that is no repository holds everything below it; the lock is on the folder itself, so one below
or above it is seen by its record only."""
from __future__ import annotations

import os
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import ledger, nested, recover, relay_lock, sessionguard, takeover_run
from .runners import ccx_alive


class InUse(Exception):
    """Somebody else is, or may be, at work in the folder; the text says who and what to do."""


def tree(cwd: Path) -> tuple[Path, bool]:
    """(the top of the working tree `cwd` is in, True), or (`cwd` itself, False) outside a repository. A worktree is a
    tree of its own: its files are not the main checkout's."""
    here = Path(os.path.realpath(cwd))
    for d in (here, *here.parents):
        if os.path.lexists(d / ".git"):
            return d, True
    return here, False


class Turns:
    """For the tasks of one command that run side by side: those that change files in the same folder, or in one below it
    outside a repository, take turns."""

    def __init__(self):
        self.at, self.free = [], threading.Condition()

    @contextmanager
    def of(self, cwd: Path):
        mine = tree(cwd)
        with self.free:
            self.free.wait_for(lambda: not any(shared(mine, x) for x in self.at))
            self.at.append(mine)
        try:
            yield
        finally:
            with self.free:
                self.at.remove(mine)
                self.free.notify_all()


def shared(one: tuple[Path, bool], two: tuple[Path, bool]) -> bool:
    a, b = (Path(os.path.normcase(x[0])) for x in (one, two))
    return a == b or not one[1] and a in b.parents or not two[1] and b in a.parents


def _key(cwd: Path) -> str:
    return sessionguard.FOLDER + os.path.normcase(str(tree(cwd)[0]))


def hold(p, cwd: Path, what: str, not_agent=(), doubts=True):
    """Take the folder for this process; gives the function that lets go of it. InUse when another one has it, when
    a run is at work in it, or when nothing can be locked on this file system. `not_agent`: numbers of processes the
    person looked at and said are not an AI of ccx's (as for `ccx resume --not-agent`). `doubts` False: a process that only may be one is
    passed over."""
    try:
        release = sessionguard.hold_session(p, _key(cwd), what)
    except sessionguard.SessionHeld as e:
        raise InUse(str(e)) from None
    try:
        if release.not_held:
            raise InUse(f"this folder cannot be locked ({release.not_held}), so ccx cannot keep a second one out of it")
        if who := at_work(p, cwd, not_agent, doubts):
            raise InUse(who)
    except BaseException:
        release()
        raise
    return release


def look(p, cwd: Path, not_agent=()) -> None:
    """What `hold` would say, without keeping anything: for the half of `--bg` that only starts the other."""
    if who := sessionguard.held_elsewhere(p, _key(cwd)) or at_work(p, cwd, not_agent):
        raise InUse(who)


def at_work(p, cwd: Path, not_agent=(), doubts=True, unread=True) -> str | None:
    """Who is, or may be, changing files in this working tree, in words; None when there is nobody. `unread` False: a run
    whose record cannot be read is passed over (it may be anywhere)."""
    here, since = tree(cwd), time.strftime("%Y%m%d", time.localtime(time.time() - nested.DAYS * 86400))
    for d in dict.fromkeys((here[0], Path(os.path.realpath(cwd)))):
        if said := relay_lock.held(d):
            return said
    try:
        names = sorted(os.listdir(p.runs), reverse=True)
    except FileNotFoundError:
        return None
    except OSError as e:
        return f"the list of runs cannot be read ({e}), so ccx cannot tell whether one is at work here"
    patience = ledger.Patience()
    for name in names:
        if not name[:8].isdigit() or name[:8] < since:
            continue
        folder = p.runs / name
        try:
            rec = ledger.read_record(folder / "run.json", patience=patience)
            if not isinstance(rec, dict):
                raise ValueError("no record")
            said = _at_work(rec, folder, here, not_agent, doubts)
        except (FileNotFoundError, NotADirectoryError):     # a run has its record before its AI starts
            continue
        except (*nested.UNREADABLE, TypeError, AttributeError, OverflowError):      # refused, damaged, or odd values
            said = unread and nested.moving(folder) and (f"{ledger.cannot_read(name)} and something was written there just now, so "
                                              "it may be at work here: try again in a moment")
        if said:
            return said
    return None


def _at_work(rec: dict, folder: Path, here: tuple[Path, bool], not_agent, doubts: bool) -> str | None:
    name, ours = folder.name, rec.get("host") in (None, socket.gethostname())
    if (rec.get("mode") == "read" or ours and rec.get("ccx_pid") == os.getpid()
            or not shared(here, tree(Path(str(rec.get("cwd") or os.sep))))):
        return None
    going = rec.get("state") == "running"
    if going and (ccx_alive(rec) if ours and rec.get("ccx_pid") else nested.moving(folder)):
        return (f"run {name} ({rec.get('to') or 'an AI'}) is at work in this folder: wait for it "
                f"(`ccx show {name} --wait`) or stop it (`ccx stop {name}`)")
    if going and ours and not rec.get("pid") and nested.moving(folder):
        return (f"the ccx of run {name} is gone, and it had not written down yet which process its AI is: look whether "
                "one is at work here, and try again in some minutes")
    if itself := takeover_run.itself_since({**rec, "run_id": name}, not_agent, doubts):
        return itself
    left = recover.left_running(rec, folder)
    if not left or not left[1] and (left[0] in not_agent or not doubts):
        return None
    if left[1]:
        return (f"the AI of run {name} (process {left[0]}) goes on in this folder although its ccx has ended: "
                f"`ccx stop {name}` ends it, or let it finish")
    seen = [f"{n} ({what})" if what else str(n) for n, what, _ in left.others][:recover.SHOWN_LEFT] or [str(left[0])]
    return (f"run {name} worked in this folder and may have left something at work: process {', '.join(seen)}. ccx "
            f"cannot be sure and ends nothing. Look at it; end it, or if it is not at work here add --not-agent {left[0]}")
