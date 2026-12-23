"""`ccx stop w-...` and `ccx resume w-...` (experimental, effect Unknown; #917 §6): stopping a `ccx way --preset`
pipeline and going on from where it stopped. The running itself is `pipeline._drive`; this reads and checks its record
(`pipeline.json` in `<hub>/ccx/ways/<id>/`), holds the one lock that keeps two ccx processes from running it at once,
and works out what has to be agreed to before it goes on."""
from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path

from . import gitconfig, holds, ledger, oslock
from .config import Paths
from .pipeline import (DOC_PATHS, STOP_FILE, _drive, _finish, _kind_of, _record, _save, _seat_doc, _seat_of,
                       _spent, changes, head_of, keep_listing, load, lost, resolve)


WID = re.compile(r"w-[0-9A-Za-z][0-9A-Za-z-]{0,63}")
RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9A-Za-z]{1,32}")      # ledger.new_run_id's form: no path, no ".."
TREE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
LOCK_FILE = "run.lock"          # an OS lock (oslock) held by the one ccx process that runs the pipeline now
WHO_FILE = "run.lock.who"       # who that is, for the one turned away; the lock itself is the truth
LOCK_WAIT_S = 1.0               # outlasts `ccx stop` looking at the lock, not a run
CUT_KINDS = ("user_stopped", "interrupted")     # a run that ended like this did not finish: its session goes on
KEEP = object()                 # resume(max_usd=KEEP): the cap the pipeline was started with


class Busy(ValueError):
    """Another ccx process runs this pipeline now (#917 §6: two at once would run each stage twice)."""


PROGRESS = {"task": str, "seats": dict, "done": list, "runs": dict, "costs": dict, "unsettled": dict, "recheck": list,
            "docs": dict, "lead": str}
BROKEN = ("It cannot be stopped or continued by its id; each stage's run is still there (`ccx show <run id>`), and "
          "running the preset again starts from the first stage.")


def _folder(p: Paths, wid: str) -> Path:
    if not isinstance(wid, str) or not WID.fullmatch(wid):
        raise ValueError(f"{wid!r} is not a pipeline id: they look like w-20261216-101500-ab12 (`ccx way --preset` "
                         "prints it)")
    folder = p.state / "ways" / wid
    if not folder.is_dir():
        raise ValueError(f"there is no pipeline {wid} on this machine (nothing in {folder})")
    return folder


def _shape(rs: dict) -> str:
    """The first field of the progress that is not of the form ccx writes, or "" (#1256: a run id from the record
    becomes a path, a tree id a git argument)."""
    def rid(x) -> bool:
        return isinstance(x, str) and RUN_ID.fullmatch(x) is not None

    def tree(x) -> bool:
        return x is None or (isinstance(x, str) and TREE.fullmatch(x) is not None)
    bad = next((k for k, t in PROGRESS.items() if not isinstance(rs.get(k), t)), "")
    if bad:
        return bad
    checks = (
        ("runs", all(isinstance(k, str) and rid(v) for k, v in rs["runs"].items())),
        ("unsettled", all(rid(k) and isinstance(v, str) for k, v in rs["unsettled"].items())),
        ("costs", all(rid(k) for k in rs["costs"])),
        ("done", all(isinstance(x, str) for x in rs["done"] + rs["recheck"])),
        ("running", rs.get("running") is None or (
            isinstance(rs["running"], dict) and isinstance(rs["running"].get("stage"), str)
            and all(rs["running"].get(k) is None or rid(rs["running"][k]) for k in ("run_id", "continues")))),
        ("checking", rs.get("checking") is None or rid(rs["checking"])),
        ("docs", isinstance(rs["docs"].get("runs"), list) and tree(rs["docs"].get("start")) and all(
            isinstance(r, list) and len(r) == 2 and tree(r[0]) and tree(r[1]) for r in rs["docs"]["runs"])),
        ("tree", tree(rs.get("tree"))),
        ("spans", isinstance(rs.get("spans", {}), dict) and all(   # trees become git arguments (#1265)
            isinstance(k, str) and isinstance(v, list) and all(
                isinstance(x, dict) and rid(x.get("run")) and tree(x.get("from")) and tree(x.get("to")) for x in v)
            for k, v in rs.get("spans", {}).items())),
        ("parts", isinstance(rs.get("parts", {}), dict) and all(
            isinstance(v, dict) and all(isinstance(n, list) and all(isinstance(x, str) for x in n) for n in v.values())
            for v in rs.get("parts", {}).values())),
        ("counted", isinstance(rs.get("counted", {}), dict) and all(
            rid(k) and v in ("own", "unclear") for k, v in rs.get("counted", {}).items())),
        ("head", rs.get("head") is None or (           # becomes a git argument too (`ccx resume` compares it)
            isinstance(rs["head"], dict) and isinstance(rs["head"].get("sha"), str)
            and TREE.fullmatch(rs["head"]["sha"]) is not None
            and (rs["head"].get("branch") is None or (isinstance(rs["head"]["branch"], str)
                                                      and not rs["head"]["branch"].startswith("-"))))),
        ("judge", isinstance(rs.get("judge", {}), dict) and all(
            isinstance(k, str) and (v is None or rid(v)) for k, v in rs.get("judge", {}).items())),
        ("max_usd", rs.get("max_usd") is None or (isinstance(rs["max_usd"], (int, float))
                                                 and not isinstance(rs["max_usd"], bool) and rs["max_usd"] >= 0)),
    )
    return next((k for k, ok in checks if not ok), "")


