"""The session start's numbers and history-wide upkeep, done by a small detached process (#1689).

`ccx mem delta` schedules it as the hook begins (`schedule`: a small `python -c` start, BOOT, that finds this copy of
ccx on the child's own sys.path or else puts the package's parent first, so ccx/ itself is never on sys.path and
ccx/queue.py cannot hide the standard library's `queue`), and then reads only small
files: the waiting count's cache (`waitcount`, #1520, which the process counts again every time) and
`<state>/start-summary.json` (how many projects the catalog holds). Each number is shown with the time it was
counted. The process (`main`) does what the hook used to do at its end: the probable verdicts and the ability table (every
`startup_maintenance.UPKEEP_EVERY_S`, and then also the expired `ccx now` reader files), the benchmark staleness
check, the project catalog's rescan, the new-models check (`routing.find_models`); then it counts
and writes. With `--counts-only` it only counts (the hook did the upkeep itself). It has its own lock
(`start-summary.lock`; when it began is the mtime of `start-summary.scheduled`): one that cannot take it within
LOCK_WAIT_S leaves: another one is doing the work, nothing is recorded. It gives up after DEADLINE_S, recording that
in hook-errors.jsonl, so a stuck one does not hold the lock for good; the temporary files such a one leaves are
removed (tailread._sweep: its writer is dead, or the file is over TMP_KEEP_S old). It is not the archive worker: that one does not start with CCX_NO_START_ARCHIVE=1, skips when archive.lock is
busy, and makes `ccx run`'s ending wait while it holds that lock.

What the hook does (`busy`, `late`, `fresh`, `projects_count`):
- the process still holds its lock: nothing scheduled, no upkeep in the hook, and the start says it is still
  running;
- the waiting count (missing one matters): the cache while the ledger did not change and it is younger than
  waitcount.WAITING_TTL_S (10 minutes), as in #1520; otherwise counted on the spot, in at most
  waitcount.START_SHARE_S when a process started by this start, or one still running, will usually count after it
  (#1746), else in full;
- the project count: used while the summary is younger than STALE_S and the catalog file did not change;
  otherwise counted on the spot;
- the upkeep: left to the process; done in the hook as before when the process cannot be started (or
  CCX_NO_START_SUMMARY=1), or when the one scheduled at an earlier start left without writing; the process then
  only counts. A summary older than STALE_S has its numbers counted on the spot, the upkeep still in the process.
One line (`hint_summary`) says why the summary was not used, and which numbers this start counted itself.
No model, no network (the benchmark refresh it may start is the same detached download as before)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

FILE = "start-summary.json"
LOCK = "start-summary.lock"
SCHEDULED = "start-summary.scheduled"   # when a start last started the process (its mtime; its pid inside)
DEADLINE_S = 300             # the process gives up after this long, whatever it was doing
LOCK_WAIT_S = 0.5            # how long it waits for its lock (a start may hold it a moment to see if it is busy)
TMP_KEEP_S = 3600            # `<file>.<pid>.tmp` older than this is left by a process that gave up: removed
STALE_S = 6 * 3600           # older than this, the other numbers are counted on the spot as well
LATE_S = 120                 # a process started this long ago that wrote nothing: it did not finish
SCHEDULE_GAP_S = 30          # a summary this young is not counted again by the next start
VERSION = 2                  # 2: the waiting count lives in its own cache only (waitcount)


def summary_file(p) -> Path:
    return p.state / FILE


def scheduled_file(p) -> Path:
    return p.state / SCHEDULED


def disabled() -> bool:
    return os.environ.get("CCX_NO_START_SUMMARY") == "1"


def load(p) -> dict:
    """The summary, or {} when there is none, it cannot be read, or the process is switched off. Never raises."""
    if disabled():
        return {}
    try:
        s = json.loads(summary_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return {}
    if not isinstance(s, dict) or s.get("v") != VERSION or not _time(s.get("at")):
        return {}
    return s


def _time(x) -> bool:
    return type(x) in (int, float) and 0 < x < time.time() + 60


def projects_key(p) -> list | None:
    """The catalog file's stamp: a scan since the summary means the count is taken again."""
    try:
        st = (p.state / "projects.json").stat()        # projects.store(p), without importing the catalog code
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def recent(s: dict) -> bool:
    """The summary is so young that `schedule` starts no process for it (SCHEDULE_GAP_S)."""
    return bool(s) and 0 <= time.time() - s["at"] < SCHEDULE_GAP_S


