"""Taking the work of a run out of the project again, for `ccx undo`: one new commit on the branch that `ccx q accept` (or
`ccx autonomy merge`) put it into, which takes back what that merge brought and nothing else. It is worked out beside the
project (`git merge-tree`) and put on with a merge that can only go forward, so the project has all of it or none; no
history is rewritten and nothing is pushed. ccx/landed.py says what was put in; here is whether and how it goes out."""
from __future__ import annotations

import time
from pathlib import Path

from . import accept, autonomy, events, folderhold, happened, lead, ledger, queue as wq, unfinished
from .config import load_config
from .jsonfile import read_json
from .stillthere import few, names, runs_of

GOING = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")


def _git(root: Path, *args: str) -> tuple[int, str]:
    return autonomy._git(root, *args)


def _in_the_way(p, root: Path, into: str) -> str | None:
    """Why nothing may be put on the branch now, whatever it is."""
    ref, on = f"refs/heads/{into}", _git(root, "symbolic-ref", "-q", "HEAD")[1]
    name = autonomy.shown(into)
    if on != ref:
        return f"the project is on {autonomy.shown(on.removeprefix('refs/heads/')) if on else 'no branch'} now, not on {name}: switch to it first (项目现在不在 {name} 上)"
    if autonomy.protected(root, into, autonomy.settings(load_config(p))["protected"]):
        return f"{name} is protected, ccx does not take work out of it from the command line ({name} 受保护，命令行不撤)"
    if accept.rebasing(root, ref) or any(_git(root, "rev-parse", "-q", "--verify", x)[0] == 0 for x in GOING):
        return "a merge or rebase is under way in the project: end it first (项目里有一次合并或变基没做完)"
    rc, dirty = _git(root, "-c", "core.quotepath=false", "status", "--porcelain", "--untracked-files=no")
    if rc or dirty:
        return ("the project has changes that are not committed, and nothing was touched: commit them first (项目里有没提交的改动)"
                + (f": {few([x[2:].strip() for x in dirty.splitlines()])}" if dirty else ""))
    q = wq.load(root)
    if cut := unfinished.look(p, root, accept._top(root), unfinished.items_by_record(p, root, q["items"]), ref, clear=False, own=root)[0]:
        return f"an accept into {name} was cut off and is to be settled first: {cut['why']}"
    if i := accept.writer_here(p, q, root):
        return f"{i} is writing in the project folder right now: undo after it has finished"
    return folderhold.at_work(p, root, doubts=False)


def _own_way(root: Path, files: list[str]) -> list[str]:
    """Those that git does not merge line by line with a conflict where both sides changed the same place."""
    out = []
    for i in range(0, len(files), 50):
        rows = _git(root, "check-attr", "-z", "merge", "--", *files[i:i + 50])[1].split("\0")
        out += [name for name, how in zip(rows[::3], rows[2::3]) if how not in ("unspecified", "set", "unset", "text", "binary")]
    return out


def plan(p, root: Path, into: str, head: str) -> tuple[dict | None, str]:
    """({tip, tree, files}, ""): what the branch would be without what the merge `head` brought, or (None, why not)."""
    if why := _in_the_way(p, root, into):
        return None, why
    rc, raw = _git(root, "diff-tree", "-r", "-z", "--no-renames", f"{head}^1", head)
    if rc or any("160000" in x.split()[:2] or x.startswith(":160000") for x in raw.split("\0")[::2]):
        return None, "it changed a submodule, which ccx does not take back (改到了子模块)"
    tip = _git(root, "rev-parse", "HEAD")[1]
    if own := _own_way(root, sorted(names(root, "diff-tree", "-r", "--name-only", f"{head}^1", head)
                                    & names(root, "diff-tree", "-r", "--name-only", head, tip))):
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


