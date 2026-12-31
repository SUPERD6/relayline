"""Work that goes on by itself: a run that waits for a usage limit to come back, and one a restart or a power cut ended.
While there is such a run, or one that a power cut could end, Windows keeps an alarm for this ccx folder (ccx/alarm.py);
when it rings, ccx/commands/go_on.py looks here for what is due. Off as shipped: `run.go_on`. What waits is listed in
ccx/waitlist.py."""
from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import alarm, awake, jobcost, ledger, notin, paidreview, runners, waitlist
from .config import load_config
from .fixrounds import NOTHING_RAN
from .gitpaths import unquoted
from .gitstate import git, git_z
from .queueruns import runner
from .receipt import _tokens
from .stop import dispatch_mark
from .untracked import blobs
from .wake import trial_hub
from .workspace import tree_state

HERE = os.name == "nt" or sys.platform == "darwin"      # where a computer is kept awake, or woken
TRIES = 3                       # in a row, with next to nothing done: then a person looks
NOTHING_DONE = 1000             # tokens: a run the limit stopped again at once used none
MARGIN_S = 120.0                # after the limit is said to be back
KEEP_S = 7.5 * 86400            # a weekly limit comes back within 7 days
ALARM_DAYS = alarm.DAYS - 1      # an alarm cannot be set for later: Windows deletes it by then
DIED_S = 180.0                  # a run that worked shows a sign of life every minute (delegate's heartbeat)
LOOK_AT_MOST = 20000            # files of a folder without git


clock_base = runners.clock_base if os.name == "nt" else awake.began        # a night with the lid closed is no restart
LISTS = "lists"                 # `run.go_on`: only a queue whose whole list the person said yes to


def on(p, cfg: dict) -> bool:
    """For a queue with the person's yes. Where there is no alarm it goes on once somebody is there (listwake.kick)."""
    return may(p) and wanted(cfg)


def runs_on(p, cfg: dict) -> bool:
    """For a single run too."""
    return may(p) and alarm.here() and (cfg.get("run") or {}).get("go_on") is True


def wanted(cfg: dict) -> bool:
    return (cfg.get("run") or {}).get("go_on") in (True, LISTS)


def may(p) -> bool:
    """A trial hub never registers anything on the computer it runs on."""
    return not os.environ.get("CCX_NO_ALARM") and not trial_hub(p)


def look(p, got: dict) -> None:
    """Those of the list that ended without their ccx (its window was closed, say), which could not write down here what
    became of them: one that waits for its limit gets its time, one that went down with the computer stays."""
    for rid, e in list(got["runs"].items()):
        if e.get("at") is not None or e.get("new"):
            continue
        try:
            rec = ledger.load_run(p, rid)
        except (FileNotFoundError, ValueError):
            rec = {}
        except OSError:                                 # not to be read at this moment
            continue
        if rec.get("state") == "running":
            continue
        e["at"] = back_at(rec)[0]
        if e["at"] is None and not (rec and _cut(p, rid, e)):
            del got["runs"][rid]
    for key, e in list(got["lists"].items()):
        if list_gone(p, key, e):
            del got["lists"][key]


# ---------------------------------------------------------------- a run begins and ends
def own(rec: dict) -> bool:
    """Work somebody gave ccx, that ccx alone goes on with: not a question, a review, a piece of a queue (`ccx q run` goes
    on with those), or a run inside another one."""
    label = str(rec.get("label") or "")
    return not (rec.get("ephemeral") or rec.get("parent_run") or rec.get("pipeline")
                or rec.get("queue_dispatch_id") or label.startswith((*ledger.OWN_LABELS, "q:"))
                or str(rec.get("caller") or "").startswith("ccx"))