def schedule(p, counts_only: bool = False, s: dict | None = None) -> bool:
    """Start the process, detached and windowless, unless it is switched off or the summary is a few seconds old
    (`counts_only`: the hook did the upkeep). True when one was started (or need not be). `s`: the summary the caller
    already read with `load` (`{}` or one with its `at`), so that it and `recent(s)` decide on the same one (#1746). Never raises."""
    if disabled():
        return False
    try:
        if recent(load(p) if s is None else s):
            return True
        from .config import Paths
        from .winproc import BACKGROUND
        p = Paths(p.hub.resolve())
        p.state.mkdir(parents=True, exist_ok=True)
        argv, env = command(p, counts_only)
        child = subprocess.Popen(argv, cwd=p.state, env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True, **BACKGROUND)
        threading.Thread(target=child.wait, name="ccx-start-summary-reaper", daemon=True).start()
        try:
            scheduled_file(p).write_text(str(child.pid), encoding="utf-8")
        except OSError:
            pass
        return True
    except (OSError, RuntimeError, ValueError):
        return False


# The process's start, run with `python -c BOOT <package parent> <hook-errors.jsonl> <its size cap> <hub>
# [--counts-only]`. It drops the working folder (the state folder) from sys.path, then asks its own interpreter
# (its sys.path, PYTHONPATH as it is, user site, editable installs) whether `import ccx` gives this copy; only if not is the package's parent put first. PYTHONPATH is left as it is (a wheel's parent is
# site-packages, which must stay after the standard library). A failed import is appended to hook-errors.jsonl in
# the shape hooktimeout.note writes, so `ccx doctor` sees it, unless the file has reached ERROR_LOG_CAP (passed in).
BOOT_PREP = r"""
import sys
if "" in sys.path:
    sys.path.remove("")      # -c puts the working folder (the state folder) first: no file there hides a module
root, errors, cap = sys.argv[1], sys.argv[2], int(sys.argv[3])
del sys.argv[1:4]
try:
    import importlib.util, os
    spec = importlib.util.find_spec("ccx")
    mine = os.path.normcase(os.path.realpath(os.path.join(root, "ccx", "__init__.py")))
    if spec is None or not spec.origin or os.path.normcase(os.path.realpath(spec.origin)) != mine:
        sys.path.insert(0, root)
    from ccx import start_summary
except Exception as e:
    try:                     # hooktimeout.note's cap, without its lock: two failing at once may lose a line
        import json, datetime
        if os.path.exists(errors) and os.path.getsize(errors) >= cap:
            sys.exit(1)
        with open(errors, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                                "cmd": "start summary", "step": "start summary import", "type": type(e).__name__,
                                "n": 1}) + "\n")
    except Exception:
        pass
    sys.exit(1)
"""
BOOT = BOOT_PREP + "sys.exit(start_summary.main(sys.argv[1:]))\n"


def command(p, counts_only: bool = False) -> tuple[list[str], dict]:
    """(argv, environment) of the process: BOOT with this package's parent and the hub's hook-errors.jsonl, then the
    hub; the environment is this process's, unchanged."""
    from .hooktimeout import ERROR_LOG_CAP, error_log
    root = str(Path(__file__).resolve().parents[1])
    argv = [sys.executable, "-c", BOOT, root, str(error_log(p)), str(ERROR_LOG_CAP), str(p.hub)] + (["--counts-only"] if counts_only else [])
    return argv, dict(os.environ)


def busy(p) -> bool:
    """The process holds its lock right now (it is still counting). One try, no wait; False when no lock can be
    had here. A lock held while the last process was scheduled over DEADLINE_S (and a little) ago is another start
    trying it at the same moment, not a process: that one has given up by now (#1760 review). Never raises."""
    from . import oslock

    class Held(Exception):
        pass
    try:
        oslock.let_go(oslock.take(p.state / LOCK, 0, Held))
        return False
    except Held:
        at = scheduled_at(p)
        return at is None or time.time() - at < DEADLINE_S + SCHEDULE_GAP_S     # None: run by hand, or just now
    except (oslock.Unlockable, OSError):
        return False


def scheduled_at(p) -> float | None:
    """When a start last started the process, or None."""
    try:
        return scheduled_file(p).stat().st_mtime
    except OSError:
        return None


def fresh(s: dict) -> bool:
    """The summary is young enough for the numbers other than the waiting count."""
    return bool(s) and 0 <= time.time() - s["at"] < STALE_S


def late(p, s: dict | None = None) -> float | None:
    """When the process started by an earlier start was scheduled, if it never wrote a summary since (more than
    LATE_S ago); else None. Only asked when it does not hold its lock (`busy`): a slow one is not late."""
    at = None if disabled() else scheduled_at(p)
    if at is None:
        return None
    s = load(p) if s is None else s
    if time.time() - at < LATE_S or (s and s["at"] >= at):
        return None
    return at


