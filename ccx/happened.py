"""Who did what, and when, in one job: the lines of a run's events.jsonl (ccx/events.py) that follow from its records.
ledger.write_record is the one place where a run's record is written, and it hands each version to `keep`: what the record
says and the file does not yet is added. So the two cannot tell different stories, and a line that could not be written is
made up for by the next version that still says it. Who it was stands in the records themselves, written by whoever did it (lead.behind)."""
from __future__ import annotations

import math
import sys
from datetime import datetime
from pathlib import Path

from . import events, hookbudget
from .assessment import in_words, not_seen_to_run, review_shown
from .jsonfile import read_json
from .printed import one_line

WAIT = 0.3                      # for another ccx that writes there: the caller may hold a lock others wait for
# what undone.json says was not taken back
UNDO_LISTS = ("not_undone", "not_moved", "not_restored", "new_left", "left_untracked", "left_ignored")
_APART = ("dismissed", "left_out", "piece", "abandoned")        # each of these beside others of its kind, not in their place
_said: set[str] = set()


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _rows(v) -> list[dict]:
    return [_dict(x) for x in v] if isinstance(v, list) else []


def number(v) -> float:
    return v if isinstance(v, (int, float)) else 0


def _data(**fields) -> dict:
    """What is known of it: short values only, so that nothing a person or an AI wrote gets in."""
    out = {}
    for k, v in fields.items():
        if isinstance(v, str) and v:
            out[k] = v.encode("utf-8", "replace").decode()[:200]
        elif isinstance(v, (bool, int)) or isinstance(v, float) and math.isfinite(v):
            out[k] = v
    return out


def _by(src: dict) -> tuple[str, dict]:
    """(who, what else is known of them): from a record that lead.behind was written into."""
    who = src.get("who")
    return who if who in events.WHO else "unknown", {k: src.get(k) for k in ("by", "grant")}


def _check(chk: dict, **more) -> tuple[str, str, dict]:
    return "check", "ccx", _data(**more, unconfirmed=bool(not_seen_to_run(chk)) or None, **{k: chk.get(k) for k in ("passed", "broken", "stopped", "seconds")})


def facts(run_dir: Path, rec: dict) -> list[tuple[str, str, dict]]:
    """[(kind, who, data)] that this record, its stop.request and its undone.json say, oldest first; [] for a run of an
    older ccx, which did not write down who: its lines would have wrong times."""
    began = _dict(rec.get("started_by"))
    if "who" not in began:
        return []
    who, more = _by(began)
    out = [("start", who, _data(
        ts=rec.get("ts"), mode=rec.get("mode"), **more, parent=rec.get("parent_run"), after=rec.get("resumed_from") or rec.get("review_of"),
        fix=rec.get("review_round") or None, new_task=bool(rec.get("continued")) or None))]
    for n, a in enumerate(_rows(rec.get("attempts")), 1):
        out.append(("attempt", "ccx", _data(n=n, **{k: a.get(k) for k in (
            "agent", "model", "effort", "ok", "kind", "seconds")})))
    checks = [] if rec.get("checks_of") else _rows(rec.get("checks"))       # else of the run that finished this one's work
    out += [_check(c, n=n) for n, c in enumerate(checks, 1)]
    if last := _dict(rec.get("check")):                     # the one that counts, when it is not the last of them as it was
        row = _check(last)
        if not checks or row != _check(checks[-1]):
            out.append(("check", "ccx", {**row[2], "counts": True}))
    if review := _dict(rec.get("review")):
        found, shown = review.get("issues"), review_shown(review)
        out.append(("review", "ccx", _data(run=review.get("run_id"), verdict=review.get("verdict"), by=review.get("by"),
                                           shown=shown if shown != review.get("verdict") else None, late=review.get("late") or None,
                                           issues=len(found) if isinstance(found, list) else found)))
    asked, why = read_json(run_dir / "stop.request")
    if asked or why:
        who, more = _by(asked or {})
        out.append(("stop", who, _data(ts=_dict(asked).get("ts"), **more)))
    if rec.get("state") not in (None, "running"):
        out.append(("end", "ccx", _data(state=rec["state"], ok=rec.get("ok"), kind=rec.get("kind"))))
    later = []
    for name in ("verdict", "dismissed", "left_out"):
        if said := _dict(rec.get(name)):
            who, more = _by(said)
            later.append(("verdict", who, _data(ts=said.get("ts"), **more, **(
                {"ok": said.get("ok"), "soft": said.get("soft")} if name == "verdict" else {name: True}))))
    done, why = read_json(run_dir / "undone.json")
    if done or why:
        done = done or {}
        who, more = _by(done)
        out_of = [x for k in UNDO_LISTS if isinstance(done.get(k), list) for x in done[k]]
        later.append(("undo", who, _data(ts=done.get("ts"), **more, **{"with": done.get("undone_with")}, left=len(out_of) or None)))
    return out + sorted(later, key=lambda r: number(r[2].get("ts")))


