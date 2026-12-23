"""Are a landed piece's changes still in the branch? `ccx q accept` asks before it takes a piece as landed, and the
clean-up of an accept that was cut off asks the same (ccx/unfinished.py). Reads git and the run's record only."""
from __future__ import annotations

from pathlib import Path

from . import autonomy, ledger


def _rec(p, run_id: str | None) -> dict | None:
    if not run_id:
        return None
    try:
        rec = ledger.read_record(Path(p.runs) / run_id / "run.json")
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def _names(root: Path, *args) -> set[str]:
    rc, out = autonomy._git(root, "-c", "core.quotepath=false", *args)
    return set(out.splitlines()) if rc == 0 else set()


def _merge_tree(root: Path, ours: str, theirs: str, *how) -> str | None:
    """The tree a clean merge of the two gives; None on a conflict or a git before 2.38 (2.40 for --merge-base)."""
    rc, out = autonomy._git(root, "merge-tree", "--write-tree", *how, ours, theirs)
    return out.splitlines()[0] if rc == 0 and out else None


def _few(names) -> str:
    """Names for a text with commands in it (`autonomy.shown`: a name may come from somebody else's repo)."""
    return ", ".join(autonomy.shown(x) for x in sorted(names)[:20]) + (
        f" and {len(names) - 20} more" if len(names) > 20 else "")


def _came_in(root: Path, sha: str, tip: str) -> tuple[str | None, str]:
    """What brought the commit `sha` into `tip`: (the commit before, the merge), or (None, sha) for a fast-forward."""
    rc, out = autonomy._git(root, "rev-list", "--ancestry-path", "--parents", f"{sha}..{tip}")
    rows = [x.split() for x in out.splitlines()] if rc == 0 else []
    inside = {sha, *(x[0] for x in rows)}
    return next(((x[1], x[0]) for x in reversed(rows) if x[1] not in inside), (None, sha))


def _taken_out(p, root: Path, it: dict, sha: str, tip: str) -> str | None:
    """`tip` has the piece's commit `sha` already: None when its changes are still there too, else why not (a revert
    leaves the commit in). What brought it in, a merge or the run itself, is merged again and must change nothing."""
    if autonomy._git(root, "diff-tree", "--quiet", sha, tip)[0] == 0:
        return None
    base, work = _came_in(root, sha, tip)
    if not base:                                                # fast-forward: from where the run started
        rec = _rec(p, it.get("run")) or {}
        base = (autonomy.upstream_start(p, rec) or {}).get("sha") or autonomy._run_head(
            p, autonomy._run_chain(p, rec, it.get("run"))[-1], "undo.json")
    known = base and autonomy._git(root, "merge-base", "--is-ancestor", base, work)[0] == 0
    files = (_names(root, "diff-tree", "-r", "--name-only", base, work)
             & _names(root, "diff-tree", "-r", "--name-only", work, tip)) if known else set()
    tree = _merge_tree(root, tip, work, f"--merge-base={base}") if files else None
    if known and (not files or tree == autonomy._git(root, "rev-parse", f"{tip}^{{tree}}")[1]):
        return None
    return ("its changes are not all there now, reverted maybe (改动不全在了，可能被撤掉过；要它就先撤销那次 revert)"
            if tree else "ccx cannot tell whether its changes are still there (无法确认它的改动还在不在)"
            + ("; git before 2.40 never can once one of its files was changed (git 低于 2.40 时，这些文件后来只要改过就判断不了)"
               if files else "")) + (
        f"; changed since, which does not mean lost: {_few(files)} (后来改过的文件，不一定都缺了)" if files else "") + (
        f": look, and if it is all right `ccx q done {it['id']} --ok 1`")