def projects_count(p, s: dict | None = None) -> tuple[int, float]:
    """(projects in the catalog, when that was counted): the summary's while it is younger than STALE_S and the
    catalog file did not change."""
    s = load(p) if s is None else s
    c = s.get("projects") if s else None
    if (isinstance(c, dict) and type(c.get("n")) is int and c["n"] >= 0 and _time(c.get("at")) and fresh(s)
            and 0 <= time.time() - c["at"] < STALE_S and c.get("key") == projects_key(p)):
        return c["n"], c["at"]
    from . import projects as pj
    return len(pj.load(p).get("projects") or []), time.time()


def clock(at: float) -> str:
    """When a number was counted, as the start line shows it: HH:MM today, else MM-DD HH:MM (local time)."""
    t, now = time.localtime(at), time.localtime()
    return time.strftime("%H:%M" if t[:3] == now[:3] else "%m-%d %H:%M", t)


def write(path: Path, obj) -> None:
    """Replace `path` in one step, as tailread.write_json does, but raise OSError when it cannot be written: the
    process's only output must not vanish unseen (#1689)."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def compute(p, counts_only: bool = False) -> dict:
    """The upkeep the start used to do at its end (not with `counts_only`), then the numbers; each step on its
    own, as in the hook. The waiting count goes to its own cache, counted again whatever its age."""
    from . import hooktimeout
    started = time.time()
    if not counts_only:
        from .startup_maintenance import upkeep
        upkeep(p)
    out = {"v": VERSION, "started": started}
    try:
        from . import waitcount
        waitcount.recount(p, write=write)
    except Exception as e:  # noqa: BLE001 — one step failing leaves the others
        hooktimeout.note(e, "waiting items")
    try:
        from . import projects as pj
        key = projects_key(p)
        out["projects"] = {"n": len(pj.load(p).get("projects") or []), "at": time.time(), "key": key}
    except Exception as e:  # noqa: BLE001
        hooktimeout.note(e, "project catalog")
    out["at"] = time.time()
    return out


def run(p, counts_only: bool = False) -> int:
    """One at a time per hub; a second one leaves after LOCK_WAIT_S. Call inside `hooktimeout.recording` (as `main` does)
    for failures to reach hook-errors.jsonl under "start summary" (`ccx doctor` shows them)."""
    from . import hooktimeout, oslock

    class Held(Exception):
        pass
    try:
        f = oslock.take(p.state / LOCK, LOCK_WAIT_S, Held)
    except Held:                          # another one is running: it does the work, nothing went wrong
        return 0
    except oslock.Unlockable:
        f = None                          # no lock to be had here: go on without it, as other callers do
    try:
        sweep(p)
        try:
            write(summary_file(p), compute(p, counts_only))
        except OSError as e:
            hooktimeout.note(e, "start summary file")
        return 0
    finally:
        if f is not None:
            oslock.let_go(f)


def sweep(p) -> None:
    """Remove the temporary files a process that gave up mid-write left (`<file>.<pid>.tmp`): its writer is dead,
    or it is over TMP_KEEP_S old (no live writer takes that long, the deadline is DEADLINE_S)."""
    from .tailread import _sweep
    from .waitcount import FILE as WAITING
    for name in (FILE, WAITING):
        _sweep(p.state / name, keep_s=TMP_KEEP_S)


def _give_up(p) -> None:
    from . import hooktimeout
    hooktimeout.note("DeadlineExceeded", "start summary deadline")
    os._exit(3)                           # the lock goes with the process; the next start sees it late


def main(argv: list[str]) -> int:
    """The process: `<hub> [--counts-only]`. Leaves after DEADLINE_S whatever it is doing; every failure is
    recorded, none is raised (housekeeping must never affect a session start)."""
    from . import hooktimeout
    from .config import Paths
    try:
        p = Paths(Path(argv[0]))
    except Exception:  # noqa: BLE001 — no hub, nowhere to record it
        return 1
    with hooktimeout.recording("start summary", p):
        timer = threading.Timer(DEADLINE_S, _give_up, (p,))
        timer.daemon = True
        timer.start()
        try:
            from .winproc import install
            install()
            return run(p, counts_only="--counts-only" in argv[1:])
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, "start summary")
            return 1
        finally:
            timer.cancel()


if __name__ == "__main__":                 # python -m ccx.start_summary <hub> [--counts-only]
    sys.exit(main(sys.argv[1:]))