def _which(kind: str, data: dict) -> tuple:
    return kind, data.get("n"), data.get("counts"), *(data.get(k) for k in _APART)


def missing(rows: list[dict], said: list[tuple[str, str, dict]]) -> list[tuple[str, str, dict]]:
    """Those of `said` that are not the last word of `rows` on the same thing. What was said and is not any more is no
    event: an older copy of the record may have been written over it."""
    last = {_which(r["kind"], _dict(r.get("data"))): (r.get("who"), r.get("data")) for r in rows}
    out = [(kind, who, data) for kind, who, data in said if last.get(_which(kind, data)) != (who, data)]
    ended = _dict(last.get(_which("end", {}), (None, None))[1]).get("state")
    if any(kind == "review" and data.get("late") for kind, _, data in said):    # what it found is the record's kind now: no second end
        out = [x for x in out if x[0] != "end" or x[2].get("state") != ended]
    return out


def job(rec: dict, run_dir: Path) -> str:
    return rec.get("task_id") or run_dir.name


def keep(run_dir: Path, look) -> None:
    """Add what the record that `look()` gives (None: there is none to be had) says and events.jsonl does not. Never
    raises: the record is written, and the run goes on. Asked again when nobody else can write there: a record read from
    the disk may be an older one by then."""
    def new():
        return missing(events.read(run_dir)[0], facts(run_dir, look() or {}))

    def add():
        if new():
            events.add(run_dir, new, job=job(look() or {}, run_dir), wait=hookbudget.lock_wait(WAIT))
    _never_fails(run_dir, add)


def note(run_dir: Path, rec: dict | None, kind: str, data: dict, behind: dict) -> None:
    """One that leaves nothing in the records to go by."""
    who, more = _by(behind)
    if facts(run_dir, rec or {}):
        _never_fails(run_dir, lambda: events.append(run_dir, kind, who, _data(**data, **more), job=job(rec, run_dir),
                                                    wait=hookbudget.lock_wait(WAIT)))


def began(run_dir: Path) -> dict:
    """What was written down when this run began (`facts`), for when its record does not say. {}: nothing."""
    try:
        return _dict(next((r for r in events.read(run_dir)[0] if r["kind"] == "start"), {}).get("data"))
    except OSError:
        return {}


def after(run_dir: Path) -> str | None:
    """The run that this one went on from in the same job, for when its record does not say."""
    first = began(run_dir)
    came = None if first.get("new_task") else first.get("after")
    return came if isinstance(came, str) and Path(came).name == came else None


def _never_fails(run_dir: Path, do) -> None:
    try:
        do()
    except Exception as e:  # noqa: BLE001 — a damaged old record, a full disk: never worth the run
        if str(run_dir) not in _said:
            _said.add(str(run_dir))
            print(f"ccx: what happened in {run_dir.name} could not be written down ({type(e).__name__}: {e}); "
                  "what its record still says when it is written next is added then", file=sys.stderr)


# ---- as `ccx show RUN --full` prints it ----

