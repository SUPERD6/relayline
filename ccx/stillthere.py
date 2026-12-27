"""Are a landed piece's changes still in the branch? `ccx q accept` asks before it takes a piece as landed, and the
clean-up of an accept that was cut off asks the same (ccx/unfinished.py). Reads git and the run's record only."""
from __future__ import annotations

import contextlib
from pathlib import Path

from . import autonomy, events, ledger
from .gitpaths import unquoted
from .jsonfile import read_json


def record(p, run_id: str | None) -> dict | None:
    if not run_id:
        return None
    try:
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def git(root: Path, *args) -> tuple[int, str]:
    return autonomy._git(root, *args)


def names(root: Path, *args) -> set[str]:
    rc, out = git(root, "-c", "core.quotepath=false", *args)
    return {x for x in out.split("\n") if x} if rc == 0 else set()       # git quotes a "\n" in a name, and no other line end


def merge_tree(root: Path, ours: str, theirs: str, *how) -> str | None:
    """The tree a clean merge of the two gives; None on a conflict or a git before 2.38 (2.40 for --merge-base)."""
    rc, out = autonomy._git(root, "merge-tree", "--write-tree", *how, ours, theirs)
    return out.splitlines()[0] if rc == 0 and out else None


def _is_tree(root: Path, tree: str | None, commit: str) -> bool:
    """Is `tree` (None: git could not make it) just what that commit holds?"""
    return bool(tree) and tree == autonomy._git(root, "rev-parse", f"{commit}^{{tree}}")[1]


def _apart(root: Path, a: str, b: str) -> bool | None:
    """Do the two hold different files? None: git cannot tell."""
    return {0: False, 1: True}.get(autonomy._git(root, "diff-tree", "--quiet", a, b)[0])


def own_way(root: Path, merge: str, tip: str) -> list[str]:
    """The files of a merge that were changed since, not just put back, and that git merges in a way of their own (`merge=` in
    .gitattributes): it need not say so when both sides changed the same place, so a clean merge_tree proves nothing."""
    files = sorted(set.intersection(*(names(root, "diff-tree", "-r", "--name-only", a, b)
                                      for a, b in ((f"{merge}^1", merge), (merge, tip), (f"{merge}^1", tip)))))
    out = []
    for i in range(0, len(files), 50):
        rows = autonomy._git(root, "check-attr", "-z", "merge", "--", *files[i:i + 50])[1].split("\0")
        out += [name for name, how in zip(rows[::3], rows[2::3]) if how not in ("unspecified", "set", "unset", "text", "binary")]
    return out


def _back(root: Path, out: str, at: str) -> str | None:
    """Is what the commit `out` took out in `at` again: "all" of it, "some" of it, or None."""
    def as_it_is(c: str, theirs: str, base: str) -> bool | None:        # does this merge change nothing there? None: a conflict
        tree = merge_tree(root, c, theirs, f"--merge-base={base}")
        return _is_tree(root, tree, c) if tree else None
    if as_it_is(at, f"{out}^1", out):
        return "all"
    if (gone := as_it_is(at, out, f"{out}^1")) is not None:             # would taking it out once more change nothing?
        return None if gone else "some"
    # the same places were changed since: was it all put back at some commit in between, or was one file of it? Only what was
    # built on `out` says so: a side branch that began before it has the work all along, and nobody put that back
    files = names(root, "diff-tree", "-r", "--name-only", f"{out}^1", out)
    commits = names(root, "rev-list", "--ancestry-path", "--full-history", f"{out}..{at}", "--", *(f":(top,literal){x}" for x in sorted(files)[:200]))
    if any(as_it_is(c, f"{out}^1", out) for c in commits):
        return "all"
    return "some" if any(files - names(root, "diff-tree", "-r", "--name-only", f"{out}^1", c) for c in (at, *commits)) else None


def tip_of(root: Path, into: str) -> str:
    """The commit that branch is at, or the one checked out when the branch is gone: deleted, after it was merged on, say."""
    with contextlib.suppress(OSError):                      # the project's folder is gone
        for at in (f"refs/heads/{into}", "HEAD"):
            rc, sha = autonomy._git(root, "rev-parse", "--verify", "-q", at)
            if rc == 0:
                return sha
    return "HEAD"


