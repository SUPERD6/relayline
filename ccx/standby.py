"""Work that goes on by itself: a run that waits for a usage limit to come back, and one a restart or a power cut ended.
While there is such a run, or one that a power cut could end, Windows keeps one alarm for this ccx folder (ccx/alarm.py);
when it rings, ccx/commands/go_on.py looks here for what is due. Off as shipped: `run.go_on`.

`state/go-on.json` only says where to look: {"runs": {run id: {"at": when to look at it, or null while it works, "idle":
tries in a row that got nowhere, "quiet": no reason to wake the computer, "cut": when it went down under this run}}, "set":
the alarm as registered}. Whether a run may go on is told from its own
record, at that moment: nothing in this file makes ccx start something."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import alarm, awake, jobcost, ledger
from .config import load_config
from .fixrounds import NOTHING_RAN
from .gitstate import _git, _git_z
from .jsonfile import atomic_json
from .oslock import hold
from .receipt import _tokens
from .runners import clock_base
from .wake import _trial_hub

HERE = os.name == "nt" or sys.platform == "darwin"      # where a computer is kept awake, or woken
FMT = 1
TRIES = 3                       # in a row, with next to nothing done: then a person looks
NOTHING_DONE = 1000             # tokens: a run the limit stopped again at once used none
MARGIN_S = 120.0                # after the limit is said to be back
KEEP_S = 7.5 * 86400            # a weekly limit comes back within 7 days
AGAIN_S = 86400.0               # an alarm registered longer ago is registered anew: Windows deletes it after 8 days
DIED_S = 180.0                  # a run that worked shows a sign of life every minute (delegate's heartbeat)
LOOK_AT_MOST = 20000            # files of a folder without git
WENT_ON = "CCX_WENT_ON"         # set for the `ccx resume` that go_on.py starts: {"at", "why", "n"} (`came`)


def on(p, cfg: dict) -> bool:
    """A trial hub never registers anything on the computer it runs on."""
    return (alarm.here() and (cfg.get("run") or {}).get("go_on") is True and not os.environ.get("CCX_NO_ALARM")
            and not _trial_hub(p))


# ---------------------------------------------------------------- the list
def _file(p) -> Path:
    return p.state / "go-on.json"


def _lock(p):
    return hold(p.state / "go-on.lock", 10.0, "the list of work that goes on by itself")


def _read(p) -> dict:
    try:
        got = json.loads(_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"runs": {}}
    runs = got.get("runs") if isinstance(got, dict) and got.get("fmt") == FMT else None
    return {**got, "runs": {k: v for k, v in runs.items() if isinstance(v, dict)}} if isinstance(runs, dict) else {"runs": {}}


def _write(p, got: dict) -> None:
    if got["runs"] or got.get("set"):
        atomic_json(_file(p), {"fmt": FMT, **got})
    else:
        _file(p).unlink(missing_ok=True)


def _arm(p, got: dict) -> None:
    """The alarm as the list needs it now, or none. OSError: Windows did not take it."""
    if not got["runs"]:
        if got.pop("set", None) and not alarm.drop(p.hub):
            got["set"] = {"left": True}                 # looked at again by the next run, `ccx doctor` and uninstall
        return
    times = [(e["at"], bool(e.get("quiet"))) for e in got["runs"].values() if ledger._is_finite_num(e.get("at"))]
    at, quiet = min(times, default=(None, True))
    want = {"at": at, "wake": not quiet and awake.on_mains()}
    have = got.get("set") or {}
    if {k: have.get(k) for k in want} == want and 0 <= time.time() - (have.get("made") or 0) < AGAIN_S:
        return
    alarm.put(p.hub, [str(Path(__file__).parent / "commands" / "go_on.py"), str(p.hub)], want["at"], want["wake"])
    got["set"] = {**want, "made": time.time()}


def clear(p, run_id: str | None = None) -> bool:
    """A person wants nothing (more) to go on by itself, or not this run. Was there anything?"""
    if not _file(p).exists():
        return False
    with _lock(p):
        got = _read(p)
        gone = bool(got["runs"].pop(run_id, None)) if run_id else bool(got["runs"] or got.get("set"))
        if not run_id:
            got["runs"] = {}
        _arm(p, got)
        _write(p, got)
    return gone


def left(p) -> bool:
    """Is an alarm registered, as far as this ccx folder knows?"""
    return bool(_read(p).get("set"))


def listed(p) -> dict[str, dict]:
    return _read(p)["runs"]


# ---------------------------------------------------------------- a run begins and ends
def own(rec: dict) -> bool:
    """Work somebody gave ccx, that ccx alone goes on with: not a question, a review, a piece of a queue (`ccx q run` goes
    on with those), a run inside another one, or one billed per token."""
    label = str(rec.get("label") or "")
    return not (rec.get("ephemeral") or rec.get("parent_run") or rec.get("pipeline") or rec.get("provider")
                or rec.get("queue_dispatch_id") or label.startswith((*ledger.OWN_LABELS, "q:"))
                or str(rec.get("caller") or "").startswith("ccx"))


def came() -> dict:
    """For the record of a run that the alarm started: when, why, and how often that has happened to its job. Taken out of
    the environment: a fix round inside this run, and whatever it starts, was not."""
    try:
        got = json.loads(os.environ.pop(WENT_ON, None) or "null")
    except ValueError:
        got = None
    return {"went_on": got} if isinstance(got, dict) else {}


class Watch:
    """While one call of delegate.run lasts: the computer stays awake, and the alarm for it is there."""

    def __init__(self, p, beat):
        self.p, self.beat, self.over, self.why = p, beat, threading.Event(), None
        self.threads, self.cfg = [], None
        if os.environ.get("CCX_PARENT_RUN"):            # inside another run, which does this
            return
        try:
            self.cfg = load_config(p)
        except (OSError, ValueError):                   # the run itself says so
            return
        if (self.cfg.get("run") or {}).get("keep_awake") is True and not os.environ.get("CCX_NO_ALARM"):
            self._start(awake.keep, self.over)
        if on(p, self.cfg):
            self._start(self._begin)

    def _start(self, what, *args) -> None:
        t = threading.Thread(target=what, args=args, name="ccx-standby", daemon=True)
        t.start()
        self.threads.append(t)

    def _begin(self) -> None:
        while self.beat.record is None:                 # its record is written once all is prepared
            if self.over.wait(0.2):
                return
        rec = self.beat.record
        if not own(rec):
            return
        try:
            with _lock(self.p):
                got = _read(self.p)
                before = _before(got["runs"], rec)
                idle = max((e.get("idle", 0) for e in before), default=0) if rec.get("went_on") else 0
                got["runs"][rec["run_id"]] = {"at": None, "idle": idle}
                try:
                    _arm(self.p, got)
                finally:
                    _write(self.p, got)
        except Exception as e:  # noqa: BLE001 — the work itself goes on; the receipt says it
            self.why = str(e)[:300]

    def end(self) -> None:
        """The run is over, whatever became of it. What is to go on by itself is written in its record."""
        self.over.set()
        for t in self.threads:
            t.join(30)
        if self.cfg is None:
            return
        rec = self.beat.record
        if not on(self.p, self.cfg):
            if not _trial_hub(self.p):                  # switched off by hand in the settings file, say
                clear(self.p)
            return
        if rec is None or not own(rec):
            return
        try:
            said = self._settle(rec)
        except Exception as e:  # noqa: BLE001 — as above
            said = {"at": None, "why": str(e)[:300]}
        if said:
            rec["go_on"] = said
            try:
                ledger.write_record(self.p.runs / rec["run_id"], rec)
            except OSError:
                pass

    def _settle(self, rec: dict) -> dict | None:
        at, why = back_at(rec)
        with _lock(self.p):
            got = _read(self.p)
            mine = got["runs"].pop(rec["run_id"], {})
            idle = 0 if _tokens(rec)["tokens"] >= NOTHING_DONE else mine.get("idle", 0)
            if at and idle >= TRIES:
                at, why = None, f"it went on by itself {idle} times in a row and got nowhere"
            if at:
                got["runs"][rec["run_id"]] = {"at": at, "idle": idle}
            for rid in [x for x, e in got["runs"].items() if e.get("at") is None and _over(self.p, x, e)]:
                del got["runs"][rid]
            try:
                _arm(self.p, got)
            except OSError as e:
                got["runs"].pop(rec["run_id"], None)
                at, why = None, str(e)[:300]
            finally:
                _write(self.p, got)
        return {"at": at} if at else {"at": None, "why": why} if why else {"at": None, "why": self.why} if self.why else None


def _over(p, rid: str, e: dict) -> bool:
    """A run of the list that ended without its ccx (its window was closed, say), and not with the computer."""
    try:
        rec = ledger.load_run(p, rid)
    except (OSError, ValueError):
        return True
    return rec.get("state") != "running" and not back_at(rec)[0] and not _cut(p, rid, e)


def _cut(p, rid: str, e: dict) -> float | None:
    """When the computer went down under it; kept once known, because it may go down again before the run goes on."""
    return e.get("cut") or cut_at(p.runs / rid)


def _before(runs: dict, rec: dict) -> list[dict]:
    """What the list has of the run this one goes on from, taken out of it: that one waits for nothing any more."""
    ids = [x for x in (rec.get("resumed_from"), rec.get("review_of")) if x in runs]
    return [runs.pop(x) for x in dict.fromkeys(ids)]


def back_at(rec: dict) -> tuple[float | None, str | None]:
    """(when a run that a usage limit stopped may go on, why it cannot by itself)."""
    if rec.get("state") == "running" or rec.get("kind") != "quota":
        return None, None
    at = (rec.get("quota_stop") or {}).get("resets_at") if isinstance(rec.get("quota_stop"), dict) else None
    if not ledger._is_finite_num(at) or at <= 0:
        return None, "the tool did not say when its limit is back"
    if not rec.get("session_id"):
        return None, "it had no conversation to go on with"
    return at + MARGIN_S, None


# ---------------------------------------------------------------- the alarm rang
def due(p, now: float | None = None) -> tuple[list[dict], dict[str, str]]:
    """([{"rec", "why", "cut"}] of what goes on now, {run id: why not, for those that never will}). Everything is looked at
    anew: hours or days have passed."""
    now, go, never = now or time.time(), [], {}
    verdicts = ledger.read_verdicts(p)
    for rid, e in listed(p).items():
        try:
            rec = ledger.load_run(p, rid)
        except (OSError, ValueError):
            never[rid] = ""
            continue
        if rec.get("state") == "running":
            continue                                    # at work, or its ccx cannot be asked: the next sweep closes it
        at = e.get("at") or back_at(rec)[0]               # none kept: its ccx ended before it could, or was cut off again
        if at and at > now:
            continue
        since = _ended(p.runs / rid)
        cut = _cut(p, rid, e) if rec.get("kind") == "interrupted" else None
        why, since, no = ("restart", cut, None) if cut else ("quota", since, None if back_at(rec)[0] else "")
        no = no if no is not None else _not_any_more(p, rec, verdicts, since, now)
        if no is None and e.get("idle", 0) >= TRIES:
            no = f"it went on by itself {e['idle']} times in a row and got nowhere"
        if no is None:
            go.append({"rec": rec, "why": why, "cut": cut})
        else:
            never[rid] = no
    return go, never


def _not_any_more(p, rec: dict, verdicts: dict, since: float, now: float) -> str | None:
    """Why a run that waited is not gone on with, "" when somebody has settled it; None: go on."""
    rid = rec["run_id"]
    if not own(rec) or rec.get("host") not in (None, socket.gethostname()):
        return ""
    if rec.get("dismissed") or rid in verdicts or (rec.get("verdict") or {}).get("ok") is not None:
        return ""
    if (p.runs / rid / "stop.request").exists():
        return ""
    if now - since > KEEP_S:
        return "it waited for more than a week"
    if any(jobcost._when(r) > jobcost._when(rec) and r.get("kind") not in NOTHING_RAN for r in jobcost.runs(p, rec)[0].values()):
        return ""                                       # another run went on with it
    cwd = Path(rec.get("cwd") or "")
    if not rec.get("cwd") or not cwd.is_dir():
        return f"its folder {cwd} is not there"
    if rec.get("mode") != "read" and (what := touched(cwd, since)):
        return f"{what} since it stopped, so somebody has worked there"
    return None


def _mtime(f: Path) -> float:
    try:
        return f.stat().st_mtime
    except OSError:
        return 0.0


def _ended(run_dir: Path) -> float:
    """When the run was closed."""
    return _mtime(run_dir / "final.lock") or _mtime(run_dir / "run.json")


def _last_shutdown() -> float:
    """When Windows was last shut down in order; 0 when unknown. A power cut leaves no trace here."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Windows") as k:
            raw = winreg.QueryValueEx(k, "ShutdownTime")[0]
        return int.from_bytes(raw[:8], "little") / 1e7 - 11644473600
    except (ImportError, OSError, TypeError, ValueError):
        return 0.0