def read(p: Paths, wid: str) -> tuple[dict, dict]:
    """The receipt and the progress of pipeline `wid`. ValueError, in words a person can act on, when the id is not a
    pipeline's, there is no such pipeline or its record cannot be read."""
    folder = _folder(p, wid)
    f = folder / "pipeline.json"
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"pipeline {wid} has no record ({f} is missing). {BROKEN}") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"the record of pipeline {wid} ({f}) cannot be read ({type(e).__name__}): it may have been "
                         f"damaged or edited by hand. {BROKEN}") from None
    rs = doc.get("progress") if isinstance(doc, dict) else None
    if not isinstance(rs, dict):
        raise ValueError(f"the record of pipeline {wid} ({f}) has nothing to continue from: it was written by a ccx "
                         f"that could not continue a pipeline yet, or it was damaged. {BROKEN}")
    bad = _shape(rs)
    if bad or not isinstance(doc.get("stages"), list) or not all(isinstance(s, dict) for s in doc["stages"]):
        raise ValueError(f"the record of pipeline {wid} ({f}) is damaged (field {bad or 'stages'!r}). {BROKEN}")
    try:
        for d in rs["seats"].values():
            _seat_of(d)
    except (KeyError, TypeError, AttributeError):
        raise ValueError(f"the record of pipeline {wid} ({f}) is damaged (field 'seats'). {BROKEN}") from None
    out = {k: v for k, v in doc.items() if k != "progress"}
    return out, rs


def _vouch(p: Paths, wid: str, rs: dict) -> None:
    """Every run the record names that has a record of its own says it is a run of this pipeline; ValueError when
    one does not (the record was edited or damaged): nothing is stopped or continued then (#1256)."""
    run = rs.get("running") or {}
    ids = ({*rs["runs"].values(), *rs["unsettled"], *rs["costs"], rs.get("checking"), run.get("run_id"),
            run.get("continues"), *rs.get("judge", {}).values()} - {None})
    for rid in sorted(ids):
        f = p.runs / rid / "run.json"
        if not f.exists():
            continue                                   # set in advance and never started: nothing to trust or not
        try:
            rec = ledger.read_record(f)
        except (OSError, ValueError):
            continue                                   # unreadable: said where it is used
        pl = rec.get("pipeline") if isinstance(rec, dict) else None
        own = pl.get("id") if isinstance(pl, dict) else None
        if own != wid:
            raise ValueError(f"the record of pipeline {wid} names run {rid}, which is not a run of this pipeline ("
                             + (f"it belongs to {own}" if own else "it belongs to no pipeline") + "): the record was "
                             f"edited or damaged, so nothing was stopped or continued. {BROKEN}")


class _Taken(Exception):
    pass


