"""One run of a task at a time (#1588), whether `ccx run`, `ccx batch` or `ccx q run` gives it out: a second one of the same task, while the first is still going, is told
which run has it instead of doing the work twice. An OS lock (ccx/oslock.py) held by the process that runs the task, so
it ends with that process however it ends. Once it has ended the task may be given again: whoever does so soon after is
told which run did it (`last`, #1836), and is not held back for it."""
import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from . import oslock, pictures

# what makes it the same task; `--bg`, `--wait` or a budget do not make it another one
NAMED = ("to", "provider", "model", "effort", "tier", "mode", "role", "seat", "label", "check", "worktree",
         "user_words_file", "user_task_file", "after", "task", "step")
WAIT_S = float(os.environ.get('TMPW') or 1.0)                    # outlasts the short look of a `--bg` call, not a run
NAME_S = 3.0                    # a holder names its run right after it took the lock: wait for that, the caller needs it


class Going(Exception):
    """The same task is being done by another process; `run_id` when it has said which run that is. `ended`: it let go of the
    task at the moment this one gave up waiting for it."""

    def __init__(self, run_id: str | None, ended: bool = False):
        self.run_id, self.ended = run_id, ended
        super().__init__(f"run {run_id} had this same task and ended just now" if ended else
                         f"run {run_id or '(just starting)'} is doing this same task right now")


def key(a, text: str) -> str:
    what = {k: v if (v := getattr(a, k, None)) != "auto" and v else None for k in NAMED}
    what |= {k: v for k in ("from_branch", "branch") if (v := getattr(a, k, None)) is not None}
    if os.environ.get("CCX_COPY_ADDED"):    # `--worktree` came from the MCP job tools (another job writes there), not from
        what["worktree"] = None             # whoever asked: it is the same task as without
    what |= {"cwd": os.path.normcase(os.path.realpath(a.cwd or os.getcwd())), "text": text.strip()}
    if also := getattr(a, "also", None):    # in another second folder it is another task
        what["also"] = os.path.normcase(os.path.realpath(also))
    if getattr(a, "image", None):           # the same question about another picture is another task, also when its file is called the same
        what["image"] = [x["sha256"] for x in pictures.agreed(pictures.named(a))]
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()[:24]


def key_of(t: dict, cwd) -> str:
    """The same for a task of a plan or a list, as if `ccx run` had been given it. Its id there does not make it another one."""
    mode = t.get("mode") if t.get("mode_source") in (None, "explicit") else None
    named = {k: t.get(k) for k in (*NAMED, "from_branch") if k not in ("label", "after")}
    return key(SimpleNamespace(**{**named, "mode": mode}, cwd=str(cwd)), t.get("brief") or "")


_held: dict[tuple[str, str], list] = {}         # what this process holds: [how often, its `hold`]
_changing = threading.Lock()


@contextmanager
def hold_here(p, name: str, rid: str, *, inside: bool = False):
    """`hold` for a command that does several at once. The same task twice in one plan is meant (the command asks for "again"): they share it. Not inside a run,
    unless `inside`: what a sub-agent may give out is not looked at here."""
    if os.environ.get("CCX_PARENT_RUN") and not inside:
        yield
        return
    mine = (str(p.state), name)
    with _changing:
        if mine not in _held:
            it = hold(p, name)
            it.__enter__()(rid)
            _held[mine] = [0, it]
        _held[mine][0] += 1
    try:
        yield
    finally:
        with _changing:
            _held[mine][0] -= 1
            if not _held[mine][0]:
                _held.pop(mine)[1].__exit__(None, None, None)


@contextmanager
def hold(p, name: str, *, at_once: bool = False):
    """Hold the task for the block; Going when another process has it (`at_once`: without waiting for it or its name). Gives a function that notes the run id. Where
    nothing can be locked, nothing is held and the run goes on as before."""
    lock = p.state / "task-locks" / f"{name}.lock"
    who = lock.with_suffix(".run")
    before = _named(who.with_suffix(".last"))   # another name there later: that one ended while this one waited

    def note(rid: str | None) -> None:
        try:
            who.write_text(rid or "", encoding="utf-8")
        except OSError:
            pass                                # only the name for the one turned away; the lock itself is the truth
    while True:
        try:
            f = oslock.take(lock, 0 if at_once else WAIT_S, lambda: _going(who, before, 0 if at_once else NAME_S))
            break
        except oslock.Unlockable:
            yield lambda rid: None
            return
        except Going as e:
            if not e.ended or (p.runs / e.run_id / "run.json").exists():
                raise
            before = e.run_id                   # it was turned down before it did anything: the task is still to do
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


def _named(f: Path) -> str | None:
    """The run named there, "" for none, None when it cannot be read now (Windows, while it is being moved)."""
    try:
        return f.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        return None


def _going(who: Path, before: str | None, wait: float) -> Going:
    """Which run has the task, or had it until a moment ago: its name is then where `hold` puts it at the end."""
    end = time.monotonic() + wait
    ended = None
    while True:
        if rid := _named(who):
            return Going(rid)
        if ended:                               # looked once more: no third one has taken the task since
            return Going(ended, ended=True)
        rid = _named(who.with_suffix(".last"))
        if rid and before is not None and rid != before:
            ended = rid
            time.sleep(min(wait, 0.1))
            continue
        if time.monotonic() >= end:
            return Going(None)
        time.sleep(0.05)