def cut_at(run_dir: Path) -> float | None:
    """When the computer went down under this run; None when it did not, or the run had ended before (its window closed,
    say, which may have been meant): it showed no sign of life in the last minutes before, or was closed by then."""
    alive, closed = _mtime(run_dir / "beat"), _ended(run_dir)
    down, up = _last_shutdown(), clock_base()
    if not alive:
        return None
    if alive <= down + 1 and closed >= down:
        return down if down - alive < DIED_S else None      # shut down in order, whether or not Windows began anew after it
    return up if alive < up <= closed + 1 else None         # no shutdown since that sign of life, and yet it began anew


def touched(cwd: Path, since: float) -> str | None:
    """What somebody changed in that folder after `since`, in words; None = nothing seen."""
    since += 5
    try:
        log = _git(cwd, "rev-parse", "--git-path", "logs/HEAD")
        if log.returncode == 0:
            if _mtime(cwd / log.stdout.rstrip("\r\n")) > since:
                return "git has something new (a commit, another branch)"
            top = _git(cwd, "rev-parse", "--show-toplevel").stdout.rstrip("\r\n")
            said = _git_z(cwd, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
            if said.returncode:
                return "git cannot say what changed"
            files = [Path(top) / x[3:] for x in os.fsdecode(said.stdout).split("\0") if len(x) > 3]
        else:
            files = _all(cwd)
    except (OSError, subprocess.SubprocessError) as e:
        return f"ccx cannot tell what changed ({type(e).__name__})"
    if files is None:
        return "ccx cannot tell what changed (no git, and too many files)"
    late = next((f for f in files if ".ccx" not in f.parts and _mtime(f) > since), None)          # ccx's own notes there
    return f"{late.name} was changed" if late else None


def _all(cwd: Path) -> list[Path] | None:
    out = []
    for d, _, names in os.walk(cwd):
        out += [Path(d) / n for n in names]
        if len(out) > LOOK_AT_MOST:
            return None
    return out


def starts(p, one: dict) -> None:
    """Counted before it starts: a run that takes the computer down with it must not do so for ever."""
    with _lock(p):
        got = _read(p)
        if e := got["runs"].get(one["rec"]["run_id"]):
            got["runs"][one["rec"]["run_id"]] = {"at": None, "idle": e.get("idle", 0) + 1, "cut": one["cut"]}
            _write(p, got)


def settle(p, drop=(), later=(), again: float | None = None) -> None:
    """After the alarm rang: forget `drop`, and set the next alarm, or none. `later`: those of `due` that could not go on
    yet; looked at `again`, without waking the computer for it."""
    with _lock(p):
        got = _read(p)
        for rid in drop:
            got["runs"].pop(rid, None)
        got["set"] = {"left": True}                     # the one that rang is spent
        for one in later:
            if e := got["runs"].get(one["rec"]["run_id"]):
                e.update(at=again, quiet=True, cut=one["cut"])
        try:
            _arm(p, got)
        finally:
            _write(p, got)


def tell(p, rid: str, why: str) -> None:
    """Write in a run's record why it does not go on by itself, for its receipt and the list of what waits."""
    try:
        rec = ledger.load_run(p, rid)
        rec["go_on"] = {"at": None, "why": why}
        ledger.write_record(p.runs / rid, rec)
    except (OSError, ValueError):
        pass