def _who(folder: Path) -> dict:
    try:
        w = json.loads((folder / WHO_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pid": None}
    return w if isinstance(w, dict) else {"pid": None}


def _holder(folder: Path) -> dict | None:
    """Who runs the pipeline now (its note), or None when nobody does. The OS lets go of the lock when its process
    ends however it ends, so a ccx that was killed never keeps anyone out."""
    f = folder / LOCK_FILE
    if not f.exists():
        return _unlocked(folder)        # a ccx that could not even make the lock file may still run it
    try:
        oslock.let_go(oslock.take(f, 0, _Taken))
    except _Taken:
        return _who(folder)
    except oslock.Unlockable:
        return _unlocked(folder)
    return None


def _unlocked(folder: Path) -> dict | None:
    """Where no lock can be taken: the note of a ccx that runs it without one, if that process still lives ("unsure":
    it cannot be confirmed), else None (#1256)."""
    from .runners import proc_start
    w = _who(folder)
    if not w.get("no_lock") or not isinstance(w.get("pid"), int):
        return None
    if w.get("host") not in (None, socket.gethostname()):
        return {**w, "unsure": True}
    if w.get("start") and proc_start(w["pid"]) != w["start"]:
        return None                    # that process has ended (its number is gone or taken by another)
    return {**w, "unsure": True}       # alive, or this platform cannot say


class _Lock:
    """One ccx process at a time runs a pipeline: a fresh run and every `ccx resume` take this, and a second one is
    refused (Busy) instead of running the same stages again beside it. An OS lock (ccx/oslock.py, as the merge and
    session locks): nothing is taken over by hand, so two that find one left behind cannot both get it. Where this
    file system takes no locks, it goes on without one and says so (`not_held`)."""

    def __init__(self, folder: Path, wid: str):
        self.folder, self.f, self.wid, self.fh, self.not_held = folder, folder / LOCK_FILE, wid, None, None

    def _busy(self) -> Busy:
        held = _who(self.folder)
        pid = held.get("pid")
        where = "" if held.get("host") in (None, socket.gethostname()) else f" on {held['host']}"
        return Busy(f"pipeline {self.wid} is already running (ccx process {pid or '?'}{where}): only one ccx runs it "
                    f"at a time, so nothing was started here. Wait for it to end, or stop it with `ccx stop "
                    f"{self.wid}`, then `ccx resume {self.wid}`")

    def __enter__(self):
        from .runners import proc_start
        me = {"pid": os.getpid(), "start": proc_start(os.getpid()), "host": socket.gethostname(), "since": time.time()}
        try:
            self.fh = oslock.take(self.f, LOCK_WAIT_S, self._busy)
        except oslock.Unlockable as e:
            self.not_held = (f"no lock: the pipeline's lock could not be taken here ({e}), so a second `ccx resume` "
                             "of it would not be turned away, and `ccx stop` cannot be sure whether it still runs")
            me["no_lock"] = True       # `ccx stop` reads it: "cannot tell", not "not running" (#1256)
        try:
            (self.folder / WHO_FILE).write_text(json.dumps(me), encoding="utf-8")
            self.wrote = True
        except OSError:
            self.wrote = False
        return self

    def __exit__(self, *exc):
        if getattr(self, "wrote", False):
            try:
                (self.folder / WHO_FILE).unlink()
            except OSError:
                pass
        if self.fh is not None:
            oslock.let_go(self.fh)
            self.fh = None
        return False


def _find_run(p: Paths, wid: str, stage: str, rs: dict, *, open_only: bool, scan: int = 400) -> str:
    """The newest run of this pipeline's `stage` that the progress does not know of yet (or, `open_only`, that is
    still `running`): the one a ccx cut off in it was running. "" = none."""
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)[:scan]
    except OSError:
        return ""
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json")
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("pipeline") != {"id": wid, "stage": stage}:
            continue
        if open_only and rec.get("state") == "running":
            return d.name
        if not open_only and d.name not in rs["costs"]:
            return d.name
    return ""


def _open_runs(p: Paths, wid: str, rs: dict) -> list[tuple[str, str]]:
    """(stage, run id) of this pipeline's runs whose record still says running: the stages not passed, and the one
    `running` names. `ccx resume` refuses to go on past one; `ccx stop w-...` stops it (the same list, #1256)."""
    found = [(n, r) for n, r in rs["runs"].items() if n not in rs["done"]]
    run = rs.get("running") or {}
    if run.get("stage"):
        rid = run.get("run_id") or _find_run(p, wid, run["stage"], rs, open_only=True)
        if rid:
            found.append((run["stage"], rid))
    out = []
    for n, r in found:
        try:
            open_ = _record(p, r).get("state") == "running"
        except (OSError, ValueError):
            open_ = False
        if open_ and (n, r) not in out:
            out.append((n, r))
    return out


def is_id(p: Paths, any_id: str) -> bool:
    """Does `ccx stop` / `ccx resume` mean a pipeline? Its id starts with w- (a run id is digits) and names no run."""
    return isinstance(any_id, str) and any_id.startswith("w-") and not (p.runs / any_id).is_dir()


def stop(p: Paths, wid: str, wait: float = 15.0) -> dict:
    """`ccx stop w-...`: no further stage starts, and the stage running now is stopped the way `ccx stop <run id>`
    stops a run. The answer says at which stage it stopped; when nothing runs it says so."""
    from .stop import stop_for_cli as stop_run
    out, rs = read(p, wid)
    _vouch(p, wid, rs)
    folder = p.state / "ways" / wid
    base = {"pipeline": wid}
    stage = (rs.get("running") or {}).get("stage")
    if _holder(folder) is None:
        opened = _open_runs(p, wid, rs)
        if opened:       # its ccx is gone and a run of it is still open: close that as `ccx stop` does
            stage, rid = opened[-1]
            res = stop_run(p, rid, wait)
            if res.get("status") == "stop_unknown":
                return {**base, **res, "stage": stage, "run": res}
            return {**base, "stopped": bool(res.get("stopped")), "stage": stage, "run_id": rid, "run": res,
                    "why": f"the pipeline's own ccx process was gone; its {stage} run {rid} was still open: "
                           f"{res.get('why') or 'it is stopped now'}", "resume": f"ccx resume {wid}"}
        state = out.get("state")
        why = "not running: nothing to stop"
        if state == "running":
            state = "interrupted"
            why += f" (its ccx process ended while it ran {stage or 'a stage'})"
        r = {**base, "stopped": False, "state": state, "why": why}
        if out.get("stopped_at"):
            r["stopped_at"] = out["stopped_at"]
        if state != "done" and not rs.get("final"):
            r["resume"] = out.get("resume") or f"ccx resume {wid}"
        return r
    unsure = bool((_holder(folder) or {}).get("unsure"))
    request = json.dumps({"ts": time.time(), "pid": os.getpid(), "host": socket.gethostname()})
    (folder / STOP_FILE).write_text(request, encoding="utf-8")
    try:                     # read again after the request went in: a check after the docs stage that started
        _, again = read(p, wid)  # meanwhile is seen here, or it saw the request itself (#1256)
        _vouch(p, wid, again)
        rs = again
    except ValueError:
        pass
    checking = rs.get("checking")
    planted = None
    if isinstance(checking, str) and (p.runs / checking).is_dir():
        # the check after the docs stage: that run has finished (`ccx stop <run id>` would say "not running"), so
        # the signal the check watches is put down here, and taken back below once the check is over
        planted = p.runs / checking / "stop.request"
        planted.write_text(request, encoding="utf-8")
        stage = "docs"
    running = rs.get("running") or {}
    rid = running.get("run_id") if isinstance(running.get("run_id"), str) else ""
    until = time.time() + min(wait, 5.0)
    while not rid:                    # a record from before run ids were set in advance: look for it
        try:
            _, rs = read(p, wid)
        except ValueError:
            break
        running = rs.get("running") or {}
        stage = running.get("stage") or stage
        rid = (running.get("run_id") if isinstance(running.get("run_id"), str) else
               _find_run(p, wid, stage, rs, open_only=True) if running else "")
        if rid or not running or time.time() > until or _holder(folder) is None:
            break
        time.sleep(0.2)
    stage = running.get("stage") or stage
    res = stop_run(p, rid, wait) if rid else None
    until = time.time() + wait
    while _holder(folder) is not None and time.time() < until:     # its own ccx writes the final state
        time.sleep(0.2)
    stopped = _holder(folder) is None
    rs_now = rs
    try:
        out, rs_now = read(p, wid)
    except ValueError:
        pass
    if planted is not None and (stopped or rs_now.get("checking") != checking):
        _take_back(planted, request)        # that check is over: a request left there would refuse its auto-merge
    if res and res.get("status") == "stop_unknown":
        return {**base, **res, "requested": True, "stage": stage, "run": res}
    r = {**base, "requested": True, "stopped": stopped}
    if stopped and not (out.get("state") == "stopped" and "`ccx stop`" in str(out.get("why") or "")):
        # it ended by itself before the request was seen: nothing was stopped; say how it really ended (#1256)
        _take_back(folder / STOP_FILE, request)
        r.update(requested=False, stopped=False, state=out.get("state"), stage=out.get("stopped_at"),
                 why=f"it had already ended by itself, so nothing was stopped: {out.get('state')}"
                     + (f" at {out['stopped_at']}" if out.get("stopped_at") else "")
                     + (f": {out['why']}" if out.get("why") else ""))
        if rid:
            r.update(run_id=rid, run=res)
        if out.get("state") != "done" and not rs_now.get("final"):
            r["resume"] = out.get("resume") or f"ccx resume {wid}"
        return r
    if stopped:
        r.update(state=out.get("state"), stage=out.get("stopped_at"),
                 why=f"stopped at {out.get('stopped_at')}: {out.get('why')}. The stages before it finished; the ones "
                     "after it did not start")
    elif unsure:
        r.update(state="unknown", stage=stage,
                 why="stop requested, but this file system takes no locks, so whether it still runs cannot be "
                     "confirmed: a stage running now stops at its next step and no further stage starts. See "
                     f"`ccx resume {wid}` once its ccx process {(_who(folder).get('pid') or '?')} has ended")
    else:
        r.update(state="running", stage=stage,
                 why=(f"stop requested: its {stage} stage is being stopped" + (f" ({res['why']})" if res and
                                                                                res.get("why") else "")
                      if stage else "stop requested: the pipeline is between two stages") +
                 "; it starts no further stage. See `ccx resume " + wid + "` once it has stopped")
    if rid:
        r.update(run_id=rid, run=res)
    if out.get("state") != "done":
        r["resume"] = out.get("resume") or f"ccx resume {wid}"
    return r


def _take_back(f: Path, request: str) -> None:
    """Remove the stop request `f` if it is still the one written here (a later one is someone else's)."""
    try:
        if f.read_text(encoding="utf-8") == request:
            f.unlink()
    except OSError:
        pass


def _stale(f: Path, began: float) -> bool:
    """Is the stop request `f` from before `began` (or unreadable)? A later one was made for this resume (#1256)."""
    try:
        ts = json.loads(f.read_text(encoding="utf-8")).get("ts")
    except (OSError, ValueError, AttributeError):
        return True
    return not isinstance(ts, (int, float)) or ts < began


def _settle(p: Paths, cfg: dict, out: dict, rs: dict, cwd: Path) -> None:
    """Before going on: the run a cut-off ccx was in (found by its pipeline field, closed by the sweep) becomes that
    stage's run, and what each unsettled run spent is read from its record now, so nothing is counted twice or left
    out. One that had ended on its own before its ccx was cut off is judged on the way, not continued (`judge`,
    #1256). A docs run cut off before its tree after it was taken counts as having made every change since (safe
    side)."""
    from .delegate import compact
    from .leadview import receipt_headline
    from .ways import _attempts, _unknown_n, _usd
    from .workspace import full_tree
    cut = rs.get("running")
    if cut:
        rid = cut.get("run_id") if isinstance(cut.get("run_id"), str) else ""
        if not (rid and (p.runs / rid / "run.json").exists()):     # set in advance, but it never wrote a record
            rid = "" if rid else _find_run(p, out["pipeline"], cut["stage"], rs, open_only=False)
        if rid:
            rs["unsettled"].setdefault(rid, cut["stage"])
            rs["runs"][cut["stage"]] = rid
            try:
                rec = _record(p, rid)
            except (OSError, ValueError):
                rec = {}
            # judged rather than continued: a run that ended on its own. Not one its cap stopped: that goes on in its
            # session once the cap allows, at the first resume that raises it (#1256)
            capped = rec.get("kind") == "max_usd" or bool(rec.get("max_usd"))
            if rec.get("state") not in (None, "running") and rec.get("kind") not in CUT_KINDS and not capped:
                rs.setdefault("judge", {})[cut["stage"]] = cut.get("continues")
        rs["running"] = None
    for rid, name in list(rs["unsettled"].items()):
        try:
            rec = _record(p, rid)
        except (OSError, ValueError):
            continue
        if rec.get("state") == "running":
            continue
        atts = _attempts(rec)
        usd, unknown = _usd(rec), _unknown_n(atts)
        if not atts and rec.get("session_id"):        # it talked to the model, and nothing says what that cost
            unknown = max(unknown, 1)
        rs["costs"][rid] = [round(usd, 6), unknown]
        del rs["unsettled"][rid]
        if name not in rs.get("judge", {}) and not any(r.get("run_id") == rid for r in out["stages"]):
            s = _seat_of(rs["seats"][_kind_of(name)])
            out["stages"].append({"stage": name, "run_id": rid, "who": s.rung, "pinned_model": s.model,
                                  "actual_model": rec.get("actual_model"),
                                  "headline": receipt_headline(compact(rec, cfg)), "ok": False,
                                  "status": rec.get("status"), "usd": round(usd, 6), "cut_off": True,
                                  **({"missing_cost_n": unknown} if unknown else {})})
            gitconfig.note(out["stages"][-1], rec.get("git_config_changed"), rec.get("git_held"))
    runs = rs["docs"]["runs"]
    if runs and runs[-1][1] is None and rs["runs"].get("docs") and "docs" not in rs["done"]:
        runs[-1][1] = full_tree(cwd)
        keep_listing(p.state / "ways" / out["pipeline"], cwd, runs[-1][1])


def _held_open(p: Paths, rs: dict, at: str) -> bool:
    """Did the write stage it goes on with end with git held (#1656), so that nobody knows how its run left the
    files?"""
    runs = (rs.get("spans") or {}).get(at) or []
    if not runs or runs[-1].get("to") or at in rs["done"]:
        return False
    if (rs.get("held") or {}).get(at) == runs[-1]["run"]:      # by somebody else's run, while this one worked
        return True
    try:
        return bool(_record(p, runs[-1]["run"]).get("git_held"))
    except (OSError, ValueError):
        return False


def _reseat(p: Paths, cfg: dict, out: dict, rs: dict, cwd: Path) -> tuple[list[str], list[str], dict]:
    """The stages that have not started a run yet are set up again by the configuration as it is now (#917 §6); the
    seats of the others stay. Returns (what changed, "stage: before -> now", for the person to agree to; problems that
    keep it from going on; the new seats, put into `rs` only once it goes on). A docs stage that has run takes its
    `paths` from now: a file put into them since no longer stops it."""
    started = {_kind_of(n) for n in rs["runs"]} | {_kind_of(r["stage"]) for r in out["stages"]}
    pending = [k for k in rs.get("order") or rs["seats"] if k not in started]
    changes: list[str] = []
    problems: list[str] = []
    seats: dict = {}
    if pending:
        try:
            lineup = resolve(p, cfg, out["preset"], cwd=cwd, caller=rs["lead"])
        except ValueError as e:
            return [], [f"preset {out['preset']!r} cannot be read now: {e}"], {}
        now = {s.kind: s for s in lineup.seats}
        problems += [x for x in lineup.problems if not x.startswith("stage ")]
        for k in pending:
            new = now.get(k)
            if new is None:
                problems.append(f"preset {out['preset']!r} has no {k} stage now; put it back, or run the preset anew")
                continue
            if new.problem:
                problems.append(f"{k}: {new.problem}")
                continue
            old = _seat_of(rs["seats"][k])
            if (old.rung, old.note, old.paths) != (new.rung, new.note, new.paths):
                said = f"{k}: {old.rung} -> {new.rung}" if old.rung != new.rung else f"{k}: same agent, note or paths changed"
                changes.append(said)
            seats[k] = _seat_doc(new)
    elif "docs" in rs["seats"] and "docs" not in rs["done"]:
        try:                          # a docs file put into `paths` since no longer stops it (#917 §6)
            stage = next((s for s in load(cfg, out["preset"]) if s.kind == "docs"), None)
        except ValueError:
            stage = None
        old = _seat_of(rs["seats"]["docs"])
        if stage is not None and stage.paths != old.paths:
            changes.append(f"docs paths: {', '.join(old.paths or DOC_PATHS)} -> {', '.join(stage.paths or DOC_PATHS)}")
            seats["docs"] = {**rs["seats"]["docs"], "paths": list(stage.paths) if stage.paths else None}
    return changes, problems, seats


def _moved(cwd: Path, then: dict | None, now: dict | None, files_same: bool) -> dict | None:
    """What `ccx resume` says when HEAD or the branch is not where the pipeline left it (#1256), or None. Committing
    what the stages changed is common: then the files are as they were, and it says so."""
    from .workspace import _git
    if not then or not now or then == now:
        return None
    a, b = then["sha"], now["sha"]
    if then.get("branch") != now.get("branch"):
        why = (f"you are on {('branch ' + now['branch']) if now.get('branch') else 'a detached HEAD'} now, not "
               f"{('branch ' + then['branch']) if then.get('branch') else 'the detached HEAD'} the pipeline ran on "
               f"(HEAD {a[:12]} -> {b[:12]})")
    else:
        on = f"branch {then['branch']}" if then.get("branch") else "the detached HEAD"
        if _git(cwd, "merge-base", "--is-ancestor", a, b)[0] == 0:
            rc, n = _git(cwd, "rev-list", "--count", f"{a}..{b}")
            why = f"{n if rc == 0 else 'some'} new commit(s) on {on} since it stopped (HEAD {a[:12]} -> {b[:12]})"
        else:
            why = (f"HEAD of {on} moved from {a[:12]} to {b[:12]}, and not by new commits on top (a reset, rebase or "
                   "amend)")
    why += ("; the files are as the pipeline left them, so only what is committed changed" if files_same else
            "; the files changed too (above)")
    return {"what": "HEAD", "then": then, "now": now,
            "why": why + ". `ccx undo` of its stages puts files back, not commits"}


def resume(p: Paths, cfg: dict, wid: str, *, yes: bool = False, max_usd=KEEP, runner=None, say=None) -> dict:
    """`ccx resume w-...` (experimental, effect Unknown): go on from where the pipeline stopped. The stages that
    passed are not run again; one cut off in its run continues that run (its session, model and effort); one that had
    ended before its ccx recorded it is judged, not run again; the rest start as usual. What needs the person's yes
    (`--yes`) first, without which nothing runs ($0): the working tree, HEAD or the branch is not as the pipeline left
    it (or cannot be compared), a stage not started yet would now be done by someone else, the last stage met a
    problem with the machine, or a snapshot the docs check needs is gone. With a check, changes made outside the
    pipeline are checked first; `ccx stop w-...` ends that check. `max_usd`: KEEP = the cap it was started with
    (kept in its record), None = no cap, a number = that cap; what was spent already counts towards it. Busy: another
    ccx runs it now."""
    from .recover import sweep
    from .workspace import full_tree, run_check
    folder = _folder(p, wid)
    began = time.time()
    with _Lock(folder, wid) as lock:
        # a stop from before this resume is cleared; one made after it began (while it waited for the lock) is this
        # resume's to obey. From here on a request is only looked at, never removed (#1256)
        if (folder / STOP_FILE).exists() and _stale(folder / STOP_FILE, began):
            try:
                (folder / STOP_FILE).unlink()
            except FileNotFoundError:
                pass
        out, rs = read(p, wid)                     # read once it is ours: nobody writes it meanwhile
        _vouch(p, wid, rs)
        cwd = Path(out["cwd"])
        sweep(p)
        cut = (rs.get("running") or {}).get("stage")
        _settle(p, cfg, out, rs, cwd)
        _save(folder, out, rs)
        base = {"pipeline": wid, "preset": out.get("preset"), "experimental": True, "ran": False}
        if lock.not_held:
            base["lock_note"] = lock.not_held
        if out.get("state") == "done":
            return {**base, "state": "done", "why": "it is done: nothing to go on with"}
        if rs.get("final"):
            return {**base, "state": out.get("state"), "stopped_at": out.get("stopped_at"),
                    "why": f"nothing to go on with: it ended because {rs['final']}. That is a result, not an "
                           "interruption, so going on would end the same way",
                    "next": out.get("next") or "fix it by hand, or run the preset again"}
        if not cwd.is_dir():
            return {**base, "state": out.get("state"), "why": f"its folder {cwd} is not there any more: nothing ran"}
        at = out.get("stopped_at") or cut or "?"
        for name, rid in _open_runs(p, wid, rs)[:1]:
            return {**base, "state": out.get("state"), "why": f"its {name} run {rid} is still open (its sub-agent "
                    f"may still be running): stop it first with `ccx stop {wid}`, then `ccx resume {wid}`. "
                    "Nothing ran"}
        if h := holds.held(cwd, "git"):          # #1656: nothing can be compared yet, so nothing is agreed to either
            return {**base, "state": out.get("state"), "stopped_at": at, "why": holds.said(h, "git"),
                    "next": f"nothing ran, $0: after that, `ccx resume {wid}`"}
        cap = rs.get("max_usd") if max_usd is KEEP else max_usd
        spent = _spent(rs)
        if cap and spent["usd"] >= cap:
            started = rs.get("max_usd")
            said = (f"the cap it was started with is ${cap:g}" + (f" ({rs['max_usd_from']})" if rs.get("max_usd_from")
                                                                    else "")
                    if max_usd is KEEP else f"--max-usd ${cap:g} is not more than that"
                    + (f" (it was started with ${started:g})" if started else ""))
            return {**base, "state": out.get("state"), "stopped_at": at, "spent_usd": round(spent["usd"], 6),
                    "max_usd": cap,
                    "why": f"nothing ran, $0: it has spent ${spent['usd']:.4f} so far, and {said}. To go on, give a "
                           f"higher cap: `ccx resume {wid} --max-usd <more than {spent['usd']:.4f}>`"}
        asks: list[dict] = []
        now = full_tree(cwd)
        keep_listing(folder, cwd, now)
        changed = changes(folder, cwd, rs["tree"], now) if rs.get("tree") and now else None
        judged = cut and cut in rs.get("judge", {})
        held_open = _held_open(p, rs, at)
        if changed is None:
            asks.append({"what": "working tree", "why": "git could not compare the working tree with how the pipeline "
                         "left it" + (" (its listing of that tree is gone)" if rs.get("tree") and lost(
                             folder, cwd, [rs["tree"]]) else "") + ", so changes made since cannot be listed"})
        elif changed:
            asks.append({"what": "working tree", "files": changed, "why": f"{len(changed)} file(s) differ from how the "
                         "pipeline left them" + (
                             f" (its {cut} stage had ended, but the pipeline had not written that down: these may be "
                             "its own changes)" if judged else
                             f" (its {cut} stage was cut off while it ran: some may be its own unfinished work)"
                             if cut else f" (git was held when its {at} stage stopped, so they could not be listed "
                             "then: some may be its own unfinished work)" if held_open else "")})
        head = head_of(cwd)
        moved = _moved(cwd, rs.get("head"), head, changed == [])
        if moved:
            asks.append(moved)
        lineup_changes, problems, seats = _reseat(p, cfg, out, rs, cwd)
        if problems:
            return {**base, "state": out.get("state"), "problems": problems,
                    "why": "the stages still to come cannot start as the configuration is now: fix the problems "
                           "above. Nothing ran"}
        if lineup_changes:
            asks.append({"what": "who does the stages still to come", "changes": lineup_changes,
                         "why": "not what you agreed to when it started: the cost may differ"})
        last = rs["runs"].get(at)
        try:
            env = bool(last) and at not in rs["done"] and _record(p, last).get("kind") == "env"
        except (OSError, ValueError):
            env = False
        if env:
            asks.append({"what": "environment", "why": f"its {at} stage stopped on a problem with the machine (kind "
                         "env): go on only once that is fixed, or the same wall is met and paid for again"})
        docs = rs["docs"]
        gone = (lost(folder, cwd, [docs.get("start"), *(t for r in docs["runs"] for t in r)])
                if "docs" in rs["recheck"] and not docs.get("unchecked_ok") else [])
        if gone:
            asks.append({"what": "docs check", "why": f"the listing of {len(gone)} snapshot(s) of the working tree the "
                         "docs stage is compared with is gone (not in the pipeline's folder, and git no longer has "
                         "it), so 'documentation only' cannot be checked. Look at what it changed first with `ccx "
                         f"undo {rs['runs'].get('docs')}`: with --yes the docs stage counts as passed without that "
                         "check"})
        if asks and not yes:
            return {**base, "state": out.get("state"), "stopped_at": at, "needs_yes": True, "to_agree": asks,
                    "next": f"nothing ran, $0: look at the items above; to go on with them, `ccx resume {wid} --yes`"}
        entry: dict = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "from": at}
        if asks:
            entry["agreed"] = asks
            if say:
                say([f"ccx resume {wid} --yes: you agreed to"] + [f"  {a['what']}: {a['why']}"
                                                                     + (f": {', '.join(a.get('files') or a.get('changes') or [])}"
                                                                        if a.get("files") or a.get("changes") else "")
                                                                     for a in asks])
        if changed and held_open:
            entry["unclear_changes"] = changed            # #1656: the stage's own row says so too
        elif changed:
            entry["accepted_changes"] = changed
            out["outside_changes_accepted"] = True        # "changes made outside the pipeline were accepted on resume"
        elif changed is None:
            entry["not_compared"] = ("git could not compare the working tree with how the pipeline left it; you "
                                     "agreed to go on (--yes)")
            out["outside_changes_accepted"] = True
        if moved:
            entry["accepted_head"] = moved["why"].split(". `ccx undo`")[0]
        if gone:
            docs["unchecked_ok"] = True
        if max_usd is not KEEP:
            entry["max_usd"] = cap
            rs["max_usd"], rs["max_usd_from"] = cap, "--max-usd on ccx resume" if cap else ""
        if lock.not_held:                 # said on the receipt it goes on to write, not only on this answer
            entry["no_lock"] = True
            out["lock_note"] = lock.not_held
        else:
            out.pop("lock_note", None)
        out.setdefault("resumes", []).append(entry)
        out.pop("for_the_person", None)           # looked at by now, or asked again
        # #1656: what a held stage left may be half done: it goes on first, and the check after it says how that is
        if (changed or changed is None) and out.get("check") and not held_open:
            chk = run_check(out["check"], cwd, stop_file=folder / STOP_FILE)
            said = ("stopped" if chk.get("stopped") else "passed" if chk.get("passed") else
                    "broken" if chk.get("broken") else "failed")
            entry["check"] = said
            git_said = f"; {gitconfig.said_held(chk['git_held'])}" if chk.get("git_held") else ""      # #1656
            if said == "stopped":
                out.update(state="stopped", stopped_at=at, why="stopped by `ccx stop` during the check run before "
                           "going on (no result): nothing went on" + git_said)
                return _finish(p, out, rs, folder, cap)
            if said != "passed":
                if chk.get("git_held"):          # #1656
                    out.update(state="failed", stopped_at=at, why=gitconfig.said_held(chk["git_held"]))
                    return _finish(p, out, rs, folder, cap)
                out.update(state="failed", stopped_at=at, why=(
                    f"the check could not test anything (check_broken, exit {chk.get('exit')})" if said == "broken"
                    else f"the check failed on the working tree with the changes made outside the pipeline (exit "
                         f"{chk.get('exit')})") + ", before anything went on: fix that, then resume again")
                return _finish(p, out, rs, folder, cap)
        rs["tree"] = now or rs.get("tree")
        rs["head"] = head or rs.get("head")
        rs["seats"].update(seats)
        for k in ("state", "stopped_at", "why", "headline", "summary", "next", "resume", "undo", "resets_at",
                  "undo_unclear", "unverified", "max_usd_reached"):
            out.pop(k, None)
        return _drive(p, cfg, out, rs, folder, cap, runner)