def paid(rec: dict, cfg: dict) -> str | None:
    """Who in it is, or may be, billed per token, as the reason why it does not go on with nobody there."""
    agents = [rec.get("agent"), rec.get("to"), *(a.get("agent") for a in ledger.attempts_of(rec))]
    if rec.get("mode") == "write" and rec.get("review_mode") != "off":
        rc = cfg.get("review") or {}
        also = rc.get("also") or []
        agents += [rec.get("reviewer"), *(rc.get("by") or {}).values(), *([also] if isinstance(also, str) else also)]
    who = rec.get("to") if rec.get("provider") else next(
        (a for a in (str(x).split(":")[0] for x in agents if x) if paidreview.per_token(cfg, a)), None)
    return f"{who}, which does or may review this work, is billed per token" if who else None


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
        if runs_on(p, self.cfg):
            self._start(self._begin)

    def _start(self, what, *args) -> None:
        t = threading.Thread(target=what, args=args, name="ccx-standby", daemon=True)
        t.start()
        self.threads.append(t)

    def _begin(self) -> None:
        while self.beat.record is None and not self.over.wait(0.2):     # its record is written once all is prepared
            pass
        rec = self.beat.record                          # there also when all of it was over within that time
        if rec is None or not own(rec) or paid(rec, self.cfg):
            return
        try:
            with waitlist.lock(self.p):
                got = waitlist.read(self.p)
                before = _before(got["runs"], rec)
                idle = max((e.get("idle", 0) for e in before), default=0) if rec.get("went_on") else 0
                got["runs"][rec["run_id"]] = {"at": None, "idle": idle}
                try:
                    waitlist.arm(self.p, got)
                finally:
                    waitlist.write(self.p, got)
        except Exception as e:  # noqa: BLE001 — the work itself goes on; the receipt says it
            self.why = str(e)[:300]

    def end(self) -> None:
        """The run is over, whatever became of it. What is to go on by itself is written in its record."""
        self.over.set()
        for t in self.threads:
            t.join(30)
        if self.cfg is None or not may(self.p):
            return
        rec = self.beat.record
        try:
            cfg = load_config(self.p)                   # as it is now: it may have been switched while this worked
            if not runs_on(self.p, cfg):
                waitlist.clear(self.p, why="it was switched off", runs_only=on(self.p, cfg))
                return
            if rec is None or not own(rec):
                return
            run_dir = self.p.runs / rec["run_id"]
            by = ledger.final_holder(run_dir)
            if by and by[1].get("pid") != os.getpid():
                waitlist.clear(self.p, rec["run_id"])            # `ccx stop --abandon`, say: that record stands
                return
            self._settle(rec, cfg)
            return
        except Exception as e:  # noqa: BLE001 — the work is done; the receipt says it
            said = {"at": None, "why": str(e)[:300]}
        if rec is not None:
            self._say(rec, said)

    def _say(self, rec: dict, said: dict) -> None:
        rec["go_on"] = said                             # for its receipt
        waitlist.put(self.p, rec["run_id"], said)

    def _settle(self, rec: dict, cfg: dict) -> None:
        at, why = back_at(rec)
        if at and (why := paid(rec, cfg)):
            at = None
        with waitlist.lock(self.p):
            got = waitlist.read(self.p)
            mine = got["runs"].pop(rec["run_id"], {})
            try:                                        # called off after it had ended, before this
                if at and (dispatch_mark(self.p).exists()
                           or _settled(self.p, ledger.load_run(self.p, rec["run_id"]), ledger.read_verdicts(self.p))):
                    at, why = None, "it was called off"
            except (OSError, ValueError) as e:
                at, why = None, str(e)[:300]
            idle = 0 if _tokens(rec)["tokens"] >= NOTHING_DONE else mine.get("idle", 0)
            if at and idle >= TRIES:
                at, why = None, f"it went on by itself {idle} times in a row and got nowhere"
            if at:
                got["runs"][rec["run_id"]] = {"at": at, "idle": idle}
            look(self.p, got)
            try:
                waitlist.arm(self.p, got)
            except OSError as e:
                got["runs"].pop(rec["run_id"], None)
                at, why = None, str(e)[:300]
                with contextlib.suppress(OSError):      # without this one: nothing may stay behind for it
                    waitlist.arm(self.p, got)
            finally:
                waitlist.write(self.p, got)
        if at or why or self.why:                       # outside: whoever judges the run holds its lock and wants the list
            self._say(rec, {"at": at} if at else {"at": None, "why": why or self.why})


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
    # when several vendors had the job, the first of them that is back: the last one is asked, has none left, and hands it on
    ats = [x.get("resets_at") for k in ("quota_stop", "quota_no_switch") if isinstance(x := rec.get(k), dict)]
    at = min((x for x in ats if ledger.is_finite_num(x) and x > (rec.get("ts") or 0)), default=None)
    if at is None:
        return None, "the tool did not say when its limit is back"
    if at > time.time() + ALARM_DAYS * 86400:
        return None, "its limit is back only in more than a week"
    return at + MARGIN_S, None


