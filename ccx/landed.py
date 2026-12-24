"""`ccx undo` of a run whose work is in the project already. A run in a copy of its own (a ccx worktree) is taken back in that
copy, which takes nothing out of the project: so when its work was put there, that is said, with the command that takes it
out, and nothing is changed. Every `ccx undo` goes through here: the command, a grant and the page."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import autonomy, events, landing, ledger, notin, queue as wq, workspace
from .gitpaths import canonical, worktree_repo
from .happened import UNDO_LISTS
from .jsonfile import read_json
from .stillthere import merge_tree

PUT = ("merged", "by_hand")
COMMITS_MAX = 100               # of a copy, looked through for the run's change when no record says that it was put in
MADE_HERE = re.compile(r"commit|cherry-pick|revert|am\b|rebase.*\((?!start|finish)|.*: Merge made")      # in git's log of a copy


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    try:
        return autonomy._git(cwd, *args)
    except OSError as e:                                    # the project's folder is gone
        return 128, str(e)


def _record(p, run: str) -> dict:
    rec = ledger.look_record(p.runs / run / "run.json", 0)[0]
    return rec if isinstance(rec, dict) else {}


def _time(row: dict) -> float:
    try:
        return datetime.fromisoformat(str(row["at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return 0


def _began(p, run: str) -> float:
    """When the run began; by its record, and when that cannot be read by the first line of its events.jsonl. 0: not known."""
    ts = _record(p, run).get("ts")
    return ts if isinstance(ts, (int, float)) else _time(next(iter(events.read(p.runs / run)[0]), {}))


def _copy(folder: object) -> str:
    """The top folder of the ccx worktree this folder is (in); "" when it is in none."""
    if not isinstance(folder, str) or not folder or not (project := worktree_repo(folder)):
        return ""
    at = canonical(folder)
    while worktree_repo(at.parent) == project:
        at = at.parent
    return str(at)


def copies(p) -> dict[str, str]:
    """{run: the copy of its own it worked in, "" for one that worked in the project itself}, for every run that says where
    it worked: by its undo.json or run.json, else by the branch that its merge.json names."""
    out, rest = {}, []
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        if folder := notin.snapshot(d).get("repo") or _record(p, d.name).get("cwd"):
            out[d.name] = _copy(folder)
        elif (d / "merge.json").is_file():
            rest.append(d)
    names = {(canonical(worktree_repo(x)), f"ccx/{Path(x).name}"): x for x in set(out.values()) if x} if rest else {}
    for d in rest:
        x = read_json(d / "merge.json")[0] or {}
        if isinstance(x.get("repo"), str) and (at := names.get((canonical(x["repo"]), x.get("branch")))):
            out[d.name] = at
    return out


def _taken_back(p, run: str, same: list[str]) -> float:
    """When `ccx undo` took all of this run back in the copy, by itself or with another run of its chain; 0 when it did not."""
    group, began, out = notin.undo_group(p.runs / run), _began(p, run), 0
    for i in (run, *(x for x in same if notin.undo_group(p.runs / x) == group)):
        done = notin.undone(p.runs / i) or {}
        ts = done.get("ts")
        if isinstance(ts, (int, float)) and ts > began and not any(done.get(k) for k in UNDO_LISTS):
            out = max(out, ts)
    return out


def _put(p, copy: str, run: str) -> list[dict]:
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
    if not out and copy:
        try:
            rows = wq.load(worktree_repo(copy))["items"].values()
        except (OSError, wq.QueueUnreadable):
            rows = []
        out = [{} for it in rows if it.get("merged") and run in (it.get("run"), it.get("latest_run"), it.get("verdict_run"))]
    return [{k: v for k, v in x.items() if v and isinstance(v, (int, float) if k == "ts" else str)} for x in reversed(out)]


def recorded(p, run_id: str, where: dict[str, str], *, covered: bool = False) -> tuple[str, list[dict], list[str]]:
    """What the records say of this run's work being put into the project: (the run that was put in: itself or a later one of
    the same copy, which took it along; the times, newest first, [] when none says so; the later runs). `where`: copies().
    `covered`: also the earlier ones that `ccx undo` of it takes back too."""
    copy = where.get(run_id) or ""
    if own := _put(p, copy, run_id):
        return run_id, own, []
    same = [i for i, x in where.items() if copy and x == copy and i != run_id]
    if not same:
        return run_id, [], []
    began, mine, back = {i: _began(p, i) for i in same}, _began(p, run_id), _taken_back(p, run_id, same)
    later = sorted((i for i in same if not began[i] or began[i] >= mine), key=began.get)
    group = notin.undo_group(p.runs / run_id)
    earlier = [i for i in same if i not in later and notin.undo_group(p.runs / i) == group] if covered else []
    for who in (*later, *earlier):
        if puts := [x for x in _put(p, copy, who) if not back or x.get("ts", 0) <= back]:     # what was put in after that
            return who, puts, later                                                           # did not have it any more
    return run_id, [], later


def _along(p, run_id: str, where: dict[str, str], ts: float) -> list[str]:
    """The other runs whose change the merge of `ts` brought in too: of the same copy, there by then and not taken back or
    put in before."""
    same = [i for i, x in where.items() if x == where.get(run_id) and i != run_id]
    out = []
    for i in same:
        rec, back = _record(p, i), _taken_back(p, i, [x for x in where if where[x] == where[i] and x != i])
        if (_began(p, i) <= ts and not 0 < back <= ts and (not rec or rec.get("mode") == "write" and rec.get("kind") != "no_changes")
                and not any(x.get("ts", 0) < ts for x in _put(p, "", i))):
            out.append(i)
    return sorted(out)


def _branches(project: Path, sha: str, copy: Path) -> list[str]:
    """The project's own branches that have this commit, not those of ccx's copies."""
    rc, out = _git(project, "for-each-ref", "--contains", sha, "--format=%(refname:short)", "refs/heads")
    theirs = _git(copy, "symbolic-ref", "--short", "-q", "HEAD")[1] if copy.is_dir() else None
    here = [x for x in out.splitlines() if x != theirs and not x.startswith("ccx/")] if rc == 0 else []
    return here or (["HEAD"] if _git(project, "merge-base", "--is-ancestor", sha, "HEAD")[0] == 0 else [])


def _changed(project: Path, a: object, b: object) -> dict[str, str]:
    """{file: its mode and id in `b`, zeros when it is gone} of what differs between two commits or trees."""
    rc, out = _git(project, "diff-tree", "-r", "-z", "--no-renames", str(a), str(b)) if a and b else (1, "")
    parts = out.split("\0") if rc == 0 else []
    return {name: f"{m[1]} {m[3]}" for meta, name in zip(parts[::2], parts[1::2]) if len(m := meta.split()) == 5}


def _same(project: Path, files: dict[str, str], commit: str) -> list[str]:
    """Those of `files` ({file: mode and id, or the id alone}) that are like that in the commit."""
    rc, out = _git(project, "ls-tree", "-r", "-z", commit) if files else (1, "")
    has = {n: m.split() for m, _, n in (x.partition("\t") for x in out.split("\0")) if n}
    return [n for n, x in files.items() if rc == 0 and (
        [y.strip("0") for y in x.split()] == ["", ""] if n not in has else x in (has[n][2], f"{has[n][0]} {has[n][2]}"))]


def _committed_here(project: Path, copy: Path) -> set[str] | None:
    """The commits made in the copy, by git's own log of it: not the project's, which a `git merge` or a reset brought. None
    when there is no such log."""
    rc, out = _git(copy, "log", "-g", "--format=%H %gs", "HEAD") if copy.is_dir() else \
        _git(project, "log", "-g", "--format=%H %gs", f"refs/heads/ccx/{copy.name}")
    return {x.split()[0] for x in out.splitlines() if MADE_HERE.match(x.partition(" ")[2])} if rc == 0 and out else None


def _by_git(p, project: Path, copy: Path, run_id: str) -> tuple[list[str], list[str]]:
    """What git shows of this run's change being in the project, though no record says so (merged by hand, say): (the branches
    that have it, []), or ([], the files that are there as the run left them, when only some of them are). A commit counts
    that was made in the copy during the run, or one with all of its files as it left them; so does their text, for a squash."""
    snap = notin.snapshot(p.runs / run_id)
    after = snap.get("after") if isinstance(snap.get("after"), dict) else {}
    start, end, base = snap.get("head"), after.get("head"), workspace.git_base(snap) if snap else None
    rc, tip = _git(copy, "rev-parse", "HEAD") if copy.is_dir() else _git(project, "rev-parse", "-q", "--verify", f"refs/heads/ccx/{copy.name}")
    began, here = int(_began(p, notin.undo_group(p.runs / run_id))), _committed_here(project, copy)
    before = _changed(project, after.get("tree"), base)         # its files as they were when it began

    def commits(a: object, b: object, since: int = 0) -> list[str]:
        rc, out = _git(project, "rev-list", "--timestamp", f"--max-count={COMMITS_MAX}", f"{a}..{b}") if a and b else (1, "")
        return [x.split()[1] for x in reversed(out.splitlines()) if int(x.split()[0]) >= since] if rc == 0 else []

    def have(sha: str) -> list[str]:                            # not a branch where all of it was reverted
        return [b for b in _branches(project, sha, copy) if not before or len(_same(project, before, b)) < len(before)]
    made = [x for x in commits(start, end or (tip if rc == 0 else None), began) if here is None or x in here]
    for sha in made:
        if has := have(sha):
            return has, []
    ours = _changed(project, base, after.get("tree"))           # what it left without a commit: without what it only put back
    if not made:                                                # to the last commit, or took over from the project
        left = _changed(project, end, after.get("tree"))
        ours = {n: x for n, x in ours.items() if left.get(n) == x}
    rc_, fork = _git(project, "merge-base", str(start), "HEAD")
    if rc_ == 0:                                                # and without what the project had like that all along
        apart = _changed(project, fork, after.get("tree"))
        ours = {n: x for n, x in ours.items() if n in apart}
    new = snap.get("end_blobs")
    ours |= {n: x for n, x in new.items() if n not in (snap.get("untracked") or [])} if isinstance(new, dict) else {}
    for sha in commits(end, tip if rc == 0 else None) if ours else ():
        if len(_same(project, ours, sha)) == len(ours):
            if has := have(sha):
                return has, []
            break
    there = _same(project, ours, "HEAD")
    return (["HEAD"], []) if ours and len(there) == len(ours) else ([], there)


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


def _left_behind(p, project: Path, copy: Path, runs) -> str | None:
    """The branch an accept put it into and could not take it back from, when it is still there."""
    for i in runs:
        x = notin.last_try(p.runs / i)
        if x.get("result") == "rollback_failed" and isinstance(x.get("head"), str) and _branches(project, x["head"], copy):
            return str(x.get("into") or "the project")
    return None


def look(p, run_id: str) -> tuple[dict | None, list[str]]:
    """(what stands against taking this run back in its own copy: its work was put into the project; None when it was not, or
    when it worked in the project itself; else the files that the project has as the run left them)."""
    where = copies(p)
    if not (copy := where.get(run_id)):
        return None, []
    project, top = worktree_repo(copy), Path(copy)
    who, puts, later = recorded(p, run_id, where, covered=True)
    log = f'`git -C "{project}" log --graph --oneline -20 --branches` shows what is there (先看看项目里有什么)'
    out = {"run_id": run_id, "applied": False}
    if not puts:
        if into := _left_behind(p, project, top, (run_id, *later)):
            return {**out, "in_project": (
                f"an accept put the work of run {run_id} into {autonomy.shown(into)} and could not take it back out "
                f"(收的时候合进去了，没退干净): `ccx q accept` says what to do about it. {log}")}, []
        has, some = _by_git(p, project, top, run_id)
        if not has:
            return None, some
        names = "what the project has checked out" if has == ["HEAD"] else ", ".join(autonomy.shown(x) for x in has[:5])
        return {**out, "in_project": (
            f"{names} has the changes of run {run_id} already, and ccx has no record of putting them there: merged by hand, an "
            f"accept that was cut off, or somebody made the same change (项目里已经有它的改动，没有 ccx 收下的记录). {log}")}, []
    states = [(x, _merge_of(project, x)) for x in puts]
    x, state = next((s for s in states if s[1] == "in"), states[0])
    into, head = autonomy.shown(x["into"]) if x.get("into") else "the project", str(x.get("head") or "")[:12]
    if who in (run_id, *later):
        along = "" if who == run_id else f" with run {who}, which went on in the same copy and took it along"
        why = f"the work of run {run_id} was put into {into}{along} (它的改动已经收进 {into} 了)"
    else:
        why = (f"the work of run {who}, which an undo of run {run_id} takes back too, was put into {into} "
               f"({who} 的改动已经收进 {into} 了，撤 {run_id} 会连它一起撤)")
    out |= {**({"into": x["into"]} if x.get("into") else {}), **({"merge": x["head"]} if state else {})}
    if state == "in":
        more = len([s for s in states if s[1] == "in"]) - 1
        others = _along(p, run_id, where, x.get("ts") or float("inf"))
        n = _git(project, "rev-list", "--count", f"{x['head']}^1..{x['head']}^2")[1]
        out["in_project"] = (
            f"{why}. `ccx undo` cannot take it out of there; `take_out` has the commands that take out all that this merge "
            f"brought, {n} commit(s)" + (f", with the work of {', '.join(others)}" if others else "")
            + (f" (ccx undo 撤不了项目里的，命令在 take_out；会把这次合并带进来的全撤掉{'，连同 ' + '、'.join(others) if others else ''})"))
        if more:
            out["in_project"] += f"; it was put there {more + 1} times, and they take out only the last (收过不止一次，这里只撤最后一次)"
        out["take_out"] = autonomy.undo_text(project, x["into"], x["head"], x["from"])
    elif state == "out":
        out["in_project"] = (f"{why} as merge {head}, and its changes are not there any more: there is nothing left to take "
                             "out (后来已经撤掉了，没有要撤的)")
    elif state == "gone":
        out["in_project"] = (f"{why} as merge {head}, and that branch does not have this merge any more: look whether the "
                             f"changes are there some other way. {log}")
    else:
        out["in_project"] = f"{why}, and ccx cannot tell by which merge, so it gives no command to take it out (说不准是哪一次合并). {log}"
    return out, []


def refusal(p, run_id: str, apply: bool, wrong: bool = False) -> tuple[dict | None, list[str]]:
    """The answer of `ccx undo` when the work is in the project, else (None, see look)."""
    out, some = look(p, run_id)
    if out and apply:
        out["refused"] = f"not applied, nothing was changed: {out['in_project']}"
        if wrong:
            out["next"] = f"no verdict was recorded: `ccx verify {run_id} --ok 0` does that"
    return out, some


def undo(p, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *, authorize=None) -> dict:
    """See workspace.undo. An `apply` holds the merge lock of the project from the look on, so nothing lands meanwhile."""
    def go() -> dict:
        there, some = (None, []) if wrong and piece is not None else refusal(p, run_id, apply, wrong)
        if there:
            return there
        out = workspace.undo(p, run_id, apply, wrong, piece, authorize=authorize)
        return {**out, "still_in_project": some[:20], "still_in_project_note": (
            "the project has these files as this run left them; only the copy is put back (项目里这几个文件和它改完的一样，这里只退副本)")
            } if some and isinstance(out, dict) else out
    folder = notin.snapshot(p.runs / run_id).get("repo") or _record(p, run_id).get("cwd") if apply else None
    if not (copy := _copy(folder)):
        return go()
    try:
        with landing.landing(p, worktree_repo(copy), f"ccx undo {run_id} --apply"):
            return go()
    except landing.Busy as e:
        return workspace.undo_busy(run_id, e)
