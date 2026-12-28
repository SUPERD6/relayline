"""`ccx undo` of a run whose work is in the project already. A run in a copy of its own (a ccx worktree) is taken back in that
copy, which takes nothing out of the project: so when its work was put there, it is taken out of the project instead
(ccx/takeout.py), or it is said why not, with the commands that do it, and nothing is changed. Every `ccx undo` goes through
here: the command, a grant and the page."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from . import autonomy, events, landing, ledger, named_worktree, notin, printed, queue as wq, untracked, workspace
from .gitpaths import canonical, worktree_repo
from .happened import UNDO_LISTS
from .jsonfile import read_json
from .stillthere import merge_tree, own_way, taken_out, tip_of

PUT = ("merged", "by_hand")
FILES_MAX = 20                  # named in an answer
NOT_HERE = "from here ccx does not touch the project, `ccx undo` in a terminal says whether it can (要在终端里打 `ccx undo` 来撤)"
PIECE = "`--piece` is for the run's own copy, out of the project goes the whole of it or nothing (只能整件撤，不能只撤一块)"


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
    return str(named_worktree.enclosing(Path(folder)) or "") if isinstance(folder, str) and folder else ""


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


def _same_copy(p, run: str, where: dict[str, str]) -> list[str]:
    """Compare the saved identities, not the checkout that happens to be there today."""
    def identity(i: str) -> dict:
        snap = notin.snapshot(p.runs / i)
        return snap if "named_worktree" in snap else _record(p, i)

    path = where.get(run)
    candidates = [i for i, x in where.items() if path and x == path and i != run]
    if not candidates:
        return []
    mine = identity(run)
    return [i for i in candidates if not named_worktree.separate(mine, identity(i))]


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
    """The times this run's work was put into the project, newest first, by its records: {into, head, from, ts} and `run`, whose
    records say so; a value that is not known left out."""
    d, out = p.runs / run, []
    for r in events.read(d)[0]:
        if r["kind"] == "accept" and isinstance(x := r.get("data"), dict) and x.get("result") in PUT:
            out.append({"into": x.get("into"), "head": x.get("head"), "from": x.get("was"), "ts": _time(r), "run": run})
    if (d / "merge.json").is_file():
        x = read_json(d / "merge.json")[0] or {}
        x = {k: x.get(k) for k in ("into", "head", "from", "ts")} | {"run": run}
        if not out or x.get("head"):
            out = [y for y in out if y["head"] != x.get("head")] + [x]           # the last one
    if not out and copy:
        try:
            rows = wq.load(worktree_repo(copy))["items"].values()
        except (OSError, wq.QueueUnreadable):
            rows = []
        for it in rows:                                                         # done again: the piece's first run has the records
            if it.get("merged") and run in (it.get("run"), it.get("latest_run"), it.get("verdict_run")):
                first = _put(p, "", it["run"]) if it.get("run") not in (None, run) else []
                began = _began(p, run)
                out += [x for x in reversed(first) if x.get("ts", began) >= began] if first else [{}]
    return [{k: v for k, v in x.items() if v and isinstance(v, (int, float) if k == "ts" else str)} for x in reversed(out)]


def recorded(p, run_id: str, where: dict[str, str], *, covered: bool = False, but: tuple = ()) -> tuple[str, list[dict], list[str]]:
    """What the records say of this run's work being put into the project: (the run that was put in: itself or a later one of
    the same copy, which took it along; the times, newest first, [] when none says so; the later runs). `where`: copies().
    `covered`: also the earlier ones that `ccx undo` of it takes back too, those in `but` not."""
    copy = where.get(run_id) or ""
    same = _same_copy(p, run_id, where)
    began, mine, back = {i: _began(p, i) for i in same}, _began(p, run_id), _taken_back(p, run_id, same) if copy else 0
    later = sorted((i for i in same if not began[i] or began[i] >= mine), key=began.get)
    group = notin.undo_group(p.runs / run_id)
    earlier = [i for i in same if i not in (*later, *but) and notin.undo_group(p.runs / i) == group] if covered else []
    for who in (run_id, *later, *earlier):
        if puts := [x for x in _put(p, copy, who) if not back or x.get("ts", 0) <= back]:     # what was put in after that
            return who, puts, [] if who == run_id else later                                  # did not have it any more
    return run_id, [], later


def _along(p, project: Path, run_id: str, where: dict[str, str], ts: float, merge: object) -> list[str]:
    """The other runs whose change this merge of `ts` brought in too: of the same copy, there by then and not taken back or
    put in before. Not one that found all it brought there already: a piece comes in as it ended, what a later one did does not."""
    same = _same_copy(p, run_id, where)
    out = []
    for i in same:
        rec, back = _record(p, i), _taken_back(p, i, [run_id, *(x for x in same if x != i)])
        if (_began(p, i) <= ts and not 0 < back <= ts and (not rec or rec.get("mode") == "write" and rec.get("kind") != "no_changes")
                and not any(x.get("ts", 0) < ts for x in _put(p, "", i))
                and not ((at := str(notin.snapshot(p.runs / i).get("began") or "").partition(" ")[0]) and merge
                         and _git(project, "merge-base", "--is-ancestor", f"{merge}^2", at)[0] == 0)):
            out.append(i)
    return sorted(out)


def _branches(project: Path, sha: str, copy: Path) -> list[str]:
    """The project's own branches that have this commit, not those of ccx's copies."""
    rc, out = _git(project, "for-each-ref", "--contains", sha, "--format=%(refname:short)", "refs/heads")
    theirs = _git(copy, "symbolic-ref", "--short", "-q", "HEAD")[1] if copy.is_dir() else None
    here = [x for x in out.splitlines() if x != theirs and not x.startswith("ccx/")] if rc == 0 else []
    return here or (["HEAD"] if _git(project, "merge-base", "--is-ancestor", sha, "HEAD")[0] == 0 else [])


def _changed(project: Path, a: object, b: object) -> dict[str, str]:
    """{file: the id of its text in `b`, zeros when it is gone} of what differs between two commits or trees."""
    rc, out = _git(project, "diff-tree", "-r", "-z", "--no-renames", str(a), str(b)) if a and b else (1, "")
    parts = out.split("\0") if rc == 0 else []
    return {name: m[3] for meta, name in zip(parts[::2], parts[1::2]) if len(m := meta.split()) == 5 and m[2] != m[3]}


def _left(project: Path, run_dir: Path) -> dict[str, str]:
    """{file: the id of its text, zeros when it is gone} as the run left what it changed, without what the project had like
    that before and the run only put back."""
    snap = notin.snapshot(run_dir)
    tree = snap["after"].get("tree") if isinstance(snap.get("after"), dict) else None
    ours = _changed(project, workspace.git_base(snap) if snap else None, tree)
    rc, fork = _git(project, "merge-base", str(snap.get("head")), "HEAD")
    if rc == 0:
        apart = _changed(project, fork, tree)
        ours = {n: x for n, x in ours.items() if n in apart}
    new = snap.get("end_blobs")
    return ours | ({n: x for n, x in new.items() if n not in (snap.get("untracked") or [])} if isinstance(new, dict) else {})


def _still_there(p, project: Path, runs: set[str]) -> list[str]:
    """The files that are in the project's folder now as one of these runs left them, whoever put them there: merged or copied
    by hand, say."""
    out = set()
    for ours in (_left(project, p.runs / i) for i in runs):
        has = untracked.blobs(project, sorted(ours)) if ours else {}
        out |= {n for n, x in ours.items() if has.get(n) == x or not x.strip("0") and not os.path.lexists(project / n)}
    return sorted(out)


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
    return "out" if merge_tree(project, ref, f"{head}^1", f"--merge-base={head}") == tip and not own_way(project, head, ref) else "in"


def _left_behind(p, project: Path, copy: Path, runs) -> str | None:
    """The branch an accept put it into and could not take it back from, when it is still there."""
    for i in runs:
        x = notin.last_try(p.runs / i)
        if x.get("result") == "rollback_failed" and isinstance(x.get("head"), str) and _branches(project, x["head"], copy):
            return str(x.get("into") or "the project")
    return None


def _same_job(p, run_id: str, others) -> bool:
    if not others:
        return True
    job = ledger.job_of(p.runs / run_id)
    return job is not None and all(ledger.job_of(p.runs / i) == job for i in others)


def look(p, run_id: str, but: tuple = ()) -> tuple[dict | None, dict | None]:
    """What stands against taking this run back in its own copy: by the records, its work was put into the project. (None, None)
    when they do not say so, or when it worked in the project itself. Else (what to say, {root, x, runs, new}): `x` the merge to
    take out, when ccx can (`undo` asks takeout.plan about the rest), or taken out already with the commit `new`."""
    where = copies(p)
    if not (copy := where.get(run_id)):
        return None, None
    project, top = worktree_repo(copy), Path(copy)
    who, puts, later = recorded(p, run_id, where, covered=True, but=but)
    log = f'`git -C {printed.folder(project)} log --graph --oneline -20 --branches` shows what is there (先看看项目里有什么)'
    out = {"run_id": run_id, "applied": False}
    if not puts:
        into = _left_behind(p, project, top, (run_id, *later))
        return ({**out, "in_project": (
            f"an accept put the work of run {run_id} into {autonomy.shown(into)} and could not take it back out "
            f"(收的时候合进去了，没退干净): `ccx q accept` says what to do about it. {log}")} if into else None), None
    done = {}
    for n, x in enumerate(puts):
        gone = taken_out(p, project, [x["run"]], tip_of(project, x["into"])) if x.get("into") else None
        if gone and gone["merge"] and x.get("head") in (None, gone["merge"]):
            puts[n], done[gone["merge"]] = {**x, "head": gone["merge"]}, gone["commit"]
    states = [(x, "out" if x.get("head") in done else _merge_of(project, x)) for x in puts]
    x, state = next((s for s in states if s[1] == "in"), next((s for s in states if s[0].get("head") in done), states[0]))
    mine = who in (run_id, *later)
    if not mine and state == "out":                          # an earlier run's, which is not there any more: another one's?
        return look(p, run_id, (*but, who))
    others = _along(p, project, run_id if mine else who, where, x.get("ts") or float("inf"), x.get("head"))
    group = sorted({run_id, x["run"], *others}) if x.get("run") and _same_job(p, run_id, others) else None
    into, head = autonomy.shown(x["into"]) if x.get("into") else "the project", str(x.get("head") or "")[:12]
    if mine:
        along = "" if who == run_id else f" with run {who}, which went on in the same copy and took it along"
        why = f"the work of run {run_id} was put into {into}{along} (它的改动已经收进 {into} 了)"
    else:
        why = (f"the work of run {who}, which an undo of run {run_id} takes back too, was put into {into} "
               f"({who} 的改动已经收进 {into} 了，撤 {run_id} 会连它一起撤)")
    out |= {**({"into": x["into"]} if x.get("into") else {}), **({"merge": x["head"]} if state else {})}
    if state == "in":
        n = _git(project, "rev-list", "--count", f"{x['head']}^1..{x['head']}^2")[1]
        out["take_out"] = autonomy.undo_text(project, x["into"], x["head"], x["from"])
        out["in_project"], brings = why, (
            f"all that this merge brought, {n} commit(s)" + (f", with the work of {', '.join(others)}" if others else "")
            + f" (会把这次合并带进来的全撤掉{'，连同 ' + '、'.join(others) if others else ''})")
        if (more := len([s for s in states if s[1] == "in"])) > 1:
            no = f"it was put there {more} times, and they take out only the last (收过不止一次，命令只撤最后一次)"
        elif not mine:
            no = (f"run {run_id} itself was not put there. `ccx undo {who} --apply` takes that out, and then `ccx undo {run_id}` "
                  f"is about the copy ({run_id} 自己没收进去；要撤的是 {who} 就写它的编号)")
        elif not group:
            no = "that merge brought the work of another job too (那次合并还带进了别的活)"
        elif top.is_dir() and _git(top, "merge-base", "--is-ancestor", f"{x['head']}^2", "HEAD")[0]:
            no = "what it brought is not the work in this run's copy as it is now (和它副本里的对不上)"
        else:
            return {**out, "brings": brings}, {"root": project, "x": x, "runs": group}
        return _by_hand(out, brings, no), None
    if state == "out" and (new := done.get(x.get("head"))):
        out["in_project"] = f"{why} as merge {head}, and taken out again with commit {new[:12]} (已经从项目里撤掉过了); the run's own copy stays as it is"
        return out, {"root": project, "x": x, "runs": group or [run_id, x["run"]], "new": new}
    if state == "out":
        out["in_project"] = (f"{why} as merge {head}, and its changes are not there any more: there is nothing left to take "
                             "out (后来已经撤掉了，没有要撤的)")
    elif state == "gone":
        out["in_project"] = (f"{why} as merge {head}, and that branch does not have this merge any more: look whether the "
                             f"changes are there some other way. {log}")
    else:
        out["in_project"] = f"{why}, and ccx cannot tell by which merge, so it gives no command to take it out (说不准是哪一次合并). {log}"
    return out, None


def _by_hand(out: dict, brings: str, why: str) -> dict:
    return {**out, "in_project": f"{out['in_project']}. Nothing was taken out: {why}. `take_out` has the commands that take out "
                                 f"{brings} by hand (ccx 没有撤；要手动撤，命令在 take_out)"}


def refusal(p, run_id: str, apply: bool, wrong: bool = False, *, here: str | None = None) -> dict | None:
    """The answer of `ccx undo` when the work was put into the project, else None (see look). `here`: why it is not taken out
    of the project from here, or None: then it is, when it can be."""
    record, snap = _record(p, run_id), notin.snapshot(p.runs / run_id)
    if not snap and record.get("automatic_copy") and "named_worktree" not in record and _put(p, "", run_id):
        # Only this run's own merge receipt, never an inference from a sibling or the queue. Without the
        # snapshot there is no plan, even for an unprotected branch or a previously interrupted undo.
        named_worktree.require(record)
        out = {"run_id": run_id, "applied": False, "in_project": (
            "This run has a record of a merge into the project, but the undo snapshot is missing or unreadable. "
            "Check the project history by hand (有合并记录，但撤销快照丢失或损坏，请手动核对项目历史)")}
        go = None
    else:
        named_worktree.require_undo(record, snap, project_only=True)
        out, go = look(p, run_id)
    if not out:
        return None
    from . import takeout                                   # here: it loads all that `ccx q accept` needs
    if go and go.get("new"):
        if apply and not here:                              # a cut-off may have come before this was written down
            out |= takeout.write_down(p, go["root"], run_id, go["runs"], go["x"], go["new"])
    elif go:
        brings = out.pop("brings")
        todo, no = (None, here) if here else takeout.plan(p, go["root"], go["x"])
        if todo and apply:
            return takeout.take_out(p, go["root"], run_id, go["x"], todo, go["runs"], wrong)
        out = ({**out, **takeout.said_files(todo), "in_project": (
            f"{out['in_project']}. `ccx undo {run_id} --apply` takes it out of there with one new commit: {brings}. The copy "
            "stays as it is (加 --apply 就从项目里撤掉，多一个提交，历史不改)")} if todo else _by_hand(out, brings, no))
    if apply:
        out["refused"] = f"not applied, nothing was changed: {out['in_project']}"
        if wrong:
            out["next"] = f"no verdict was recorded: `ccx verify {run_id} --ok 0` does that"
    return out


def _copy_of(p, run_id: str) -> str:
    return _copy(notin.snapshot(p.runs / run_id).get("repo") or _record(p, run_id).get("cwd"))


def said_whole(plan: dict) -> dict:
    """This plan of an undo with what git ignores and would stay among the lines that a page's confirm box shows (#1222). What a
    page asked about is compared with what comes later in this form only."""
    ignored = plan.get("left_ignored")
    return {**plan, "not_checked": ". ".join(filter(None, (plan.get("not_checked"), workspace.ignored_left(ignored))))} if ignored else plan


def _said(p, run_id: str, copy: str, out: dict) -> dict:
    """The answer of an undo in a copy: that only the copy is put back, and which of the files the project has."""
    group = notin.undo_group(p.runs / run_id)
    runs = {run_id, *(out.get("also_undone") or []), *(d.name for d in p.runs.iterdir() if notin.undo_group(d) == group)}
    out["only_its_copy"] = (f"this is about the run's own copy, {copy}: nothing in the project is touched "
                            "(只动它自己的副本，项目里的不碰)")
    if some := _still_there(p, worktree_repo(copy), runs):
        more = f" and {len(some) - FILES_MAX} more" if len(some) > FILES_MAX else ""
        out |= {"still_in_project": some[:FILES_MAX], "still_in_project_note": (
            f"the project has these files as the run left them, whoever put them there, and they stay (项目里这几个文件和它改完的"
            f"一样，不会被撤): {', '.join(some[:FILES_MAX])}{more}")}
    if page := sorted(i for i in runs if notin.taken_in(p.runs / i) in ("in", "unclear")):          # changed since, maybe
        said = (f"what the chat page moved into the project folder of the work of {', '.join(page)} is not touched here: that page "
                "says how it stands, and whether it can still take it out (聊天页搬进项目的那些，这里不碰；现在怎么样、还能不能撤，看聊天页)")
        out["still_in_project_note"] = "; ".join(filter(None, (out.get("still_in_project_note"), said)))
    return out


def preview(p, run_id: str, **args) -> dict:
    """What a grant to undo this run would do."""
    out = refusal(p, run_id, True, here=NOT_HERE) or workspace._undo(p, run_id, grant_preview=True, **args)
    return _said(p, run_id, copy, out) if not out.get("in_project") and (copy := _copy_of(p, run_id)) else out


def undo(p, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *, authorize=None) -> dict:
    """See workspace.undo. An `apply` holds the merge lock of the project from the look on, so nothing lands meanwhile."""
    copy, verdict_only = _copy_of(p, run_id), wrong and piece is not None

    def go() -> dict:
        here = PIECE if piece is not None else NOT_HERE if authorize else None
        if not verdict_only and (there := refusal(p, run_id, apply, wrong, here=here)):
            return there
        out = workspace.undo(p, run_id, apply, wrong, piece, authorize=authorize)
        return _said(p, run_id, copy, out) if copy and not verdict_only and isinstance(out, dict) else out
    if not (copy and apply):
        return go()
    try:
        with landing.landing(p, worktree_repo(copy), f"ccx undo {run_id} --apply"):
            return go()
    except landing.Busy as e:
        return workspace.undo_busy(run_id, e)
