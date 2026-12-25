"""Taking the work of a run out of the project again, for `ccx undo`: one new commit on the branch that `ccx q accept` (or
`ccx autonomy merge`) put it into, which takes back what that merge brought and nothing else. It is worked out beside the
project (`git merge-tree`) and put on with a merge that can only go forward, so the branch has all of it or none; no
history is rewritten and nothing is pushed. ccx/landed.py says what was put in; here is whether and how it goes out."""
from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

from . import accept, autonomy, events, folderhold, happened, lead, ledger, queue as wq, unfinished, waitlist
from .config import load_config
from .gitpaths import canonical
from .jsonfile import read_json
from .stillthere import few, names, own_runs, own_way
from .untracked import undo_path

FILES_MAX = 200                 # in an answer
GOING = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")


def _git(root: Path, *args: str) -> tuple[int, str]:
    return autonomy._git(root, *args)


def _dirty(root: Path) -> list[str] | None:
    """The files git looks after that have changes which are not committed; None when git cannot tell."""
    out: set[str] = set()
    for how in ((), ("--cached",)):
        rc, rows = _git(root, "diff", "--name-only", "-z", "--no-renames", *how, "HEAD")
        if rc:
            return None
        out |= {x for x in rows.split("\0") if x}
    return sorted(out)


def _new_files(root: Path, tip: str, new: str) -> list[str]:
    """The files on disk that the new commit has and the one before it has not."""
    return sorted(x for x in names(root, "diff-tree", "-r", "--name-only", "--diff-filter=A", tip, new)
                  if os.path.lexists(undo_path(root / x)))


def _put_back(root: Path, changed: list[str], more: list[str]) -> str:
    """How to have the project as it was before git stopped. `more`: files it wrote that it does not look after yet."""
    more = [x for x in more if x not in changed]
    return "; ".join([
        *([f"`git -C \"{root}\" restore --source=HEAD --staged --worktree -- FILE` for each of them puts them back, when you changed "
           f"nothing in them yourself (一个个放回去；要是你自己也改过就先别放): {few(changed)}"] if changed else []),
        *([f"these are new and not in git, delete them when they are not yours (多出来的，不是你自己的就删掉): {few(more)}"] if more else [])])


def _half(p, root: Path, x: dict, changed: list[str]) -> str | None:
    """What an earlier `ccx undo` that was cut off while git wrote the files left, and what to do; None when nothing says so."""
    noted = (read_json(p.runs / x["run"] / "merge.json")[0] or {}).get("taken_out")
    new = noted.get("commit") if isinstance(noted, dict) else None
    if not isinstance(new, str) or _git(root, "rev-parse", "-q", "--verify", f"{new}^1") != _git(root, "rev-parse", "HEAD") or (
            not set(changed) <= names(root, "diff-tree", "-r", "--name-only", "HEAD", new)):
        return None
    more = [i for i in _new_files(root, "HEAD", new) if i not in (noted.get("there") or ())]
    return ("an earlier `ccx undo` was cut off while git wrote the files, and the branch does not have it (上次撤到一半断了，分支没动，"
            f"但有文件改了一半): {_put_back(root, changed, more)}; then `ccx undo` again") if changed or more else None


def _in_the_way(p, root: Path, x: dict, queues: list[Path]) -> str | None:
    """Why nothing may be put on the branch now, whatever it is."""
    ref, on = f"refs/heads/{x['into']}", _git(root, "symbolic-ref", "-q", "HEAD")[1]
    name = autonomy.shown(x["into"])
    if accept.rebasing(root, ref) or any(_git(root, "rev-parse", "-q", "--verify", i)[0] == 0 for i in GOING):
        return "a merge or rebase is under way in the project: end it first (项目里有一次合并或变基没做完)"
    if on != ref:
        at = autonomy.shown(on.removeprefix("refs/heads/")) if on else "no branch"
        return f"the project is on {at} now, not on {name}: switch to it first (项目现在不在 {name} 上)"
    if autonomy.protected(root, x["into"], autonomy.settings(load_config(p))["protected"]):
        return f"{name} is protected, ccx does not take work out of it from the command line ({name} 受保护，命令行不撤)"
    dirty = _dirty(root)
    if dirty is not None and (half := _half(p, root, x, dirty)):
        return half
    if dirty is None or dirty:
        return ("the project has changes that are not committed, and nothing was touched: commit them first (项目里有没提交的改动)"
                + (f": {few(dirty)}" if dirty else ""))
    for folder in queues:
        q = wq.load(folder)
        if cut := unfinished.look(p, folder, accept._top(folder), unfinished.items_by_record(p, folder, q["items"]), ref,
                                  clear=False, own=folder)[0]:
            return f"an accept into {name} was cut off and is to be settled first: {cut['why']}"
        if i := accept.writer_here(p, q, folder):
            return f"{i} is writing in the project folder right now: undo after it has finished"
    return folderhold.at_work(p, root, doubts=False)


