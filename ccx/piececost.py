"""What the work on a piece of a queue costs, whoever does it: `ccx q run`, a late review (ccx/latereview.py), or a run that
went on with the piece on its own (`ccx resume`, `ccx run --after`). One place says which piece a run is work on and whether its
list still has money, and one adds up what `ccx q run` did not do itself."""
from __future__ import annotations

import re
import socket
import sys
from pathlib import Path

from . import hookbudget, learn, ledger, queue as wq
from .config import paths
from .gitpaths import canonical
from .metering import of_reviews, own_usd
from .osproc import pid_alive
from .printed import is_run_id
from .runroot import queue_piece
from .wholejob import is_side, went_on_from


class InHook(RuntimeError):
    """Not here: a session hook does not wait for a list."""


def queues_of(record: dict) -> list[tuple[Path, str]]:
    """(folder, item id) of each queue that may hold the piece this run was started for."""
    from .gitpaths import worktree_repo

    label, cwd, rid = record.get("label") or "", record.get("cwd"), record.get("run_id")
    if not isinstance(label, str) or not cwd or not rid:
        return []
    repo, asked = worktree_repo(cwd), record.get("asked_in")            # a queue may live in a subfolder of the repository
    if not label.startswith("q:"):                     # a run of its own: `ccx q accept` gave it a row (ccx/adopt.py)
        try:
            items = wq.load(repo)["items"] if repo and wq.journal(repo).is_file() else {}
        except (OSError, wq.QueueUnreadable):          # it says nothing against judging a run: accept reads the run's own verdict
            return []
        return [(repo, i) for i, it in items.items() if it.get("adopted") and rid in (it.get("run"), it.get("verdict_run"))]
    roots = dict.fromkeys((Path(asked) if asked else None, repo, Path(cwd), Path.cwd() if repo else None))
    return [(root, label[2:]) for root in roots if root is not None and wq.journal(root).is_file()]


def asked_to_stop(p, root: Path, *, gone: bool = False) -> list[Path]:
    """`ccx stop` on this queue that its runner has not noted on the queue: the request files. `gone`: only of runners that are
    not there any more and left it behind. PermissionError: a record is refused, whose it is is not known."""
    from .runners import same_process
    out = []
    for f in (p.state / "queue-runs").glob("q-*.stop"):
        try:
            rec = ledger.read_record(f.with_suffix(".json"))
            if (rec["host"] == socket.gethostname() and canonical(rec["root"]) == canonical(root)
                    and not (gone and pid_alive(rec["pid"]) and same_process(rec["pid"], rec.get("pid_start")))):
                out.append(f)
        except PermissionError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            continue                                        # the runner is through, and noted it; or no record of one
    return out


def pieces_of(p, record: dict, first=lambda root: None):
    """(folder, queue, item) of the piece this run was started for. A run that went on with the piece on its own (`ccx resume`,
    `ccx run --after`, `--carry-on`) is not in the list, but it was given out in the list's folder and it, or a run before it,
    names the piece. None of a new task in the piece's conversation, of a message answered there, or of a run that was only
    accepted into a list. `first(folder)` is called before that list is read."""
    at, seen = record, set()
    while p and not queue_piece(at):                        # back to the run that the list began: a later one keeps its label
        if at.get("continued") or is_side(at):
            return
        seen.add(at.get("run_id"))
        up = went_on_from(at)
        before = ledger.look_record(p.runs / up / "run.json")[0] if is_run_id(up) and up not in seen else None
        if not before:
            break
        at = before
    if not at.get("cwd") or not str(at.get("label") or "").startswith("q:"):
        return
    given_out_in, began = canonical(at.get("asked_in") or at["cwd"]), at.get("ts")
    for root, item_id in queues_of(at):
        first(root)
        q = wq.load(root)
        it = q["items"].get(item_id)
        if not it or it.get("adopted") or it.get("run") != at["run_id"] and canonical(root) != given_out_in:
            continue
        if ledger.is_finite_num(began) and ledger.is_finite_num(it.get("added")) and began < it["added"] - 1:
            continue                                        # the list was begun anew since: another piece has that number now
        yield root, q, it