def do(p, root: Path, run_id: str, x: dict, todo: dict) -> tuple[str | None, str]:
    """Put it on. -> (the new commit, ""), or (None, why nothing was changed). x["run"]: the run whose records name the
    merge. What is about to be done is written into its merge.json first, so that a cut-off here is told rightly afterwards."""
    where = x["run"]
    row, bad = read_json(p.runs / where / "merge.json")
    if not row:
        return None, f"the record of the merge ({where}/merge.json) {'cannot be read' if bad else 'is gone'}"
    sign = ["-S"] if _git(root, "config", "--type=bool", "commit.gpgsign")[1] == "true" else []
    rc, new = _git(root, *autonomy._ident(root), "commit-tree", *sign, todo["tree"], "-p", todo["tip"], "-m",
                   f"Take out the work of ccx run {run_id}\n\nThis reverts merge {x['head']}, by `ccx undo {run_id}`.")
    if rc:
        return None, f"git could not make the commit: {new[-300:]}"
    try:
        autonomy.keep_merge(p, where, {**row, "taken_out": {"commit": new, "merge": x["head"], "into": x["into"], "ts": time.time(), **lead.behind()}})
    except OSError as e:
        return None, f"it could not be written down first: {e}"
    said = _git(root, "merge", "--ff-only", "--no-overwrite-ignore", new)[1]
    if _git(root, "merge-base", "--is-ancestor", new, f"refs/heads/{x['into']}")[0] == 0:
        return new, ""
    autonomy.keep_merge(p, where, row)
    return None, f"git did not put it on, and nothing was changed (什么也没动): {said[-300:]}"


def write_down(p, root: Path, run_id: str, runs: list[str], x: dict, new: str) -> dict:
    """What happened, and the queue after it: the piece is not in the project any more, and what waits on it waits again.
    Said again, it does nothing more. -> what to say about the pieces that build on it."""
    out, behind = {}, lead.behind()
    for i in sorted({run_id, *runs}, key=run_id.__ne__):                                 # the one that was asked for first
        if any(r["kind"] == "undo" and (r.get("data") or {}).get("head") == new for r in events.read(p.runs / i)[0]):
            continue
        beside = {"with": run_id} if i != run_id else {}
        ledger.append_event(p, {"type": "taken_out", "run_id": i, "repo": str(root), "into": x["into"], "merge": x["head"],
                                "head": new, "ts": time.time(), **beside, **behind})
        happened.note(p.runs / i, ledger.look_record(p.runs / i / "run.json")[0], "undo", {"into": x["into"], "head": new, **beside}, behind)

    def lines(q: dict) -> list[dict]:
        mine = [i for i, it in q["items"].items() if it.get("worktree") and set(runs) & set(runs_of(p, it))]
        out["built_on_it"] = [i for i in q["order"] if i not in mine and set(mine) & accept.waited_on(q, i)
                              and q["items"][i]["status"] in ("doing", "done", "unverified")]
        return [{"ev": "update", "id": i, "merged": None, "verified_run": q["items"][i].get("run")} for i in mine
                if q["items"][i].get("merged")]
    try:
        wq.put(root, lines)
    except (OSError, ValueError, RuntimeError) as e:
        out["queue_not_updated"] = f"{e}: `ccx undo` again writes it down"
    return {k: v for k, v in out.items() if v}


def take_out(p, root: Path, run_id: str, x: dict, todo: dict, runs: list[str], wrong: bool) -> dict:
    """All of it, under the merge lock of the project (held by the caller). -> the answer of `ccx undo --apply`."""
    new, why = do(p, root, run_id, x, todo)
    if not new:
        return {"run_id": run_id, "applied": False, "refused": f"not applied, nothing was changed: {why}"}
    out = {"run_id": run_id, "applied": True, "taken_out_of": x["into"], "commit": new, "files": todo["files"][:200],
           **({"with": sorted(set(runs) - {run_id})} if set(runs) - {run_id} else {}), **write_down(p, root, run_id, runs, x, new),
           "back": f"git revert {new}", "note": (
               f"taken out of {autonomy.shown(x['into'])} with one new commit, the history is as it was and nothing was pushed; the "
               "run's own copy still has the work. No check was run on the project after it (已从项目里撤掉，多了一个提交；它自己的"
               "副本没动；撤完没跑检查)")}
    if wrong:
        from .verdicts import verify
        verify(p, run_id, False, note="ccx undo --wrong", reason="wrong")
        out["verdict"] = "recorded as wrong (undo --wrong)"
    return out
