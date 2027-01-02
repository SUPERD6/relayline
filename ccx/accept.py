"""`ccx q accept`: land the pieces a `ccx q run` left on worktree branches, one at a time, in dependency order.

For each piece: merge its branch (ccx/<run>) into the branch the project has checked out (autonomy's merge steps:
commit what the worktree still has, `git merge --no-ff`, abort on a conflict), then run the joint check on the
merged tree (the --check given here, else the piece's own check) and take that one merge back (_take_back) when it
fails, or when somebody switched the project or committed meanwhile (#1112). A check that shows no test run gives no
answer (#2314): then only a verdict or an independent review of the piece lands it, or that somebody named an
unverified piece here and gave no --check. A merged piece is accepted as `ccx q
done <id> --ok 1` would (its run gets the lead's verdict, what waited on it is released) and the merge goes into the
ledger (`q_accept` rows, runs/<run>/merge.json).

--all-ready skips unverified pieces, those whose check misses their change (#2380), those with a part that nobody reviewed though
they stand as done (half_unseen), and those put aside (`ccx verify --dismiss`) and names them (`left_unverified`, `left_aside`). Naming one in `q accept` manually accepts it
and lands its branch, if any. Alternatively, `ccx verify <run_id> --ok 1` confirms the run
first. Use `q accept` for any branch still outstanding.
Refused, each with why: a piece that is not done (running, failed, no_changes, review_failed, blocked, still
todo), a done piece with no evidence (older queues), a piece whose review is still running, whose branch is
missing, whose run was said to be wrong or that builds on such a
piece (#1224, queue.judged), or that waits on a piece not accepted. A conflict stops
that piece (and what waits on it) and leaves the others. Never pushes. Never merges into a protected branch (main
and the like) unless the person said yes (--into-protected). --dry-run only shows the plan."""
from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path

from . import (adopt, autonomy, check_programs, folderhold, gitconfig, inway, landing, lead, leftcopy, ledger, notin, own_files, plan_check,
               printed, queue as wq, staging, stillthere, testcmd, unfinished, wholejob)
from .assessment import (EACH_OTHER, assess, each_by_another, evidence_source, late_problems, none_due, not_seen_to_run, open_issues, review_status,
                         unseen_before)
from .config import paths
from .jsonfile import read_json
from .keyfiles import is_key
from .lang import Keyed
from .stillthere import came_in, tip_of, few as _few, merge_tree, names as _names, not_all_there, record as _rec
from .testsran import NOTE_FAILED
from .verdicts import check_not_counted, evidence
from .workspace import canonical, contains, full_tree, run_check, worktree_repo

FAILED_WHY = {
    "no_changes": "its run changed nothing: there is nothing to merge",
    "review_failed": "its review failed: fix it (`ccx resume <run>`) and run it again",
    "review_issues": "its review found issues: fix them (`ccx resume <run>`) and run it again",
    "check_failed": "its check failed",
    "check_broken": "its check tested nothing or does not count (`ccx show <run>` says why)",
}


