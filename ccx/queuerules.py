"""What the queue commands and a person's one-time grants must decide the same way: which project's queue is meant, whether
a piece reads or writes, whether it may be started again, what is written down when a person settles it and what is said
after."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import decisions, holds, ledger, notin, project, queue as wq, staging, wholejob
from .config import paths
from .fixrounds import NOTHING_RAN
from .gitpaths import canonical
from .queueruns import asked_to_stop, item_runs, runner
from .osproc import pid_alive
from .printed import folder


def root_of(a) -> Path:
    """The project whose queue a command is about: `--cwd`, else the folder it was typed in."""
    root = project.find_root(Path(a.cwd) if getattr(a, "cwd", None) else None)
    if root:
        return root
    return Path(getattr(a, "cwd", None) or os.getcwd())


def mode_of(it: dict) -> dict:
    """An item's read/write mode, decided the same way when `q run` counts its writers and when it runs: from its
    own words (task-split's title for a piece without a brief), never from SPLIT_HINT, whose "JSON list" read as
    analysis and made a plain "Disk backend" piece read-only."""
    from .modes import resolve_mode  # compile the intent patterns only when a task needs a mode
    return resolve_mode(it.get("mode"), it.get("mode_from") or it.get("brief", ""))


def _not_yet(it: dict | None, i: str) -> str | None:
    """Why a piece whose run was stopped cannot be named yet, or need not be, with the command that comes first."""
    if it and it["status"] == "doing":
        return (f"{i} is still marked as being worked on. When its `ccx q run` is gone, `ccx q resume` writes down how it "
                f"ended; if it was stopped, `ccx q run --retry {i}` then goes on with it")
    return f"{i} has not been started, or is to be started again: `ccx q run` does that when it is its turn" if it and it["status"] == "todo" else None


def _check_if_run(q: dict, i: str, run: str | None) -> None:
    """#2301: a retry that ccx suggested is for one run (`--if-run`). Pasted later, it may meet another piece of that number."""
    it = q["items"].get(i) or {}
    if run is None or run in (it.get("run"), it.get("live")):
        return
    has = f"{i} in {q.get('root') or 'this queue'} has {'run ' + it['run'] if it.get('run') else 'no run'} now" if it else f"there is no {i} in this queue"
    raise ValueError(f"this retry was for run {run}, but {has}: nothing was started or changed. Look at `ccx q ls` in the project you mean "
                     "and choose the retry again (这条命令是给另一次运行的，什么都没开始也没改；请到对的项目里看 `ccx q ls`，重新选)")


def _check_retry_options(retry, force, reason, q: dict, if_run: str | None = None) -> None:
    """A piece the person stopped goes on by its name alone; a failed one needs --force and what changed."""
    if if_run is not None and retry is None:
        raise ValueError("--if-run requires --retry ID")
    if retry is not None:
        i = wq.norm_id(retry, q["items"])
        _check_if_run(q, i, if_run)
        if wq.is_stopped(it := q["items"].get(i)) and reason is None:
            return
        if not force and (first := _not_yet(it, i)):
            raise ValueError(first)
        if not force or not (reason or "").strip() or len(reason.splitlines()) != 1:
            raise ValueError("retry needs --force and --reason with one non-empty line")
    elif reason is not None:
        raise ValueError("--reason requires --retry ID")


def _check_retry(q: dict, i: str, gate: bool, if_run: str | None = None) -> None:
    _check_if_run(q, i, if_run)
    it = q["items"].get(i)
    if it:
        decisions.require_answered(it)
    if not it or it["status"] != "failed" and not wq.is_stopped(it) or it.get("verdict") is False:
        raise ValueError("; ".join(filter(None, (f"{i} is not a failed dispatch, nor one that was stopped", _not_yet(it, i)))))
    if wq.children(q, i):
        raise ValueError(f"{i} is a split parent; retry its failed child instead (see ccx q tree)")
    candidate = {**it, "status": "todo"}
    view = {**q, "items": {**q["items"], i: candidate}}
    if candidate not in wq.ready(view, gate):
        on = list(dict.fromkeys([*wq.not_accepted(view, candidate, gate), *wq.held_by(view, candidate, gate)]))
        done = [j for j in on if q["items"].get(j, {}).get("status") == "done"]
        raise ValueError(f"{i} is not ready to retry" + (f": it waits for {', '.join(on)}" if on else "")
                         + (f". Accept what is done first: `ccx q accept {' '.join(done)}`" if done else ""))


def settlement(root: Path, it: dict, ok: bool, loose: list[str]) -> dict:
    """What `ccx q done` writes. A yes whose work git does not show in the project goes to `loose` as well."""
    refuse_at_work(root, it)
    settled = wq.verdict_fields(it, ok)
    if not ok or not it.get("worktree") or _already_merged(it, settled):
        return settled
    from .accept import landed_head
    now = {**it, **settled}
    if (not it.get("merged") and wq.settled_run(now) == now.get("run")
            and wq.awaiting_merge(now) and (head := landed_head(root, it))):
        return {**settled, "merged": head}
    again = it.get("verdict") is True and wq.settled_run(it) == settled.get("verdict_run")
    held = held_for_merge(root, now, again=again)
    if held is not None and (not it.get("merged") or wq.awaiting_merge({**now, **held})):
        loose.append(it["id"])
    return {**settled, **(held or {})}


def refuse_at_work(root: Path, it: dict) -> None:
    """No verdict on a piece while an AI works on it: what waits on it would start before the work is there, and the result
    would no longer be written down. One whose `ccx q run` was cut off can be settled by hand, also while a program that its AI
    left behind still runs."""
    if it["status"] != "doing":
        return
    from .recover import left_running
    from .runners import ccx_alive, unreaped
    p, i = paths(), it["id"]
    runs = item_runs(p, root, it)
    at_it = runner(root)                       # and it took up this piece, not one that is left from before
    at_it = at_it and it["updated"] >= (at_it.get("started") or 0)
    if not (at_it or any(r.get("state") == "running" and ccx_alive(r) or r.get("pid") and pid_alive(r["pid"])
                                and not unreaped(r["pid"]) and left_running(r, p.runs / r["run_id"]) for r in runs)):
        return
    run = runs[-1]["run_id"] if runs else it.get("live")
    raise ValueError(f"{i} is at work now, so it has no result to judge yet; nothing was recorded. Wait until it has ended"
                     + (f" (`ccx show {run} --wait`), or stop it first (`ccx stop {run}`)" if run else "") + ", then say it again")


def _already_merged(it: dict, fields: dict) -> bool:
    """The first merge still counts for that delivery, never for a new repair (#2303)."""
    return bool(it.get("merged") and fields.get("verdict_run") == wq.settled_run(it)
                and not wq.awaiting_merge({**it, **fields}))


def held_for_merge(root: Path, now: dict, *, again: bool = False, by_run: bool = False) -> dict | None:
    """What a yes to a worktree piece writes besides while its work is not in the project: the yes is to the work, so
    what waits on the piece goes on waiting for the merge (#1219, #1521; queue.awaiting_merge). When git shows the
    whole work in the checked-out branch, return None or clear the hold on a repair of an earlier merge.
    `now`: the piece as the yes leaves it. `again`: the yes was given before; saying it once more to the piece itself, or
    a worktree that is gone on the first delivery, settles it without a merge git can show (a squash by hand,
    work you did yourself). A missing path alone never confirms a repair of an earlier merge."""
    from . import unfinished
    from .accept import _top, branch_landed, repair_landed, worktree_clean
    from .landing import landing_busy
    from .stillthere import own_runs, taken_out
    p, top = paths(), _top(root)
    # Keep the original merge for undo. Only a hold naming the later run can outlive it.
    hold = {"verified_run": now.get("verdict_run") if now.get("merged") else now.get("run")}
    if landing_busy(p, top):                 # in the branch now, perhaps, but a running accept may still take it back
        return {} if again else hold
    if unfinished.of_piece(p, root, top, now) or taken_out(p, root, own_runs(now), some=not again):
        return hold
    if now.get("merged") or wq.settled_run(now) != now.get("run"):
        if (again and not by_run) or repair_landed(root, now):
            return {"verified_run": None}
        return hold
    gone = not Path(now["worktree"]).exists()
    if not wq.awaiting_merge(now) and branch_landed(root, now) and (gone or worktree_clean(now)):
        return None
    return {"verified_run": None} if again or gone else hold


def yes_to_run(root: Path, it: dict, fields: dict) -> dict:
    """held_for_merge for a yes to the run (`ccx verify`, the workbench). Said again it settles nothing, and it does not
    hold back a piece that `ccx q done` settled with this run (#1626: also when the yes was taken back meanwhile)."""
    if not fields["verdict"] or not it.get("worktree") or _already_merged(it, fields):
        return {}
    settled = (it["status"] == "done" and it.get("verdict") is not None and not wq.awaiting_merge(it)
               and fields["verdict_run"] == wq.settled_run(it))
    return held_for_merge(root, {**it, **fields}, again=settled, by_run=True) or {}


def _note_for(note: str, i: str, items: dict) -> bool:
    """Does `q1: tests pass` (or `1: ...`) speak of piece i?"""
    head, sep, _ = note.partition(":")
    return bool(sep) and wq.norm_id(head, items) == i


def _run_record(p, run_id: str) -> dict | None:
    """The record ccx wrote for run_id, if any (None when it was never written or cannot be read)."""
    try:
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except Exception:  # noqa: BLE001
        return None


def no_record(p, run_id: str | None) -> bool:
    """That run never wrote one. One that is there and cannot be read is no such sign: an AI may have worked."""
    return not run_id or ledger.look_record(Path(p.runs) / run_id / "run.json")[1] == ledger.MISSING


def never_began(p, it: dict, run: str) -> bool:
    """That start of the piece failed before its record was written (no key, say): it asked no AI. The piece says so
    (`no_start`); for one of an older ccx, only when its folder is there, holds nothing that a run at work leaves (its record,
    its events, what an AI printed, its beat), and the ledger does not name it."""
    if run == it.get("no_start"):
        return True
    try:
        there = [f.name for f in (Path(p.runs) / run).iterdir()]
        return (not any(n in ("run.json", "beat") or n.startswith("events.") for n in there)
                and all(r.get("run_id") != run for r in ledger.rows(p)) and not ledger.unreadable_lines(p))
    except OSError:                          # it cannot be looked at: no sign that nothing began
        return False


def done_notes(p, q: dict, ids: list[str], ok: bool, notes: list[str]) -> dict[str, str]:
    """{id: the note kept with its verdict}. One id: every --note, joined (as before). Several ids accepted at
    once: each needs evidence of its own, its run's passed check or review, or a `--note "<id>: why"` naming it;
    otherwise nothing is recorded and the ones without are named."""
    from .verdicts import evidence
    items = q["items"]
    unknown = [i for i in ids if i not in items]
    if unknown:
        raise ValueError(f"no piece {', '.join(unknown)} in this queue (`ccx q ls` lists them)")
    for i in ids:  # Check the whole batch before recording any verdict.
        decisions.require_answered(items[i])
    if len(ids) == 1:
        return {ids[0]: " ".join(notes)}
    out, lacking = {}, []
    for i in ids:
        own = [n.partition(":")[2].strip() for n in notes if _note_for(n, i, items)]
        run_id = items[i].get("latest_run") or items[i].get("run")
        rec = _run_record(p, run_id) if run_id else None
        ev = evidence(wholejob.Earlier(p)(rec)) if rec else None
        if ok and not own and not ev:
            lacking.append(i)
        out[i] = "; ".join(own) or (ev or "")
    if lacking:
        raise ValueError(f"accepting several pieces at once needs evidence for each: {', '.join(lacking)} had no "
                         "passed check or review; add --note \"<id>: what you checked\" for each (nothing was "
                         "recorded)")
    return out


def _to_land(items: list[dict]) -> str:
    """Pieces with a yes whose work git does not show in the checked-out branch: how to go on."""
    say = [wq.repair_next(it) for it in items if it.get("merged") and wq.awaiting_merge(it)]
    items = [it for it in items if not it.get("merged")]
    here = [it["id"] for it in items if Path(it["worktree"]).exists()]
    gone = [it["id"] for it in items if it["id"] not in here]
    held = [it["id"] for it in items if wq.awaiting_merge(it)]
    if here:
        say.append(f"the work of {', '.join(here)} is not, or not all, in the checked-out branch (its branch, or changes in "
                   f"its worktree that are not committed): land it with `ccx q accept {' '.join(here)}`")
    if held:
        say.append(f"What waits on {', '.join(held)} starts after that. If you merge it by hand instead, did the work "
                   f"yourself, or merged it already and only leftovers are in its worktree (an accept would commit them), "
                   f"say so with `ccx q done {' '.join(held)} --ok 1` once more, after the merge")
    if gone:
        say.append(f"the worktree of {', '.join(gone)} is gone, and git does not show its work in the checked-out branch")
    return ". ".join(say)


def finish_done(root: Path, ids: list[str], loose: list[str], judged: dict | None = None) -> dict:
    """judged: the pieces as they were when the word on them was given, marked by queue.judged."""
    out = {"id": ids[0]} if len(ids) == 1 else {"ids": ids}
    if other := [it for i in ids if (it := (judged or {}).get(i, {})).get("no_result_in")]:
        out["judged_run"] = {"runs": {it["id"]: it["latest_run"] for it in other}, "why": "; ".join(
            f"run {it['no_result_in']} did not finish {it['id']}, so your word on it is to run {it['latest_run']}, in which its work went on"
            for it in other)}
    if loose:   # recorded as asked; but their work is still only on their branches
        from .accept import merge_not_recorded
        items = wq.load(root)["items"]
        said, about = merge_not_recorded(root, loose)
        rest = [items[i] for i in loose if i not in about]
        say = [x for x in (said, _to_land(rest)) if x]
        if free := [i for i in loose if wq.accepted(items[i])]:
            say.append(f"What waits on {', '.join(free)} no longer waits for it, and goes on without that work unless "
                       "you merged it yourself")
        out["not_merged"] = {"ids": loose, "next": ". ".join(say)}
    out.update(wq.yes_to_older_runs(paths(), root, ids))
    out.update(wq.settle(root))
    _in_by_hand(root, ids)
    if keys := _keys_left(root, ids):
        out["left_out"] = keys
    from .ability import after_verdict
    after_verdict(paths())
    return out


def _in_by_hand(root: Path, ids: list[str]) -> None:
    """The rows `ccx q accept` made for a run (ccx/adopt.py) that this yes settles: written down on the run too, or its
    own lists go on asking for it. That is all that is lost when the queue cannot be read now: the yes is written already."""
    from .accept import merged_by_hand
    try:
        items = wq.load(root)["items"]
    except (OSError, wq.QueueUnreadable):
        return
    for it in (items[i] for i in ids if i in items):
        if it.get("adopted") and it.get("verdict") is True and it.get("worktree") and not wq.awaiting_merge(it):
            merged_by_hand(paths(), root, it, said=True)


def _keys_left(root: Path, ids: list[str]) -> dict:
    """{accepted piece: the files in its worktree that look like keys and were never committed}: a merge by hand has none
    of them. {} where git or the queue cannot be asked: the word on the piece is written either way."""
    out = {}
    try:
        items = wq.load(root)["items"]
    except (OSError, wq.QueueUnreadable):
        return out
    for i, it in items.items():
        if i in ids and it.get("worktree") and it.get("verdict") is True:
            wt = Path(it["worktree"])
            try:
                if wt.is_dir() and not holds.held(wt, "git") and (keys := staging.said(staging.left_out(wt))):
                    out[i] = keys
            except OSError:
                pass
    return out


def check_run_verdict(record: dict, p=None) -> None:
    """Call before a verdict is written: raises when `record_run_verdict` could not read the queue it has to update."""
    for root, item_id in _judged_pieces(p, record):
        it = wq.items_or(root, "so the verdict was not written").get(item_id, {})
        if record.get("run_id") in (it.get("run"), wq.settled_run(it)) or _redone(p, record, it)[0] or _let_write(p, record, it)[0]:
            wq.writable(root)
            return


def _verdict_queues(record: dict) -> list[tuple[Path, str]]:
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


def _judged_pieces(p, record: dict) -> list[tuple[Path, str]]:
    """_verdict_queues, and for a run that went on with the work of a piece under another label the piece (#2322)."""
    out, up, seen = _verdict_queues(record), record, set()
    while p and up and not out and not up.get("continued") and isinstance(parent := up.get("resumed_from"), str) and parent not in seen:
        seen.add(parent)
        up = ledger.look_record(p.runs / parent / "run.json")[0]
        if up and str(up.get("label") or "").startswith("q:"):
            return _verdict_queues(up)
    return out


def lists_of(record: dict) -> list[Path]:
    """The folders of the queues that this run is a piece of."""
    return list(dict.fromkeys(root for root, _ in _verdict_queues(record)))


def leave_out(record: dict) -> None:
    """The change of this run is not put into the project after all: the row an accept made for it waits for nothing."""
    for root, i in _verdict_queues(record):
        wq.put(root, lambda q, i=i: [{"ev": "update", "id": i, "status": "done", "worktree": None, "verified_run": None}]
               if q["items"].get(i, {}).get("adopted") and not q["items"][i].get("merged") else [])


def piece_of(record: dict) -> dict:
    """The queue item whose run this is, {} when there is none."""
    for root, item_id in _verdict_queues(record):
        it = wq.load(root)["items"].get(item_id, {})
        if it.get("run") == record.get("run_id"):
            return it
    return {}


def why_no_more(record: dict) -> str | None:
    """Why nothing further is begun for the piece this run was started for, though it is not finished: its list was
    stopped, or what may be spent on the list or the piece is spent. A run that went on with the piece on its own
    (`ccx resume`) is not in the list, but it was given out in the list's folder and names the piece."""
    given_out_in = canonical(record.get("asked_in") or record["cwd"])
    found = False
    for root, item_id in _verdict_queues(record):
        asked = asked_to_stop(paths(), root)                # before the list is read: a runner notes it there, then takes it away
        q = wq.load(root)
        it = q["items"].get(item_id)
        if not it or it.get("run") != record["run_id"] and canonical(root) != given_out_in:
            continue
        found = True
        if asked or q["meta"].get("stopped"):
            return "its list was stopped (`ccx stop`)"
        for whose, most, used in (("list", q["budget_usd"], wq.spent(q)), ("piece", it.get("budget_usd"), it.get("cost_usd"))):
            if most is not None and float(used or 0) >= float(most):
                return f"the budget of its {whose} is used up"
    if found or not re.fullmatch(r"q:q\d+", str(record.get("label") or "")):
        return None
    return "its list (`ccx q ls`) does not show the piece, so whether it was stopped is not known"


def late_review(record: dict, each_other=None) -> None:
    """A piece that waited only for its review (ccx/latereview.py) is done once an independent one passed. One that two
    companies reviewed for each other goes on waiting for the person, unless `each_other` says that it counts in its list (nod.each_other)."""
    from .assessment import check_status, hides_a_failure, review_status, unseen_before
    said, check = review_status(record), check_status(record)
    if (said not in ("passed", "mutual") and (said, check) != ("part", "passed") or check in ("failed", "broken")
            or (record.get("result") or {}).get("status") != "done" or unseen_before(record) or hides_a_failure(record.get("check"))):
        return
    for root, item_id in _verdict_queues(record):
        wq.update_of_run(root, item_id, record["run_id"], lambda it, root=root: {"status": "done"} if it.get("status") == "unverified" and (
            said != "mutual" or each_other and each_other(wq.load(root), it, record)) else None)
        wq.settle(root)


def late_cost(record: dict, usd: float, unknown: bool = False) -> None:
    """What a late review of this piece, or the fix after it, cost: the piece's budget counts it too. `unknown`: some of
    it is not known, so the figure is a floor (#1061). A row made by accepting a run (ccx/adopt.py) has no costs of its own."""
    for root, item_id in _verdict_queues(record) if usd or unknown else []:
        wq.update_of_run(root, item_id, record["run_id"], lambda it: None if it.get("adopted") else {
            "cost_usd": round(float(it.get("cost_usd") or 0) + usd, 6), **({"cost_unknown": True} if unknown else {})})


def late_fix(record: dict, fix: dict, each_other=None) -> None:
    """`fix` put right what a late review found in the piece of `record`: from now it is what the piece is. Done when
    its own review passed, else it goes on waiting for that or for the person."""
    for root, item_id in _verdict_queues(record):
        now = {"run": fix["run_id"], "agent": fix.get("to"), "summary": str((fix.get("result") or {}).get("summary") or "")[:300]}
        wq.update_of_run(root, item_id, record["run_id"], lambda it: now if it.get("status") == "unverified" else None)
    late_review(fix, each_other)


def _redo_of(p, record: dict, first: str | None) -> tuple[bool, str | None]:
    """(is this run a resume of `first`, directly or through other resumes (a fix round is one too)?, why that cannot
    be told). Not one that only goes on in the same session with a new piece (`continued`)."""
    up, left = record, 50
    while first and not up.get("continued") and left:
        parent, left = up.get("resumed_from"), left - 1
        if not isinstance(parent, str) or parent == first:
            return parent == first, None
        if not p:
            break
        up, why = ledger.look_record(p.runs / parent / "run.json")
        if up is None:
            return False, (f"there is no record of run {parent} any more" if why == ledger.MISSING
                           else ledger.cannot_read(parent))
    return False, None


def _redone(p, record: dict, it: dict) -> tuple[bool, str | None]:
    """A possible repair of a rejected run, or one that went on with the work, including when the first no is on a resume of
    approved work: whether this run is the one to judge there is for the caller to ask (queue.judge_runs)."""
    if p and (it.get("verdict") is True or it.get("verdict") is None and it.get("status") in ("done", "unverified")):
        return _redo_of(p, record, it.get("run"))[0], None
    if it.get("verdict") is not False:
        return False, None
    first = ledger.look_record(p.runs / str(it.get("run")) / "run.json")[0] if p else None
    if first and wholejob.only_an_answer(record, first):    # a question about it, or a message answered in its session, repairs nothing
        return False, None
    redo, unknown = _redo_of(p, record, wq.settled_run(it))
    return (True, None) if redo or it.get("run") and _redo_of(p, record, it["run"])[0] else (False, unknown)


def is_nothing(rec: dict) -> bool:
    """No round of the work: its AI was never started, or it only answered a message."""
    return rec.get("kind") in NOTHING_RAN or wholejob.is_side(rec)


def _let_write(p, record: dict, it: dict) -> tuple[bool, str | None]:
    """#2335: the piece stopped because files have to change. (Is this the run that was let do that, or one after it?, why
    that cannot be told)"""
    if it.get("status") != "needs_write" or record.get("mode") != "write" or not it.get("run") or is_nothing(record):
        return False, None
    return _redo_of(p, record, it["run"])


def that_wrote(it: dict, runs: dict) -> dict | None:
    """The newest run that was let do what this piece had stopped to ask for, and was not judged wrong. `runs`: {id: record}."""
    def of_it(rec: dict) -> bool:
        seen = set()
        while rec and not rec.get("continued") and rec.get("run_id") not in seen:
            seen.add(rec.get("run_id"))
            if rec.get("resumed_from") == it["run"]:
                return True
            rec = runs.get(rec.get("resumed_from"))
        return False
    if it.get("status") != "needs_write" or not it.get("run"):
        return None
    return max((r for r in runs.values() if r.get("mode") == "write" and r.get("label") == f"q:{it['id']}" and not is_nothing(r)
                and (r.get("verdict") or {}).get("ok") is not False and of_it(r)), key=lambda r: (r["ts"] if ledger.is_finite_num(r.get("ts")) else 0, r["run_id"]), default=None)


def _not_the_last(p, root: Path, it: dict, record: dict, state: str = "rejected") -> dict | None:
    """#1652: why a yes to this run does not approve a rejected piece, or one that waits (`state`): a newer one of the piece
    speaks for it, or a record cannot be read. None when this run is the last one."""
    item_id, rid = it["id"], record["run_id"]
    found = wq.judge_runs(p, wq.load(root), [item_id], dry_run=True).get(item_id) if p else None
    if not found:
        return None
    if found.error:
        return {"why": f"{found.error}, so ccx cannot tell whether {rid} is the last run of {item_id} in {root}",
                "next": f"the verdict on {rid} is written; {item_id} stays {state}. Once that record can be read, give "
                        f"the verdict again: ccx verify {rid} --ok 1"}
    others = {r: rec for r in found.ids if r != rid and (rec := ledger.look_record(p.runs / r / "run.json")[0])}
    work = wholejob.work_in(p, record, others.values())       # another run when this one only read, and that one changed files
    others = {r: rec for r, rec in others.items() if not wholejob.only_an_answer(rec, work)
              and (rec.get("state") == "running" or not ledger.never_sent(rec))}     # ended before it began: no work

    def at(rec: dict) -> float:
        return rec["ts"] if isinstance(rec.get("ts"), (int, float)) else 0
    later = [r for r, rec in others.items()              # not by the clock alone: it may have been set back in between
             if work is not record or _redo_of(p, rec, rid)[0] or at(rec) > at(record) and not _redo_of(p, record, r)[0]]
    if not later:
        return None
    new = max(later, key=lambda r: (at(others[r]), r))
    why = f"{new} is a newer run of {item_id} in {root}, and that one is what the piece is now"
    if (others[new].get("verdict") or {}).get("ok") is False:
        on = new if record.get("mode") == "read" and others[new].get("mode") == "write" else rid                # from a run that only read, going on would only read again
        return {"why": f"{why}; you judged it wrong",
                "next": f"the verdict on {rid} is written; {item_id} stays {state}. To go on from {on}: "
                        f'ccx resume {on} --brief-file FILE (what is still to do), then judge that run'}
    if it.get("merged"):
        from .lang import say
        return {"why": why, "next": say("hint_queue_old_approval", run=rid, id=item_id,
                                       action=wq.repair_next(it, new, by_run=True))}
    return {"why": why,
            "next": f"the verdict on {rid} is written; {item_id} stays {state} until you look at {new}: "
                    f"ccx verify {new} --ok 1 if it is right"}


def _still_in(root: Path, row: dict) -> bool | None:
    """Does the recorded branch still have what this merge brought? None if it cannot be shown either way.
    The copy can have newer work by now. Compare the merge's own files at a fixed tip, not the copy or HEAD."""
    from . import stillthere
    into, head, base = row.get("into"), row.get("head"), row.get("from")
    if (row.get("repo") != str(root) or not isinstance(into, str) or not into
            or not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head)):
        return None

    def tip_of_branch():
        return stillthere.git(root, "show-ref", "--verify", "--hash", f"refs/heads/{into}")

    def changed(a, b):
        # Raw pairs keep leading whitespace in the first name, too (git() strips its output).
        rc, diff = stillthere.git(root, "diff-tree", "-r", "--raw", "-z", "--no-renames", "--ignore-submodules=none", a, b)
        return set(diff.split("\0")[1::2]) if not rc else None

    try:
        rc, tip = tip_of_branch()
        if rc or not tip:
            return None
        rc, parents = stillthere.git(root, "rev-list", "--parents", "-n1", head)
        if rc or len(parents.split()) != 3 or parents.split()[:2] != [head, base]:
            return None
        files = changed(base, head)
        if not files:
            return None
        if tip == base:  # the branch is back at the first parent of this non-empty merge
            present = False
        elif stillthere.git(root, "merge-base", "--is-ancestor", head, tip)[0]:
            return None
        elif (later := changed(head, tip)) is None:
            return None
        elif not files & later:
            # Even a recorded undo can have been undone in turn. Trust the files at the tip.
            present = True
        elif stillthere.git(root, "diff-tree", "--quiet", "--ignore-submodules=none", base, tip)[0] == 0:
            # Require the entire pre-merge tree. The old paths alone can look restored after a move and edit.
            present = False
        else:
            return None
        return present if tip_of_branch() == (0, tip) else None
    except (OSError, ValueError):
        return None