# ---------------------------------------------------------------- the alarm rang
def due(p, cfg: dict, failed, now: float | None = None) -> tuple[list[dict], dict[str, str]]:
    """([{"key": its id, "rec", "why", "cut"}] of what goes on now, {run id: why not, for those that never will}). Everything
    is looked at anew: hours or days have passed. `failed(run id)`: a context that keeps what goes wrong with one from the others."""
    now, go, never = now or time.time(), [], {}
    verdicts = ledger.read_verdicts(p)
    for rid, e in waitlist.listed(p).items():
        with failed(rid):
            one = _due(p, cfg, rid, e, verdicts, now)
            if isinstance(one, str):
                never[rid] = one
            elif one:
                go.append(one)
    return go, never


def _due(p, cfg: dict, rid: str, e: dict, verdicts: dict, now: float) -> dict | str | None:
    """One of them: what goes on, why it never will, or None: it waits."""
    if (e.get("at") or 0) > now:
        return None
    try:
        rec = ledger.load_run(p, rid)
    except (FileNotFoundError, ValueError):
        return ""
    if rec.get("state") == "running":
        return None                                     # at work, or its ccx cannot be asked: the next sweep closes it
    at, _ = back_at(rec)
    if not e.get("at") and at and at > now:              # none kept: its ccx ended before it could, or was cut off again
        return None
    cut = _cut(p, rid, e) if rec.get("kind") == "interrupted" else None
    if not cut and not at:
        return ""
    if _settled(p, rec, verdicts):
        return ""
    if (no := _not_any_more(p, cfg, rec, cut or _ended(p.runs / rid), now)) is not None:
        return no
    if e.get("idle", 0) >= TRIES:
        return f"it went on by itself {e['idle']} times in a row and got nowhere"
    return {"key": rid, "rec": rec, "why": "restart" if cut else "quota", "cut": cut}


def _settled(p, rec: dict, verdicts: dict) -> bool:
    """Has somebody stopped, judged or dismissed it?"""
    return bool(rec.get("dismissed") or rec["run_id"] in verdicts or (rec.get("verdict") or {}).get("ok") is not None
                or (p.runs / rec["run_id"] / "stop.request").exists())


def _not_any_more(p, cfg: dict, rec: dict, since: float, now: float) -> str | None:
    """Why a run that waited is not gone on with, "" when that needs no words; None: go on."""
    rid = rec["run_id"]
    if not own(rec) or rec.get("host") not in (None, socket.gethostname()):
        return ""
    if now - since > KEEP_S:
        return "it waited for more than a week"
    if who := paid(rec, cfg):
        return who
    if any(jobcost.when(r) > jobcost.when(rec) and r.get("kind") not in NOTHING_RAN for r in jobcost.runs(p, rec)[0].values()):
        return ""                                       # another run went on with it
    cwd = Path(rec.get("cwd") or "")
    if rec.get("cwd") and cwd.anchor and not os.path.exists(cwd.anchor):
        return None                                     # a drive that is not there yet after a restart: go_on.py waits
    if not rec.get("cwd") or not cwd.is_dir():
        return f"its folder {cwd} is not there"
    if rec.get("mode") != "read" and (what := _changed(p, rid, cwd, since)):
        return f"{what} since it stopped, so somebody has worked there"
    return taken_out(p, rec)


def taken_out(p, rec: dict) -> str | None:
    """Did `ccx undo` take what this run goes on from out of the project? Whatever is checked out there now."""
    if not (project := notin.project_of(rec)):
        return None
    from .stillthere import not_wanted_back                    # here: every run loads this module
    why = not_wanted_back(p, project, [rec["run_id"]], f"ccx verify {rec['run_id']} --ok 0", at=None)
    return why and f"{why}. To go on with it all the same: `ccx resume {rec['run_id']} \"go on\"`"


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
    return _went_down(_mtime(run_dir / "beat"), _ended(run_dir))