def _queues(p, root: Path, x: dict) -> list[Path]:
    """The folders whose queue may have the piece: the project may be a folder of a bigger repository, with its own. One that was
    renamed is not made anew."""
    own = (read_json(p.runs / x["run"] / "merge.json")[0] or {}).get("repo")
    return [*([root] if root.is_dir() else []), *([Path(own)] if isinstance(own, str) and Path(own).is_dir() and canonical(own) != canonical(root) else [])]


def plan(p, root: Path, x: dict) -> tuple[dict | None, str]:
    """({tip, tree, files}, ""): what the branch would be without what the merge x["head"] brought, or (None, why not)."""
    head, (row, bad) = x["head"], read_json(p.runs / x["run"] / "merge.json")
    if not row:
        return None, (f"the record of the merge ({x['run']}/merge.json) {'cannot be read' if bad else 'is gone'}, so it could not be "
                      "written down (那次合并的记录没了或坏了)")
    if why := _in_the_way(p, root, x, _queues(p, root, x)):
        return None, why
    rc, raw = _git(root, "diff-tree", "-r", "-z", "--no-renames", f"{head}^1", head)
    if rc or any("160000" in x.split()[:2] or x.startswith(":160000") for x in raw.split("\0")[::2]):
        return None, "it changed a submodule, which ccx does not take back (改到了子模块)"
    tip = _git(root, "rev-parse", "HEAD")[1]
    if own := own_way(root, head, tip):
        return None, ("these files were changed since and git merges them in a way of their own (`merge=` in .gitattributes), which "
                      f"may leave some of it in (这些文件后来改过，又设了自己的合并方式，怕撤不干净): {few(own)}")
    rc, out = _git(root, "-c", "core.quotepath=false", "merge-tree", "--write-tree", "--name-only", "--no-messages",
                   f"--merge-base={head}", tip, f"{head}^1")
    tree, *files = out.splitlines() or [""]
    if rc == 1:
        return None, ("the same places were changed since, and nothing was touched (后来又改过同样的地方，什么也没动): "
                      + few(set(files)))
    if rc or not tree:
        return None, "this git cannot work it out, it takes git 2.40 or newer (git 版本太旧)"
    changed = _git(root, "-c", "core.quotepath=false", "diff-tree", "-r", "--name-only", "--no-renames", tip, tree)[1].splitlines()
    return {"tip": tip, "tree": tree, "files": changed}, ""


def _left(root: Path, tip: str, new: str) -> list[str]:
    """The files that are not on disk as the new commit has them: git goes on when one cannot be deleted (Windows: another
    program has it open)."""
    gone, now = (names(root, "diff-tree", "-r", "--name-only", f"--diff-filter={x}", tip, new) for x in "DA")
    other = {x.casefold() for x in now}                       # a.txt for A.txt, where the disk takes them for one
    return sorted({x for x in gone if x.casefold() not in other and os.path.lexists(at := undo_path(root / x))
                   and (os.path.islink(at) or not os.path.isdir(at))} | set(_dirty(root) or ()))


