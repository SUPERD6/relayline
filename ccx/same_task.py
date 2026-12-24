"""One `ccx run` of a task at a time (#1588): a second one of the same task, while the first is still going, is told
which run has it instead of doing the work twice. An OS lock (ccx/oslock.py) held by the process that runs the task, so
it ends with that process however it ends. Once it has ended the task may be given again: whoever does so soon after is
told which run did it (`last`, #1836), and is not held back for it."""
import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import oslock

# what makes it the same task; `--bg`, `--wait` or a budget do not make it another one
NAMED = ("to", "provider", "model", "effort", "tier", "mode", "role", "seat", "label", "check", "worktree",
         "user_words_file", "user_task_file", "after")
WAIT_S = 1.0                    # outlasts the short look of a `--bg` call, not a run
NAME_S = 3.0                    # a holder names its run right after it took the lock: wait for that, the caller needs it


class Going(Exception):
    """The same task is being done by another process; `run_id` when it has said which run that is."""

    def __init__(self, run_id: str | None):
        self.run_id = run_id
        super().__init__(f"run {run_id or '(just starting)'} is doing this same task right now")


def key(a, text: str) -> str:
    what = {k: getattr(a, k, None) or None for k in NAMED}
    if os.environ.get("CCX_COPY_ADDED"):    # `--worktree` came from the MCP job tools (another job writes there), not from
        what["worktree"] = None             # whoever asked: it is the same task as without
    what |= {"cwd": os.path.normcase(os.path.realpath(a.cwd or os.getcwd())), "text": text.strip()}
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()[:24]


@contextmanager
def hold(p, name: str):
    """Hold the task for the block; Going when another process has it. Gives a function that notes the run id. Where
    nothing can be locked, nothing is held and the run goes on as before."""
    lock = p.state / "task-locks" / f"{name}.lock"
    who = lock.with_suffix(".run")

    def note(rid: str | None) -> None:
        try:
            who.write_text(rid or "", encoding="utf-8")
        except OSError:
            pass                                # only the name for the one turned away; the lock itself is the truth
    try:
        f = oslock.take(lock, WAIT_S, lambda: Going(_noted(who)))
    except oslock.Unlockable:
        yield lambda rid: None
        return
    try:
        note(None)                              # one a killed holder left
        yield note
    finally:
        try:
            if who.stat().st_size:
                os.utime(who)                   # when it ended
                os.replace(who, who.with_suffix(".last"))
            else:
                who.unlink()
        except OSError:
            pass
        oslock.let_go(f)                        # the lock file stays: another process may be waiting on this very file


def last(p, name: str) -> tuple[str, float | None] | None:
    """(the run that had this task last, when it let go of it: None when it did not, or has not yet). Asked before `hold`,
    which forgets the name of one that did not. What became of the run is for its record to say."""
    who = p.state / "task-locks" / f"{name}.run"
    for f, kept in ((who, False), (who.with_suffix(".last"), True)):
        try:
            if rid := f.read_text(encoding="utf-8").strip():
                return rid, f.stat().st_mtime if kept else None
        except (OSError, ValueError):
            pass
    return None


def _noted(who: Path) -> str | None:
    end = time.monotonic() + NAME_S
    while True:
        try:
            if rid := who.read_text(encoding="utf-8").strip():
                return rid
        except (OSError, ValueError):
            pass
        if time.monotonic() > end:
            return None
        time.sleep(0.05)