def money_gone(q: dict, it: dict) -> tuple[str, float, float] | None:
    """(whose budget is used up, what it is, what was spent), None when none is."""
    for whose, most, used in (("list", q["budget_usd"], wq.spent(q)), ("piece", it.get("budget_usd"), it.get("cost_usd"))):
        if most is not None and float(used or 0) >= float(most):
            return whose, float(most), float(used or 0)
    return None


def _so_far(p, record: dict) -> float:
    """What a run cost and, when it is the fix of what a review found, those before it, with their reviews. The sum of such a chain
    (delegate.link_fix) is on its record once it is through."""
    at, usd, seen = record, 0.0, set()
    while at and at.get("run_id") not in seen:
        seen.add(at.get("run_id"))
        if (chain := (at.get("cost_chain") or {}).get("ae_usd")) is not None:
            return usd + float(chain)
        usd += float(own_usd(at))
        up = went_on_from(at) if at.get("review_round") else None
        at = ledger.look_record(p.runs / up / "run.json")[0] if is_run_id(up) else None
    return usd


LIST_STOPPED = "its list was stopped (`ccx stop`)"


def why_no_more(record: dict, lost: bool = True) -> str | None:
    """Why nothing further is begun for the piece this run was started for, though it is not finished: its list was
    stopped, or what may be spent on the list or the piece is spent. `lost`: also when its list is not there to say so."""
    p, found, asked = paths(), False, []
    # asked before the list is read: a runner notes it there, then takes the request away
    for _, q, it in pieces_of(p, record, lambda root: asked.extend(asked_to_stop(p, root))):
        found = True
        if asked or q["meta"].get("stopped"):
            return LIST_STOPPED
        if it["status"] == "doing" and it.get("live") in (record.get("run_id"), record.get("queue_dispatch_id")):
            it = {**it, "cost_usd": float(it.get("cost_usd") or 0) + _so_far(p, record)}            # not in the list before its `ccx q run` is through
            q = {**q, "items": {**q["items"], it["id"]: it}}
        if gone := money_gone(q, it):
            return f"the budget of its {gone[0]} is used up"
    if found or not lost or is_side(record) or not re.fullmatch(r"q:q\d+", str(record.get("label") or "")):
        return None
    return "its list (`ccx q ls`) does not show the piece, so whether it was stopped is not known"


def late_cost(record: dict, usd: float, unknown: bool = False, once: bool = False) -> None:
    """What work on this piece cost that its `ccx q run` did not do: a late review, or a run that went on with it on its own. The
    piece's budget counts it too. `unknown`: some of it is not known, so the figure is a floor (#1061). `once`: it is all that
    this run cost, and is added no second time."""
    mine = record.get("run_id")

    def add(it: dict) -> dict | None:
        if it["status"] == "doing" and it.get("live") and it["live"] in (mine, record.get("queue_dispatch_id")):
            return None                                     # its `ccx q run` is gone or not through: it adds up this run, with its review
        if once and mine in (it.get("apart") or ()):
            return None
        return {"cost_usd": round(float(it.get("cost_usd") or 0) + usd, 6), **({"cost_unknown": True} if unknown else {}),
                **({"apart": [*(it.get("apart") or ()), mine]} if once else {})}

    for root, _, was in pieces_of(paths(), record) if usd or unknown else []:
        wq.update_of_run(root, was["id"], None, add)


def count_apart(record: dict) -> None:
    """A run has ended that went on with a piece on its own, or fixed what a late review found in it: its list counts what it
    cost. Called before the run's ledger row is written, so that whoever writes a row that is still owed (recover.sweep) calls it
    again. It raises in a session hook only, which cannot wait for the list: the row stays owed until the next ccx command."""
    if queue_piece(record) or str(record.get("label") or "").startswith(ledger.OWN_LABELS):
        return                                              # the queue adds that up itself; a review is counted with its run
    try:
        if hookbudget.in_hook() and next(pieces_of(paths(), record), None):
            raise InHook(f"run {record.get('run_id')}: its list is told by the next ccx command")
        late_cost(record, own_usd(record), any(map(learn.cost_unknown, ledger.attempts_of(record))) or bool(of_reviews(record, "usd_unknown")), once=True)
    except InHook:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"ccx: what run {record.get('run_id')} cost could not be added to its list: {type(e).__name__}: {e}", file=sys.stderr)
