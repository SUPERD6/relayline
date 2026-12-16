"""#1229: a `ccx q accept` cut off (killed, window closed, power gone) between its merge and its last record leaves the
merge on the project's branch, unchecked and unrecorded. Right before each merge, accept writes down which piece it
lands and where the branch was (one small file next to its merge lock, autonomy.landing); when that piece's outcome is
recorded, the file goes. A file still there at the next accept means the one that wrote it never finished: that
accept stops and says so, with the two ways on, and the person chooses. Nothing here changes a branch.
A record that no longer matches (the merge is out of the branch, its changes were reverted, the piece was recorded
since, the branch is gone, the file cannot be read) is dropped with a note; deleting the file always lets accepts
through again, and the stop says where it is."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import autonomy


def record_file(p, top: Path) -> Path:
    """Next to the merge lock of `top` (the same key): one record per working tree."""
    return p.state / (autonomy._landing_name(top).removesuffix(".lock") + ".open.json")


def begin(p, top: Path, about: dict) -> Path | None:
    """Written right before the merge (`about`: id, run, branch, into, ref, prev, sha, check, what); None when it
    cannot be written: the accept goes on as before this record."""
    f = record_file(p, top)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**about, "head": None, "pid": os.getpid(), "since": time.time()}), encoding="utf-8")
    except OSError:
        return None
    return f


def merged(f: Path | None, head: str) -> None:
    """The merge commit, once git made it."""
    if not f:
        return
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "head": head}), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass                      # look() finds the merge from `prev` and `sha` as well


def drop(p, top: Path) -> None:
    try:
        record_file(p, top).unlink()
    except OSError:
        pass


def look(p, root: Path, top: Path, items: dict, clear: bool) -> tuple[dict | None, str | None]:
    """(what a cut-off accept left, when its merge is still in the branch and the queue has not recorded it; why an
    old record was dropped, when one was there that no longer matches). Only `clear` (a real accept, which holds the
    merge lock) deletes such a record; a dry run only looks."""
    from .accept import _came_in, _taken_out
    f = record_file(p, top)
    if not f.exists():
        return None, None

    def gone(why: str) -> tuple[None, str | None]:
        if not clear:
            return None, None
        drop(p, top)
        return None, (f"an older accept of {who} had been cut off, but {why}: its record was dropped "
                      "(之前有一次验收中途断了，但它的记录已经对不上，已删掉)")
    who = "a piece"
    try:
        rec = json.loads(f.read_text(encoding="utf-8"))
        i, ref, prev, sha = (str(rec[k]) for k in ("id", "ref", "prev", "sha"))
    except (OSError, ValueError, TypeError, KeyError):
        return gone(f"its record {f} cannot be read")
    who = i
    it = items.get(i)
    if not it:
        return gone(f"{i} is not in the queue any more")
    if it.get("merged") or it.get("verdict") is True:
        return gone(f"{i} was recorded as accepted since")
    rc, tip = autonomy._git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    if rc != 0 or not tip:
        return gone(f"the branch {autonomy.shown(ref.removeprefix('refs/heads/'))} is not there any more")
    head = rec.get("head")
    if not head and autonomy._git(root, "merge-base", "--is-ancestor", sha, tip)[0] == 0:
        base, work = _came_in(root, sha, tip)
        head = work if base == prev else None
    if not head or autonomy._git(root, "merge-base", "--is-ancestor", str(head), tip)[0] != 0:
        return gone("its merge is not in the branch (taken back, or never made)")
    head = str(head)
    if _taken_out(p, root, it, sha, tip):
        return gone("its changes are not all in the branch now (reverted, maybe)")
    branch = ref.removeprefix("refs/heads/")
    since = rec.get("since")
    when = time.strftime(" at %H:%M:%S on %Y-%m-%d", time.localtime(float(since))) if isinstance(
        since, (int, float)) else ""
    check = rec.get("check")
    again = f"`ccx q accept {i}`" + (f" with the same check as before (it was running: {check})" if check else "")
    why = (f"the accept of {i} that began{when} was cut off after merging it into {autonomy.shown(branch)} "
           f"(merge {head[:12]}, on top of {prev[:12]}) and before its joint check and records were done: that merge "
           "is in the branch, not checked and not recorded, and nothing is merged on top of it until you settle it "
           "(上一次验收在合并之后、检查和记账完成之前中断了：这次合并留在分支上，没检查、没记账；在你处理之前不往上叠)")
    nxt = (f"choose one (二选一，由你决定): 1) check it now: {again}; when the check passes it is recorded as accepted, "
           f"when it fails the merge is taken back to {prev} (接着检查：通过就记为已验收，不通过就撤回). "
           f"2) take it back yourself (撤回): " + autonomy.way_back(top, branch, head, prev)
           + f"\n# then accept the others again. If the merge is to stay as it is without a check, delete the record "
             f"{f} instead; the next accept then goes on on top of it (要原样保留、不检查，就删掉这个记录文件，"
             "下一次验收会接着往上合)")
    return {"id": i, "run": rec.get("run"), "into": autonomy.shown(branch), "prev": prev, "head": head,
            "record": str(f), "why": why, "next": nxt}, None

