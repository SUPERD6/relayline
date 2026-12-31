"""A piece of a list goes on from what the pieces before it left on their branches, before anybody accepted those (`ccx q nod`).

Only under the person's yes to the list, and only from work that ccx itself found good: it is done and as it was left, its check
passed and an independent review passed (or two companies wrote it and each passed what the other wrote, nod.each_other). What has
no check or no such review, what a review found problems in, what is "not verified" and what somebody turned down is waited for as
before. Nothing lands by it: `ccx q accept` lands the pieces later, each after those it was built on, and none without them.

`mark` notes in the queue in memory, never on disk, which pieces can start that way: q["starts"] = {id: {"on": the pieces
they need not wait for, "parts": the commits a new copy has to hold, "sha": one commit that holds them all, "ref",
"built_on"}}. queue.not_accepted and queue.held_by go by it. What a piece was really built on is written on it when it starts
(`built_on`: each piece with the run and the commit it had then)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import accept, autonomy, gitstate, ledger, queue as wq, stillthere, wholejob
from .assessment import assess, each_by_another, late_problems, not_verified, receipt_ok, task_program
from .config import load_config, worktree_base
from .osproc import git_exe
from .queuerules import mode_of
from .workspace import canonical, contains, real_objects


def git(root: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run([git_exe(root), *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, env=real_objects())
    return r.returncode, r.stdout.strip()


_JOINED: dict[tuple, str | None] = {}           # (project, commits) -> the commit that holds them all


def _writes(it: dict) -> bool:
    return mode_of(it)["mode"] == "write"


def _can(it: dict, standing, retry: str | None = None) -> bool:
    """May this open piece start from the work of others? One that names a branch starts there; one that only reads has no copy.
    `retry`: the one named to `ccx q run --retry`."""
    return (it["status"] in ("todo", "dep_blocked") or it["id"] == retry) and "from_branch" not in it and standing.allows(it) and _writes(it)


def _passed(rec: dict) -> bool:
    """By ccx's own record: done, checked and reviewed, with nothing open."""
    said, check = assess(rec), rec.get("check") or {}
    checked = said["check"] in ("passed", "self_checked") or said["check"] == "weak" and not (        # it changed tests that were there
        check.get("weak") or check.get("unchanged_tree") or task_program(check))
    return (checked and (said["review"] == "passed" or each_by_another(rec)) and said["delivery"] == "done" and said["execution"] == "finished"
            and said["decision"] != "rejected" and receipt_ok(rec) and not (rec.get("max_usd") or not_verified(rec) or late_problems(rec)))


class _Look:
    """One look at a queue: each piece and each join is asked about once."""

    def __init__(self, p, root: Path, q: dict, standing):
        self.p, self.root, self.q, self.standing, self.known = p, root, q, standing, {}
        rc, self.head = git(root, "rev-parse", "--verify", "HEAD^{commit}")
        self.head = self.head if rc == 0 else None

    def left(self, i: str) -> dict | None:
        """What piece `i` hands on, {"id", "run", "sha", "ref"}; None: whoever waits for it goes on waiting."""
        if i not in self.known:
            self.known[i] = None                                    # and none for one that is built on itself, by a damaged queue
            try:
                self.known[i] = self._left(self.q["items"][i])
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):      # a damaged record is no pass
                pass
        return self.known[i]

    def _left(self, it: dict) -> dict | None:
        p, i, run = self.p, it["id"], it.get("run")
        if (it["status"] != "done" or not run or not (i in self.standing.covered or self.standing.finished.get(i) == run)
                or not it.get("worktree") or it.get("merged") or "from_branch" in it
                or it.get("verdict") is False or it.get("latest_run") or it.get("newer_run") or wq.children(self.q, i)
                or wq.rejection(self.q, i) or i in self.q.get("unverified_redos", {})):
            return None
        wt, rec = Path(it["worktree"]), ledger.load_run(p, run)
        if canonical(rec.get("cwd") or "") != canonical(wt) or not _passed(wholejob.whole(p, rec)):
            return None
        if any(ledger.load_run(p, r).get("continued") for r in autonomy.run_chain(p, rec, run) or [run]):
            return None                                             # it went on in the copy of the piece before it (--lanes)
        branch, _ = accept.piece_branch(p, it)
        if not branch or accept.own_end(p, self.root, it) != (None, None, None) or accept.changed_after(p, self.root, it):
            return None
        rc, sha = git(wt, "rev-parse", "HEAD")
        if rc or not accept.worktree_clean(it) or not self.stands(it, sha):
            return None
        return {"id": i, "run": run, "sha": sha, "ref": f"refs/heads/{branch}"}

    def stands(self, it: dict, tip: str) -> bool:
        """Is all that `it` was built on still so: accepted and in the project, or handed on, and at `tip` not older than it is now?"""
        for b in it.get("built_on") or ():
            if wq.accepted(self.q["items"].get(b["id"], {}), q=self.q):
                if not accept.built_on_is_in(self.root, self.q, b, self.head):
                    return False
            elif not (now := self.left(b["id"])) or not contains(self.root, now["sha"], b["sha"]) or not contains(self.root, tip, b["sha"]):
                return False
        return True

    def behind(self, x: dict) -> list[str]:
        """The finished pieces that nobody accepted yet and `x` waits for, with those they were built on."""
        items, out = self.q["items"], []
        todo = wq.not_accepted(self.q, x) + [j for j in wq.held_by(self.q, x) if items[j]["status"] == "done"]
        while todo:
            i = todo.pop(0)
            if i in out or i not in items:
                continue
            if kids := wq.children(self.q, i):
                todo += [k["id"] for k in kids if not wq.accepted(k, q=self.q)]
                continue
            out.append(i)
            todo += [j for j in wq.built_on(items[i]) if not wq.accepted(items.get(j, {}), q=self.q)]
        return out

    def only_here(self, x: dict) -> bool:
        """Is work it needs in the project folder and in no commit yet? A copy would lack it."""
        before = wq.prerequisites(self.q, x["id"])
        there = any(o["status"] == "done" and not o.get("worktree") and o.get("verdict") is not False and _writes(o)
                    and (o["id"] in before or wq.overlaps(x, o, self.q.get("root"))) for o in self.q["items"].values())
        return there and not gitstate.clean(self.root)

    def start(self, x: dict) -> dict | None:
        """How `x` can go on now from work that nobody accepted yet; None: it has none of it, or it has to wait."""
        ids = self.behind(x)
        if not ids or any(self.left(i) is None for i in ids):
            return None
        if x.get("resume") and x.get("worktree") and Path(x["worktree"]).is_dir():        # where it was, with what it has there
            rc, tip = git(Path(x["worktree"]), "rev-parse", "HEAD")
            mine = {b["id"] for b in x.get("built_on") or ()}
            return {"on": ids} if rc == 0 and mine >= set(ids) and self.stands(x, tip) else None
        if self.only_here(x):
            return None
        had = [self.left(i) for i in ids]
        parts = list(dict.fromkeys([self.head, *(b["sha"] for b in had)]))
        parts = [c for c in parts if not any(c != o and contains(self.root, o, c) for o in parts)]
        sha = _join(self.root, parts)
        return sha and {"on": ids, "parts": parts, "sha": sha, "ref": had[-1]["ref"],
                        "built_on": [{k: b[k] for k in ("id", "run", "sha")} for b in had]}


