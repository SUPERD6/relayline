"""`ccx stop w-...` and `ccx resume w-...` (experimental, effect Unknown; #917 §6): stopping a `ccx way --preset`
pipeline and going on from where it stopped. Moved out of pipeline.py unchanged; the running itself stays there
(`pipeline._drive`)."""
from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path

from . import ledger
from .config import Paths
from .pipeline import (DOC_PATHS, STOP_FILE, _drive, _finish, _kind_of, _record, _save, _seat_doc, _seat_of,
                       load, resolve, tree_changes)


WID = re.compile(r"w-[0-9A-Za-z][0-9A-Za-z-]{0,63}")


LOCK_FILE = "run.lock"                      # held by the one ccx process that runs the pipeline now


class Busy(ValueError):
    """Another ccx process runs this pipeline now (#917 §6: two at once would run each stage twice)."""


PROGRESS = {"task": str, "seats": dict, "done": list, "runs": dict, "costs": dict, "unsettled": dict, "recheck": list,
            "docs": dict, "lead": str}


def read(p: Paths, wid: str) -> tuple[dict, dict]:
    """The receipt and the progress of pipeline `wid`. ValueError, in words a person can act on, when the id is not a
    pipeline's, there is no such pipeline or its record cannot be read."""
    if not isinstance(wid, str) or not WID.fullmatch(wid):
        raise ValueError(f"{wid!r} is not a pipeline id: they look like w-20261216-101500-ab12 (`ccx way --preset` "
                         "prints it)")
    folder = p.state / "ways" / wid
    f = folder / "pipeline.json"
    if not folder.is_dir():
        raise ValueError(f"there is no pipeline {wid} on this machine (nothing in {folder})")
    broken = ("It cannot be stopped or continued by its id; each stage's run is still there (`ccx show <run id>`), "
              "and running the preset again starts from the first stage.")
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"pipeline {wid} has no record ({f} is missing). {broken}") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"the record of pipeline {wid} ({f}) cannot be read ({type(e).__name__}): it may have been "
                         f"damaged or edited by hand. {broken}") from None
    rs = doc.get("progress") if isinstance(doc, dict) else None
    if not isinstance(rs, dict):
        raise ValueError(f"the record of pipeline {wid} ({f}) has nothing to continue from: it was written by a ccx "
                         f"that could not continue a pipeline yet, or it was damaged. {broken}")
    bad = [k for k, t in PROGRESS.items() if not isinstance(rs.get(k), t)]
    if not bad and not isinstance(rs["docs"].get("runs"), list):
        bad = ["docs"]
    if bad or not isinstance(doc.get("stages"), list) or not all(isinstance(s, dict) for s in doc["stages"]):
        raise ValueError(f"the record of pipeline {wid} ({f}) is damaged (field {(bad or ['stages'])[0]!r}). {broken}")
    try:
        for d in rs["seats"].values():
            _seat_of(d)
    except (KeyError, TypeError, AttributeError):
        raise ValueError(f"the record of pipeline {wid} ({f}) is damaged (field 'seats'). {broken}") from None
    out = {k: v for k, v in doc.items() if k != "progress"}
    return out, rs


def _holder(folder: Path) -> dict | None:
    """Who runs the pipeline now (the lock's content), or None when nobody does: no lock, or its process is gone."""
    from .runners import pid_alive, same_process
    f = folder / LOCK_FILE
    try:
        text = f.read_text(encoding="utf-8")
        age = time.time() - f.stat().st_mtime
    except OSError:
        return None
    try:
        held = json.loads(text)
    except ValueError:
        held = None
    if not isinstance(held, dict) or type(held.get("pid")) is not int:
        return {"pid": None} if age < 5 else None          # being written right now, or left half-written long ago
    if held.get("host") != socket.gethostname():
        return held                                         # another machine (a shared hub): cannot be asked from here
    alive = pid_alive(held["pid"]) and same_process(held["pid"], held.get("start"))
    return held if alive else None