def record_run_verdict(record: dict, *, granted: bool = False, p=None) -> dict | None:
    """_on_its_piece, and for a run in a copy of its own that nobody queued: a yes puts nothing into the project, so the
    answer says so and which command does (`not_in_project`)."""
    out = _on_its_piece(record, granted=granted, p=p) or {}
    if p and "not_merged" not in out and (root := notin.waits(p.runs / record["run_id"], record) or notin.came_along(p.runs / record["run_id"], record)):
        from .accept import merged_by_hand
        rid = record["run_id"]
        if row := notin.including_merge(p, rid, record):
            history = f"already merged with run {row['run_id']}"
            present = _still_in(root, row)
            if present:
                return {**out, "in_project": history}
            key, why = (("not_in_project", "the changes were taken out again (改动后来撤掉了)") if present is False else
                        ("project_status_unknown", "cannot confirm the changes are still there (无法确认改动是否还在)"))
            return {**out, key: {"why": f"{history}; {why}",
                                 "next": f"check the project history: `git -C {folder(root)} log --oneline --graph --all -20`"}}
        if head := merged_by_hand(p, root, {"run": rid, "worktree": record["cwd"]}):
            return {**out, "in_project": f"its changes are in {root} already ({head[:12]})"}
        out["not_in_project"] = {"why": f"judged right; its changes are still only in its own copy, not in {root} "
                                        "(判过没问题了，改动还没放进项目)", "next": f"ccx q accept {rid} --cwd {folder(root)}"}
    return out or None