def list_cut(p, key: str, e: dict) -> float | None:
    """As `_cut`, for a queue: nobody closes one that ended without its ccx."""
    return e.get("cut") or (None if e.get("at") else _went_down(_mtime(waitlist.beat(p, key)), time.time()))


def list_gone(p, key: str, e: dict) -> bool:
    """Is its `ccx q run` over without a word, and the computer did not go down under it (its window was closed, say)? One that
    go_on.py starts at this moment ("new") is not."""
    return e.get("at") is None and not e.get("new") and not runner(Path(e["root"])) and not list_cut(p, key, e)


def _went_down(alive: float, closed: float) -> float | None:
    """When the computer went down under what showed its last sign of life at `alive` and was found to be over at `closed`."""
    down, up = _last_shutdown(), clock_base()
    if not alive:
        return None
    if alive <= down + 1 and closed >= down:
        return down if down - alive < DIED_S else None      # shut down in order, whether or not Windows began anew after it
    return up if alive < up <= closed + 1 else None         # no shutdown since that sign of life, and yet it began anew


def _changed(p, rid: str, cwd: Path, since: float) -> str | None:
    """What is not as that run left it, in words; None = nothing. Told from the content, as `ccx resume` does; from the
    files' times for a run that could not write down how it left them (a power cut), and in a folder without git."""
    try:
        snap = json.loads((p.runs / rid / "undo.json").read_text(encoding="utf-8"))
        left, repo = snap["after"], Path(snap["repo"])
        now = tree_state(cwd)
        if (was := snap.get("end_branch")) is not None and was != (ref := git(cwd, "symbolic-ref", "-q", "HEAD").stdout.strip()):
            return f"branch {ref.removeprefix('refs/heads/')} is checked out" if ref else "another commit is checked out, on no branch,"
        if left and now:
            as_left = [{k: s.get(k) for k in ("head", "tree")} | {"new": {unquoted(n): t.get(unquoted(n)) for n in s["untracked"]
                                                                          if not unquoted(n).startswith(".ccx/")}}
                       for s, t in ((left, snap.get("end_blobs") or {}), (now, blobs(repo, now["untracked"])))]
            if as_left[0] != as_left[1]:
                return touched(cwd, since) or "the files are not as it left them"
            # too long, or too many, to be compared by what is in them
            late = next((n for n, t in as_left[1]["new"].items() if t is None and _mtime(repo / n) > since + 5), None)
            return f"{late} was changed" if late else None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass
    return touched(cwd, since)