def review_running(p, run_id: str, scan: int = 80) -> bool:
    """Is a review of run_id still going (a `review:<run>` run in state running)?"""
    try:
        dirs = sorted((d for d in Path(p.runs).iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return False
    for d in dirs:
        rec = _rec(p, d.name) or {}
        if rec.get("label") == f"review:{run_id}" and rec.get("state") == "running":
            return True
    return False


def _assessment(p, it: dict | None) -> dict:
    """#1134: {"assessment": ...} of the piece's run, read now (no fingerprint here: revision unknown); {} with no
    run record. #1224: of the newer run that speaks for it, when an earlier one was rejected (as why_not)."""
    it = it or {}
    rec = _rec(p, wq.run_that_counts(it))
    return {"assessment": assess(wholejob.whole(p, rec))} if rec else {}


def not_reviewed(p, it: dict) -> str:
    """Why nobody else has looked at this piece though a review was due, in one line; "" when somebody has, or none was asked for."""
    from .transcript import redact_words
    rec = _rec(p, wq.run_that_counts(it)) or {}
    review = rec.get("review")
    if review_status(rec) not in (("not-run", "missing", "owed") if isinstance(review, dict) else ("not-run",)):
        return ""
    why = redact_words(str((review or {}).get("error") or (review or {}).get("summary") or ("not yet" if review else "it was stopped")), commits=True)
    return printed.one_line(why if why.startswith("not reviewed") else f"not reviewed: {why}", 200)


def by_each_other(p, it: dict) -> str:
    """What to say of a piece that only the companies which wrote it have reviewed, each the part of the other; "" for any other."""
    return EACH_OTHER if each_by_another(_rec(p, wq.run_that_counts(it)) or {}) else ""


def begins_later(p, it: dict) -> str:
    """What to say of a piece whose review did not see what an earlier run of it had changed; "" for any other."""
    if not (left := unseen_before(rec := _rec(p, wq.run_that_counts(it)) or {})):
        return ""
    none = none_due(rec)
    if not left["files"]:
        return f"ccx could not tell what the runs before its last one changed; {'no review was due for' if none else 'the review saw only'} that last one"
    names, more = left["files"][:3], len(left["files"]) - 3 + (left.get("more") or 0)
    return printed.one_line(f"nobody reviewed what run {left.get('run')} changed before: {', '.join(map(printed.file_name, names))}"
                            + (f" and {more} more" if more > 0 else "") + ("; no review was due for what came after that" if none else "; the review saw only what came after that"), 400)


def half_unseen(p, it: dict) -> str:
    """Of a piece that stands as done and that nobody said yes to: begins_later, or that the review of the run in which its work went
    on by hand is still due; "" for any other. An older ccx may have called it done too."""
    from .verdicts import how_it_ended
    if it.get("status") != "done" or it.get("verdict") is True or it.get("merged") or not it.get("run"):
        return ""
    rec = _rec(p, wq.run_that_counts(it))
    if not rec or assess(rec)["decision"] == "accepted":
        return ""
    return begins_later(p, it) or (not_reviewed(p, it) if it.get("newer_run") and how_it_ended(rec)[0] == "unverified" else "")


def how_reviewed(p, it: dict) -> str:
    """What `ccx q ls` says of the review of a piece, "" when there is nothing to know about it."""
    return not_reviewed(p, it) or begins_later(p, it) or by_each_other(p, it)


def already_in(root: Path, q: dict, it: dict) -> str:
    """#1224, for a piece judged wrong: what of it, and of the pieces built on it, is in the checked-out branch already
    (ccx takes nothing back). '' when nothing is."""
    def landed(x: dict) -> bool:
        return bool(x.get("merged") or (x.get("worktree") and x.get("verdict") is True and branch_landed(root, x)))

    mine = landed(it)
    on_top = [i for i in q["order"] if it["id"] in wq.rejected_behind(q, i) and landed(q["items"][i])]
    if not mine and not on_top:
        return ""
    what = "its changes are already in the checked-out branch" if mine else ""
    if on_top:
        what += (", and so are those of " if mine else "already in the checked-out branch, built on it: ") + \
            ", ".join(on_top)
    return what + ": fix or revert that yourself (内容已经合进去了，要自己改或撤回)"


def _drop(root: Path, it: dict) -> str:
    """The command that says a piece is not wanted; by its run, when the queue does not have this run as that piece."""
    run = it.get("latest_run") or it.get("run")
    kept = wq.load(root)["items"].get(it["id"]) or {} if it.get("adopted") else it
    return f"ccx q done {it['id']} --ok 0" if run in stillthere.own_runs(kept) else f"ccx verify {run} --ok 0"


def problems_open(rec: dict, said: dict) -> bool:
    """Did a review find problems that nobody has settled, in this work or in what it goes on from? Also while its own review is owed."""
    return said["review"] == "issues" or said["review"] == "owed" and bool(open_issues(rec))


def _last_run_is_no_proof(p, it: dict, rec: dict, said: dict) -> str | None:
    """`rec`: the last run of a piece that nobody judged wrong. Why it does not speak for what is there: something is open
    from the first run, about which nobody has said anything since, or this one did not end well."""
    from .verdicts import how_it_ended
    first = _rec(p, it.get("run"))
    if rec["run_id"] == it.get("run") or it.get("verdict") is False or not first or rec.get("state") == "running":
        return None
    first = wholejob.whole(p, first)
    was, new, yes = assess(first), rec["run_id"], said["decision"] == "accepted"
    if was["decision"] == "rejected":                                   # the repair of it speaks for itself (#2303)
        return None
    if review_running(p, first.get("work_run") or first["run_id"]):
        return "the review of its first run is still running: wait for it"
    if late_problems(first, rec.get("verdict") if yes else None) or not yes and problems_open(first, was):
        what = "found issues"
    elif not yes and was["check"] in ("failed", "broken"):
        what = f"check {was['check']}"
    else:
        status, why = ("done", None) if yes else how_it_ended(rec)
        return None if status in ("done", "unverified") else (
            f"its work went on in {new}, which did not end well ({why or status}): look at it, and go on with it (`ccx resume {new}`), "
            f"or say that it is right now (`ccx verify {new} --ok 1`)")
    return (f"its first run's {'check' if what[0] == 'c' else 'review'} {what.removeprefix('check ')}, and its work went on in {new}: when that "
            f"is put right there, say so (`ccx verify {new} --ok 1`), else go on with it (`ccx resume {new}`)")


def why_not(p, q: dict, it: dict | None, joint: bool, root: Path, cut_off: bool = False, *,
            tree: str | None = None, coming=()) -> str | None:
    """Why this piece cannot be accepted now, or None. `coming`: what is asked for with it, so may land before it. joint: a --check is given here (it counts as evidence).
    cut_off (#1229): an accept of it was cut off after its merge: its branch is in, but nothing checked it, so a
    verdict given before (`ccx q done --ok 1`) does not make it "already accepted"."""
    if it is None:
        return "no such piece in this queue"
    kids = wq.children(q, it["id"])
    if kids:
        return f"it was split into {', '.join(k['id'] for k in kids)}: accept those"
    st = it["status"]
    if st == "doing":
        live = it.get("live") or it.get("run")
        return f"still running ({live}): wait with `ccx show {live} --any --wait`" if live else "still running"
    if st in ("todo", "dep_blocked"):
        return "it has not run yet"
    rec = _rec(p, it.get("run"))
    said_run = said if (said := wq.run_that_counts(it)) != it.get("run") else None      # #1224, #2322: a newer run of it
    if st == "failed":
        kind = (rec or {}).get("kind")
        if it.get("verdict") is False and it.get("merged"):       # a repair of it is judged with the piece
            return f"you said that it is not right: once you looked and it is, `ccx q done {it['id']} --ok 1`, then this again"
        return FAILED_WHY.get(kind, f"it failed ({kind or 'failed'})")
    if st not in ("done", "unverified"):
        return f"it is {st}, not done"
    if out := stillthere.not_wanted_back(p, root, stillthere.own_runs(it), _drop(root, it), before=not it.get("merged")):
        return out + (". The queue still has it as accepted: `ccx undo` of the run again writes it down" if it.get("merged") else "")
    new = wq.yes_is_older(it)                # #2322: the work went on after the yes, and nobody looked at that
    repair = wq.awaiting_merge(it) and it.get("merged") and not it.get("rejected")     # #1649: it has its yes and is not in the project yet
    if it.get("merged") and not (repair and not new):
        there = already_in(root, q, it) if it.get("rejected") else ""
        if new:
            return f"its first work is merged already; {wq.look_again(it)}"
        if wq.repair_to_judge(it):
            return f"its first work is merged already, and a later run of it is what counts now: {wq.repair_next(it)}"
        return "already accepted (merged)" + (f", but {it['rejected']}; {there}" if there else "")
    if it.get("rejected"):
        there = already_in(root, q, it)
        return it["rejected"] + (f"; {there}" if there else "")
    behind = wq.rejected_behind(q, it["id"])
    if behind:
        return (f"it builds on {', '.join(behind)}, judged wrong: settle {'that' if len(behind) == 1 else 'those'} "
                "first (`ccx q ls` says how)")
    if new:
        return wq.look_again(it)
    if not it.get("worktree") and st != "unverified":
        if it.get("verdict") is True:
            return "already accepted"
        return f"its work is already in the project folder (no branch to merge): `ccx q done {it['id']} --ok 1`"
    if (it.get("verdict") is True and not cut_off and not wq.awaiting_merge(it) and branch_landed(root, it)
            and (not it.get("worktree") or not Path(it["worktree"]).exists() or worktree_clean(it))):
        return "already accepted (its branch is already in the checked-out branch)"
    if rec is None:
        return f"its run record ({it.get('run')}) is missing"
    now = _rec(p, said_run) if said_run else rec
    if not now or now.get("run_id") != (said_run or it["run"]):
        return f"cannot confirm run {said_run or it['run']}, check its record and retry"
    now = wholejob.whole(p, now)             # a question asked after the work is not the work
    v, work = now.get("verdict") or {}, now.get("work_run") or now["run_id"]
    if v.get("ok") is False and not v.get("soft"):
        return (f"you rejected this run (`ccx verify {work} --ok 0`): send it back "
                f"(`ccx resume {now['run_id']} --brief-file FILE`) or verify it ok first")
    if now.get("state") == "running":
        return "its run is still running"
    if review_running(p, work):
        return "its review is still running: wait for it"
    said = assess(now)
    if late_problems(now, v):
        return (f"you accepted it before it was reviewed, and its later review found issues: fix it (`ccx resume "
                f"{now['run_id']}`), or say again that it is ok (`ccx verify {now['run_id']} --ok 1`)")
    if said["decision"] != "accepted" and (said["check"] in ("failed", "broken") or problems_open(now, said)):
        # #1134: a piece left `done` while its run's check failed or its review found issues (an item settled before
        # these were read, or edited): only your verdict lands it, a --check given here does not
        return (f"its run's check {said['check']}" if said["check"] in ("failed", "broken") else
                f"the review of run {left.get('run')}, which it goes on from, found issues and none has seen that work since"
                if (left := open_issues(now)) else "its run's review found issues") + (f": fix it (`ccx resume {now['run_id']}`), or verify it ok "
                                                    f"first (`ccx verify {now['run_id']} --ok 1`)")
    if no := _last_run_is_no_proof(p, it, now, said):
        return no
    if not it.get("worktree"):
        return None  # explicitly named unverified piece, already in the project
    if not Path(it["worktree"]).exists() or autonomy._git(Path(it["worktree"]), "rev-parse", "HEAD")[0] != 0:
        return f"its worktree is gone ({it['worktree']})" + ("" if cut_off else (
            f"; when its work is in the project (merged by hand, or you did it yourself): `ccx q done {it['id']} --ok 1`"))
    if repair and canonical(now.get("cwd") or "") != canonical(it["worktree"]):
        return f"its repair {said_run} is not in its worktree. {wq.repair_by_hand(it, said_run)}"
    if later := _later_run(p, it, rec):
        return later
    branch, why = autonomy.run_branch(p, rec, Path(it["worktree"]), rec["run_id"])   # #384: what accept merges
    if not branch:
        return off_branch(p, it, why)
    if st != "unverified" and not joint and evidence(now) is None:
        lacks = check_not_counted(now) or "no check passed, no review passed and no verdict of yours"
        return (f"not verified: {lacks}; look at the diff and "
                f"`ccx verify {now['run_id']} --ok 1 --note \"...\"`, or give --check here")
    start = autonomy.upstream_start(p, rec)
    if start and start.get("unknown"):      # #349: never guess head for a chain that breaks
        return autonomy.unknown_start(start)
    if start and start.get("parts"):        # it was built on pieces that nobody had accepted
        if gone := _built_on_missing(root, q, it, "HEAD", start, coming):
            return gone
    elif start:                             # #349: a --base upstream piece on a branch that lacks where it started
        rc, here = autonomy._git(root, "symbolic-ref", "--short", "HEAD")
        behind = autonomy.behind_start(root, here if rc == 0 and here else "HEAD", start)
        if behind:
            return behind
    own, after, why = own_end(p, root, it)
    if after and tree:
        why = why or not_beforehand(after)
    return why or more_than_shown(p, root, it, "HEAD", own, tree=tree, landing=False)


def built_on_is_in(root: Path, q: dict, b: dict, target: str) -> bool:
    """Is the work `b` (one entry of a piece's `built_on`), accepted meanwhile, in `target`: that very commit, or its changes, landed
    by squash or rebase? Not those of its branch now: what a repair took out would come back with the piece built on it."""
    it = q["items"].get(b["id"]) or {}
    return contains(root, target, b["sha"]) or wq.accepted(it, q=q) and _content_in(root, b["sha"], at=target) and not stillthere.taken_out(
        paths(), root, stillthere.own_runs(it), target, some=True)


def _built_on_missing(root: Path, q: dict, it: dict, target: str, start: dict, coming=()) -> str | None:
    """Why `it` cannot land in `target` yet: that lacks work it was built on. `coming`: pieces that are to land before it."""
    lacks = [c for c in start.get("parts") or () if not contains(root, target, c)]
    if not lacks:
        return None
    of = {b["sha"]: b for b in it.get("built_on") or ()}
    here = {i: tip_of(Path(w), "") for i in coming if (w := (q["items"].get(i) or {}).get("worktree")) and Path(w).is_dir()}
    lacks = [c for c in lacks if not (c in of and (built_on_is_in(root, q, of[c], target)
                                                   or here.get(of[c]["id"]) and contains(root, here[of[c]["id"]], c)))]
    if not lacks:
        return None
    first = [of[c] for c in lacks if c in of]
    if not first:
        return (f"the branch that is checked out lacks the commit {lacks[0][:12]} that it started from: go to the branch the list was working on, "
                "then accept it again (现在这个分支没有它开工时的起点)")
    ids = " ".join(dict.fromkeys(b["id"] for b in first))
    if all(wq.accepted(q["items"].get(b["id"], {}), q=q) for b in first):
        return (f"it was built on an earlier version of {ids.replace(' ', ', ')} than the one that was accepted (它接着做的是前一件的旧版，收下的是另一版): "
                f"it has to be done again. Close it with `ccx q done {it['id']} --ok 0`, then add it anew (`ccx q add`, with what waited for it)")
    return (f"it was built on {', '.join(b['id'] + ' as run ' + b['run'] + ' left it (' + b['sha'][:12] + ')' for b in first)}, and that is not in the "
            f"project (它是接着前一件做的，那一件还没收下): `ccx q accept {ids} {it['id']}` takes them in order. If {ids.replace(' ', ', ')} "
            "was done anew or taken back since, this one has to be done again too")


def _later_run(p, it: dict, rec: dict) -> str | None:
    """Why landing the worktree would take in more than the person looked at: a run is at work there, or, for a run
    named by itself (ccx/adopt.py), a later one nobody said yes to changed it since."""
    wt = Path(it["worktree"])
    if busy := folderhold.at_work(p, wt, doubts=False, unread=bool(it.get("adopted"))):
        return busy
    if not it.get("adopted"):
        return None
    chain = autonomy.run_chain(p, rec, it["run"]) or [it["run"]]
    runs = _runs_in(p, wt, chain)
    if runs is None:
        return "ccx cannot read the record of every run here, so one of them may have changed this worktree since"
    if undone := notin.taken_back(Path(p.runs), rec, runs):
        return ("its work was taken back" + (f" together with run {undone}, which went on from it" if undone != it["run"]
                else "") + " (`ccx undo`): what is left in its worktree is not what you looked at (已经撤回了)")
    for run in runs[len(chain):]:
        later = _rec(p, run) or {}
        said = later.get("verdict") or {}
        if run <= it["run"] or said.get("ok") is True and not said.get("soft") or not notin.stands(Path(p.runs) / run, later):
            continue
        if said.get("ok") is False and not said.get("soft"):
            apart = notin.undo_group(Path(p.runs) / run) != notin.undo_group(Path(p.runs) / it["run"])
            return (f"run {run} worked in the same worktree after it and you judged it wrong: " + (
                f"take that one back (`ccx undo {run} --apply`), then accept this one" if apart else
                f"have it put right (`ccx resume {run} --brief-file FILE`) and accept the run that does it; `ccx undo` would "
                "take back the work of both") + " (同一个副本里后来又做过一次，判过不对)")
        return (f"run {run} worked in the same worktree after it and you have not said that it is right: look at that one, "
                f"then `ccx q accept {run}` (同一个副本里后来又做过一次，还没看过)")
    return None


def not_beforehand(after: str) -> str:
    return (f"run {after} of another piece worked in the same worktree after it, which a permission given beforehand does not tell apart: "
            "accept it yourself (这件要本人收)")


def own_end(p, root: Path, it: dict) -> tuple[str | None, str | None, str | None]:
    """(the commit this piece left its worktree at, the run of another piece that worked there after it; why that cannot be told).
    (None, None, None): no other piece came after it, and what is there is its own, or the person said that the rest is right
    too. Pieces of one lane share a worktree, and each is committed as it ends, also one that failed."""
    wt, run = Path(it["worktree"]), it.get("run")
    if not run:
        return None, None, None
    chain = autonomy.run_chain(p, _rec(p, run) or {}, run, hops=9999) or [run]
    began = next((n for n, i in enumerate(chain, 1) if (_rec(p, i) or {}).get("continued")), None)
    mine = {*chain[:began], *stillthere.own_runs(it)}                   # not the piece that it went on from in this worktree
    items = [x for i, x in wq.load(root)["items"].items() if i != it["id"]]
    theirs = {*chain, *(x.get(k) for x in items for k in ("run", "latest_run"))} - {None} - mine
    runs = _runs_in(p, wt, chain)
    if runs is None and any(x.get("worktree") and canonical(x["worktree"]) == canonical(wt) for x in items):
        return None, None, ("ccx cannot read the record of every run here, so another piece may have changed this worktree since "
                            f"(有一次运行的记录读不出来): look for a damaged run.json in {p.runs}, then accept this again")
    if gone := next(((x["id"], r) for x in items if not x.get("merged") and x.get("verdict") is not True and x.get("worktree") and canonical(x["worktree"]) == canonical(wt)
                     for r in (x.get("run"), x.get("latest_run")) if r and r > run and r not in mine and _rec(p, r) is None), None):
        return None, None, (f"the record of run {gone[1]} is gone, which piece {gone[0]} had in the same worktree after it, so ccx cannot tell its changes from "
                            f"these (后来在同一个副本里做的 {gone[0]}，运行记录不见了，分不开): put {Path(p.runs) / gone[1]} back from a backup, or merge what "
                            f"you want by hand, and then `{_by_hand_said(it)}`")
    after, back, unclear = [], False, []
    for r in sorted(r for r in runs or () if r > run and notin.stands(Path(p.runs) / r, _rec(p, r) or {})):
        line = autonomy.run_chain(p, _rec(p, r) or {}, r, hops=9999)
        if not line:                                        # whose it is cannot be told: the records before it break off
            unclear.append(r)
        other = r if not line else next((x for x in line if x in mine or x in theirs or (_rec(p, x) or {}).get("continued")), None)
        if other is None or other in mine:                  # one that somebody ran there for this piece, or beside both
            back = back or bool(after)
        else:
            after.append(r)
    if not after:
        return None, None, None
    snap = read_json(Path(p.runs) / after[0] / "undo.json")[0] or {}
    head, _, tree = str(snap.get("began") or "").partition(" ")         # how it found the files
    if not head and not snap.get("chain_from") and snap.get("head") and snap["head"] == snap.get("base") and all(map(is_key, snap.get("untracked") or [])):
        head = str(snap["head"])                                        # a record from before `began`: nothing was changed there
        tree = head + "^{tree}"
    rc, new = autonomy._git(wt, "diff-tree", "-r", "-z", "--name-only", head, tree) if head and tree else (1, "")
    there = rc == 0 and _meet(wt, head, "HEAD") == {head} and all(is_key(x) for x in new.split("\0") if x)
    if there and not back and not unclear:
        return head, after[0], None
    said = {r: (_rec(p, r) or {}).get("verdict") or {} for r in after}
    after = next((r for r in after if said[r].get("ok") is not True or said[r].get("soft")), None)
    if not after:
        return None, None, None
    return None, after, (f"run {after} worked in the same worktree after it, and "
                         + ("its records do not say for which piece" if after in unclear else "this piece was worked on again after that" if there
                            else "what this piece had left is not there as a commit of its own")
                         + ", so ccx cannot take in the one without the other (同一个副本里后来又做过别的活，分不开): look at that run's changes too. When they "
                         f"are right, `ccx verify {after} --ok 1`, and accept this again; else merge what you want by hand, and then `{_by_hand_said(it)}`")


def _by_hand_said(it: dict) -> str:
    """The command that says a piece merged by hand is in: a row made for a run is known to the person by the run's id."""
    return f"ccx verify {it['run']} --ok 1" if it.get("adopted") else f"ccx q done {it['id']} --ok 1"


def piece_branch(p, it: dict) -> tuple[str | None, str | None]:
    """#384: the branch `ccx q accept` merges for a worktree piece: the one its worktree has checked out, when that is
    ccx/<id> of its run or of a run up its resume chain (autonomy.run_branch), not the name the queue noted when the
    run ended (a literal `HEAD` for a detached worktree, or stale once the worktree moved). -> (branch, None) or
    (None, why not)."""
    return autonomy.run_branch(p, _rec(p, it.get("run")) or {}, Path(it["worktree"]), it.get("run"))


def off_branch(p, it: dict, why: str | None) -> str:
    """#384: run_branch's refusal (written for the unattended autonomy merge) with what to do in `ccx q accept`. The
    command to switch back names only a branch ccx made for this work (ccx/<id> of its run or of one it resumed); when
    the queue noted another ccx/* branch, the work is on that one and switching would leave it behind."""
    why = (why or "its worktree is not on its run's branch").removesuffix(": the person merges it")
    rc, cur = autonomy._git(Path(it["worktree"]), "symbolic-ref", "--short", "-q", "HEAD")
    why = why.replace(cur, autonomy.shown(cur)) if rc == 0 and cur else why    # the name may be anybody's
    noted, run = it.get("branch") or "", it.get("run")
    ours = autonomy.run_chain(p, _rec(p, run) or {}, run) or [run]
    branch = printed.made_branch(it if printed.branch_run(noted) else _rec(p, run) or {}, run)
    back = (f"switch it back (`git -C {printed.folder(it['worktree'])} switch {branch}`) and accept again, or "
            if printed.branch_run(branch) in ours and autonomy.plain_name(branch) else "")
    return f"{why}: {back}merge it by hand and `{_by_hand_said(it)}`; look first that its commits add no file with keys"


def _meet(root: Path, a: str, b: str) -> set[str] | None:
    """Every best common ancestor of two commits (there can be several): what `git merge` starts from. None when git
    cannot say."""
    rc, out = autonomy._git(root, "merge-base", "--all", a, b)
    return set(out.split()) if rc == 0 else set() if rc == 1 and not out else None


def _commit(root: Path, tree: str, parent: str) -> str:
    """A commit object no branch has, to compare merges with."""
    return autonomy._git(root, "-c", "user.name=ccx", "-c", "user.email=ccx@localhost", "commit-tree", tree, "-p",
                         parent, "-m", "ccx: compare")[1]


def _merged(root: Path, tip: str, commit: str) -> tuple[str, set[str]] | None:
    """What merging `commit` into `tip` gives, without doing it: (tree, the files that conflict). None when git cannot
    say (`merge-tree --write-tree` needs 2.38)."""
    rc, out = autonomy._git(root, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", tip, commit)
    tree, *files = out.split("\0")
    return (tree.strip(), {x for x in files if x}) if rc in (0, 1) and len(tree.strip()) >= 40 else None


def _differ(root: Path, a: str, b: str) -> set[str] | None:
    rc, out = autonomy._git(root, "diff-tree", "-r", "-z", "--name-only", "--no-renames", a, b)
    return {x for x in out.split("\0") if x} if rc == 0 else None


def _runs_in(p, wt: Path, chain: list[str]) -> list[str] | None:
    """The write runs that worked in this worktree: the chain, and later ones the queue item does not name (after
    `ccx resume <run>` it still names the run before). None when a record cannot be read."""
    home, out = canonical(wt), list(chain)
    try:
        for d in Path(p.runs).iterdir():            # ids start with their time: no run before the first one counts
            if d.name <= chain[-1] or d.name in chain:
                continue
            if not (d / "run.json").is_file():
                began = (read_json(d / "undo.json")[0] or {}).get("repo")
                if isinstance(began, str) and canonical(began) == home:         # its record is gone, and it changed files here
                    return None
                continue
            rec = _rec(p, d.name)
            if rec is None:
                return None
            cwd = canonical(rec.get("cwd") or ".")
            if rec.get("mode") == "write" and home in (cwd, *cwd.parents):
                out.append(d.name)
    except OSError:
        return None
    return out


def changed_after(p, root: Path, it: dict) -> str | None:
    """What says that the worktree of this piece is not as the last run there left it, or that nobody can tell; None when it is. It comes in all the
    same: it may have been put right by hand."""
    try:
        as_it_ended(p, root, it)
    except (Keyed, OSError) as exc:
        return str(exc)
    return None


def as_it_ended(p, root: Path, it: dict) -> None:
    """leftcopy.as_it_ended for the worktree of this piece. Of one that comes in as an earlier commit of it that does not matter."""
    wt, run = Path(it["worktree"]), it.get("run")
    if own_end(p, root, it) == (None, None, None):
        chain = autonomy.run_chain(p, _rec(p, run) or {}, run) if run else None
        runs = _runs_in(p, wt, chain) if chain else None
        leftcopy.as_it_ended(p, wt, _rec(p, max(runs)) if runs else None)


def _run_start(p, it: dict) -> check_programs.Start | None:
    """What the project held when the piece's first run began (#774), None when no record says it."""
    run = it.get("run")
    chain = autonomy.run_chain(p, _rec(p, run) or {}, run) if run else None
    start = check_programs.start_of(Path(p.runs) / chain[-1]) if chain else None
    return start if start and start.ref else None


def _joined_during(p, root: Path, wt: Path, chain: list[str], tip: str, both: bool) -> str | None:
    """Why the piece's branch may have taken up the project's commits while a run of it was going; None when that came
    after its runs had ended (the lead resolving a conflict in the worktree, say): each run met the project's branch at
    its end where it did at its start, and left no merge open (when `both`, files both sides changed, it must say so)."""
    for i in (_runs_in(p, wt, chain) if chain else None) or [""]:
        try:
            snap = json.loads((Path(p.runs) / i / "undo.json").read_text(encoding="utf-8")) if i else {}
            was = _meet(root, tip, snap["head"])
            if was is None or was != _meet(root, tip, snap["after"]["head"]):
                return "its run already settled"
            left = snap.get("merging")
            if left or (both and left is None):
                return (f"run {i} " + ("left a merge unfinished" if left else "has no record of whether it left a "
                        "merge unfinished") + ", so it may have settled")
        except (OSError, ValueError, KeyError, TypeError):
            return (f"run {i} has no record of how it ended, so it may have settled" if i else
                    "ccx cannot read the record of every run here, so one of them may have settled")
    return None


def _merged_own(p, root: Path, chain: list[str], start: str) -> set[str]:
    """The commits ccx merged of this work before that had nothing of the project's beyond what the work started from
    (or went on from): what came after one of them is the piece's own."""
    out: set[str] = set()
    for i in reversed(chain):
        h = autonomy._run_head(p, i, "merge.json")
        was = _meet(root, f"{h}^1", f"{h}^2") if h else None
        if was and (was <= out or was == _meet(root, f"{h}^1", start)):
            out |= autonomy._merged_before(p, [i], root)
    return out


def _piece_before(p, root: Path, chain: list[str], tip: str, landing: bool) -> str | None:
    """The run of an earlier piece in this worktree (warm lanes) whose work is on the branch, not in `tip`, and that the
    lead rejected, or, when `landing` (the pieces before it in a batch are in then), has not judged."""
    recs, named = [_rec(p, x) or {} for x in chain], {x.get("run") for x in wq.load(root)["items"].values()}
    for n, i in enumerate(chain[1:]):
        if recs[n].get("continued"):            # its runs, latest first, back to where it began
            end = next((m for m in range(n + 1, len(chain)) if recs[m].get("continued")), len(chain) - 1)
            j = next((m for m in range(n + 1, end + 1) if chain[m] in named), end)      # the one its queue item names
            said = [recs[m].get("verdict") or {} for m in (j, *range(n + 1, end + 1))]
            i, ok = chain[j], next((v.get("ok") for v in said if "ok" in v and not v.get("soft")), None)
            at = autonomy._run_head(p, chain[n], "undo.json")
            if ok is not True and (landing or ok is False) and at and _meet(root, at, tip) != {at}:
                return i
    return None


def _gone(p, root: Path, meet: set[str], chain: list[str], start: str, tip: str, landed: str) -> set[str] | None:
    """The files of a part of this piece merged before whose changes are neither in `tip` nor in `landed`, the tree that
    landing gives: a revert leaves the commits in. An earlier piece of that worktree does not count. None: unknown."""
    mine = chain[:next((n for n, i in enumerate(chain, 1) if (_rec(p, i) or {}).get("continued")), None)]
    part = autonomy._git(root, "rev-list", "--topo-order", "-n1", *(f"--grep=^ccx run {i}: " for i in mine), *meet,
                         f"^{start}")[1] or next(
        (x for x in autonomy._merged_before(p, mine, root) if _meet(root, x, tip) == {x}), None)
    if not mine or not part:
        return set()
    base, work = came_in(root, part, tip)
    once = _commit(root, f"{work}^{{tree}}", base or start)
    again = [(at, _merged(root, at, once)) for at in (tip, _commit(root, landed, tip))]
    left = [_differ(root, at, m[0]) if m else None for at, m in again]
    return None if None in left else (left[0] - again[0][1][1]) & (left[1] - again[1][1][1])


def more_than_shown(p, root: Path, it: dict, tip: str, sha: str | None = None, *,
                    tree: str | None = None, landing: bool = True) -> str | None:
    """Why the lead merges it by hand: landing this piece on `tip` would change more of the project than the piece's own
    diff (from where its work started) shows, or git cannot say; None when it would not. `sha`: the commit about to be
    merged; without it, the worktree as it is now. What lands counts from where the branch meets the project: there it
    must hold just what one commit with the piece's content, made right on its start, would bring, as a clean sync or
    rebase does. Files both sides changed pass when they were settled after the runs (_joined_during), and what came
    after a merge by ccx is the piece's own."""
    run, wt = it.get("run"), Path(it["worktree"])
    own = sha or autonomy._git(wt, "rev-parse", "HEAD")[1]
    rec = _rec(p, run) or {}
    chain = autonomy.run_chain(p, rec, run)
    start = (autonomy.upstream_start(p, rec) or {}).get("sha") or (
        autonomy._run_head(p, chain[-1], "undo.json") if chain and wt.name == chain[-1] else None)

    def by_hand() -> str:
        return (f"{autonomy.by_hand(root, autonomy.run_branch(p, rec, wt, run)[0] or own, wt)}. After that, "
                f"`{_by_hand_said(it)}`")

    keys = autonomy.key_commits(root, tip, own, autonomy.run_branch(p, rec, wt, run)[0] or own, wt)
    # with keys it does not land now: to take its commits back would take back those of a piece before it that is not in
    other = _piece_before(p, root, chain, tip, landing=bool(keys) or landing and bool(sha))
    if other:
        return ((f"{keys[0]}. Before that: " if keys else "")
                + f"its branch also has the work of run {other}, an earlier piece in the same worktree that is not "
                f"accepted (同一个 worktree 里的前一块还没验收): settle that one first, or merge by hand"
                + (", the earlier piece and those files with it" if keys else "") + f". {by_hand()}")
    if keys:
        return f"{'. '.join(keys)}. After that, `{_by_hand_said(it)}`"
    meet = _meet(root, tip, own)
    if meet == set() or (start and meet and meet == _meet(root, tip, start)):
        return None                             # nothing in common: `git merge` refuses that by itself
    if not start:
        return ("there is no record of where its work started, so its own diff cannot be compared with what landing it "
                f"would change (找不到起点的记录). {by_hand()}")
    tree = f"{sha}^{{tree}}" if sha else tree or full_tree(wt) or ""
    got = _merged(root, tip, sha or _commit(root, tree, own))
    if got and got[1]:
        return None                             # a conflict: `git merge` stops at it, and it is reported as one
    gone = _gone(p, root, meet, chain, start, tip, got[0] if got else "") if meet else None
    if gone:
        return (f"a part of it was merged before and its changes in {_few(gone)} are not there now, nor would they be "
                "after landing it: reverted maybe (以前合过的这部分改动不在了，可能被撤掉过). To have them, revert that "
                f"revert first and accept it again; or land only the rest by hand. {by_hand()}")
    if gone is not None and meet <= _merged_own(p, root, chain, start):
        return None
    once, lands = _commit(root, tree, start), _differ(root, tip, got[0]) if got else None
    wants = [_merged(root, at, once) for at in meet or ()]
    others = [_differ(root, w[0], tree) if w else None for w in wants]
    known = gone is not None and lands is not None and None not in others
    both = {x for w in wants for x in w[1] & lands} if known else set()
    extra = {x for w, o in zip(wants, others) for x in (o - w[1]) & lands} if known else set()
    if extra:
        return (f"landing it would also change what the project has now in {_few(extra)}, which the piece's own diff "
                "does not show (合进去还会改掉项目里这些文件现在的内容). Put those files right in its worktree and "
                f"accept it again, or merge it by hand. {by_hand()}")
    if known and not both:
        return None
    during = _joined_during(p, root, wt, chain, tip, bool(both)) if gone is not None else ""
    if during is None:
        return None
    return (f"{during} files that the project changed too: {_few(both)}; look at which side it kept "
            f"(两边都改过的文件，先看留下的是哪一边). {by_hand()}" if both and during else
            "git cannot compare what landing it would change with the piece's own diff (a branch like this needs git "
            f"2.38; 比不出合进去会改什么). {by_hand()}")


def worktree_clean(it: dict) -> bool:
    """Nothing uncommitted in it, besides the files ccx leaves out of its commits."""
    return staging.dirty(Path(it["worktree"])) is False


def repair_landed(root: Path, it: dict) -> bool:
    """Use the repair's current checkout. The old path may now point to a different clean tree.
    The branch was merged before, so only a commit made since the repair began can prove its delivery."""
    branch = it.get("branch")
    if not branch or branch == "HEAD":
        return False
    ref = f"refs/heads/{branch}"
    rc, out = autonomy._git(root, "for-each-ref", "--format=%(refname)%00%(worktreepath)%00", ref)
    name, _, path = out.partition("\0")
    if rc or name != ref or not path.endswith("\0") or path.count("\0") != 1:
        return False
    changed, since = _repair_start(it)
    since = since or (it.get("merged") if changed else None)
    if changed and not since:
        return False
    if path == "\0":
        return bool(it.get("merged") and branch_landed(root, it, since=since))
    checkout = Path(path[:-1])
    if not (checkout / ".git").is_file():
        return False
    current = {**it, "worktree": str(checkout)}
    return branch_landed(root, current, since=since) and worktree_clean(current)


def _repair_start(it: dict) -> tuple[bool, str | None]:
    """(did a run after the piece's own one change anything, the commit the last of those went on from). No commit when it
    was not written down. When the records break off, something was changed as far as anybody can tell."""
    p, run = paths(), wq.settled_run(it)
    chain = autonomy.run_chain(p, _rec(p, run) or {}, run)
    if it.get("run") not in chain:
        return True, None
    for rid in chain[:chain.index(it["run"])]:
        if notin.stands(p.runs / rid, _rec(p, rid) or {"mode": "write"}):
            snap = notin.snapshot(p.runs / rid)          # its `head` can be where the whole chain began, `began` never is
            return True, str(snap.get("began") or "").partition(" ")[0] or None if snap.get("chain_from") else snap.get("head")
    return False, None


def landed_head(root: Path, it: dict) -> str | None:
    """Record a hand merge only for a clean piece with commits beyond its original fork, and not while an accept or L2
    merge holds the landing lock: its merge may still be taken back. An accept that was killed holds no lock, but its
    record says that the merge it left was never checked (#1521)."""
    if Path(it["worktree"]).exists() and not worktree_clean(it):
        return None
    # After a merge, merge-base can be the branch tip itself. Use the pre-run snapshot instead.
    p, run = paths(), it.get("run")
    chain = autonomy.run_chain(p, _rec(p, run) or {}, run)
    start = autonomy._run_head(p, chain[-1], "undo.json") if chain else None
    if not start:
        return None
    rc, head = autonomy._git(root, "rev-parse", "--verify", "HEAD")
    # Ask about this very commit: an accept that merges and takes its merge back meanwhile leaves the same HEAD behind.
    if rc or not head or not branch_landed(root, it, since=start, at=head):
        return None
    if landing.landing_busy(p, _top(root)):
        return None
    if unfinished.of_piece(p, root, _top(root), it):
        return None
    # Read HEAD again after the lock: an accept that ended in between may have taken `head` back.
    return head if autonomy._git(root, "rev-parse", "--verify", "HEAD") == (0, head) else None


def merged_by_hand(p, root: Path, it: dict, *, said: bool = False) -> str | None:
    """A run nobody queued whose work the person merged themselves: written down, so that no list asks for it again.
    `said`: `ccx q done` took the person's word for it, also where git cannot show it (a squash).
    -> the commit it was found in."""
    head = None if (p.runs / it["run"] / "merge.json").exists() else landed_head(root, it)
    if not head and (not said or (p.runs / it["run"] / "merge.json").exists()):
        return None
    into = autonomy._confirmed(root)[0]                # no `head` in merge.json: that is a merge commit ccx made
    autonomy.keep_merge(p, it["run"], {"ts": time.time(), "result": "by_hand", "into": into, "at": head})
    _write_down(p, {"run": it["run"], "key": "by_hand", "head": head, **({} if head else {
        "why": "the person said so (`ccx q done`); git does not show it"})}, into)
    return head


def merge_not_recorded(root: Path, ids: list[str]) -> tuple[str | None, list[str]]:
    """What to do after a verdict whose merge could not be recorded, because another accept or merge is running, or
    because the merge in the branch is one that a cut-off accept left unchecked (#1521); and the pieces this is about."""
    p, top = paths(), _top(root)

    def named(these: list[str]) -> str:
        """`ccx verify` takes a run id, so it may have been typed in another project's folder."""
        return " ".join(these) + ("" if canonical(Path.cwd()) == canonical(root) else f' --cwd {printed.folder(root)}')
    if not landing.landing_busy(p, top):
        items = wq.load(root)["items"]
        left = {i: found for i in ids if i in items and (found := unfinished.of_piece(p, root, top, items[i]))}
        cut = list(left)
        if not cut:
            return None, []
        if blind := next((x for x in left.values() if not x["id"]), None):       # whose merge it was is not known
            return f"your verdict is written, but it does not count as merged yet: {blind['why']}. {blind['next']}", cut
        return (f"an accept of {', '.join(cut)} was cut off after its merge, before the check on it ended: your "
                "verdict is written, but it does not count as merged and what waits on it does not start until "
                f"`ccx q accept {named(cut)}` has run that check (上次验收在检查途中断了：你的结论已记下，但要再运行一次"
                "这条命令、检查通过，才算合并)"), cut
    return ("another merge into this project is running and may still be taken back, so no merge was recorded "
            "(另一个合并还在进行，可能被撤回，所以没有记成已合并). Once it has finished, land what is still not merged "
            f"with `ccx q accept {named(ids)}`; for a branch you merged by hand, run `ccx q done {named(ids)} --ok 1` again"), ids


def branch_landed(root: Path, it: dict, *, since: str | None = None, at: str = "HEAD") -> bool:
    """Are the piece's committed branch commits already ancestors of what the project has checked out (merged by
    hand, say)? `at`: judge this commit instead.

    #402: with its worktree still there, the commit the worktree has checked out must be in, so new commits on a
    detached worktree count, and a resumed piece (whose own ccx/<run> never existed: its worktree is on the first
    run's branch, see autonomy.run_branch) is judged by the branch it is really on. The branch the queue noted (or
    the one in the run's record when it noted `HEAD` or nothing) must be in too when that ref exists, so a worktree moved to a branch
    that is already in does not hide its run's branch. When that ref does not exist, the worktree's commit is trusted
    only while the worktree is on a ccx/* branch; detached or on another branch, the answer is "not landed", as before
    #402 (the run's real branch is not known then).
    #413: a ref that is not an ancestor still counts when its changes are already there (landed by squash,
    cherry-pick or rebase), see _content_in.
    #1347: with `since` (the commit the run started from), the branch must also have a commit of its own after it,
    so a branch still at its fork point (its per-piece commit failed) is not landed.
    Limits: uncommitted changes in the worktree are not looked at here (landed_head checks a worktree that still
    exists). With the worktree gone only the name is left, noted here or in the run's record; commits made only on a detached worktree are not seen, and uncommitted work lost with the worktree
    is not noticed."""
    if stillthere.taken_out(paths(), root, stillthere.own_runs(it), at, some=True):
        return False                            # its commits are in, and `ccx undo` took their changes out again
    noted = it.get("branch")
    # #384: `HEAD` is always an ancestor
    branch = noted if noted and noted != "HEAD" else printed.made_branch(_rec(paths(), it.get("run")) or {}, it.get("run"))
    wt = it.get("worktree")
    head = None
    if wt and Path(wt).exists():
        rc, top = autonomy._git(Path(wt), "rev-parse", "--show-toplevel")
        # a folder left after the worktree was removed (under .ccx/worktrees, say) would answer for the project
        if rc == 0 and top and canonical(top) == canonical(wt):
            rc, out = autonomy._git(Path(wt), "rev-parse", "--verify", "-q", "HEAD^{commit}")
            head = out if rc == 0 and out else None
    if since:
        rc, commit = autonomy._git(root, "rev-list", "-1", f"{since}..{head or branch}")
        if rc or not commit:
            return False
    if head is None:
        if autonomy._git(root, "rev-parse", "--verify", "-q", f"{branch}^{{commit}}")[0] != 0:
            return False
        return _in_head(root, branch, {}, at)
    refs = [head]
    if autonomy._git(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] == 0:
        refs.append(branch)
    else:
        rc, cur = autonomy._git(Path(wt), "symbolic-ref", "--short", "-q", "HEAD")
        if rc != 0 or not printed.branch_run(cur):   # #402 review: moved off its run's branch, which we cannot name
            return False
    seen: dict = {}
    return all(_in_head(root, r, seen, at) for r in refs)


def _in_head(root: Path, ref: str, seen: dict, at: str = "HEAD") -> bool:
    """Is ref in what the project has checked out: an ancestor of HEAD, or (#413) its changes already there.
    seen: shared by the calls of one branch_landed, so HEAD's tree is read once."""
    return autonomy._git(root, "merge-base", "--is-ancestor", ref, at)[0] == 0 or _content_in(root, ref, seen, at)


def _content_in(root: Path, ref: str, seen: dict | None = None, at: str = "HEAD") -> bool:
    """#413: are the changes of ref (not an ancestor of HEAD) already in HEAD, landed by squash, cherry-pick or rebase?

    1. `git merge-tree --write-tree HEAD ref` (git 2.38+) merges ref into HEAD. A clean merge decides alone: landed
       when the result is HEAD's own tree (this sees a squash, many commits landed as one, as well as a cherry-pick
       and a rebase); not landed otherwise (part of it missing, or its landing reverted: the patches are still in the
       history, so `git cherry` would wrongly say landed; #420 review).
    2. Only when that merge conflicts (the files changed again since) or merge-tree cannot run (an older git):
       `git cherry HEAD ref`, landed when every commit of ref not in HEAD has an equal patch (same patch-id) in HEAD
       since the fork. This still sees a cherry-pick or rebase after later edits to the same files, but not a squash
       (one patch for many).
    Limits: a squash whose files changed again so that the merge conflicts reads as not landed (the conservative
    side: accept then merges again, as before #413). A landing that was reverted and whose files then changed so that
    the merge conflicts reads as landed (git cherry only sees patches). With a git older than 2.38 only test 2 runs:
    a squash is not seen and a reverted cherry-pick reads as landed. Test 1 writes the merged tree into the object
    store (unreferenced, gc removes it); nothing in the work tree, index or refs changes."""
    seen = {} if seen is None else seen
    rc, out = autonomy._git(root, "merge-tree", "--write-tree", at, ref)
    if rc == 0 and out:
        if "tree" not in seen:
            rc2, own = autonomy._git(root, "rev-parse", f"{at}^{{tree}}")
            seen["tree"] = own if rc2 == 0 and own else None
        return seen["tree"] is not None and out.splitlines()[0].strip() == seen["tree"]
    rc, out = autonomy._git(root, "cherry", at, ref)
    lines = [x for x in out.splitlines() if x.strip()] if rc == 0 else []
    return bool(lines) and all(x.startswith("-") for x in lines)


def accepted_unmerged(root: Path, q: dict) -> list[str]:
    """Worktree pieces given `ccx q done <id> --ok 1` whose branch never reached the checked-out branch (and was
    not landed by `ccx q accept`): their work is still only on the branch."""
    items = q["items"]
    return [i for i in q["order"] if items[i]["status"] == "done" and items[i].get("worktree")
            and items[i].get("verdict") is True and not items[i].get("merged")
            and Path(items[i]["worktree"]).exists() and not branch_landed(root, items[i])]


def _all_ready(root: Path, q: dict) -> list[str]:
    """What `--all-ready` asks for: also a repair that has its yes, of a piece that was merged before (#1649)."""
    asked = {*(u["id"] for u in wq.unmerged(q)), *accepted_unmerged(root, q),
             *(i for i, it in q["items"].items() if it["status"] == "done" and it.get("merged") and wq.awaiting_merge(it)
               and Path(it["worktree"]).exists())}
    return [i for i in q["order"] if i in asked]


def _order(q: dict, ids: list[str]) -> list[str]:
    """ids in dependency order (a piece after every piece it waits on, directly or through others), queue order
    otherwise."""
    items, want, out, seen = q["items"], set(ids), [], set()

    def under(i: str, stack: tuple) -> set[str]:
        got: set[str] = set()
        for d in _named(items.get(i, {})):
            if d in stack:
                continue
            got |= {d} | under(d, stack + (d,))
        return got
    before = {i: under(i, (i,)) & want for i in ids}
    rank = {i: n for n, i in enumerate(q["order"])}
    left = sorted(want, key=lambda i: rank.get(i, len(rank)))
    while left:
        nxt = next((i for i in left if before[i] <= seen), left[0])
        out.append(nxt)
        seen.add(nxt)
        left.remove(nxt)
    return out


def waited_on(q: dict, i: str) -> set[str]:
    """Every piece i waits on, directly or through others."""
    items, out, todo = q["items"], set(), _named(q["items"].get(i, {}))
    while todo:
        d = todo.pop()
        if d not in out:
            out.add(d)
            todo += _named(items.get(d, {}))
    return out


def _named(it: dict) -> list[str]:
    return [*it.get("deps", []), *wq.built_on(it)]


def writer_here(p, q: dict, root: Path) -> str | None:
    """A piece writing in the project folder right now (not in a worktree): merging under it would mix its edits
    with the merge."""
    for i in q["order"]:
        it = q["items"][i]
        if it["status"] != "doing":
            continue
        rec = _rec(p, it.get("live") or it.get("run")) or {}
        cwd = str(rec.get("cwd") or "")
        if rec.get("mode") == "write" and cwd and worktree_repo(cwd) is None:
            try:
                if Path(cwd).resolve() == root.resolve():
                    return i
            except OSError:
                continue
    return None


def accept(p, cfg: dict, root: Path, ids: list[str], all_ready: bool = False, check: str | None = None,
           dry_run: bool = False, into_protected: bool = False, *, authorize=None) -> tuple[dict, int]:
    """-> (what `ccx q accept` prints, exit code: 0 when everything asked for landed (or nothing was there),
    2 when something was refused, conflicted, rolled back or stopped, or when the pieces that landed do not pass their
    checks together (_still_right)). A rollback that does not go through, or a
    joint check that leaves edits in tracked files, stops the batch: nothing more is merged on top.
    #1212: all of it, from the first look at the queue to the last record, is one landing.landing(): a second
    accept (or `ccx autonomy merge --apply`) into the same branch meanwhile is turned away with `busy` and writes
    nothing. A dry run does not hold it; it says so when something else does."""
    top = _top(root)
    if dry_run:
        return _accept(p, cfg, root, ids, all_ready, check, True, into_protected, landing.landing_busy(p, top))
    what = "ccx q accept " + ("--all-ready" if all_ready else " ".join(ids))
    try:
        with landing.landing(p, top, what) as not_locked:
            if authorize is not None:
                def attempt(preview, pinned=None):
                    return _accept(p, cfg, root, ids, all_ready, check, preview, into_protected, None, pinned)
                return authorize(not_locked, attempt)
            out, code = _accept(p, cfg, root, ids, all_ready, check, False, into_protected, None)
            return ({**out, "not_locked": not_locked} if not_locked else out), code
    except landing.Busy as e:
        q = wq.judged(p, wq.load(root))                   # only read: the same keys as any refusal
        items = q["items"]
        if all_ready:
            asked = _all_ready(root, q)
        else:
            asked = list(dict.fromkeys(wq.norm_id(x, items) for x in ids))     # `1` is shown as q1, as elsewhere
        return _tidy({"busy": str(e), "accepted": [], "into": autonomy._confirmed(root)[0],
                      "refused": [{"id": i, "why": str(e), **_assessment(p, items.get(i))} for i in asked],
                      "next": f"`{what}` again once the other one has finished: it looks at everything anew"}), 2


def _accept(p, cfg: dict, root: Path, ids: list[str], all_ready: bool, check: str | None, dry_run: bool,
            into_protected: bool, busy: str | None, pinned: dict | None = None) -> tuple[dict, int]:
    q = wq.load(root)
    items = q["items"]
    runs = [] if all_ready else adopt.runs_named(p, items, ids)
    if runs:
        if pinned is not None:
            return {"into": None, "refused": [{"id": i, "why": "with --grant, name pieces of the queue"} for i in runs]}, 2
        pieces, lines, not_these = adopt.look(p, root, _top(root), q, runs)
        if lines and not dry_run:             # their rows are written only when nothing stands in the way of landing them
            seen, _ = _accept(p, cfg, root, ids, False, check, True, into_protected, None)
            ready = [r for r in lines if r in {s["id"] for s in seen.get("plan", [])}]
            named = {x["id"]: x for x in seen.get("refused", [])}
            not_these += [named[r] for r in lines if r not in ready and r in named]
            pieces = {r: i for r, i in pieces.items() if r not in lines}
            if ready:
                got, more = adopt.write(p, root, _top(root), ready)
                pieces, not_these = {**pieces, **got}, not_these + more
            q = wq.load(root)
            items = q["items"]
        ids = [pieces.get(str(x), x) for x in ids if str(x) not in {x["id"] for x in not_these}]
    target, ref, tip = autonomy._confirmed(root)          # #1112: before anything is judged against it
    if all_ready:
        asked = _all_ready(root, q)
    else:
        asked = list(dict.fromkeys(wq.norm_id(x, items) for x in ids))
    if pinned is None:
        # Judge the same records now and at each recheck, including explicitly named unverified pieces.
        relevant = {i for i in asked if items.get(i, {}).get("status") in ("done", "unverified")}
        for i in list(relevant):
            relevant.update(wq.prerequisites(q, i))
        known = wq.judge_runs(p, q, relevant, dry_run=dry_run)
    else:
        known = None
        wq.judged(p, q)  # match the grant's preview
    put_aside = {i for i in asked if all_ready and known and i in known and known[i].aside}
    not_tested = {i: why for i in asked if all_ready and i not in put_aside and (why := wq.not_tested(p, items[i]))}
    off = not all_ready or (cfg.get("review") or {}).get("mode") == "off"
    not_seen = {i: why for i in asked if not off and i not in put_aside and i not in not_tested and (why := half_unseen(p, items[i]))
                and not (known and i in known and known[i].error or why_not(p, q, items[i], bool(check), root, coming=asked))}    # refused below
    asked = [i for i in asked if i not in put_aside and i not in not_tested and i not in not_seen]   # "all of them" is no word about one that nobody wanted, or looked at
    if pinned is not None and not dry_run:
        from .grantcheck import merge_change
        if ref != pinned["ref"] or tip != pinned["tip"] or asked != list(pinned["pieces"]):
            from .grants import Refused
            raise Refused("changed", detail="the approved merge destination or piece list changed")
    out: dict = {"accepted": [], "refused": not_these if runs else []}
    if pinned is not None and len(asked) > 1 and any(i in items and not items[i].get("worktree") for i in asked):
        why = "with --grant, accept project-folder pieces one at a time, without other pieces"
        return {"into": target, "plan": [], "refused": [{"id": i, "why": why} for i in asked]}, 2
    # #1229: an accept cut off between its merge and its records; a dry run beside a running accept does not look
    top = _top(root)
    cut, cleared, elsewhere = (None, None, None) if busy else unfinished.look(
        p, root, top, unfinished.items_by_record(p, root, items), ref, clear=not dry_run, own=root)
    # #1290: of another project's queue in this repository: it stops this accept, and only an accept there settles it
    theirs, cut = (cut, None) if cut and cut.get("queue") else (None, cut)
    if cleared:
        out["unfinished_cleared"] = cleared
    if elsewhere:                                 # another branch's: it does not stop this one (#1252 review)
        out["unfinished_elsewhere"] = elsewhere
    running = [i for i in q["order"] if items[i]["status"] == "doing"]
    if all_ready and running:
        out["running"] = running                     # not refused: they are simply not finished yet
    if all_ready:                                    # left out, not refused; said, or they would wait unseen
        out["left_unverified"] = [
            {"id": i, "why": ("its check passes without its change too" if i in not_tested else not_seen.get(i) or
                              check_not_counted(_rec(p, items[i].get("run"))) or begins_later(p, items[i]) or "it is not verified yet")
             + "; read its changes, then " + ", then ".join(f"`{x}`" for x in (wq.how_to_take(items[i]) if i in not_tested or i in not_seen else [f"ccx q accept {i}"]))} for i in q["order"] if items[i]["status"] == "unverified" or i in not_tested or i in not_seen]
    if put_aside:
        out["left_aside"] = [{"id": i, "why": f"it was put aside; `ccx q accept {i}` takes it in all the same"}
                             for i in q["order"] if i in put_aside]
    ok_ids: list[str] = []
    for i in asked:
        tree = pinned["pieces"][i].get("tree") if pinned is not None else None
        why = known[i].error if known and i in known else None
        if not why:
            why = why_not(p, q, items.get(i), bool(check), root, cut_off=bool(cut and cut["id"] == i), tree=tree, coming=asked)
        if why:
            out["refused"].append({"id": i, "why": why, **_assessment(p, items.get(i))})
        else:
            ok_ids.append(i)
    # a piece waiting on another that is not accepted, and not landing here before it, cannot land first
    order = _order(q, ok_ids)
    for i in list(order):
        waiting = [d for d in waited_on(q, i) if d in items and d not in order]
        missing = [d for d in waiting if not wq.accepted_with(q, d, order)]
        why = _dependency_error(q, waiting, known)
        if why or missing:
            order.remove(i)
            out["refused"].append({"id": i, "why": why or (
                f"it waits on {', '.join(sorted(missing))}, not accepted yet: "
                f"accept {'it' if len(missing) == 1 else 'them'} first (`ccx q accept {' '.join(sorted(missing))} {i}`)")})
    out["into"] = target
    stop = None
    merging = any(items[i].get("worktree") for i in order)
    dirty_project = False
    if order:
        if busy:                                     # a dry run's look (#1212); a real accept never gets here busy
            stop = busy
        elif merging and not target:
            stop = "the project is not on a branch: check out a working branch first"
        elif merging and not into_protected and autonomy.protected(root, ref.removeprefix("refs/heads/"),
                                                       autonomy.settings(cfg)["protected"]):
            stop = (f"{target} is protected: merging into it goes to the person; check out a working branch, "
                    "or add --into-protected once the person said yes")
        else:
            dirty_project = merging and bool(autonomy._git(root, "status", "--porcelain", "--untracked-files=no")[1])
            w = writer_here(p, q, root)
            if w:
                stop = f"{w} is writing in the project folder right now: accept after it has finished"
            elif merging:                            # and a run nobody queued. A record that cannot be read stops only
                own = any(items[i].get("adopted") for i in order)        # such a run, not the pieces beside it
                stop = folderhold.at_work(p, root, doubts=False, unread=own)
    if stop:
        out["refused"] += [{"id": i, "why": stop} for i in order]
        order = []
    plan, lost = [], set()
    for i in list(order):
        if dirty_project and items[i].get("worktree"):
            # A local verdict does not merge anything. Only this branch and its dependents must wait.
            lost.add(i)
            order.remove(i)
            out["refused"].append({"id": i, "why": "the project has uncommitted changes: commit or stash them first"})
            continue
        held = sorted(waited_on(q, i) & lost)
        if not items[i].get("worktree"):
            if held:
                lost.add(i)
                order.remove(i)
                out["refused"].append({"id": i, "why": f"it waits on {', '.join(held)}, which cannot land now"})
                continue
            plan.append({"id": i, "run": items[i]["run"], "check": check, **_assessment(p, items[i])})
            continue
        branch, why = piece_branch(p, items[i])
        if branch and not held:
            step = {"id": i, "run": _landing_run(p, items[i]), "branch": branch,
                    **planned_check(p, cfg, root, items[i], cut, check), **_assessment(p, items[i])}
            if items[i]["status"] == "unverified" and not check and not step.get("check_from"):      # --all-ready never gets here with
                # one; `check_from`: the check of an accept that was cut off, which may have been a --check
                step["named"] = True
            if after := own_end(p, root, items[i])[1]:
                step["not_with_it"] = after
            elif keys := staging.said(staging.left_out(Path(items[i]["worktree"]))):
                step["left_out"] = keys
            if since := changed_after(p, root, items[i]):
                step["changed_after"] = since
            if pinned is not None and not check and step.get("check") != pinned["pieces"][i].get("check"):
                from .grants import Refused
                raise Refused("changed", detail=f"the inherited check for {i} changed")
            plan.append(step)
            continue
        lost.add(i)                 # its worktree left its branch since why_not looked: never merge a None branch
        order.remove(i)
        out["refused"].append({"id": i, "why": off_branch(p, items[i], why) if not branch else
                               f"it waits on {', '.join(held)}, which cannot land now"})
    if left := cut or theirs:       # #1229: that piece first, again; without it nothing lands on top of its merge
        mine = [s for s in plan if cut and s["id"] == cut["id"]]
        if mine:
            plan = mine + [s for s in plan if s["id"] != cut["id"]]
        else:
            out["unfinished"] = {k: v for k, v in left.items() if k not in ("elsewhere", "check_origin", "check_spec")}
            out["refused"] += [{"id": s["id"], "why": left["why"], **_assessment(p, items[s["id"]])} for s in plan]
            order, plan = [], []
    if dry_run:
        out.pop("accepted")
        name = {pieces[r]: r for r in lines} if runs else {}         # no row is written yet: only the run's id says which
        out["plan"] = [{k: v for k, v in s.items() if k not in ("check_origin", "check_spec", "named", "given")} for s in plan]
        for x in (*out["plan"], *out["refused"]):
            x["id"] = name.get(x["id"], x["id"])
        if order:
            out["next"] = "ccx q accept " + " ".join(name.get(i, i) for i in order)
        return _tidy(out), (2 if out["refused"] else 0)
    timeout = int(cfg["defaults"].get("check_timeout_sec", 900))
    not_landed: set[str] = set()
    landed: list[dict] = []
    halt = None
    for step in plan:
        i, it = step["id"], items[step["id"]]
        if halt:                                     # the project is not in a known state: touch nothing more
            out["refused"].append({"id": i, "why": halt})
            continue
        held = sorted(waited_on(q, i) & not_landed)
        if held:
            out.setdefault("skipped", []).append({"id": i, "why": f"it waits on {', '.join(held)}, which did not "
                                                                    "land"})
            not_landed.add(i)
            continue
        pin = pinned["pieces"][i] if pinned is not None else None
        if pin is not None:
            why, blocked = merge_change(p, root, it, pin, check_source=True), False
        else:
            why, blocked = _decision_change(p, root, it, known)
        if why:
            out.setdefault("skipped" if blocked else "refused", []).append({"id": i, "why": why})
            not_landed.add(i)
            continue
        if not it.get("worktree"):
            chk = run_check(check, root, timeout, base=_run_start(p, it)) if check else None
            unsure = _no_answer(p, it, chk)
            if chk and (unsure or not chk["passed"]):
                out.setdefault("failed", []).append({"id": i, "why": unsure or "project check failed", "check": chk})
                if chk.get("git_held"):              # #1656
                    halt = f"stopped: {gitconfig.said_held(chk['git_held'])}"
                if chk.get("own_files_changed"):
                    halt = f"{halt}; {chk['broken']}" if halt else f"stopped: {chk['broken']}"
                not_landed.add(i)
                continue
            skipped = []
            why = _record_accept(p, root, it, pin, known, "ccx q accept: manually accepted in the project folder",
                                 skipped)
            if why:
                out["refused"].append({"id": i, "why": why})
                not_landed.add(i)
                continue
            out["accepted"].append({"id": i, "run": it["run"], "check": chk,
                                    **({"learn_skipped": skipped[0]} if skipped else {})})
            continue
        again = cut if cut and cut["id"] == i else None
        row = _land(p, root, it, step, target, ref, tip, autonomy.settings(cfg)["protected"], timeout, again, pin,
                    known=known)
        _write_down(p, row, target, tip)
        # #1229: its outcome is recorded. The record of a cut-off accept of it goes only once that merge is settled
        kept = None if row.pop("keep_record", None) else (        # #1656: kept, the next accept settles it
            unfinished.settle(p, root, top, again, wq.load(root)["items"]) if again else unfinished.drop(p, top, ref))
        halt = row.pop("halt", None)
        for k in ("check_from", "check_not_run", "changed_after"):
            if step.get(k):
                row[k] = step[k]
        if kept and "Settle that merge first" not in str(row.get("why")):     # unfinished.settle_first says it all
            row["why"] = (f"{row['why']}; " if row.get("why") else "") + (
                f"the merge its cut-off accept left is still in {target}, not checked: the next accept says how to "
                "settle it (上次中断留下的合并还在分支上，没检查；下一次验收会说明怎么处理)")
        if kept:
            halt = halt or (f"stopped: {i}, whose earlier accept was cut off, is not settled: look at what it says "
                            "before accepting the rest")
        if (own := (row.get("check") or {}).get("own_files_changed")) and not halt:
            halt = f"stopped: {own_files.said(own)}"
        if row.get("merged"):
            landed.append({"id": i, "run": row["run"], "was": tip, "tip": row["head"], "check": row.get("check"), "step": step,
                           "of": it.get("run")})
            tip = row["head"]
            out["accepted"].append({k: row[k] for k in ("id", "run", "head", "check", "check_from", "check_not_run",
                                                        "learn_skipped", "left_out", "not_with_it", "changed_after")
                                    if row.get(k) is not None})
        else:
            not_landed.add(i)
            key = row.pop("key")
            out.setdefault(key, []).append({k: v for k, v in row.items()
                                            if k in ("id", "run", "conflicts", "why", "check", "head", "prev",
                                                     "into", "project_moved", "warning", "check_from",
                                                     "check_not_run", "left_out", "not_with_it", "changed_after")})
            if key == "rollback_failed" and not halt:
                halt = f"stopped: the merge of {i} could not be taken back: first do what its `warning` says"
        dirty = [] if halt else [x for x in autonomy._git(root, "diff", "HEAD", "--name-only")[1].splitlines()
                                 if x.strip()]
        if dirty:
            halt = (f"stopped: the joint check, a hook or somebody left changes in tracked files "
                    f"({', '.join(dirty[:5])}); commit or discard them, then accept the rest")
            out.setdefault("dirty_after", []).append({"id": i, "files": dirty})
    out.update(_still_right(p, cfg, root, landed, target, ref, tip, halt, timeout))
    for x in out["accepted"]:
        if why := not_reviewed(p, items[x["id"]]) or begins_later(p, items[x["id"]]):
            x["not_reviewed"] = why
        elif why := by_each_other(p, items[x["id"]]):
            x["reviewed"] = why
    if out["accepted"]:
        out.update({k: v for k, v in wq.settle(root).items() if k in ("unblocked", "not_updated")})
        if "not_updated" not in out and wq.ready(wq.judged(p, wq.load(root))):
            out["next"] = "ccx q run: pieces that waited on these can start now"
        out.update(wq.yes_to_older_runs(p, root, [x["id"] for x in out["accepted"]]))
    if out.get("broken_together"):                   # before anything is started on top of it
        later = list(dict.fromkeys(i for x in out["broken_together"] for i in reversed(x["landed_after"])))
        undo = [f"`ccx undo {x['run']} --apply`" for x in reversed(landed) if x["id"] in later]
        out["next"] = (f"all of them are in {target}, nothing was taken back: put it right on top of them, or take out what came later, "
                       f"the last one first: {', then '.join(undo)} (without --apply it only shows what would go; "
                       "where it refuses, as in a protected branch, `take_out` in its answer has the git commands) "
                       "(都还在分支上，没有撤；在上面修好，或从最后收的开始撤)")
    elif out.get("not_checked_together"):
        out["next"] = (f"first settle what the `why` in `not_checked_together` says, then run its check yourself on {target}, before anything "
                       "is started on top of it (先处理 why 里说的事，再自己把那条检查跑一遍)")
    if out.get("conflict"):
        out["conflict_next"] = ("the other pieces were not touched; for each conflict, merge the project's branch "
                                "into the piece's worktree and resolve it there yourself (or redo the piece on top "
                                "of what landed), then `ccx q accept` it again; when a sub-agent resolves it, the "
                                "last merge is yours to make by hand")
    bad = (out["refused"] or out.get("conflict") or out.get("rolled_back") or out.get("rollback_failed")
           or out.get("failed") or out.get("skipped") or out.get("dirty_after") or out.get("unfinished")
           or out.get("broken_together") or out.get("not_checked_together"))
    return _tidy(out), (2 if bad else 0)


def _still_right(p, cfg: dict, root: Path, landed: list[dict], target: str, ref: str, tip: str, halt: str | None,
                 timeout: int) -> dict:
    """Each piece's check ran on the tree as it was when that piece landed. What landed later can break it, and the later one's own
    check need not see that. So each check whose last run was before the end of this accept runs once more, on the final tree;
    the same command only once, and not at all when the last piece's was that one (and showed its tests, if it did before). What landed stays, also when one fails:
    each passed what it was asked for, and whoever asked decides which one goes.
    `landed`: {id, run, was, tip, check, step, of}, in order. -> checked_together | broken_together | not_checked_together, dirty_after."""
    last: dict[str, dict] = {}
    for n, x in enumerate(landed):
        if x["check"] and (cmd := _alone(x["step"], cfg)):
            was = last.get(cmd) or {"ids": [], "of": [], "was": x["was"]}
            if was.get("seen") and not_seen_to_run(x["check"]):
                continue                             # it ran tests before, and none with this piece in: that is no pass of those before
            last[cmd] = {**was, "ids": [*was["ids"], x["id"]], "of": [*was["of"], x["of"]], "n": n, "tip": x["tip"],
                         "given": x["step"].get("given"), "seen": not not_seen_to_run(x["check"])}
    out: dict = {}
    for cmd, x in last.items():
        if x["tip"] == tip:
            continue
        ids = ", ".join(x["ids"])
        after = [y["id"] for y in landed[x["n"] + 1:] if y["was"] != y["tip"]]       # the others were in the branch before
        chk, why = None, halt or _moved(root, target, ref, tip)
        if not why:
            try:
                said = [] if x["given"] else [testcmd.refused(_rec(p, i) or {}, cmd, root, then="when it is right, run it yourself")
                                              for i in x["of"]]
                chk = next(filter(None, said), None) or run_check(cmd, root, timeout, env={**os.environ, "CCX_CHECK_BASE": x["was"]})
            except (OSError, ValueError) as exc:     # every piece is recorded by now: what became of them is still told
                chk, why = None, str(exc) or type(exc).__name__
            if not chk:
                pass
            elif chk.get("git_held"):
                why = halt = f"stopped: {gitconfig.said_held(chk['git_held'])}"
            elif chk.get("own_files_changed"):
                why = halt = f"stopped: {chk['broken']}"
            else:
                why = chk["broken"] if chk.get("not_agreed") else _moved(root, target, ref, tip)
        row = {"ids": x["ids"], "landed_after": after, "check": {"cmd": cmd}}
        if chk:
            from .transcript import check_tail
            row["check"].update(exit=chk["exit"], tail=check_tail(chk)[-400:], **own_files.kept(chk))
        if why:
            key, row["why"] = "not_checked_together", (
                f"the check of {ids} gave no answer on the final code, with {', '.join(after)} in: {why} (最后的代码上没有检查结果)")
        elif not chk["passed"] or x["seen"] and not_seen_to_run(chk):
            key, row["why"] = "broken_together", (
                f"the check of {ids} passed when it landed and " + ("does not pass" if not chk["passed"] else f"does not count ({not_seen_to_run(chk)})")
                + f" on the final code, with {', '.join(after)} in (各自都过，合在一起坏了)")
        else:
            key = "checked_together"
        out.setdefault(key, []).extend(x["ids"] if key == "checked_together" else [row])
        ledger.append_event(p, {"type": "q_accept_together", "ts": time.time(), "repo": str(root), "into": target, "head": tip, "ids": x["ids"],
                                "landed_after": after, "result": key, "check": {**row["check"], **({"tree_job": chk["tree_job"]} if
                                chk and chk.get("tree_job") else {})}, **({"why": row["why"]} if row.get("why") else {})})
        if chk and not why and (dirty := sorted(_names(root, "diff", "HEAD", "--name-only"))):
            halt = f"stopped: the check of {ids} left changes in tracked files ({_few(dirty)})"
            out.setdefault("dirty_after", []).append({"id": x["ids"][-1], "files": dirty})
    return out


def _alone(step: dict, cfg: dict) -> str | None:
    """The command of a joint check without what only its own merge could answer: which files it brought (changed_only)."""
    spec = step.get("check_spec")
    if step.get("check_origin") != plan_check.PLAN or not plan_check.scoped(spec):
        return step.get("check")
    return plan_check.resolve({k: v for k, v in spec.items() if k != "changed_only"}, cfg)[0]


def _no_answer(p, it: dict, chk: dict | None, named: bool = False) -> str | None:
    """#2314: why a check that passed cannot let this piece in: it ran no test, nothing shows that one ran, or one failed, and
    nobody has said the work is right (no verdict, no independent review; `named`: they do so now, by naming an
    unverified piece). Of a failure that the report of its run did not show yet, only a verdict speaks. None when it can, or
    when it failed."""
    if not chk or not chk["passed"] or not (why := not_seen_to_run(chk)):
        return None
    run_id = wq.run_that_counts(it)
    rec = _rec(p, run_id)
    job = wholejob.whole(p, rec) if rec else {}
    source = rec and evidence_source({**job, "check": chk})
    new = chk.get("note") == NOTE_FAILED != (job.get("check") or {}).get("note")
    if source == "verdict" or not new and (named or source):
        return None
    again = f", then `ccx q accept {it['id']}` again" if it.get("worktree") else ""
    return (f"the check does not count: {why} (once you have looked at the work and it is right: `ccx verify {run_id} "
            f"--ok 1`{again}; or give --check a command that shows its tests)")


def planned_check(p, cfg, root, item, cut, given):
    """Resolve the same worktree check for the grant preview and the merge, including interrupted accepts."""
    if item.get("adopted"):
        own, not_run, origin, spec = adopt.check_of(p, item, cfg)
    else:
        (own, not_run, origin), spec = plan_check.for_item(item, cfg, p, root), item.get("check")
    step = _check_of(cut if cut and cut["id"] == item["id"] else None, given, own, cfg, origin, spec)
    if given:
        step["given"] = True
    if not_run and not step.get("check") and not step.get("check_not_run"):
        step["check_not_run"] = not_run
    return step


def _check_of(cut: dict | None, given: str | None, own: str | None, cfg: dict, origin: str = plan_check.FLAG,
              spec=None) -> dict:
    """The joint check of one step: --check, else the piece's own (`origin` and `spec`: where it came from, its words;
    ccx/plan_check.py). #1229: accepting a cut-off piece again without --check runs the check that accept was running
    (from its record, resolved again like a resumed run's: plan_check.from_record), and says so; with none there
    either, it says that no check runs on that merge."""
    def mine(cmd, o, sp) -> dict:
        return {"check": cmd, "check_origin": o,
                **({"check_spec": sp} if o == plan_check.PLAN and sp is not None else {})}
    if cut is None or given:
        return mine(given, plan_check.FLAG, None) if given else mine(own, origin, spec)
    if cut.get("check"):
        cmd, why = plan_check.from_record({"check_cmd": cut["check"], "check_origin": cut.get("check_origin"),
                                           "check_spec": cut.get("check_spec")}, cfg)
        if cmd:
            o = cut.get("check_origin") or plan_check.PLAN
            return {**mine(cmd, o, cut.get("check_spec") if cut.get("check_origin") else cut["check"]),
                    "check_from": "the check its cut-off accept was running, from that accept's record (上次中断时正在"
                                  "跑的检查，取自记录)"}
        return {**mine(own, origin, spec), **({} if own else {"check_not_run": why})}
    return {**mine(own, origin, spec),
            **({} if own else {"check_from": "none: its cut-off accept had no check and none is given here, so no "
                                             "check runs on that merge (没有跑检查)"})}


def _tidy(out: dict) -> dict:
    return {k: v for k, v in out.items() if v not in ([], None, "") or k in ("accepted", "into")}


def _on(root: Path) -> str:
    name = autonomy._confirmed(root)[0]
    return autonomy.shown(name) if name else "no branch"


def _look(root: Path, ref: str) -> tuple[bool, str]:
    """(is the project on `ref`, the commit `ref` is at), from one git process."""
    rc, out = autonomy._git(root, "for-each-ref", "--format=%(HEAD)%(objectname)", ref)
    return (out.startswith("*"), out.lstrip("* ")) if rc == 0 else (False, "")


def _moved(root: Path, target: str, ref: str, tip: str) -> str | None:
    """#1112: None when the project is on `target` at `tip`, else what somebody did. Edits and `git add` are no reason
    here: they stop the batch (`dirty_after`), like those a check or a hook leaves. No answer from git counts as one."""
    here, now = _look(root, ref)
    if not here:
        return f"the project was switched from {autonomy.shown(target)} to {_on(root)} (项目被切到了别处)"
    if now != tip:
        return f"{autonomy.shown(target)} moved from {tip[:12]} to {now[:12] or 'nothing'} (期间有人动了这个分支)"
    return None


def _top(root: Path) -> Path:
    """Where git counts file names from: the project may be a folder of a bigger repo."""
    out = autonomy._git(root, "rev-parse", "--show-prefix", "--show-toplevel")[1].splitlines()
    return Path(out[1]) if len(out) == 2 else root


def _index_still(root: Path, at: str, not_at: str) -> set[str]:
    """The files that differ between two commits and that the index has as in `at`."""
    if autonomy._git(root, "diff-index", "--cached", "--quiet", not_at)[0] == 0:
        return set()
    return (_names(root, "diff-tree", "-r", "--name-only", at, not_at)
            & _names(root, "diff-index", "--cached", "--name-only", not_at)
            - _names(root, "diff-index", "--cached", "--name-only", at))


def _mixed(root: Path, ref: str, head: str, prev: str) -> set[str]:
    """The files of the merge `head` (made on `prev`) that `ref` has as in `head`, though it does not have the merge:
    somebody committed while they were still staged."""
    if autonomy._git(root, "merge-base", "--is-ancestor", head, ref)[0] == 0:
        return set()
    return _names(root, "diff-tree", "-r", "--name-only", prev, head) - _names(root, "diff-tree", "-r", "--name-only",
                                                                               head, ref)


def rebasing(root: Path, ref: str) -> str | None:
    """Where `ref` was when a rebase of it began that has not ended, here or in another worktree (HEAD is detached until
    then, unless somebody just left it); None without one."""
    common = Path(root, autonomy._git(root, "rev-parse", "--git-common-dir")[1])
    for d in (x / y for x in (common, *common.glob("worktrees/*")) for y in ("rebase-merge", "rebase-apply")):
        name, was = ((d / x).read_text(encoding="utf-8", errors="replace").strip() if (d / x).is_file() else "?"
                     for x in ("head-name", "orig-head"))
        if name == ref:
            return was
    return None


def _held(root: Path, target: str, ref: str) -> str | None:
    """Why `ref`, which the project is not on, must stay where it is: another worktree is on it, or a rebase writes it
    when it ends."""
    if rebasing(root, ref):
        return f"{target} is in the middle of a rebase (正在 rebase)"
    _, out = autonomy._git(root, "worktree", "list", "--porcelain")
    at = next((b.splitlines()[0][9:] for b in out.split("\n\n") if f"branch {ref}" in b.splitlines()), None)
    return f"{target} is checked out in {at or 'another worktree, maybe'} now" if (
        at or not out.startswith("worktree ")) else None


def _take_back(root: Path, target: str, ref: str, head: str, prev: str) -> tuple[str | None, str | None]:
    """#1112: put branch `ref` back from the merge `head` to `prev`, wherever the project is by now. -> (why the merge
    is not cleanly out, or None; what somebody did meanwhile, or None). Not `git reset --keep`: that moves whatever
    branch is checked out, with the commits others made on it. The branch first, with its old value, so git refuses
    when it has moved on and then no file was touched; the files after."""
    autonomy._git(root, "update-index", "-q", "--refresh")      # a touched but unchanged file is not an edit
    here, now = _look(root, ref)
    held = None if here else _held(root, target, ref)
    if held or now != head:
        return held or f"{target} is not at {head[:12]} any more", _moved(root, target, ref, head)
    rc, msg = autonomy._git(root, "update-ref", "-m", f"ccx q accept: take {head[:12]} back", ref, prev, head)
    if rc != 0:
        return msg[-300:], _moved(root, target, ref, head)
    autonomy._git(root, "update-ref", "ORIG_HEAD", head)        # where `git reset` leaves what it took back
    # not here = the files are another branch's, also staged ones. Asked again, as somebody may have left or come back
    # since: before the branch moved = the files went with it; after = the merge's came along, staged, and are taken out
    on = here + _look(root, ref)[0]
    if on == 2 or on and _index_still(root, head, prev) & _names(root, "diff-index", "--cached", "--name-only", "HEAD"):
        # submodule.recurse off: `git merge` did not update submodules either
        there = inway.by_tree(root, head, prev)                 # made since, where the merge had removed a file
        rc, msg = autonomy._git(root, "-c", "submodule.recurse=false", "read-tree", "-m", "-u", head, prev) if there == [] else (1, (
            f"a file is to be put back where something lies that is not in git, and that is never written over: {_few(there)} "
            "(要放回文件的地方有没进 git 的东西，不能盖掉)" if there else "git cannot tell which files that would write (git 说不出会写哪些文件)"))
        if rc != 0:
            at = prev
            if _look(root, ref) == (True, prev):                # the branch goes back to its files
                if autonomy._git(root, "update-ref", "-m", "ccx q accept: not taken back", ref, head, prev)[0] == 0:
                    at = head
            return msg if there != [] else msg[-300:], _moved(root, target, ref, at)
    mixed = _mixed(root, ref, head, prev)
    why = f"a commit made on {target} at that moment has changes of this piece in it: {_few(mixed)}" if mixed else None
    return why, _moved(root, target, ref, prev)


def _sort_files(root: Path, head: str, prev: str) -> tuple[list[str], list[str], list[str]]:
    """What is on disk and not as in HEAD: (as in `prev` or `head`, so nothing is lost by putting HEAD's version there;
    the same, but HEAD has no such file; somebody's own)."""
    names = sorted(_names(root, "diff", "--name-only", "--ignore-submodules=all", "HEAD")
                   | _names(root, "diff", "--cached", "--name-only", "--ignore-submodules=all", "HEAD")
                   | _names(root, "diff-tree", "-r", "--name-only", prev, head))
    now, *was = ({x.split("\t", 1)[1]: x.split()[2] for x in _names(root, "ls-tree", "-r", "--full-tree", c)}
                 for c in ("HEAD", prev, head))
    files, disk = [x for x in names if (root / x).is_file()], {}
    for part in (files[n:n + 100] for n in range(0, len(files), 100)):
        rc, out = autonomy._git(root, "hash-object", "--", *part)
        disk.update(zip(part, out.splitlines() if rc == 0 else ["?"] * len(part)))
    back, over, own = [], [], []
    for x in names:
        if disk.get(x) != now.get(x):
            (own if disk.get(x) not in [b.get(x) for b in was] else back if x in now else over).append(x)
    return back, over, own


def _by_hand(root: Path, branch: str, head: str, prev: str, keep: str = "") -> str:
    """How to take the merge `head` (made on `prev`) out of `branch`, as a note line that the caller began with `# `,
    and then lines to run (see `autonomy.back_out_text`). Only what is also in a commit is to be put back or deleted;
    no file name is written into a command. `keep`: the piece, when its merge may stay instead."""
    root = _top(root)
    g, ref, say = f"git -C {printed.folder(root)}", f"refs/heads/{branch}", []
    began = rebasing(root, ref)
    if keep and (False, began) == _look(root, ref):     # HEAD and the files are the rebase's: no steps from them
        return (f"finish or abort the rebase of {autonomy.shown(branch)} first, then, with the project on that branch, "
                f"run `ccx q accept {keep}` again; either way this piece's changes are still in the branch after the "
                "rebase, take them out yourself if you do not want them (先做完或放弃那次 rebase，再让项目回到这个分支上重跑；"
                "rebase 完这一块的改动仍在分支里，不想要就自己撤)")
    back, over, own = _sort_files(root, head, prev)
    still = autonomy._git(root, "merge-base", "--is-ancestor", head, ref)[0] == 0
    mixed = not still and _mixed(root, ref, head, prev)
    there = inway.by_tree(root, head, prev) if still or mixed else []
    if there is None or (there := [x for x in there if x not in (*back, *over) or (root / x).is_symlink()]):       # else in a commit too
        say.append(f"git writes over these, which it does not have, when it takes the merge out: {_few(there)}: move them away first "
                   "(这些没进 git，撤的时候会被盖掉，先移走)" if there else "look yourself whether a file that is not in git lies where "
                   "taking the merge out puts one back (先看看有没有没进 git 的文件会被盖掉)")
        away = tuple(x for x in there or () if x.endswith("/"))
        over, own = ([x for x in some if x not in (there or ()) and not x.startswith(away)] for some in (over, own))
    if own:
        say.append(f"somebody's own changes, not from this merge: {_few(own)}: commit them or copy them away first "
                   "(这些是别人自己的改动，先提交或拷走)")
    if _names(root, "diff-index", "--cached", "--name-only", "HEAD"):
        say.append(f"`{g} reset` (it only unstages; 只是取消暂存)")
    if back:
        say.append(f"`{g} checkout -- FILE` for each of: {_few(back)} (what is there now is also in a commit; 放回原样)")
    if over:
        say.append(f"delete what git left over: {_few(over)} (also in a commit; 删掉留下的文件)")
    if still:
        say.append(f"unless `{g} branch --contains {head}` no longer lists {autonomy.shown(branch)} (it is out then; "
                   "不再列出就不用做了), "
                   + (f"either keep the merge and just run `ccx q accept {keep}` again (想保留就直接重跑), or "
                      if keep else "") + "take the merge out: " + autonomy.way_back(root, branch, head, prev))
    elif mixed:
        plain = autonomy.plain_name(branch)
        say.append(("" if plain else autonomy._name_note(branch)) + "take this piece out of that commit (in Windows "
                   "PowerShell 5.1 run the two parts one by one; 把这一块从那个提交里撤掉):\n"
                   f"{g} switch --no-guess {branch if plain else autonomy.PLACEHOLDER} && "
                   f"{g} revert --no-edit -m 1 {head}")
    if not say:
        return (f"{autonomy.shown(branch)} does not have the merge and no file is left to sort out "
                "(分支上没有这次合并，文件也不用收拾)")
    if began:
        say.insert(0, f"a rebase of {autonomy.shown(branch)} from before was never finished: end it with `{g} rebase "
                   "--quit` (or in the worktree where it began), never --abort, which puts the branch back to an old "
                   "commit (这个分支上有一次没收尾的旧 rebase，用 --quit 结束它，别 --abort，它会把分支放回旧提交)")
    return "in this order; when git refuses, see what it names, never -f (按顺序做，git 拒绝就看它说的，不要加 -f): " \
        + "; then ".join(say)


def _take_out(root: Path, target: str, tip: str, mixed: set[str]) -> str:
    """How to take a piece's files out of `target` again when no merge commit has them (so nothing to revert)."""
    root = _top(root)
    g, had = f"git -C {printed.folder(root)}", _names(root, "ls-tree", "-r", "--name-only", tip)
    say = [f"on {autonomy.shown(target)}, with nothing else uncommitted"]
    for how, files in ((f"checkout {tip} --", mixed & had), ("rm --", mixed - had)):
        if files:
            say.append(f"`{g} {how} FILE` for each of: {_few(files)}")
    return "; then ".join(say) + f"; then `{g} commit -m \"Take the piece out again\"` (把混进去的文件放回原样，再提交一次)"


def _dependency_error(q, deps, known) -> str | None:
    """A prior queue yes alone cannot approve a repair, including after an interrupted q done."""
    for i in sorted(deps):
        decision = known.get(i) if known else None
        if not decision:
            continue
        if decision.error:
            return decision.error
        it = q["items"].get(i, {})
        if it.get("verdict") is not None and decision.target != it.get("run"):
            verdict = decision.verdict
            # The queue may still say yes to the original, and the repair may have an older,
            # independent yes. Only an approval of this exact repair joins the two.
            if (it.get("verdict_run") != decision.target or not isinstance(verdict, dict)
                    or verdict.get("ok") is not True or verdict.get("soft")):
                return f"it waits on {i}: {wq.repair_next(it, decision.target)}"
    return None


def _decision_view(p, root, i, known, *, locked=False):
    """Only this piece and its prerequisites can affect this decision."""
    q = wq.load(root)
    deps = wq.prerequisites(q, i)
    relevant = deps | {i}
    # Backfilling a legacy link takes the parent's verdict lock. Once locked, only read.
    current = wq.judge_runs(p, q, relevant, dry_run=locked)
    # An unreadable record cannot prove a resume relationship. Once confirmed, never silently
    # drop it from the verdicts or locks, even if both reads around lock acquisition miss it.
    for k in sorted(relevant):
        before, now = known.get(k), current.get(k)
        if before and before.error:
            raise ValueError(before.error)
        if now and now.error:
            raise ValueError(now.error)
        if before and (not now or before.target != now.target):
            raise ValueError(f"the run for {k} changed during acceptance, retry")
        if before and k == i and now.aside and now.aside != before.aside:
            raise ValueError(f"you put run {now.aside['run']} aside during acceptance (`ccx verify --dismiss`)")
        if before and (missing := before.ids - now.ids):
            raise ValueError(f"run {min(missing)} for {k} could not be confirmed again. "
                             "Check its record before retrying.")
    known.update({k: replace(now, aside=known[k].aside) if k in known else now for k, now in current.items()})
    return q, deps, set().union(*(run.ids for run in current.values()))


def _decision_change(p, root, it, known) -> tuple[str | None, bool]:
    """Check the planned piece again before landing it."""
    try:
        q, deps, _ = _decision_view(p, root, it["id"], known)
        # The person may have approved this delivery while an earlier piece was being checked.
        current = q["items"].get(it["id"])
        if it["id"] in known and _same_approval(it, current, known[it["id"]], None):
            it = current
        return _decision_error(p, it, q, deps, known)
    except (OSError, ValueError) as exc:
        return f"cannot recheck {it['id']}: {exc}", False


def _decision_error(p, it, q, deps, known) -> tuple[str | None, bool]:
    """Return the reason to stop and whether it is a dependency, not this piece (#1414)."""
    i, items = it["id"], q["items"]
    if items.get(i) != it:
        return f"the queue item or verdict for {i} changed during acceptance", False
    if wq.yes_is_older(it):
        return wq.look_again(it), False
    run = wq.run_that_counts(it)
    rec = _rec(p, run)
    if not rec or rec.get("run_id") != run:
        return f"cannot recheck run {run}", False
    # judged() selects the latest run but only marks done pieces as rejected.
    rec = wholejob.whole(p, rec)             # why_not looked at it before the check, which takes its time
    verdict = rec.get("verdict") or {}
    if verdict.get("ok") is False and not verdict.get("soft"):
        return f"you rejected run {run} during acceptance", False
    said = assess(rec)
    if late_problems(rec) or problems_open(rec, said) and said["decision"] != "accepted":
        return f"a review of run {run} that ended during acceptance found issues", False
    if no := _last_run_is_no_proof(p, it, rec, said):
        return f"changed during acceptance: {no}", False
    if why := _dependency_error(q, deps, known):
        return why, True
    held = sorted(d for d in deps if d not in items or not wq.accepted(items[d], q=q))
    if held:
        return f"it waits on {', '.join(held)}, no longer accepted", True
    return None, False


def _same_approval(it, current, decision, merged):
    """Allow only the exact effect of a yes to the delivery being checked (`q done`, or `verify` on its run)."""
    if current == it or not current or current.get("verdict") is not True:
        return False
    verdict = decision.verdict
    if not isinstance(verdict, dict) or verdict.get("ok") is not True or verdict.get("soft"):
        return False
    expected = {**it, **wq.verdict_fields(it, True), "updated": current.get("updated")}
    if merged and current.get("merged"):
        expected["merged"] = merged
    if current.get("verified_run") == it.get("run"):         # the yes waits for this very merge (held_for_merge)
        expected["verified_run"] = it.get("run")
    return current == expected


def _forget_merged(root: Path, i: str, ref: str) -> None:
    """After a rollback, drop a `merged` that names a commit no longer in `ref`. landed_head does not record one while
    the landing lock is held; this covers a machine that cannot lock and a write that raced a cut-off accept."""
    with wq._lock(root):
        head = wq.load(root)["items"].get(i, {}).get("merged")
        # 1: not an ancestor. Any other code means git could not tell, so the record stays.
        if head and autonomy._git(root, "merge-base", "--is-ancestor", head, ref)[0] == 1:
            wq._append(root, {"ev": "update", "id": i, "merged": None})


def _record_accept(p, root, it, pin, known, note, skipped: list | None = None, **fields):
    """Serialize the last recheck with the verdict write, never with the joint check. `skipped`: gets the verdict's
    learn_skipped (#1526: the routing state was busy, the verdict is written and its learning pending)."""
    from . import oslock, verdicts
    rid = it.get("latest_run") or it["run"]
    if pin is not None:
        from .grantcheck import merge_change
        try:
            with ledger.verdict_lock(p, rid, required=True):
                why = merge_change(p, root, it, pin)
                if why:
                    return why
                _keep_skipped(verdicts.verify_locked(p, rid, True, note, ""), skipped)
                wq.update(root, it["id"], status="done", verdict=True, verdict_run=rid, **fields)
        except oslock.Unlockable as exc:
            return f"cannot recheck the run under its verdict lock: {exc}"
        return None

    # Read once to discover the locks. Acquire them in a fixed order before the queue lock,
    # then re-read under all locks. Never take an extra verdict lock out of order.
    may_be_saved = False
    try:
        _, _, runs = _decision_view(p, root, it["id"], known)
        if rid not in runs:
            return "the run changed during acceptance, retry"
        with wq.decision_lock(p, root, runs) as check:
            q, deps, now = _decision_view(p, root, it["id"], known, locked=True)
            if now != runs:
                return "the set of runs changed during acceptance, retry"
            current = q["items"].get(it["id"])
            confirmed = _same_approval(it, current, known[it["id"]], fields.get("merged"))
            why, _ = _decision_error(p, current if confirmed else it, q, deps, known)
            if why:
                return why
            before = _rec(p, rid)
            if not before or before.get("run_id") != rid or before.get("verdict") != known[it["id"]].verdict:
                return f"cannot recheck run {rid}"
            check()
            may_be_saved = True
            if confirmed:
                # Keep the person's note and timestamp. Only the merge may still need recording.
                if not fields.items() <= current.items():
                    wq._append_many(root, [{"ev": "update", "id": it["id"], **fields}], check)
                return None
            try:
                _keep_skipped(verdicts.verify_locked(p, rid, True, note, ""), skipped)
            except Exception:
                # After unlock, another writer's verdict could look like our partial write.
                may_be_saved = _rec(p, rid) != before
                raise
            event = {"ev": "update", "id": it["id"], "status": "done", "verdict": True, "verdict_run": rid, **fields}
            wq._append_many(root, [event], check)
    except (oslock.Unlockable, OSError, ValueError, RuntimeError) as exc:
        if not may_be_saved:
            return f"could not record acceptance for {rid}: {exc}"
        # A partial write is not proof of failure. Keep the merge and its recovery note.
        raise RuntimeError(f"acceptance for {rid} may be partly recorded: {exc}. "
                           "Check the branch, verdict and queue before retrying.") from exc
    return None


def _keep_skipped(result: dict, skipped: list | None) -> None:
    if skipped is not None and result.get("learn_skipped"):
        skipped.append(result["learn_skipped"])


def _landing_run(p, it: dict) -> str | None:
    """The run a merge is written down with: for a repair of a piece that was merged before its own, or the record of that
    first merge would be lost (`ccx undo` goes by it)."""
    return wq.settled_run(it) if it.get("merged") or it.get("run") and notin.merged(p.runs / it["run"]) else it.get("run")


def _land(p, root: Path, it: dict, step: dict, target: str, ref: str, tip: str, patterns: list[str],
          timeout: int, cut: dict | None = None, pin: dict | None = None, *, known) -> dict:
    """Merge one piece into `target`, confirmed at `tip`; run the joint check; take the merge back when it fails or when
    the project changed under us (#1112); record the outcome. Never raises on git. `halt` in the answer: why nothing
    more may be landed in this batch. #1229: right before the merge, unfinished.begin notes it (the caller drops the
    note once this returns); `cut`: the note an earlier accept of this piece left when it was cut off. Nothing new is
    merged on top of that merge (its worktree has more since: refused); the same commit is checked as it is, and a
    failure takes it back to where it was before when it is still the tip (unfinished.on_tip)."""
    run_id, branch, wt = _landing_run(p, it), step["branch"], Path(it["worktree"])
    row: dict = {"id": it["id"], "run": run_id}
    if pin is not None and (branch != pin.get("branch") or _look(root, ref) != (True, tip)):
        return {**row, "key": "refused", "why": "the approved branch moved before landing"}
    left: list[str] = []
    sha, after, err = own_end(p, root, it)
    if after:
        row["not_with_it"] = after
    if err:                                                     # it could be told a moment ago
        ledger.append_event(p, {"type": "q_accept", "id": it["id"], "run_id": run_id, "repo": str(root), "into": target, "branch": branch,
                                "result": "refused", "error": err, "ts": time.time()})
        return {**{k: v for k, v in row.items() if k != "not_with_it"}, "key": "refused", "why": err}
    if not sha:
        sha, err = autonomy.commit_sha(wt, run_id, ident=True, approved=pin, out=left)
    if left:
        row["left_out"] = staging.said(left)
    event = {"type": "q_accept", "id": it["id"], "run_id": run_id, "repo": str(root), "into": target,
             "branch": branch}
    if err or not sha:
        ledger.append_event(p, {**event, "result": "commit_failed", "error": err, "ts": time.time()})
        return {**row, "key": "failed", "why": f"could not commit its worktree, nothing merged: {err}"}
    event.update({"from": tip, "ts": time.time()})

    def changed(why: str) -> str:
        see = (f"look at `git status` in the project (on {_on(root)} now) before going on "
               "(先在项目里看一眼 git status)")
        row.update(project_moved=why, warning=f"# {see}", halt=f"stopped: {why}; {see}")
        event["project_moved"] = why
        return why

    def refused(why: str) -> dict:
        ledger.append_event(p, {**event, "result": "refused", "error": why})
        return {**row, "key": "refused", "why": f"{why}; this piece was not merged"}
    if pin is not None:
        # An uncommitted preview may produce one new child, with precisely the approved content.
        same = sha == pin["head"]
        if not same and pin["dirty"]:
            same = autonomy._git(wt, "rev-list", "--parents", "-n1", sha) == (0, f"{sha} {pin['head']}")
        if not same or not autonomy.committed_matches(wt, sha, pin["tree"], left):
            kept = f"; commit {sha[:12]} remains on the piece's branch {branch}" if sha != pin["head"] else ""
            return refused(f"the commit or its contents changed after approval{kept}")
    new = autonomy._git(root, "merge-base", "--is-ancestor", sha, tip)[0] != 0    # False: target had it before
    if cut and new:          # #1229: its worktree has more since the cut-off merge: nothing new lands on top of that
        return refused(unfinished.settle_first(_top(root), cut, it["id"]))
    start = autonomy.upstream_start(p, _rec(p, it.get("run")) or {}) or {}
    more = (start.get("parts") and _built_on_missing(root, wq.load(root), it, tip, start)
            or more_than_shown(p, root, it, tip, sha)) if new else None     # again, on the very commit that gets merged
    if more:
        ledger.append_event(p, {**event, "result": "refused", "error": more})
        return {**row, "key": "refused", "why": more}
    old = autonomy.merges_of(root, sha, tip) if new else set()
    moved = autonomy.project_moved(root, target, tip)
    if moved or old is None:
        return refused(changed(moved or "git cannot tell whether this commit was merged before"))
    if it.get("merged") and not new and not cut and not repair_landed(root, it):
        return refused(f"its worktree has nothing that the project lacks, and git does not show the repair there. "
                       f"{wq.repair_by_hand(it, run_id)}")
    lost = None if new else not_all_there(p, root, it, sha, tip)
    if lost:
        return refused(f"{target} has this commit already, but {lost}")
    head = at = tip                                             # `at`: where the branch has to be from here on
    # #1229: the cut-off accept's merge of this very commit, still the tip (unfinished.on_tip): checked now, and a
    # failing check takes the branch back to where it was before that merge
    again = bool(cut and cut["sha"] == sha and unfinished.on_tip(root, tip, cut["head"], cut["prev"], sha))
    if again:
        tip = str(cut["prev"])                                  # what a failed check takes it back to
        event.update({"from": tip, "cut_off_before": True})
    if new:
        # Preparing the commit and checking its contents may have taken time since the batch selected it.
        if pin is None:
            why, _ = _decision_change(p, root, it, known)
            if why:
                return refused(why)
        note = unfinished.begin(p, _top(root), {"id": it["id"], "run": run_id, "branch": branch, "into": target,
                                                "ref": ref, "prev": tip, "sha": sha, "check": step.get("check"),
                                                **{k: step[k] for k in ("check_origin", "check_spec") if k in step},
                                                "what": f"ccx q accept {it['id']}", "root": str(Path(root).resolve())})
        m = autonomy.merge_branch(root, branch, f"Merge {branch} (ccx q accept {it['id']})", ident=True, ref=sha)
        if not m["merged"]:
            moved = autonomy.project_moved(root, target, tip)
            # somebody committed while `git merge` had the piece staged: no merge, but the piece is in that commit
            tree = merge_tree(root, tip, sha) if moved else None
            mixed = _names(root, "diff-tree", "-r", "--name-only", tip, ref) if moved and "in_way" not in m else set()
            if tree:
                mixed -= _names(root, "diff-tree", "-r", "--name-only", tree, ref)
            else:                                               # what the merge would have given is not known
                mixed &= _names(root, "diff", "--name-only", f"{tip}...{sha}")
            if mixed:
                changed(moved)
                row["warning"] += "; " + ("" if tree else "when these files do have this piece's changes "
                                          "(先看一眼，有才做): ") + _take_out(root, target, tip, mixed)
                ledger.append_event(p, {**event, "result": "rollback_failed", "head": None, "check": None,
                                        "rollback_error": f"in somebody's commit: {_few(mixed)}"})
                return {**row, "key": "rollback_failed", "prev": tip, "why": (
                    f"{moved}; there is no merge, but that commit {'has' if tree else 'may have'} changes of this "
                    f"piece in it: {_few(mixed)} (没有合并提交，但这一块{'' if tree else '可能'}混进了那个提交); "
                    "not checked, not accepted")}
            if moved:
                return refused(changed(moved))
            if "in_way" in m:
                return refused(m["error"])
            files = m["conflicts"]
            why = (f"conflict in {', '.join(map(autonomy.shown, files))} with what is already on {target}; merge "
                   "aborted, nothing changed"
                   if files else f"the merge failed, aborted: {m['error']}")
            ledger.append_event(p, {**event, "result": "conflict", "conflicts": files, "error": m["error"]})
            return {**row, "key": "conflict", "conflicts": files, "why": why}
        # what is left of the window: the project switched after project_moved looked and before `git merge` did
        where = autonomy.landed(root, sha, target, tip, patterns, m["head"], old)
        if where is None:
            return refused(changed("the project was switched to something that has this commit already"))
        head = at = where["head"]
        # a post-merge hook that commits: MERGE_HEAD is still there then, so its commit has the piece as second parent
        # too, on top of the merge itself. It is there before the check, which then speaks for it as well
        if where["warning"] and where["into"] == target and autonomy._git(
                root, "rev-list", "--parents", "-n1", str(where["from"]))[1].split()[1:] == [tip, sha]:
            head = where["from"]
        elif where["warning"]:
            return _elsewhere(p, root, row, event, where, target, tip, patterns, changed)
        unfinished.merged(note, head)                       # the merge itself, under a post-merge hook's commit
        want, has = _merged(root, tip, sha), autonomy._git(root, "rev-parse", f"{head}^{{tree}}")[1]
        gone = _index_still(root, tip, head)                # then a check would look at a tree without this piece
        moved = _moved(root, target, ref, at) or (
            f"`git reset`, `git stash` or the like took the merge's changes out of the index again: {_few(gone)} "
            "(合并的内容被从暂存区里撤掉了)" if gone else
            "the merge is not what git computed for it: look at `branch.*.mergeOptions` and the merge hooks "
            "(合并结果和预先算出的不一样)" if want and (want[1] or want[0] != has) else None)
    cmd = step.get("check")
    if cmd and not new and not again and step.get("check_origin") == plan_check.PLAN and plan_check.scoped(
            step.get("check_spec")):
        # the branch had this commit already: nothing comes in to compare, so changed_only would pass on nothing
        cmd = None
        row["check_not_run"] = ("its commit was already in the branch, so its changed_only check had nothing to "
                                "compare and was not run (已在分支里，没有可比较的改动，没跑检查)")
    # CCX_CHECK_BASE: a plan's changed_only check counts what this merge brought in (ccx/plan_check.py)
    chk = None
    if cmd and not moved:                            # what was clicked at the chat page, unless --check says it anew
        chk = None if step.get("given") else testcmd.refused(ledger.look_record(Path(p.runs) / str(it.get("run")) / "run.json")[0] or {}, cmd, root, then="when it is right, give the check yourself")
        chk = chk or run_check(cmd, root, timeout, env={**os.environ, "CCX_CHECK_BASE": tip})
    if chk and chk.get("git_held"):                  # #1656: no git from here on, so nothing is taken back either
        said, mine = gitconfig.said_held(chk["git_held"]), new or again
        what = "the joint check changed git's settings" if chk.get("git_config_changed") else (
            "git was held while the joint check ran")
        if chk.get("own_files_changed"):             # said here: the next check starts from the files as they are now
            said += f"; {own_files.said(chk['own_files_changed'], '')}"
        brief = {"cmd": cmd, "exit": chk["exit"], "git_held": chk["git_held"], **own_files.kept(chk)}
        ledger.append_event(p, {**event, "result": "rollback_failed", "head": at if mine else None, "check": brief,
                                "rollback_error": "git is held"})
        return {**row, "key": "rollback_failed", "head": at, "prev": tip, "check": brief, "keep_record": True,
                "halt": f"stopped: {said}",
                "why": f"{what}, so ccx stopped there" + (
                    f": the merge is still in {target}, not accepted; do not push it (合并还在分支上，没验收，先别推送)"
                    if mine else f"; {target} had this commit before"),
                "warning": f"# {said}; then `ccx q accept {it['id']}` again: it runs the check once more" + (
                    " on that merge and takes it back when it fails (看过放行后再验收一次：会重新检查，没过就撤回)" if mine
                    else " (看过放行后再验收一次：会重新检查)")}
    if chk:
        moved = _moved(root, target, ref, at)
    why = _no_answer(p, it, chk, bool(step.get("named"))) if not chk or chk["passed"] else (
        f"the joint check does not count: {chk['broken']}" if chk.get("own_files_changed") else
        f"the joint check was {chk['broken']}. By hand: `ccx q accept {it['id']} --check \"...\"`" if chk.get("not_agreed") else
        "the joint check failed on the merged tree")
    if not moved and not why:
        note = f"ccx q accept: merged {branch} into {target} at {at[:12]}"
        if chk:
            unsure = not_seen_to_run(chk)
            note += f"; joint check does not count ({unsure}): {cmd}" if unsure else f"; joint check passed: {cmd}"
        skipped = []
        try:
            why = _record_accept(p, root, it, pin, known, note, skipped, merged=at,
                                 **({"verified_run": None} if it.get("merged") else {}))      # the repair waits no more
            if skipped:
                row["learn_skipped"] = skipped[0]
        except Exception as exc:
            if pin is None:
                raise
            raise RuntimeError(f"{it['id']} merged into {target} at {at[:12]}, but recording acceptance failed: "
                               f"{exc}. The grant was used. Check the branch, verdict and queue before retrying.") from exc
        if why:
            event["error"] = why
    if moved or why:
        if moved:
            why = f"{changed(moved)} " + ("during the joint check, so its result does not speak for the merged tree"
                                          if chk else "right after the merge, so nothing was checked")
        hooked = at != head and autonomy._git(root, "merge-base", "--is-ancestor", at, ref)[0] == 0
        back, off = (None, None) if not (new or again) else _take_back(root, target, ref, head, tip) if not hooked else (
            f"{at[:12]}, which the post-merge hook committed on top of it, is kept (钩子在它上面的提交留着)", None)
        if off and not moved:
            changed(off)
        if back:
            steps = _by_hand(root, ref.removeprefix("refs/heads/"), head, tip, it["id"])
            row["warning"] = f"{row['warning']}; {steps}" if row.get("warning") else f"# {steps}"
        elif new and row.get("project_moved"):              # `git checkout -b` during the check takes the merge along
            kept = _names(root, "for-each-ref", "--contains", head, "--format=%(refname:short)", "refs/heads/")
            if kept:
                row["warning"] += (f"; still with this merge in it, made on top of it: {_few(kept)} "
                                   "(这些分支是在合并之后建的，里面还有这一块)")
        brief = {"cmd": cmd, "exit": chk["exit"], "tail": chk["tail"][-400:], **own_files.kept(chk),
                 **{k: chk[k] for k in ("login_hint", "none_ran", "unconfirmed", "note") if chk.get(k)}} if chk else None
        # #959: the pids a check left running go only into the ledger; the row is printed for the lead agent,
        # whose tail keeps only how many
        logged = {**brief, **({"tree_job": chk["tree_job"]} if chk.get("tree_job") else {})} if chk else None
        # #1229: the cut-off merge, with commits on top of it now: nothing could be taken back, and it stays
        stays = None if new or again or not cut else "commits after the cut-off merge"
        ledger.append_event(p, {**event, "result": "rolled_back" if not (back or stays) else "rollback_failed",
                                "head": head, "check": logged, "rollback_error": back or stays})
        if brief:
            from .transcript import check_tail
            row["check"] = {**brief, "tail": check_tail(chk)[-400:]}
        still = autonomy._git(root, "merge-base", "--is-ancestor", head, ref)[0] == 0
        if stays:
            take = "# " + autonomy.way_back(_top(root), ref.removeprefix("refs/heads/"), cut["head"], cut["prev"])
            return {**row, "key": "rollback_failed", "head": cut["head"], "prev": cut["prev"],
                    "warning": f"{row['warning']}; {take[2:]}" if row.get("warning") else take,
                    "why": f"{why}; the merge its cut-off accept left ({cut['head'][:12]}) has commits after it in "
                           f"{target}, so nothing was taken back: it is still there, not accepted (上次中断留下的合并"
                           "之后又有了提交，没法自动撤回，它还在分支上)"}
        if not back:
            if new or again:
                try:
                    _forget_merged(root, it["id"], ref)
                except (OSError, RuntimeError, ValueError) as exc:
                    left = (f"the merge was taken back, but the queue may still say {it['id']} is merged ({exc}): do "
                            f"not start what waits on it before you have merged {branch} by hand "
                            "(合并已撤回，但队列里可能还写着已合并；先手动合进来，再开始等它的活)")
                    row.update(warning=f"{row['warning']}; {left}" if row.get("warning") else f"# {left}", halt=left)
            return {**row, "key": "rolled_back", "why": f"{why}: this merge was rolled back" if new or again else
                    f"{why}; {target} had this commit before, so nothing was taken back"}
        return {**row, "key": "rollback_failed", "head": head, "prev": tip,
                "why": f"{why} and the rollback did not go through ({back}): the merge is "
                       f"{f'still in {target}' if still else f'not cleanly out of {target}'}, not accepted"}
    head = at
    brief = {"cmd": cmd, "passed": True, "seconds": chk["seconds"],
             **{k: chk[k] for k in ("program_from_task_dir", "programs_passed_over", "login_hint", "none_ran", "unconfirmed", "note")
                if k in chk},
             **own_files.kept(chk)} if chk else None
    rowl = {**event, "result": "merged", "head": head, "check": brief}
    ledger.append_event(p, rowl)
    if run_id:
        try:
            autonomy.keep_merge(p, run_id, rowl)
            last = wq.settled_run(it) if it.get("verdict") is True else wq.run_that_counts(it)
            if last != run_id and not str((_rec(p, last) or {}).get("label") or "").startswith("q:"):
                notin.merged_with(p.runs, last, run_id)     # it has a card of its own, that would go on asking for its merge
        except OSError:
            pass
    return {**row, "merged": True, "head": head, "check": brief}


def _write_down(p, row: dict, target: str, was: str | None = None) -> None:
    """What became of it, in the run's events.jsonl: who put it into the project, into what, or what stood in the way."""
    said = lead.behind()
    who = said.pop("who")
    data = {"result": "merged" if row.get("merged") else row["key"], "into": row.get("into") or target,
            **({"was": was} if was else {}), **{k: row[k] for k in ("head", "why", "conflicts") if row.get(k)},
            **said}
    if row.get("run") and (why := notin.tried(p.runs / row["run"], who, data)):
        row["warning"] = f"{row['warning']}; {why}" if row.get("warning") else why


def _elsewhere(p, root: Path, row: dict, event: dict, where: dict, target: str, tip: str, patterns: list[str],
               changed) -> dict:
    """The merge is not in `target` on top of `tip`: the project was switched (or `target` moved) in the moment before
    `git merge` looked. Told, with how to take it out; not touched: nobody confirmed that branch."""
    into, head, prev = where["into"], where["head"], where["from"]
    _, ref = autonomy._git(root, "rev-parse", "--symbolic-full-name", into)
    one = head and prev and ref.startswith("refs/heads/")
    why = (f"the merge went into {into} on top of {str(prev)[:12]}, not into {target} on top of {tip[:12]} "
           "(合并落在了别处)" if one else
           f"the merge is not in {target} on top of {tip[:12]}; where git has it: {into} (合并没有落在确认过的分支上)")
    if one and autonomy.protected(root, ref[11:], patterns):
        why += f"; {into} is protected (落在了受保护的分支上)"
    changed(why)
    row["warning"] += "; " + (
        _by_hand(root, ref[11:], head, prev) if one else
        f"no branch holds the merge {head[:12]}: switch back to {autonomy.shown(target)} and it is left behind "
        "(没有分支带着它，切回去就行)" if head and into == "?" else
        f"`git -C {printed.folder(root)} log --graph -8 --oneline --all` shows where it is (请自己看一眼它在哪)")
    # the words `ccx autonomy merge` uses for this (#1108)
    ledger.append_event(p, {**event, "into": into, "confirmed_into": target, "off_target": True, "from": prev,
                            "result": "rollback_failed", "head": head, "check": None, "rollback_error": "not tried"})
    return {**row, "key": "rollback_failed", "into": into, "head": head, "prev": prev,
            "why": f"{why}; not checked, not accepted"}