def taken_out(p, root: Path, runs, at: str | None = "HEAD", *, some: bool = False) -> dict | None:
    """The commit with which `ccx undo` took the work of one of these runs out of the project ({commit, merge, into, run}), while
    that still holds in `at` (None: the branch it was taken out of): the commit is there and nothing of what it took out was put back (`some`: not all of it). By merge.json, written before the
    commit is on, and by what happened, which each run that went out with it has."""
    for run in dict.fromkeys(x for x in runs if x):
        d = Path(p.runs) / run
        noted = (read_json(d / "merge.json")[0] or {}).get("taken_out")
        found: dict[str, dict] = {}                                     # the oldest first
        gone = bool(root) and not Path(root).is_dir()                   # renamed, say: then by what was written down once it was done
        undone = []
        try:
            for r in events.read(d)[0]:
                if r["kind"] == "undo":
                    undone.append(r.get("data"))
                elif gone and r["kind"] == "accept" and isinstance(x := r.get("data"), dict) and x.get("result") in ("merged", "by_hand"):
                    undone = []                                         # it was put in again
        except OSError:                                                 # held by another program for the moment
            undone = []
        for x in (*undone, *([] if gone else [noted])):
            if isinstance(x, dict) and x.get("into") and isinstance(out := x.get("commit") or x.get("head"), str):
                found.pop(out, None)
                found[out] = x
        for out, x in reversed(found.items()):
            tip = at or tip_of(root, x["into"])
            if gone or autonomy._git(root, "merge-base", "--is-ancestor", out, tip)[0] == 0 and (
                    _back(root, out, tip) in ((None, "some") if some else (None,))):
                return {"commit": out, "merge": x.get("merge"), "into": x.get("into"), "run": run}
    return None


def own_runs(it: dict) -> list[str]:
    """The runs of a piece of the queue."""
    return [run for run in (it.get("run"), it.get("latest_run"), it.get("verdict_run")) if run]


def not_wanted_back(p, root: Path, runs: list[str], drop: str, before: bool = True, *, earlier=(), some: bool = False,
                    at: str | None = "HEAD") -> str | None:
    """Why this work is not put in: `ccx undo` took it, or a run that it goes on from, out of the project; and what to do.
    `drop`: the command for when it is not wanted. `before`: also for a run that it goes on from.
    `earlier`: such runs that the caller knows of. `at`, `some`: see `taken_out`."""
    chain = [*earlier]
    for run in runs if before else ():
        for i in autonomy.run_chain(p, record(p, run) or {}, run):
            chain.append(i)
            if (record(p, i) or {}).get("continued"):                   # before it is other work in the same copy
                break
    if not (out := taken_out(p, root, (*runs, *chain), at, some=some)):
        return None
    into = autonomy.shown(str(out["into"] or "the project"))
    what = "it was" if out["run"] in runs else (f"run {out['run']}, which it goes on from, was")
    return (f"{what} taken out of {into} again with `ccx undo` "
            f"({'收下以后又撤掉了' if out['run'] in runs else '它接着的那次收下以后又撤掉了，git 不会把那部分带回来'}): to have "
            f"{'it' if out['run'] in runs else 'that'} back, `git revert {out['commit'][:12]}` in the project, and then accept it; when it "
            f"is not wanted, `{drop}`")


def few(some) -> str:
    """Names for a text with commands in it (`autonomy.shown`: a name may come from somebody else's repo)."""
    return ", ".join(autonomy.shown(x) for x in sorted(some)[:20]) + (
        f" and {len(some) - 20} more" if len(some) > 20 else "")


def came_in(root: Path, sha: str, tip: str) -> tuple[str | None, str]:
    """What brought the commit `sha` into `tip`: (the commit before, the merge), or (None, sha) for a fast-forward."""
    rc, out = autonomy._git(root, "rev-list", "--ancestry-path", "--parents", f"{sha}..{tip}")
    rows = [x.split() for x in out.splitlines()] if rc == 0 else []
    inside = {sha, *(x[0] for x in rows)}
    return next(((x[1], x[0]) for x in reversed(rows) if x[1] not in inside), (None, sha))