def _join(root: Path, parts: list[str]) -> str | None:
    """One commit that holds all of `parts`, on no branch. None when they change the same places, or git is too old to join them
    without a folder (before 2.38): then the piece waits until they are accepted."""
    key = str(root), *parts
    if key not in _JOINED:
        sha, tree = parts[0], None
        for part in parts[1:]:
            tree = stillthere.merge_tree(root, sha, part)
            rc, sha = git(root, "-c", "user.name=ccx", "-c", "user.email=ccx@localhost", "commit-tree", tree, "-p", sha, "-p", part, "-m",
                                    "ccx: the start of a piece built on several") if tree else (1, "")
            if rc or not sha:
                return None
        _JOINED[key] = sha
    return _JOINED[key]


def mark(p, root: Path, q: dict, standing, gate: bool = False, *, retry: str | None = None, only: str | None = None) -> dict:
    """`q`, from queue.judged, with q["starts"]. Without the person's yes to the list, or with --gate (there each piece is to be
    accepted first), there is none. `only`: look at this piece alone."""
    q.pop("starts", None)
    items = q["items"].values()
    if not standing or standing.gate or gate or not any(o["status"] == "done" and o.get("worktree") and not o.get("merged") for o in items):
        return q
    todo = [x for x in items if only in (None, x["id"]) and _can(x, standing, retry)]
    if not todo or worktree_base(load_config(p)) != "head" or not (look := _Look(p, Path(root), q, standing)).head:
        return q
    starts = {x["id"]: s for x in todo if (s := look.start(x))}             # all of them before any counts
    return {**q, "starts": starts} if starts else q


def outdated(root: Path, q: dict, it: dict) -> bool:
    """Has a piece that is to go on in its own copy been overtaken: what that was built on was given up, or was done anew and the new
    work is what was accepted? Then it begins again: the old work could not land."""
    def over(b: dict) -> bool:
        under = q["items"].get(b["id"])
        return wq.given_up(under) or wq.accepted(under, q=q) and not accept.built_on_is_in(root, q, b, "HEAD")
    return any(over(b) for b in it.get("built_on") or ())


def seen(p, root: Path, q: dict, start: dict) -> tuple:
    """What `start` was judged by, quick to read again: the pieces as the queue has them, their records and their branches."""
    its = [q["items"].get(i) for i in start["on"]]

    def at(it: dict | None):
        try:
            s = (p.runs / it["run"] / "run.json").stat()
            return s.st_mtime_ns, s.st_size
        except (OSError, KeyError, TypeError):
            return None
    return [dict(it) if it else None for it in its], [at(it) for it in its], git(root, "rev-parse", "HEAD", *(
        f"refs/heads/{it['branch']}" for it in its if it and it.get("branch") not in (None, "HEAD")))


def preview(start: dict) -> dict:
    """For Request.branch_preview: where the copy starts."""
    return {"worktree_base": "branch", "base_ref": start["ref"], "base_sha": start["sha"], "base_parts": start["parts"]}


def takers(cfg: dict, q: dict, it: dict, standing) -> list[str]:
    """The pieces that could go on from the work of `it` once it is done in a copy of its own, checked and reviewed.
    Whether anybody can review it is for the caller to ask."""
    if (not standing or standing.gate or "from_branch" in it or not it.get("check") or not standing.allows(it) or not _writes(it)
            or worktree_base(cfg) != "head"):
        return []
    return [x["id"] for x in q["items"].values() if x["id"] != it["id"] and _can(x, standing) and (
        _waits(q, x, it["id"]) or wq.overlaps(x, it, q.get("root")))]


def _waits(q: dict, x: dict, i: str) -> bool:
    names, been, up = wq.waits_for(q, x), set(), i
    while up and up not in been:                                # a queue written by hand may name a piece as its own parent
        if up in names:
            return True
        been.add(up)
        up = (q["items"].get(up) or {}).get("parent")
    return False