def do(p, root: Path, run_id: str, x: dict, todo: dict) -> tuple[str | None, str]:
    """Put it on. -> (the new commit, ""), or (None, why not, and what became of the project). x["run"]: the run whose records
    name the merge. What is about to be done is written into its merge.json first, so that a cut-off here is told rightly."""
    nothing, tip = "not applied, nothing was changed: ", todo["tip"]
    row = read_json(p.runs / x["run"] / "merge.json")[0] or {}
    sign = ["-S"] if _git(root, "config", "--type=bool", "commit.gpgsign")[1] == "true" else []
    rc, new = _git(root, *autonomy._ident(root), "commit-tree", *sign, todo["tree"], "-p", tip, "-m",
                   f"Take out the work of ccx run {run_id}\n\nThis reverts merge {x['head']}, by `ccx undo {run_id}`.")
    if rc:
        return None, f"{nothing}git could not make the commit: {new[-300:]}"
    were = _new_files(root, tip, new)                           # the person's own, then git does not go on
    try:
        autonomy.keep_merge(p, x["run"], {**row, "taken_out": {
            "commit": new, "merge": x["head"], "into": x["into"], "ts": time.time(),
            **({"there": were} if were else {}), **lead.behind()}})
    except OSError as e:
        return None, f"{nothing}it could not be written down first: {e}"
    if autonomy.project_moved(root, x["into"], tip):
        with contextlib.suppress(OSError):
            autonomy.keep_merge(p, x["run"], row)
        return None, f"{nothing}the project was changed just then, try again (项目刚好有变动，再试一次)"
    said = _git(root, "merge", "--ff-only", "--no-overwrite-ignore", new)[1]
    if _git(root, "merge-base", "--is-ancestor", new, f"refs/heads/{x['into']}")[0] == 0:
        return new, ""
    on = _git(root, "for-each-ref", "--contains", new, "--format=%(refname:short)", "refs/heads")[1].splitlines()
    on = [autonomy.shown(i) for i in on] or (["no branch"] if _git(root, "rev-parse", "HEAD")[1] == new else [])
    changed, more = _dirty(root), [i for i in _new_files(root, tip, new) if i not in were]
    if on or not (changed or more):                             # else the next `ccx undo` goes by it
        with contextlib.suppress(OSError):
            autonomy.keep_merge(p, x["run"], row)
    if on:
        return None, (f"not applied: the project was switched to {on[0]} just then, and git put the commit {new[:12]} there, "
                      f"{autonomy.shown(x['into'])} was not changed (刚好切了分支，提交落到了别的地方): `git -C \"{root}\" "
                      "reset --keep ORIG_HEAD` takes it off again when nothing came after it")
    if changed or more:
        return None, (f"not applied: git stopped on the way, the branch was not changed but these files were (git 做到一半停了，分支没动，"
                      f"但有文件已经改了): {_put_back(root, changed or [], more)}. git said: {said[-300:]}")
    if changed is None:
        return None, (f"not applied, the branch was not changed; git does not tell whether files were, look with `git status` "
                      f"(分支没动，文件动没动看不出来): {said[-300:]}")
    return None, f"{nothing}git did not put it on (什么也没动): {said[-300:]}"


def _wait_no_more(p, runs: list[str]) -> list[str]:
    """The later runs in the same copy that waited for a usage limit to go on by themselves (docs/go-on.md): not any more,
    it would be with what was just taken out, and nobody would be there."""
    def copy(rid):
        rec = ledger.look_record(p.runs / rid / "run.json")[0] or {}
        return canonical(rec["cwd"]) if rec.get("cwd") and rec.get("state") != "running" else None
    try:
        here = {copy(i) for i in runs} - {None}
        for rid in (later := [i for i in waitlist.listed(p) if copy(i) in here]):
            waitlist.settled(p, rid)
        return [i for i in later if i not in waitlist.listed(p)]
    except OSError:                                             # then nothing goes on by itself either
        return []