def out_again(root: Path, base: str, work: str, tip: str) -> tuple[bool | None, set[str]]:
    """(is all that came in between these two commits out of `tip` again, None: git cannot tell; its files that are not there as
    they were before it)."""
    brought, now = ({x.split("\t", 1)[1]: x.split()[3] for x in names(root, "diff-tree", "-r", "--no-renames", "--no-abbrev", base, at)}
                    for at in (work, tip))                                      # {file: the id of its text, zeros when it is gone}
    texts = {x for x in brought.values() if x.strip("0")}
    files = {*brought} & {*now} | {n for n, x in now.items() if x in texts}     # by its text too: it may have another name by now
    if not files:                                                               # under another name and edited there
        moved = (x.split("\t") for x in names(root, "diff-tree", "-r", "-M", "--diff-filter=R", "--no-abbrev", work, tip))
        files = {new for _, old, new in moved if old in brought}
    if files or brought:
        renamed = _renamed_since(root, {*map(unquoted, brought)}, work, tip)
        if renamed is None or renamed - {*map(unquoted, files)}:                                  # too much was changed in it to know it by its text
            return None, files | (renamed or set())
    if not files:
        known = _apart(root, base, tip) is not None and _apart(root, base, work) == bool(brought)
        return True if known else None, files
    tree = merge_tree(root, tip, base, f"--merge-base={work}")          # would taking it out change nothing?
    return _is_tree(root, tree, tip) if tree else None, files


def _renamed_since(root: Path, brought: set[str], work: str, tip: str) -> set[str] | None:
    """The other names, there in `tip`, that commits since `work` gave these files; None: git cannot tell."""
    rc, out = git(root, "log", "--reverse", "--topo-order", "-M", "--diff-filter=R", "--name-status", "-z", "--format=", f"{work}..{tip}")
    rows, new = iter([x for x in out.split("\0") if x]), set()
    for _, old, name in zip(rows, rows, rows):
        if old in brought or old in new:
            new.add(name)
    there = git(root, "ls-tree", "-r", "-z", "--name-only", tip) if new else (0, "")
    return None if rc or there[0] else (new - brought) & {*there[1].split("\0")}


def not_all_there(p, root: Path, it: dict, sha: str, tip: str) -> str | None:
    """`tip` has the piece's commit `sha` already: None when its changes are still there too, else why not (a revert
    leaves the commit in). What brought it in, a merge or the run itself, is merged again and must change nothing."""
    if _apart(root, sha, tip) is False:
        return None
    base, work = came_in(root, sha, tip)
    if not base:                                                # fast-forward: from where the run started
        rec = record(p, it.get("run")) or {}
        base = (autonomy.upstream_start(p, rec) or {}).get("sha") or autonomy._run_head(
            p, autonomy.run_chain(p, rec, it.get("run"))[-1], "undo.json")
    known = base and autonomy._git(root, "merge-base", "--is-ancestor", base, work)[0] == 0
    files = (names(root, "diff-tree", "-r", "--name-only", base, work)
             & names(root, "diff-tree", "-r", "--name-only", work, tip)) if known else set()
    tree = merge_tree(root, tip, work, f"--merge-base={base}") if files else None
    if known and (not files or _is_tree(root, tree, tip)):
        return None
    return ("its changes are not all there now, reverted maybe (改动不全在了，可能被撤掉过；要它就先撤销那次 revert)"
            if tree else "ccx cannot tell whether its changes are still there (无法确认它的改动还在不在)"
            + ("; git before 2.40 never can once one of its files was changed (git 低于 2.40 时，这些文件后来只要改过就判断不了)"
               if files else "")) + (
        f"; changed since, which does not mean lost: {few(files)} (后来改过的文件，不一定都缺了)" if files else "") + (
        f": look, and if it is all right `ccx q done {it['id']} --ok 1`")