def touched(cwd: Path, since: float) -> str | None:
    """What somebody changed in that folder after `since`, in words; None = nothing seen. A folder changes with what is
    created or deleted in it."""
    since += 5
    try:
        log = git(cwd, "rev-parse", "--git-path", "logs/HEAD")
        if log.returncode == 0:
            if _mtime(cwd / log.stdout.rstrip("\r\n")) > since:
                return "git has something new (a commit, another branch)"
            top = git(cwd, "rev-parse", "--show-toplevel").stdout.rstrip("\r\n")
            said = git_z(cwd, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
            if said.returncode:
                return "git cannot say what changed"
            kept = git_z(cwd, "ls-files", "-z", "--full-name", ":/")        # one put back to what git has is in no status
            names = [x[3:] for x in os.fsdecode(said.stdout).split("\0") if len(x) > 3]
            files = [Path(top) / x for x in {*names, *os.fsdecode(kept.stdout).split("\0")} if x]
            files += {f.parent for f in files}
        else:
            files = _all(cwd)
    except (OSError, subprocess.SubprocessError) as e:
        return f"ccx cannot tell what changed ({type(e).__name__})"
    if files is None:
        return "ccx cannot tell what changed (no git, and too many files)"
    late = [f for f in files if ".ccx" not in f.parts and _mtime(f) > since]                      # ccx's own notes there
    late.sort(key=Path.is_dir)
    if not late:
        return None
    return f"{late[0].name} was changed" if not late[0].is_dir() else f"something was created or deleted in {late[0].name}"


def _all(cwd: Path) -> list[Path] | None:
    out = []
    for d, _, names in os.walk(cwd):
        out += [Path(d), *(Path(d) / n for n in names)]
        if len(out) > LOOK_AT_MOST:
            return None
    return out


def starts(p, cfg: dict, one: dict, new: str) -> bool:
    """May it start now, as the run `new`? Looked at once more: minutes may have passed since `due`, and a person may have
    stopped, judged or changed something. When not, `due` says why the next time it looks. Counted before it starts: a run
    that takes the computer down with it must not do so for ever."""
    rid = one["rec"]["run_id"]
    if _not_any_more(p, cfg, ledger.load_run(p, rid), one["cut"] or _ended(p.runs / rid), time.time()) is not None:
        return False
    with waitlist.lock(p):                              # last, and nothing slow in it: a stop meanwhile waits for it
        got = waitlist.read(p)
        e = got["runs"].get(rid)
        if (not e or not runs_on(p, load_config(p)) or dispatch_mark(p).exists()
                or _settled(p, ledger.load_run(p, rid), ledger.read_verdicts(p))):
            return False
        got["runs"][rid] = {**e, "at": None, "idle": e.get("idle", 0) + 1, "cut": one["cut"], "new": new}
        waitlist.write(p, got)
    return True


def not_started(p, rid: str) -> None:
    """`starts` said yes, and then no work came of it: no process, or one that found its tool's plan nearly used up."""
    with waitlist.lock(p):
        got = waitlist.read(p)
        if (e := got["runs"].get(rid, {})).pop("new", None):
            e["idle"] = max(0, e.get("idle", 0) - 1)
            waitlist.write(p, got)


def settle(p, drop=(), later=(), again: float | None = None) -> None:
    """After the alarm rang: forget `drop`, and set the next alarm, or none. `later`: those of `due`, here and in listwake.py,
    that could not go on yet; looked at `again`, without waking the computer for it."""
    with waitlist.lock(p):
        got = waitlist.read(p)
        for part in (got["runs"], got["lists"]):
            for key in drop:
                part.pop(key, None)
            for one in later:
                e = part.get(one["key"])
                if e and waitlist.same(one.get("seen", e), e):      # as it was then: a person's own may be at work by now
                    e.update(at=again, quiet=True, cut=one["cut"])
        _set_anew(p, got)


def stumbled(p, again: float, only: list[str] | None = None) -> None:
    """ccx itself failed when the alarm rang, at those or before it came to any (`only` None: all that were due): looked at
    `again`, but not for ever. One that is at work, or whose time has not come, keeps what it has."""
    given_up, now = [], time.time()
    with waitlist.lock(p):
        got = waitlist.read(p)
        for rid, e in list(got["runs"].items()):
            if rid in only if only is not None else (e.get("at") or 0) <= now:
                try:
                    rec = ledger.load_run(p, rid)
                except (OSError, ValueError):
                    rec = {}
                if rec.get("state") == "running":
                    continue
                e["errors"] = e.get("errors", 0) + 1
                at = e.get("at") or back_at(rec)[0] or (now if rec else None)       # none: `look` finds out
                e.update({"at": again, "quiet": True} if at and at <= now else {"at": at})
                if e["errors"] >= TRIES:
                    given_up.append(rid)
                    del got["runs"][rid]
        for key, e in list(got["lists"].items()):
            if (key in only if only is not None else (e.get("at") or 0) <= now) and not runner(Path(e["root"])):
                if list_gone(p, key, e):
                    del got["lists"][key]
                    continue
                e.pop("new", None)
                e.update(cut=list_cut(p, key, e), at=again, quiet=True, errors=e.get("errors", 0) + 1)
                if e["errors"] >= TRIES:
                    del got["lists"][key]
        _set_anew(p, got)
    for rid in given_up:
        waitlist.tell(p, rid, f"ccx failed at it {TRIES} times: see {p.state / 'go-on-error.txt'}")


def _set_anew(p, got: dict) -> None:
    got["set"] = {"left": True}                         # the one that rang is spent
    look(p, got)
    try:
        waitlist.arm_or_say(p, got)
    finally:
        waitlist.write(p, got)
