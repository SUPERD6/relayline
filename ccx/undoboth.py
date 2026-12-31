"""`ccx undo` of a job that worked in two folders (`ccx run --also`): both sides are looked at first, and put back only when
both can be; or one of them alone, when the person names it (`--only FOLDER`).

Each side is undone by the code that undoes any run (`landed.undo`, `workspace.undo`): the second one with the records kept
for it in ccx/beside.py. Its answer is under `also`. A side that has nothing to put back any more is no obstacle, so after a
cut-off, or a side that failed, the same command does the rest."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import beside, landed, lead, ledger, waitlist, workspace
from .happened import UNDO_LISTS
from .holds import plain
from .jsonfile import atomic_json, read_json
from .printed import folder as typed


def _which(rec: dict, only: str) -> str:
    """"first" or "second": the side that the folder named is, or is in."""
    at = Path(os.path.realpath(only))
    for side, folder in (("second", beside.second(rec)), ("first", str(rec.get("cwd") or ""))):
        top = Path(os.path.realpath(folder))
        if at == top or top in at.parents or at in top.parents and (at / ".git").exists():
            return side
    raise ValueError(f"--only: {plain(only)} is neither of the two folders of this job: {plain(str(rec.get('cwd')))}, {plain(str(beside.second(rec)))}")


def _no(out: dict) -> str | None:
    """Why this side would not be put back, from its answer to a look that says what --apply would."""
    return out.get("refused") or out.get("git_error") or out.get("apply_blocked")


def undo(p, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *, only: str | None = None) -> dict:
    """See landed.undo."""
    if not beside.kept(p, run_id):
        if only:
            raise ValueError("--only is for a job that worked in two folders (`ccx run --also`); this one had one")
        return landed.undo(p, run_id, apply, wrong=wrong, piece=piece)
    b = beside.fresh(p)
    rec = ledger.load_run(p, run_id)
    there, side = str(beside.second(rec)), _which(rec, only) if only else None

    def second(do: bool, **kw) -> dict:
        return {"folder": there, **workspace.undo(b, run_id, do, **kw)}
    if side == "second":
        out = {"run_id": run_id, "only": there, "also": second(apply)}
        if apply:
            _note(p, b, run_id, there, wrong)
        return out
    if side == "first":
        out = {**landed.undo(p, run_id, apply, wrong=wrong), "only": str(rec["cwd"])}
        if apply:
            _note(p, b, run_id, there, wrong)
        return out
    if not apply:
        return {**landed.undo(p, run_id, False, wrong=wrong), "also": second(False)}
    sides = ((str(rec["cwd"]), workspace._undo(p, run_id, grant_preview=True)), (there, {"folder": there, **workspace._undo(b, run_id, grant_preview=True)}))
    if any(_no(x) for _, x in sides):
        return {"run_id": run_id, "applied": False, "also": sides[1][1],
                "refused": "nothing was changed in either folder: " + ". ".join(
                    f"{plain(at)}: {_no(x) or 'could be put back'}" for at, x in sides)
                + f". One side alone: `ccx undo {run_id} --apply --only {typed(next((at for at, x in sides if not _no(x)), there))}`"}
    out = landed.undo(p, run_id, True, wrong=wrong)
    if _no(out):                             # changed since the look
        return {**out, "also": {"folder": there, "applied": False, "not_tried": "the first folder could not be put back"}}
    try:
        out["also"] = second(True)
    except Exception as e:  # noqa: BLE001 — the first side is put back by now, and that has to be said
        out["also"] = {"folder": there, "applied": False, "refused": f"not applied: {type(e).__name__}: {e}"}
    if _no(out["also"]):
        done = "was put back" if out.get("applied") else "had nothing to put back"
        out["refused"] = (f"only one side is done: {plain(str(rec['cwd']))} {done}, {plain(there)} was not: {_no(out['also'])}. "
                          f"`ccx undo {run_id} --apply` again does the rest (只撤了一边，再跑一次这条命令会接着撤另一边)")
    _note(p, b, run_id, there, wrong)
    return out


def _note(p, b: beside.Beside, run_id: str, there: str, wrong: bool) -> None:
    """The run's own undone.json speaks of both sides: what is still there of the second one is in its lists, by which every
    reader says "partly". A job whose first folder had nothing to put back is undone when the second one is."""
    f, at = p.runs / run_id / "undone.json", b.runs / run_id
    other, mark = read_json(at / "undone.json")[0], f"{there}: "
    changed = (ledger.load_run(p, run_id).get(beside.KEY) or {}).get("diffstat") != "no changes"
    done = read_json(f)[0]
    if done is None:
        if not isinstance(other, dict) or f.exists() or not _first_has_nothing(p, run_id):
            return
        done = {"ts": time.time(), "wrong": wrong, "not_compared": [], **lead.behind()}
    if not isinstance(done, dict):
        return
    lists = {k: [n for n in done.get(k) or [] if not str(n).startswith(mark)] for k in UNDO_LISTS}
    if isinstance(other, dict):
        for k in UNDO_LISTS:
            lists[k] += [mark + str(n) for n in other.get(k) or []]
    elif changed:
        lists["not_restored"].append(f"{mark}all it changed there")
    now = {**{k: v for k, v in done.items() if k not in UNDO_LISTS}, **{k: v for k, v in lists.items() if v}}
    if (changed and not (isinstance(other, dict) and other.get("as_before"))) or any(lists.values()):
        now["as_before"] = False
    if now != done or not f.exists():
        atomic_json(f, now)
        waitlist.settled(p, run_id)
        ledger.keep_told(p.runs / run_id)


def _first_has_nothing(p, run_id: str) -> bool:
    out = landed.undo(p, run_id, False)
    return bool(out.get("nothing_to_undo")) and not _no(out)


def undo_exit(out: dict) -> int:
    """workspace.undo_exit for both."""
    return max(workspace.undo_exit(out), workspace.undo_exit(out.get("also") or {}))
