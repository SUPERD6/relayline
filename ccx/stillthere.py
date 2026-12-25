"""Are a landed piece's changes still in the branch? `ccx q accept` asks before it takes a piece as landed, and the
clean-up of an accept that was cut off asks the same (ccx/unfinished.py). Reads git and the run's record only."""
from __future__ import annotations

from pathlib import Path

from . import autonomy, ledger
from .jsonfile import read_json


def record(p, run_id: str | None) -> dict | None:
    if not run_id:
        return None
    try:
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def names(root: Path, *args) -> set[str]:
    rc, out = autonomy._git(root, "-c", "core.quotepath=false", *args)
    return set(out.splitlines()) if rc == 0 else set()


def merge_tree(root: Path, ours: str, theirs: str, *how) -> str | None:
    """The tree a clean merge of the two gives; None on a conflict or a git before 2.38 (2.40 for --merge-base)."""
    rc, out = autonomy._git(root, "merge-tree", "--write-tree", *how, ours, theirs)
    return out.splitlines()[0] if rc == 0 and out else None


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


def taken_out(p, root: Path, runs, at: str = "HEAD") -> dict | None:
    """What `ccx undo` wrote into merge.json of one of these runs when it took their work out of the project ({commit, merge,
    into, run}), while that still holds in `at`: the commit is there and was not reverted itself. When git cannot tell, it holds."""
    for run in dict.fromkeys(x for x in runs if x):
        x = (read_json(Path(p.runs) / run / "merge.json")[0] or {}).get("taken_out")
        out = x.get("commit") if isinstance(x, dict) else None
        if not isinstance(out, str) or autonomy._git(root, "merge-base", "--is-ancestor", out, at)[0]:
            continue
        if merge_tree(root, at, f"{out}^1", f"--merge-base={out}") != autonomy._git(root, "rev-parse", f"{at}^{{tree}}")[1]:
            return {"commit": out, "merge": x.get("merge"), "into": x.get("into"), "run": run}
    return None


def runs_of(p, it: dict) -> list[str]:
    """The runs of a piece of the queue, and those they went on from."""
    return [i for run in (it.get("run"), it.get("latest_run"), it.get("verdict_run")) if run
            for i in (run, *autonomy.run_chain(p, record(p, run) or {}, run))]


def have_it_back(out: dict, run: str) -> str:
    """Why work that was taken out is not put in, and what to do."""
    return (f"it was taken out of {autonomy.shown(str(out['into'] or 'the project'))} again with `ccx undo` (收下以后又撤掉了): to have it "
            f"back, `git revert {out['commit']}` in the project, and then accept it; when it is not wanted, "
            f"`ccx verify {run} --dismiss`")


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


def not_all_there(p, root: Path, it: dict, sha: str, tip: str) -> str | None:
    """`tip` has the piece's commit `sha` already: None when its changes are still there too, else why not (a revert
    leaves the commit in). What brought it in, a merge or the run itself, is merged again and must change nothing."""
    if autonomy._git(root, "diff-tree", "--quiet", sha, tip)[0] == 0:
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
    if known and (not files or tree == autonomy._git(root, "rev-parse", f"{tip}^{{tree}}")[1]):
        return None
    return ("its changes are not all there now, reverted maybe (改动不全在了，可能被撤掉过；要它就先撤销那次 revert)"
            if tree else "ccx cannot tell whether its changes are still there (无法确认它的改动还在不在)"
            + ("; git before 2.40 never can once one of its files was changed (git 低于 2.40 时，这些文件后来只要改过就判断不了)"
               if files else "")) + (
        f"; changed since, which does not mean lost: {few(files)} (后来改过的文件，不一定都缺了)" if files else "") + (
        f": look, and if it is all right `ccx q done {it['id']} --ok 1`")