def lines(run_dir: Path, rec: dict | None) -> list[tuple[str, str]]:
    """[(when, what)] of one run, in the order it happened, with what the record says and the file has not got. Never
    raises: `ccx show` has more to say than this."""
    out, told = [], []
    try:
        rows, bad = events.read(run_dir)
        if bad:
            out.append(("", f"{bad} damaged line(s) in {events.NAME}"))
        told = [(_when(r), _words(r["kind"], r.get("who"), _dict(r.get("data")))) for r in rows]
        told += [(_when({"data": data}), _words(kind, who, data) + " (from its record: it was not written down when it happened)")
                 for kind, who, data in missing(rows, facts(run_dir, rec or {}))]
    except Exception as e:  # noqa: BLE001
        out.append(("", f"the rest cannot be told: {type(e).__name__}"))
    return out + [(when, one_line(what, 600)) for when, what in sorted(told, key=lambda x: (not x[0], x[0]))]


def _when(row: dict) -> str:
    """Its own time, else that of the line; the person's clock."""
    ts = _dict(row.get("data")).get("ts")
    try:
        at = datetime.fromtimestamp(ts) if ts else datetime.fromisoformat(row["at"].replace("Z", "+00:00")).astimezone()
        return at.strftime("%Y-%m-%d %H:%M:%S")
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return ""


_WHO = {"line": "you, at the command line", "page": "you, on the page", "ccx": "ccx", "unknown": "somebody (not known who)"}


def _words(kind: str, who, d: dict) -> str:
    by = _WHO.get(str(who)) or f"an AI ({d.get('by') or '?'})"
    if d.get("grant"):
        by += f", with your approval {d['grant']}"
    took = f", {d['seconds']:.0f} s" if isinstance(d.get("seconds"), (int, float)) else ""
    if kind == "start":
        return (f"started by {by}" + (f", from inside {d['parent']}" if d.get("parent") else "")
                + (f", {'a new task in the conversation of' if d.get('new_task') else 'going on from'} {d['after']}" if d.get("after") else "")
                + (f", to fix what the review found (round {d['fix']})" if d.get("fix") else ""))
    if kind == "attempt":
        name = " ".join(str(d[k]) for k in ("agent", "model", "effort") if d.get(k))
        return f"attempt {d.get('n')} by {name}: {d.get('kind') or ('ok' if d.get('ok') else 'not ok')}{took}"
    if kind == "check":
        said = "stopped" if d.get("stopped") else "does not count" if d.get("broken") else "not confirmed, nothing shows that its tests passed" if d.get("unconfirmed") and d.get("passed") else "passed" if d.get("passed") else "failed"
        return f"check{'' if d.get('counts') else ' ' + str(d.get('n'))}: {said}{took}" + (" (the one that counts)" if d.get("counts") else "")
    if kind == "review" and d.get("verdict") in ("not-run", "skipped"):
        return ("not reviewed yet" if d.get("shown") == "owed" else "not reviewed" if d["verdict"] == "not-run"
                else "not reviewed: the settings let it go without")
    if kind == "review":
        said = in_words(d.get("verdict"), d.get("shown") or str(d.get("verdict")))
        if d.get("shown") == "mutual":
            return f"{said}: {d.get('by') or '?'}"
        return f"reviewed {'later ' if d.get('late') else ''}by {d.get('by') or '?'}: {said}" + (f", {d['issues']} found" if d.get("issues") else "")
    if kind == "stop":
        return f"{'given up, without stopping it,' if d.get('abandoned') else 'stop asked for'} by {by}"
    if kind == "end":
        return f"ended: {d.get('state')}, {d.get('kind') or ('ok' if d.get('ok') else 'not ok')}"
    if kind == "verdict":
        said = ("set aside" if d.get("dismissed") else "left out of the project" if d.get("left_out")
                else f"{'probably ' if d.get('soft') else ''}judged {'right' if d.get('ok') else 'wrong'}")
        return f"{said} by {by}"
    if kind == "undo":
        return (f"{'taken out of ' + d['into'] if d.get('into') else 'taken back'} by {by}" + (f": only the piece {d['piece']}" if d.get("piece") else "")
                + (f", together with {d['with']}" if d.get("with") else "") + (f"; {d['left']} file(s) were left as they are" if d.get("left") else ""))
    if kind == "accept":
        into = f" into {d['into']}" if d.get("into") else ""
        return f"put into the project{into} by {by}" if d.get("result") == "merged" else f"not put{into}, tried by {by}: {d.get('result')}"
    if kind == "snapshot":
        return f"files kept ({d.get('when')})"
    return kind