def write_down(p, root: Path, run_id: str, runs: list[str], x: dict, new: str, wrong: bool = False) -> dict:
    """What happened, and the queue after it: the piece is not in the project any more, and what waits on it waits again.
    Said again, it does nothing more. -> what to say about the pieces that build on it."""
    out, behind, build = {}, lead.behind(), []
    for i in sorted({run_id, *runs}, key=run_id.__ne__):                                 # the one that was asked for first
        if any(r["kind"] == "undo" and (r.get("data") or {}).get("head") == new for r in events.read(p.runs / i)[0]):
            continue
        beside = {"with": run_id} if i != run_id else {}
        ledger.append_event(p, {"type": "taken_out", "run_id": i, "repo": str(root), "into": x["into"], "merge": x["head"],
                                "head": new, "ts": time.time(), **beside, **behind})
        happened.note(p.runs / i, ledger.look_record(p.runs / i / "run.json")[0], "undo",
                      {"into": x["into"], "head": new, "merge": x["head"], **beside}, behind)

    def lines(q: dict) -> list[dict]:
        mine = [i for i, it in q["items"].items() if it.get("worktree") and set(runs) & set(own_runs(it))]
        build.extend(i for i in q["order"] if i not in mine and set(mine) & accept.waited_on(q, i)
                     and (q["items"][i]["status"] in ("doing", "done", "unverified")
                          or q["items"][i]["status"] in ("todo", "blocked") and q["items"][i].get("run")))      # cut off, or it asks
        return [{"ev": "update", "id": i, "merged": None, "verified_run": q["items"][i].get("run"),
                 **(wq.verdict_fields(q["items"][i], False) if wrong else {})} for i in mine
                if q["items"][i].get("merged") or wq.accepted(q["items"][i])]      # also a yes to a part that was had back
    for folder in _queues(p, root, x):
        try:
            if wq.load(folder)["items"] and not wq.put(folder, lines):
                out["queue_not_updated"] = "it waits for `ccx q confirm`"
        except (OSError, ValueError, RuntimeError) as e:
            out["queue_not_updated"] = f"{e}: `ccx undo` again writes it down"
    waited = _wait_no_more(p, [run_id, *runs])
    return {**out, **({"built_on_it": build} if build else {}), **({"will_not_go_on": waited} if waited else {})}


def take_out(p, root: Path, run_id: str, x: dict, todo: dict, runs: list[str], wrong: bool) -> dict:
    """All of it, under the merge lock of the project (held by the caller). -> the answer of `ccx undo --apply`."""
    new, why = do(p, root, run_id, x, todo)
    if not new:
        return {"run_id": run_id, "applied": False, "refused": why}
    out = {"run_id": run_id, "applied": True, "taken_out_of": x["into"], "commit": new, **said_files(todo),
           **({"with": sorted(set(runs) - {run_id})} if set(runs) - {run_id} else {})}
    if left := _left(root, todo["tip"], new):
        out["left_on_disk"] = (f"the branch does not have it any more, but git could not delete or change these files, another program "
                               f"has them open maybe: delete them, or put them back as the branch has them, yourself (分支上已经撤了，"
                               f"但这几个文件没能删掉或改回去，可能正被别的程序开着，要你自己收拾): {few(left)}")
    try:
        out |= write_down(p, root, run_id, runs, x, new, wrong)
        if wrong:
            from .verdicts import verify
            verify(p, run_id, False, note="ccx undo --wrong", reason="wrong")
            out["verdict"] = "recorded as wrong (undo --wrong)"
    except (OSError, ValueError, RuntimeError) as e:            # it is out of the project, whatever comes after
        out["not_written_down"] = (f"it is out of the project, but not all of it could be written down ({type(e).__name__}: {e}) "
                                   f"(已经撤了，只是没记全): `ccx undo {run_id} --apply` again adds what is missing"
                                   + (f", and `ccx verify {run_id} --ok 0` the verdict" if wrong else ""))
    return {**out, "back": f"git revert {new[:12]}", "note": (
        f"taken out of {autonomy.shown(x['into'])} with one new commit, the history is as it was and nothing was pushed; the run's "
        "own copy still has the work. No check was run on the project after it (已从项目里撤掉，多了一个提交；它自己的副本没动；"
        "撤完没跑检查)")}


def said_files(todo: dict) -> dict:
    n = len(todo["files"]) - FILES_MAX
    return {"files": todo["files"][:FILES_MAX], **({"more_files": n} if n > 0 else {})}
