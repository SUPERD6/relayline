"""#1229: a `ccx q accept` cut off (killed, window closed, power gone) between its merge and its last record leaves the
merge on the project's branch, unchecked and unrecorded. Right before each merge, accept writes down which piece it
lands, into which branch, and where that branch was (one small file per branch, next to its merge lock,
landing.landing); when that piece's outcome is recorded, the file goes. A file still there at the next accept means
the one that wrote it never finished: an accept into that branch stops and says so, with the two ways on, and the
person chooses; an accept into another branch goes on and says in a line that the other branch has one. Nothing here
changes a branch.
Until it is settled nothing new of that piece is merged either: when its worktree has more commits since, its accept is
refused with the way to take the cut-off merge out first (then old and new land and are checked together).
A record goes only once its merge is settled: the queue recorded the piece as merged (`merged`, not a verdict: a piece
given `ccx q done --ok 1` before its accept is exactly the kind that gets cut off), or the merge is out of the branch
(taken back, reverted), or no local branch has it any more (a renamed branch still has it: the record then speaks for
the branch that does). Then it is dropped with a note; deleting the
file always lets accepts through again, and the stop says where it is. One that cannot be read stays and stops the
accepts into its branch: what it was about is not known, so neither is that its merge was checked.
#1254: `ccx autonomy merge --apply` (so L2's auto-merge) holds the same lock and looks at the same records before it
commits or merges anything: it stops where an accept would (automerge.merge)."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from . import autonomy, landing, printed, queue
from .gitpaths import canonical
from .jsonfile import atomic_json, read_json


def _stem(top: Path) -> str:
    return landing._landing_name(top).removesuffix(".lock")


def record_file(p, top: Path, ref: str) -> Path:
    """Next to the merge lock of `top` (the same key), one per branch (`ref`, the full name)."""
    return p.state / f"{_stem(top)}-{hashlib.sha256(ref.encode('utf-8')).hexdigest()[:8]}.open.json"


def begin(p, top: Path, about: dict) -> Path | None:
    """Written right before the merge (`about`: id, run, branch, into, ref, prev, sha, check, what, root (the folder of
    the queue the piece is in, #1254), and `head` when an earlier merge of this piece is under it); None when it cannot be written: the accept goes on as before."""
    f = record_file(p, top, about["ref"])
    try:
        atomic_json(f, {"head": None, **about, "pid": os.getpid(), "since": time.time()})
    except OSError:
        return None
    return f


def merged(f: Path | None, head: str) -> None:
    """The merge commit, once git made it."""
    if not f:
        return
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
        atomic_json(f, {**rec, "head": head})
    except (OSError, ValueError, TypeError):
        pass                      # _judge() finds the merge from `prev` and `sha` as well


def drop(p, top: Path, ref: str) -> None:
    _unlink(record_file(p, top, ref))


def _unlink(f: Path) -> None:
    try:
        f.unlink()
    except OSError:
        pass


def on_tip(root: Path, tip: str, head: str, prev: str, sha: str) -> bool:
    """Is the cut-off merge still the branch's last commit, made on `prev` from the piece's `sha`? Only then can a
    failing check take it back by moving the branch to `prev`; with anything after it (somebody's commit, a post-merge
    hook's) it cannot."""
    return tip == head and autonomy._git(root, "rev-list", "--parents", "-n1", tip)[1].split() == [tip, prev, sha]


def settle_first(top: Path, cut: dict, i: str) -> str:
    """Why `ccx q accept` of the cut-off piece merges nothing new while its worktree has more since that merge."""
    branch = cut["ref"].removeprefix("refs/heads/")
    return (f"its worktree has new commits since the merge its cut-off accept left in {cut['into']} "
            f"({cut['head'][:12]}, not checked): nothing new is merged on top of that one. Settle that merge first, "
            f"take it out (先处理上次中断留下的合并：先撤回它): " + autonomy.way_back(top, branch, cut["head"], cut["prev"])
            + f"\n# after line 2 (reset --keep), `ccx q accept {i}` again lands the old and the new changes together and "
              "checks them together. After line 1 (revert) git still counts the old commits as merged, so the accept "
              "refuses this piece until you revert that revert (`git revert` of the revert's commit); then accept it "
              "again (用第二行撤回后再验收，新旧改动一起合并、一起检查；用第一行 revert 撤回的，要先撤销那次 revert 才能再验收)")


def items_by_record(p, own: Path, items: dict):
    """For look() from the queue in `own`: a function from a record to the items of the queue it names (`root`). Two
    projects in one repository each have a queue, and both merge into the branch checked out there (#1290)."""
    from . import queue as wq
    queues = {_place(own): items}

    def of(rec: dict) -> dict:
        root = _place(rec.get("root") or own)
        if root not in queues:
            queues[root] = wq.judged(p, wq.load(Path(root)))["items"]
        return queues[root]
    return of


def _place(root) -> str:
    return os.path.normcase(str(canonical(root)))


def look(p, root: Path, top: Path, items, ref: str, clear: bool,
         own: Path | None = None) -> tuple[dict | None, str | None, str | None]:
    """(what a cut-off accept into `ref` left, when its merge is still in that branch and the queue has not recorded it;
    why old records were dropped, when some no longer match; a line about such a merge in another branch). Only `clear`
    (a real accept, which holds the merge lock) deletes a record; a dry run only looks. `items`: the queue's items, or
    a function from a record to its queue's items (#1254: `ccx autonomy merge` is not run from the queue's folder, so
    each record says which queue it is about, see `begin`). With `own` (the folder of the queue asked from), what is
    found for another queue has that one's folder as `queue`, and says to go there (#1290)."""
    cut, cleared, elsewhere = None, [], []
    for f in sorted(p.state.glob(f"{_stem(top)}-*.open.json")) if p.state.is_dir() else []:
        found, why = _judge(p, root, top, f, items, ref, own)
        if found is None:
            if clear:
                _unlink(f)
                cleared.append(why)
        elif found["ref"] == ref:
            cut = cut if cut and not cut["id"] else found          # one that cannot be read first: this one waits behind it
        else:
            elsewhere.append(found["elsewhere"])
    return cut, "; ".join(cleared) or None, "; ".join(elsewhere) or None


def of_piece(p, root: Path, top: Path, it: dict) -> dict | None:
    """#1521: the merge of this piece that a cut-off accept left, while it still stands unchecked in a local branch.
    Such a merge is in the branch, but no verdict makes it one that was checked: only its accept does. Reads only."""
    for f in sorted(p.state.glob(f"{_stem(top)}-*.open.json")) if p.state.is_dir() else []:
        rec, wrong = _record(f)                # one that cannot be read may be about this piece
        mine = wrong or rec and rec["id"] == it["id"] and (
            not rec.get("root") or canonical(rec["root"]) == canonical(root))
        if mine and (found := _judge(p, root, top, f, {it["id"]: it}, "")[0]):
            return found
    return None


def settle(p, root: Path, top: Path, cut: dict, items: dict) -> bool:
    """After this piece was accepted again: is its cut-off merge still unsettled (the record stays then)? Else the
    record goes."""
    f = Path(cut["record"])
    found, _ = _judge(p, root, top, f, items, cut["ref"])
    if found is None:
        _unlink(f)
    return found is not None


def _branches(root: Path, *which: str) -> list[str]:
    rc, out = autonomy._git(root, "for-each-ref", "--format=%(refname)", *which, "refs/heads/")
    return out.splitlines() if rc == 0 else []


def _record(f: Path) -> tuple[dict | None, str]:
    """jsonfile.read_json of a record; one without what every record has cannot be read either."""
    rec, wrong = read_json(f)
    lacks = [k for k in ("id", "ref", "prev", "sha") if not rec.get(k)] if rec is not None else []
    return (None, f"it lacks {', '.join(lacks)}") if lacks else (rec, wrong)


def _blind(p, root: Path, top: Path, f: Path, now: str, wrong: str) -> dict:
    """What a record that cannot be read says: that an accept was cut off, and nothing more. Its name tells which branch
    that was into; when no branch has that name any more (renamed), it may be `now`, so it stops that one too."""
    there = next((x for x in _branches(root) if f == record_file(p, top, x)), None)
    here = bool(now) and there in (now, None)
    name = autonomy.shown(there.removeprefix("refs/heads/")) if there else "a branch whose name is not found now"
    seen = (f"look at the last merges of {name} (`git log --merges -5`)" if there else
            "look at the last merges of every branch (`git log --branches --source --merges -50`, further back when a branch "
            "is not among them), as it is not known which one it was "
            "(不知道是哪个分支：改过名、删了，或 git 没答上来，所以每个分支都要看)")
    why = (f"an accept into {name} was cut off and its record {f} cannot be read ({wrong}): whether it left a merge there "
           "that nobody checked is not known, so nothing is merged on top (上一次验收中断了，它的记录又读不出：不知道有没有"
           "留下没检查过的合并，所以不往上叠)")
    return {"id": None, "ref": now if here else None, "into": name, "record": str(f), "why": why,
            "next": f"{seen}: when {'the newest' if there else 'the newest on each'} is checked and right, or taken back, "
                    f"delete {f} and accept again (看过{'' if there else '每个分支'}最近的合并，没问题或撤回之后，删掉这个文件再验收)",
            "elsewhere": f"the record {f} of an accept into {name} that was cut off cannot be read ({wrong}): "
                         "an accept into that branch stops and says what to do (另一个分支上中断过的验收，记录读不出)"}


def _judge(p, root: Path, top: Path, f: Path, items: dict, now: str,
           own: Path | None = None) -> tuple[dict | None, str]:
    """(what the record `f` says is unsettled, None when it does not hold any more; why not). `now`: the branch the
    project is on, which a renamed branch's record speaks for when that branch has the merge."""
    from .stillthere import came_in, few, not_all_there, out_again
    who = "a piece"

    def gone(why: str) -> tuple[None, str]:
        return None, (f"an older accept of {who} had been cut off, but {why}: its record was dropped "
                      "(之前有一次验收中途断了，但它的记录已经对不上，已删掉)")
    rec, wrong = _record(f)
    if not rec:
        return (_blind(p, root, top, f, now, wrong) if wrong else None), ""
    i, ref, prev, sha = (str(rec[k]) for k in ("id", "ref", "prev", "sha"))
    who = i
    it = (items(rec) if callable(items) else items).get(i)
    if not it:
        return gone(f"{i} is not in the queue any more")
    # a verdict alone is not a merge: `q done --ok 1` comes before accept; a repair that waits for its own is not in yet (#1649)
    if it.get("merged") and not queue.awaiting_merge(it):
        return gone(f"{i} was recorded as merged since")
    branch = ref.removeprefix("refs/heads/")
    rc, tip = autonomy._git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    if rc != 0 or not tip:                     # renamed (`git branch -m`)? whichever branch has the merge now
        holders = _branches(root, "--contains", str(rec.get("head") or sha))
        if not holders:
            return gone(f"the branch {autonomy.shown(branch)} is not there any more, and no branch has its merge")
        ref = now if now in holders else holders[0]
        branch = ref.removeprefix("refs/heads/")
        tip = autonomy._git(root, "rev-parse", f"{ref}^{{commit}}")[1]
    head = rec.get("head")
    if not head and autonomy._git(root, "merge-base", "--is-ancestor", sha, tip)[0] == 0:
        base, work = came_in(root, sha, tip)
        head = work if base == prev else None
    if not head or autonomy._git(root, "merge-base", "--is-ancestor", str(head), tip)[0] != 0:
        return gone("its merge is not in the branch (taken back, or never made)")
    head = str(head)
    partly = not_all_there(p, root, it, sha, tip)
    if partly:
        out, files = out_again(root, prev, head, tip)
        if out:
            return gone("its changes are not in the branch now (reverted, maybe)")
    name = autonomy.shown(branch)
    since = rec.get("since")
    when = time.strftime(" at %H:%M:%S on %Y-%m-%d", time.localtime(float(since))) if isinstance(
        since, (int, float)) else ""
    check = rec.get("check")
    there = str(rec["root"]) if own and rec.get("root") and _place(rec["root"]) != _place(own) else None
    again = f"`ccx q accept {i}`" + (f" in {there}, whose queue has it (在那个文件夹里运行)" if there else "") + (f" with the same check as before (it was running: {check})" if check else "")
    g = f"git -C {printed.folder(top)}"
    switch = (f"with the project on {name} (项目在 {name} 上；不在就先切回去: `{g} switch --no-guess {branch}`)"
              if autonomy.plain_name(branch) else f"with the project on {name} (项目先切回 {name})")
    if on_tip(root, tip, head, prev, sha):
        after = (f"when it fails the merge is taken back to {prev} "
                 "(接着检查：通过就记为已验收，不通过就撤回)")
    else:
        after = (f"{name} has commits after that merge, so a failing check cannot take it back by itself: take it out "
                 "yourself then, with line 1 below (合并之后分支上又有了提交，检查不过时没法自动撤回，要用下面第一行自己撤)")
    why = (f"the accept of {i} {f'(in the queue of {there}) ' if there else ''}that began{when} was cut off after merging it into {name} "
           f"(merge {head[:12]}, on top of {prev[:12]}) and before its joint check and records were done: that merge "
           f"is in {name}, not checked and not recorded, and nothing is merged on top of it until you settle it "
           "(上一次验收在合并之后、检查和记账完成之前中断了：这次合并留在分支上，没检查、没记账；在你处理之前不往上叠)")
    nxt = (f"choose one (二选一，由你决定): 1) check it now, {switch}: {again}; when the check passes it is recorded as "
           f"accepted; {after}. 2) take it back yourself (撤回): " + autonomy.way_back(top, branch, head, prev)
           + f"\n# then accept the others again (after line 1, the revert, accepting {i} itself is refused until "
             "that revert is reverted; 用第一行 revert 撤回后，要先撤销那次 revert 才能再验收这一块). If the merge is to stay as it is without a check, delete the record "
             f"{f} instead; the next accept into {name} then goes on on top of it (要原样保留、不检查，就删掉这个记录"
             "文件，下一次验收会接着往上合)")
    if partly:                                 # somebody took a part of it out, or changed the same places since
        why += (". Since then " + ("a part of it was taken out by hand, and the rest is still there" if out is False else
                "its files were changed, and git cannot tell whether all of it is out") + f": look at {few(files)} "
                + ("(后来只撤掉了一部分，剩下的还在)" if out is False else "(后来又改过，git 分不清撤干净没有)"))
        nxt = (f"choose one (三选一，由你决定), {switch}: 1) take the rest out too (`{g} diff {prev} HEAD -- FILE` shows what is not as it was), "
               f"commit that, and accept again (把剩下的也撤掉、提交，再验收). 2) to have {i} after all, put back what was taken out, for "
               f"example by reverting that commit, and then {again} (想要它：先把撤掉的放回来，再验收它). 3) when what is there now is right as it is, "
               f"delete the record {f}; the next accept into {name} then goes on on top of it (现在这样就对的话，删掉这个记录文件)")
    other = (f"{name} has a merge of {i} ({head[:12]}) from an accept that was cut off, not checked and not recorded: "
             f"an accept into {name} stops until it is settled, and says how (那个分支上有一次没检查完的合并；"
             f"往 {name} 验收时会停下并说明怎么处理). Record: {f}")
    return {"id": i, "run": rec.get("run"), "into": name, "ref": ref, "prev": prev, "head": head, "sha": sha,
            "check": check, **{k: rec[k] for k in ("check_origin", "check_spec") if k in rec},   # ccx/plan_check.py
            "record": str(f), **({"queue": there} if there else {}), "why": why, "next": nxt, "elsewhere": other}, ""