def _on_its_piece(record: dict, *, granted: bool = False, p=None) -> dict | None:
    """Persist an explicit verify on the piece of that run: one nobody judged yet, or a later change of the verdict it
    was settled with (by verify or, #1626, by `q done` / the workbench, then without calling it verified: what that
    accept said about its merge stays), or the first word on a resume of the run it was rejected with, or a yes to the run
    that did what the piece had stopped to ask for (_let_write; a no leaves it waiting). The answer is
    None, or what the receipt adds: `not_merged`, what to do when a merge was left out because another one is running;
    `not_updated`, see settle; also when a yes may belong to a repair, but a run between cannot be read."""
    rid, unsure = record.get("run_id"), None
    for root, item_id in _judged_pieces(p, record):
        from .accept import landed_head
        if granted:
            before = wq.load(root)["items"].get(item_id, {})
            head = (landed_head(root, before) if before.get("run") == rid and record["verdict"]["ok"]
                    and before.get("worktree") and not before.get("merged") else None)
        with wq._lock(root):
            q = wq.load(root)
            it = q["items"].get(item_id, {})
            settled, (redo, unknown) = wq.settled_run(it), _redone(p, record, it)
            redo = redo and (it.get("verdict") is not None or record["verdict"]["ok"])
            if redo and it.get("verdict") is not False and rid != settled:
                # Only the delivery q done would now judge can replace an existing approval, or, for a yes, the run in
                # which the work went on last (#2322).
                choice = wq.judge_runs(p, q, [item_id], dry_run=True).get(item_id)
                if choice and choice.error and record["verdict"]["ok"]:
                    unsure = unsure or {"not_updated": {
                        "why": f"{choice.error}, so ccx cannot tell whether {rid} is the last run of {item_id} in {root}",
                        "next": f"the verdict on {rid} is written; in the queue {item_id} stays as it was. Once that record "
                                f"can be read, give the verdict again: ccx verify {rid} --ok 1"}}
                if not choice or choice.error or rid not in (choice.target, choice.last):
                    unsure = unsure or record["verdict"]["ok"] and wq.yes_to_older_runs(paths(), root, [item_id]) or None
                    continue
            did_it, lost = _let_write(p, record, it) if record["verdict"]["ok"] else (False, None)
            if rid not in (it.get("run"), settled) and not redo and not did_it:
                if lost:
                    unsure = unsure or {"not_updated": {
                        "why": f"{lost}, so ccx cannot tell whether {rid} did what {item_id} in {root} had stopped for",
                        "next": f"the verdict on the run is written; {item_id} stays needs_write. If {rid} is what it was waiting "
                                f"for: ccx q done {item_id} --ok 1 --cwd {folder(root)}"}}
                if unknown and it["status"] == "done" and record["verdict"]["ok"]:
                    unsure = unsure or {"not_updated": {       # `ccx q done` cannot confirm the piece either
                        "why": f"{unknown}, so ccx cannot tell whether {rid} repairs {item_id} in {root}",
                        "next": f"the verdict on the run is written; {item_id} stays rejected. If that record cannot be "
                                "brought back, queue the work again as a new piece; once it can be read, give the "
                                f"verdict again: ccx verify {rid} --ok 1"}}
                continue                                       # the piece of this run may be in the next folder's queue
            done = it["status"] == "done"
            verified = it.get("run") == rid and (it["status"] == "unverified" or done and it.get("verdict_run", rid) == rid
                                                 and (it.get("verified_run") == rid or it.get("verdict") is None))
            if not verified and not did_it and not (redo and it["status"] == "unverified" or done and (
                    redo or it.get("verdict") is not None and settled == rid)):
                return None
            if (record["verdict"]["ok"] and (did_it or it.get("verdict") is False)
                    and (last := _not_the_last(p, root, it, record, it["status"] if did_it else "rejected"))):
                return {"not_updated": last}
            event = {"ev": "update", "id": item_id, "status": "done", "verdict": record["verdict"]["ok"],
                     **wq.verdict_binding(it, rid),
                     **({"verified_run": rid} if verified else {})}
            unmerged = event["verdict"] and it.get("worktree") and not it.get("merged")
            if unmerged and verified:
                if not granted:
                    head = landed_head(root, it)
                if head and (not granted or it == before):
                    event["merged"] = head
            elif event["verdict"]:
                event.update(yes_to_run(root, it, event))
            wq._append(root, event)
        late = wq.settle(root).get("not_updated")
        out = {**({"not_updated": late} if late else {}), **wq.yes_to_older_runs(paths(), root, [item_id])}
        if unmerged and not event.get("merged"):
            from .accept import merge_not_recorded
            if say := merge_not_recorded(root, [item_id])[0]:
                out["not_merged"] = {"ids": [item_id], "next": say}
        elif event["verdict"] and it.get("merged") and wq.awaiting_merge(now := {**it, **event}):        # a repair (#1649)
            out["not_merged"] = {"ids": [item_id], "next": wq.repair_next(now)}
        if event.get("merged") and (keys := _keys_left(root, [item_id])):
            out["left_out"] = keys
        return out or None
    return unsure
