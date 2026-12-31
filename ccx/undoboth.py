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
    if piece is not None:
        raise ValueError("--piece does not go with a job that worked in two folders: take back all of it, or one side with --only FOLDER")
    if only and wrong:
        raise ValueError(f"--wrong is said of the whole job: `ccx undo {run_id} --apply --wrong`, or `ccx verify {run_id} --ok 0` beside --only")
    b = beside.fresh(p)
    rec = ledger.load_run(p, run_id)
    here, there, side = str(rec["cwd"]), str(beside.second(rec)), _which(rec, only) if only else None

    def first(do: bool) -> dict:
        """`do`: its record says from its first write on what is left in the second one, should this end before that is done."""
        return landed.undo(p, run_id, do, wrong=wrong, still_there=_still(b, run_id, there) if do else ())

    def second(do: bool) -> dict:
        return {"folder": there, **workspace.undo(b, run_id, do)}
    if side == "second":
        out = {"run_id": run_id, "only": there, "also": second(apply)}
        if apply and out["also"].get("applied"):
            _note(p, b, run_id, here, there, out)
        return out
    if side == "first":
        out = {**first(apply), "only": here}
        if out.get("applied"):
            _note(p, b, run_id, here, there, out)
        return out
    if not apply:
        out = {**_try(run_id, lambda: first(False)), "also": {"folder": there, **_try(run_id, lambda: second(False))}}
        if bool(_no(out)) != bool(_no(out["also"])):
            out["one_side"] = _alone(run_id, there if _no(out) else here)
        if out.get("nothing_to_undo") and not out["also"].get("nothing_to_undo"):
            out["nothing_to_undo"] += f". In the second folder there is: see `also`, {plain(there)}"
        return out
    sides = ((here, _look(p, run_id)), (there, {"folder": there, **_look(b, run_id)}))
    if any(_no(x) for _, x in sides):
        return {"run_id": run_id, "applied": False, "also": sides[1][1],
                "refused": "nothing was changed in either folder: " + ". ".join(
                    f"{plain(at)}: {_no(x) or 'could be put back'}" for at, x in sides)
                + "".join(f". {_alone(run_id, at)}" for at, x in sides if not _no(x))}
    out = first(True)
    if _no(out):                             # changed since the look
        return {**out, "also": {"folder": there, "applied": False, "not_tried": "the first folder could not be put back"}}
    try:
        out["also"] = second(True)
    except Exception as e:  # noqa: BLE001 — the first side is put back by now, and that has to be said
        out["also"] = {"folder": there, "applied": False, "refused": f"not applied: {type(e).__name__}: {e}"}
    if _no(out["also"]):
        done = "was put back" if out.get("applied") else "had nothing to put back"
        out["refused"] = (f"only one side is done: {plain(here)} {done}, {plain(there)} was not: {_no(out['also'])}. "
                          f"`ccx undo {run_id} --apply` again does the rest (只撤了一边，再跑一次这条命令会接着撤另一边)")
    _note(p, b, run_id, here, there, out, wrong)
    return out


def _alone(run_id: str, at: str) -> str:
    return f"One side alone: `ccx undo {run_id} --apply --only {typed(at)}`"


def _all(folder: str) -> str:
    return f"{folder}: all it changed there"


def _still(b: beside.Beside, run_id: str, there: str) -> tuple[str, ...]:
    """What the first folder's record says of the second one before that is put back: () when nothing is to be."""
    out = _look(b, run_id)
    return () if out.get("nothing_to_undo") and not _no(out) else (_all(there),)


def _look(p, run_id: str) -> dict:
    """What --apply would do in the folder of this record."""
    return _try(run_id, lambda: workspace._undo(p, run_id, grant_preview=True))


def _try(run_id: str, look) -> dict:
    """A folder that is gone, or whose record or git cannot be read, stays as it is and does not stop the other one."""
    try:
        return look()
    except Exception as e:  # noqa: BLE001
        return {"run_id": run_id, "refused": f"it cannot be looked at: {type(e).__name__}: {plain(str(e))[:300]}"}


def _note(p, b: beside.Beside, run_id: str, here: str, there: str, out: dict, wrong: bool = False) -> None:
    """After the second folder: the run's own undone.json, and that of each run undone with it, speaks of both sides. What is still
    there of either is in its lists, by which every reader says "partly"."""
    mark = f"{there}: "
    for rid in dict.fromkeys((run_id, *(out.get("also_undone") or []), *((out.get("also") or {}).get("also_undone") or []))):
        if not beside.kept(p, rid):
            continue
        other = read_json(b.runs / rid / "undone.json")[0]
        other = other if isinstance(other, dict) else {}
        left = {k: [mark + str(n) for n in other.get(k) or []] for k in UNDO_LISTS}
        if not other:
            left["not_restored"] = [*_still(b, rid, there)]
        f = p.runs / rid / "undone.json"
        done, why = read_json(f)
        if why or done is not None and not isinstance(done, dict):
            continue
        fresh = done is None
        if fresh:                                # nothing was put back in the first folder: is there something?
            was = _look(p, rid)
            nothing = bool(was.get("nothing_to_undo")) and not _no(was)
            if not other and nothing:
                continue
            stays = {k: was[k] for k in UNDO_LISTS if was.get(k)}
            same = nothing and not (stays or was.get("left_alone") or was.get("line_ends_left") or "could be compared" in was["nothing_to_undo"])
            done = {"ts": time.time(), "wrong": wrong, "not_compared": [], **lead.behind(), "as_before_here": same,
                    **(stays if nothing else {"not_here": True, "not_restored": [_all(here)]})}         # `not_here`: workspace._may_join
        lists = {k: [n for n in done.get(k) or [] if not str(n).startswith(mark)] + left[k] for k in UNDO_LISTS}
        now = {**{k: v for k, v in done.items() if k not in UNDO_LISTS}, **{k: v for k, v in lists.items() if v}}
        whole = now.get("as_before_here", now.get("as_before")) is True and not any(lists.values()) and (not other or other.get("as_before") is True)
        now["as_before"] = whole
        if whole:
            now.pop("as_before_here", None)
        if now != done or fresh:
            atomic_json(f, now)
            if not any(lists.values()):
                waitlist.settled(p, rid)
            ledger.keep_told(p.runs / rid)


def undo_exit(out: dict) -> int:
    """workspace.undo_exit for both."""
    return max(workspace.undo_exit(out), workspace.undo_exit(out.get("also") or {}))
