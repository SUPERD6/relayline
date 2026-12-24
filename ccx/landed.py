"""`ccx undo` of a run whose work is in the project already. A run in a copy of its own (a ccx worktree) is taken back in that
copy, which takes nothing out of the project: so when its work was put there, that is said, with the command that takes it
out, and nothing is changed. Every `ccx undo` goes through here: the command, a grant and the page."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import autonomy, events, landing, ledger, notin, queue as wq, workspace
from .gitpaths import worktree_repo
from .happened import UNDO_LISTS
from .jsonfile import read_json
from .stillthere import merge_tree

PUT = ("merged", "by_hand")


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    return autonomy._git(cwd, *args)


def _began(p, run: str) -> float:
    """When the run began; by its record, and when that cannot be read by the first line of its events.jsonl. 0: not known."""
    rec = ledger.look_record(p.runs / run / "run.json", 0)[0]
    ts = rec.get("ts") if isinstance(rec, dict) else None
    return ts if isinstance(ts, (int, float)) else _time(next(iter(events.read(p.runs / run)[0]), {}))


def _time(row: dict) -> float:
    try:
        return datetime.fromisoformat(str(row["at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return 0


def _same_copy(p, run_id: str, copy: str) -> tuple[list[str], list[str]]:
    """-> (the later runs in the same copy, oldest first: what lands of them takes this one's change along; the earlier ones
    that `ccx undo` of this run takes back too). One of which nobody knows when it began counts as later."""
    began = {d.name: _began(p, d.name) for d in p.runs.iterdir()
             if d.name == run_id or notin.snapshot(d).get("repo") == copy}
    mine, group = began.pop(run_id, 0), notin.undo_group(p.runs / run_id)
    return (sorted((i for i, at in began.items() if not at or at >= mine), key=began.get),
            [i for i, at in began.items() if 0 < at < mine and notin.undo_group(p.runs / i) == group])


def _put(p, project: Path, run: str) -> list[dict]:
    """The times this run's work was put into the project, newest first, by its records: {into, head, from, ts}, a value that
    is not known left out."""
    d, out = p.runs / run, []
    for r in events.read(d)[0]:
        if r["kind"] == "accept" and isinstance(x := r.get("data"), dict) and x.get("result") in PUT:
            out.append({"into": x.get("into"), "head": x.get("head"), "from": x.get("was"), "ts": _time(r)})
    if (d / "merge.json").is_file():
        x = read_json(d / "merge.json")[0] or {}
        x = {k: x.get(k) for k in ("into", "head", "from", "ts")}
        if not out or x.get("head"):
            out = [y for y in out if y["head"] != x.get("head")] + [x]           # the last one
    if not out:
        try:
            rows = wq.load(project)["items"].values()
        except (OSError, wq.QueueUnreadable):
            rows = []
        out = [{} for it in rows if it.get("merged") and run in (it.get("run"), it.get("latest_run"), it.get("verdict_run"))]
    return [{k: v for k, v in x.items() if isinstance(v, float if k == "ts" else str) and v} for x in reversed(out)]


def _copy_of(p, run_id: str) -> tuple[Path | None, str]:
    """(the project, the copy of its own this run worked in); (None, "") when it worked in the project itself."""
    copy = notin.snapshot(p.runs / run_id).get("repo")
    project = worktree_repo(copy) if isinstance(copy, str) else None
    return project, copy if project else ""


def recorded(p, run_id: str, *, covered: bool = False) -> tuple[str, list[dict], list[str]]:
    """What the records say of this run's work being put into the project: (the run that was put in: itself or a later one of
    the same copy, which took it along; the times, newest first, [] when none says so; the later runs). `covered`: also the
    earlier ones that `ccx undo` of it takes back too."""
    project, copy = _copy_of(p, run_id)
    if project is None:
        return run_id, [], []
    done = notin.undone(p.runs / run_id) or {}
    before = done.get("ts") if not any(done.get(k) for k in UNDO_LISTS) else None      # what was put in after it was taken
    later, earlier = _same_copy(p, run_id, copy)                                       # back did not have it any more
    for who in (run_id, *later, *(earlier if covered else ())):
        if puts := [x for x in _put(p, project, who) if not before or x.get("ts", 0) <= before]:
            return who, puts, later
    return run_id, [], later


def _git_has_it(project: Path, copy: Path, snap: dict) -> bool:
    """Does git show the run's change in what the project has checked out, though no record says so (merged by hand)? Either
    all of it is there as the run left it, or the commit of the copy that has some of it is in."""
    after, base = snap.get("after"), workspace.git_base(snap)
    if not isinstance(after, dict) or not after.get("tree"):
        return False
    rc, out = _git(project, "diff-tree", "-r", "-z", "--no-renames", base, str(after["tree"]))
    parts = out.split("\0") if rc == 0 else []
    ours = {name: meta.split()[3] for meta, name in zip(parts[::2], parts[1::2]) if len(meta.split()) == 5}
    new = snap.get("end_blobs")
    ours |= {n: b for n, b in new.items() if n not in (snap.get("untracked") or [])} if isinstance(new, dict) else {}
    if not ours:
        return False

    def there(commit: str) -> list[bool]:
        rc, out = _git(project, "ls-tree", "-r", "-z", commit)
        has = {n: m.split()[2] for m, _, n in (x.partition("\t") for x in out.split("\0")) if n} if rc == 0 else None
        return [has.get(n, "0" * len(b)) == b for n, b in ours.items()] if has is not None else [False]
    if all(there("HEAD")):
        return True
    rc, sha = _git(copy, "rev-parse", "HEAD") if copy.is_dir() else _git(
        project, "rev-parse", "--verify", "-q", f"refs/heads/ccx/{copy.name}")
    return rc == 0 and _git(project, "merge-base", "--is-ancestor", sha, "HEAD")[0] == 0 and any(there(sha))


def _merge_of(project: Path, x: dict) -> str | None:
    """Is the commit noted the merge that ccx made, and what of it is left in its branch? "in", "out" (its changes are not
    there any more), "gone" (the branch does not have it), or None: not to be told, so no command is given for it."""
    head, frm, into = x.get("head"), x.get("from"), x.get("into")
    if not (head and frm and into) or _git(project, "rev-list", "--parents", "-n1", head)[1].split()[1:2] != [frm] \
            or _git(project, "rev-parse", "--verify", "-q", f"{head}^2")[0] \
            or _git(project, "rev-parse", "--verify", "-q", f"{head}^3")[0] == 0:
        return None
    rc, tip = _git(project, "rev-parse", "--verify", "-q", f"refs/heads/{into}^{{tree}}")
    if rc:
        return None
    ref = f"refs/heads/{into}"
    if rc := _git(project, "merge-base", "--is-ancestor", head, ref)[0]:
        return "gone" if rc == 1 else None
    return "out" if merge_tree(project, ref, f"{head}^1", f"--merge-base={head}") == tip else "in"


def in_project(p, run_id: str) -> dict | None:
    """What stands against taking this run back in its own copy: its work was put into the project. None when it was not, or
    when it worked in the project itself."""
    project, copy = _copy_of(p, run_id)
    if project is None:
        return None
    who, puts, later = recorded(p, run_id, covered=True)
    if not puts and not _git_has_it(project, Path(copy), notin.snapshot(p.runs / run_id)):
        return None
    look = f'`git -C "{project}" log --graph --oneline -20` shows what is there (先看看项目里有什么)'
    if not puts:
        return {"run_id": run_id, "applied": False, "in_project": (
            f"the project has the changes of run {run_id} already, and ccx did not write down how: merged by hand maybe, or somebody "
            f"made the same change (项目里已经有它的改动，不是 ccx 收的). {look}")}
    states = [(x, _merge_of(project, x)) for x in puts]
    x, state = next((s for s in states if s[1] == "in"), states[0])
    into, head = autonomy.shown(x["into"]) if x.get("into") else "the project", str(x.get("head") or "")[:12]
    along = ("" if who == run_id else f" with run {who}, which went on in the same copy and took it along" if who in later else
             f": that of run {who}, which this undo takes back too")
    why = f"the work of run {run_id} was put into {into}{along} (它的改动已经收进 {into} 了)"
    out = {"run_id": run_id, "applied": False, **({"into": x["into"]} if x.get("into") else {}), **({"merge": x["head"]} if state else {})}
    if state == "in":
        more = len([s for s in states if s[1] == "in"]) - 1
        out["in_project"] = why + ". `ccx undo` cannot take it out of there: `take_out` has the commands (ccx undo 撤不了项目里的，命令在 take_out)"
        if who in later:
            out["in_project"] += f"; they take out all that this merge brought, the work of run {who} too (会连同那一轮的一起撤掉)"
        if more:
            out["in_project"] += f"; it was put there {more + 1} times, and they take out only the last (收过不止一次，这里只撤最后一次)"
        out["take_out"] = autonomy.undo_text(project, x["into"], x["head"], x["from"])
    elif state == "out":
        out["in_project"] = (f"{why} as merge {head}, and its changes are not there any more: there is nothing left to take "
                             "out (后来已经撤掉了，没有要撤的)")
    elif state == "gone":
        out["in_project"] = (f"{why} as merge {head}, and that branch does not have this merge any more: look whether the "
                             f"changes are there some other way. {look}")
    else:
        out["in_project"] = f"{why}, and ccx cannot tell by which merge, so it gives no command to take it out (说不准是哪一次合并). {look}"
    return out


def refusal(p, run_id: str, apply: bool, wrong: bool = False) -> dict | None:
    """The answer of `ccx undo` when the work is in the project, else None."""
    if (out := in_project(p, run_id)) and apply:
        out["refused"] = f"not applied, nothing was changed: {out['in_project']}"
        if wrong:
            out["next"] = f"no verdict was recorded: `ccx verify {run_id} --ok 0` does that"
    return out


def undo(p, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *, authorize=None) -> dict:
    """See workspace.undo. An `apply` holds the merge lock of the project from the look on, so nothing lands meanwhile."""
    def go() -> dict:
        return (None if wrong and piece is not None else refusal(p, run_id, apply, wrong)) or workspace.undo(
            p, run_id, apply, wrong, piece, authorize=authorize)
    project = _copy_of(p, run_id)[0] if apply else None
    if project is None:
        return go()
    try:
        with landing.landing(p, project, f"ccx undo {run_id} --apply"):
            return go()
    except landing.Busy as e:
        return workspace.undo_busy(run_id, e)