class _Lock:
    """One ccx process at a time runs a pipeline: a fresh run and every `ccx resume` take this, and a second one is
    refused (Busy) instead of running the same stages again beside it. A lock whose process is gone is taken over."""

    def __init__(self, folder: Path, wid: str):
        self.f, self.wid, self.mine = folder / LOCK_FILE, wid, None

    def __enter__(self):
        from .runners import proc_start
        me = {"pid": os.getpid(), "start": proc_start(os.getpid()), "host": socket.gethostname(), "since": time.time()}
        for _ in range(3):
            try:
                fd = os.open(self.f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                held = _holder(self.f.parent)
                if held:
                    pid = held.get("pid")
                    where = "" if held.get("host") in (None, socket.gethostname()) else f" on {held['host']}"
                    raise Busy(f"pipeline {self.wid} is already running (ccx process {pid or '?'}{where}): only one ccx "
                               f"runs it at a time, so nothing was started here. Wait for it to end, or stop it with "
                               f"`ccx stop {self.wid}`, then `ccx resume {self.wid}`") from None
                try:
                    before = self.f.read_bytes()
                    if self.f.read_bytes() == before:          # still the one judged gone: take it over
                        self.f.unlink()
                except OSError:
                    pass
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(me, fh)
            self.mine = me
            return self
        raise Busy(f"pipeline {self.wid}: its lock ({self.f}) could not be taken; try again in a moment")

    def __exit__(self, *exc):
        try:
            if json.loads(self.f.read_text(encoding="utf-8")).get("pid") == os.getpid():
                self.f.unlink()
        except (OSError, ValueError, AttributeError):
            pass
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


def is_id(p: Paths, any_id: str) -> bool:
    """Does `ccx stop` / `ccx resume` mean a pipeline? Its id starts with w- (a run id is digits) and names no run."""
    return isinstance(any_id, str) and any_id.startswith("w-") and not (p.runs / any_id).is_dir()


def stop(p: Paths, wid: str, wait: float = 15.0) -> dict:
    """`ccx stop w-...`: no further stage starts, and the stage running now is stopped the way `ccx stop <run id>`
    stops a run. The answer says at which stage it stopped; when nothing runs it says so."""
    from .stop import stop as stop_run
    out, rs = read(p, wid)
    folder = p.state / "ways" / wid
    base = {"pipeline": wid}
    stage = (rs.get("running") or {}).get("stage")
    if _holder(folder) is None:
        rid = _find_run(p, wid, stage, rs, open_only=True) if stage else ""
        if rid:          # its ccx was cut off while the stage ran, and that run is still open: close it as `ccx stop` does
            res = stop_run(p, rid, wait)
            return {**base, "stopped": bool(res.get("stopped")), "stage": stage, "run_id": rid, "run": res,
                    "why": f"the pipeline's own ccx process was gone (cut off at {stage}); its run {rid} was still "
                           f"open: {res.get('why') or 'it is stopped now'}", "resume": f"ccx resume {wid}"}
        state = out.get("state")
        why = "not running: nothing to stop"
        if state == "running":
            state = "interrupted"
            why += f" (its ccx process ended while it ran {stage or 'a stage'})"
        r = {**base, "stopped": False, "state": state, "why": why}
        if out.get("stopped_at"):
            r["stopped_at"] = out["stopped_at"]
        if state != "done" and not rs.get("final"):
            r["resume"] = f"ccx resume {wid}"
        return r
    request = json.dumps({"ts": time.time(), "pid": os.getpid(), "host": socket.gethostname()})
    (folder / STOP_FILE).write_text(request, encoding="utf-8")
    checking = rs.get("checking")
    if isinstance(checking, str) and (p.runs / checking).is_dir() and checking == Path(checking).name:
        # the check after the docs stage: that run has finished (`ccx stop <run id>` would say "not running"), so
        # the signal the check watches is put down here
        (p.runs / checking / "stop.request").write_text(request, encoding="utf-8")
        stage = "docs"
    running = rs.get("running") or {}
    rid = running.get("run_id") if isinstance(running.get("run_id"), str) else ""
    rid, until = rid, time.time() + min(wait, 5.0)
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
    try:
        out, _ = read(p, wid)
    except ValueError:
        pass
    r = {**base, "requested": True, "stopped": stopped}
    if stopped:
        r.update(state=out.get("state"), stage=out.get("stopped_at"),
                 why=f"stopped at {out.get('stopped_at')}: {out.get('why')}. The stages before it finished; the ones "
                     "after it did not start")
    else:
        r.update(state="running", stage=stage,
                 why=(f"stop requested: its {stage} stage is being stopped" + (f" ({res['why']})" if res and
                                                                                res.get("why") else "")
                      if stage else "stop requested: the pipeline is between two stages") +
                 "; it starts no further stage. See `ccx resume " + wid + "` once it has stopped")
    if rid:
        r.update(run_id=rid, run=res)
    if out.get("state") != "done":
        r["resume"] = f"ccx resume {wid}"
    return r


def _settle(p: Paths, cfg: dict, out: dict, rs: dict, cwd: Path) -> None:
    """Before going on: the run a cut-off ccx was in (found by its pipeline field, closed by the sweep) becomes that
    stage's run, and what each unsettled run spent is read from its record now, so nothing is counted twice or left
    out. A docs run cut off before its tree after it was taken counts as having made every change since (safe side)."""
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
        if not any(r.get("run_id") == rid for r in out["stages"]):
            s = _seat_of(rs["seats"][_kind_of(name)])
            out["stages"].append({"stage": name, "run_id": rid, "who": s.rung, "pinned_model": s.model,
                                  "actual_model": rec.get("actual_model"),
                                  "headline": receipt_headline(compact(rec, cfg)), "ok": False,
                                  "status": rec.get("status"), "usd": round(usd, 6), "cut_off": True,
                                  **({"missing_cost_n": unknown} if unknown else {})})
    runs = rs["docs"]["runs"]
    if runs and runs[-1][1] is None and rs["runs"].get("docs") and "docs" not in rs["done"]:
        runs[-1][1] = full_tree(cwd)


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


def resume(p: Paths, cfg: dict, wid: str, *, yes: bool = False, max_usd: float | None = None, runner=None,
           say=None) -> dict:
    """`ccx resume w-...` (experimental, effect Unknown): go on from where the pipeline stopped. The stages that
    passed are not run again; one cut off in its run continues that run (its session, model and effort); the rest
    start as usual. Two things need the person's yes (`--yes`) first, and without it nothing runs ($0): the working
    tree is not as the pipeline left it, or a stage not started yet would now be done by someone else. With a check,
    changes made outside the pipeline are checked first. Busy: another ccx runs it now."""
    from .recover import sweep
    from .workspace import full_tree, run_check
    out, rs = read(p, wid)
    folder = p.state / "ways" / wid
    cwd = Path(out["cwd"])
    with _Lock(folder, wid):
        sweep(p)
        cut = (rs.get("running") or {}).get("stage")
        _settle(p, cfg, out, rs, cwd)
        _save(folder, out, rs)
        base = {"pipeline": wid, "preset": out.get("preset"), "experimental": True, "ran": False}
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
        busy = [(n, r) for n, r in rs["runs"].items() if n not in rs["done"]]
        for name, rid in busy:
            try:
                open_ = _record(p, rid).get("state") == "running"
            except (OSError, ValueError):
                open_ = False
            if open_:
                return {**base, "state": out.get("state"), "why": f"its {name} run {rid} is still open (its sub-agent "
                        f"may still be running): stop it first with `ccx stop {wid}`, then `ccx resume {wid}`. "
                        "Nothing ran"}
        asks: list[dict] = []
        now = full_tree(cwd)
        changed = tree_changes(cwd, rs["tree"], now) if rs.get("tree") and now else None
        if changed is None:
            asks.append({"what": "working tree", "why": "git could not compare the working tree with how the pipeline "
                         "left it, so changes made since cannot be listed"})
        elif changed:
            asks.append({"what": "working tree", "files": changed, "why": f"{len(changed)} file(s) differ from how the "
                         "pipeline left them" + (f" (its {cut} stage was cut off while it ran: some may be its own "
                                                 "unfinished work)" if cut else "")})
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
        if changed:
            entry["accepted_changes"] = changed
            out["outside_changes_accepted"] = True        # "changes made outside the pipeline were accepted on resume"
        out.setdefault("resumes", []).append(entry)
        if changed and out.get("check"):
            chk = run_check(out["check"], cwd)
            entry["check"] = "passed" if chk.get("passed") else "failed"
            if not chk.get("passed"):
                out.update(state="failed", stopped_at=at, why=f"the check failed on the working tree with the changes "
                           f"made outside the pipeline (exit {chk.get('exit')}), before anything went on: fix that, "
                           "then resume again")
                return _finish(p, out, rs, folder, max_usd)
        rs["tree"] = now or rs.get("tree")
        rs["seats"].update(seats)
        try:
            (folder / STOP_FILE).unlink()
        except FileNotFoundError:
            pass
        for k in ("state", "stopped_at", "why", "headline", "summary", "next", "resume", "undo", "resets_at",
                  "unverified"):
            out.pop(k, None)
        return _drive(p, cfg, out, rs, folder, max_usd, runner)
