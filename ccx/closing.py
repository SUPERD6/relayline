"""`ccx project close`: a project that is over is put away in one step, and `ccx project reopen` gives it back
(docs/tidy.md). It looks first and says what is unfinished; what goes, goes by what `ccx project prune` and
`ccx archive` do already. Nothing is deleted but worktrees whose work is merged, and those git makes again."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import archive, guardrails, ledger, oslock, queue, recover, tailread, tidy, workspace
from .config import Paths
from .transcript import claude_project_dirs

SCHEMA = "ccx.tidy.v1"
_NAMED_MAX = 20
_SNAPSHOT = b"ccx-snapshot 1"                       # first words of the .keep file beside a snapshot ccx packed
_WAITS = {"unseen": "nobody has read it", "receipts_unreadable": "whether it was received cannot be told",
          "unreadable": "it cannot be read", "unrecognized_header": "ccx cannot tell who it is for"}
_WORK_LEFT = {"dirty_working_tree": "changes that are not committed", "unmerged_commits": "commits that are not merged",
              "git_operation_in_progress": "a merge or rebase that is not finished",
              "ignored_files": "files git ignores, which exist only there", "locked": "it is locked",
              "hidden_from_status": "files git was told not to look at", "status_unreadable": "git cannot read it",
              "current_working_directory": "this session works in it"}


# ------------------------------------------------------------------ which projects are closed
def _marks_file(p: Paths) -> Path:
    return p.state / "closed-projects.json"


def _key(root: Path | str) -> str:
    return os.path.normcase(os.path.realpath(root))


def marks(p: Paths) -> dict[str, dict]:
    """{folder: {"at": when it was closed, "since": the first time, when it was closed again without `reopen`, "path",
    "runs", "chats"}}. OSError when the file is there and cannot be read."""
    return {k: v for k, v in tailread.read_json(_marks_file(p)).items() if isinstance(v, dict) and ledger._is_finite_num(v.get("at"))}


def _set_mark(p: Paths, root: Path, mark: dict | None) -> None:
    p.state.mkdir(parents=True, exist_ok=True)
    with oslock.hold(p.state / "closed-projects.os.lock", 10.0, "the list of closed projects"):
        rest = {k: v for k, v in marks(p).items() if k != _key(root)}
        tailread.save_json(_marks_file(p), {**rest, **({_key(root): mark} if mark else {})})


def closed(p: Paths, entries: list[dict]) -> dict[str, float]:
    """Of these projects (rows of the catalog): {path: when it was closed}. One where work went on since is not closed any
    more: a run was started there, or its files say so at the last scan."""
    had = marks(p)
    out = {e["path"]: had[_key(e["path"])]["at"] for e in entries if _key(e["path"]) in had}
    if not out:
        return {}
    later = [(_key(r["cwd"]), r["ts"]) for r in ledger.rows(p)
             if isinstance(r.get("cwd"), str) and ledger._is_finite_num(r.get("ts")) and not r.get("type")]
    for e in entries:
        at = out.get(e["path"])
        if at is not None and ((e.get("last_active") or 0) > at + 60 or any(
                ts > at and _inside(cwd, _key(e["path"])) for cwd, ts in later)):
            out.pop(e["path"])
    return out


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


# ------------------------------------------------------------------ what there is
_ALL = {"closing": True, "keep_handoffs": 0, "keep_reports_days": 0.0, "run_output": True, "keep_output_days": 0.0}


def _look(root: Path, p: Paths, cwd: Path | None) -> tuple[dict, list[dict]]:
    got = guardrails.prune_project(root, p, current_cwd=cwd, **_ALL)
    runs, *_ = guardrails._scan_runs(workspace.canonical(root), p, keep_days=0, now_ts=time.time())
    return got, runs["here"]


def _running(p: Paths, here: list[dict]) -> list[dict]:
    out = []
    for r in here:
        if r["state"] != "running":
            continue
        rec = ledger.read_record(p.runs / r["run_id"] / "run.json") or {}
        out.append({**r, "at_work": rec.get("state") == "running" and recover.may_be_at_work(rec, p.runs / r["run_id"])})
    return out


def _unfinished(root: Path, got: dict, running: list[dict]) -> list[dict]:
    out = [{"kind": "run", "id": r["run_id"], "text": "is running" if r["at_work"] else "was cut off and not gone on with",
            "next": f"ccx stop {r['run_id']}" if r["at_work"] else f"ccx resume {r['run_id']} \"what is left\""}
           for r in running]
    try:
        q = queue.load(root) if queue.qdir(root).is_dir() else {"order": [], "items": {}}
    except (OSError, ValueError) as e:
        q = {"order": [], "items": {}}
        out.append({"kind": "queue", "id": "", "text": f"the queue cannot be read: {e}", "next": "ccx q ls"})
    for i in q["order"]:
        it = q["items"][i]
        if ask := queue.open_question(it):
            out.append({"kind": "decision", "id": i, "text": f"asks: {ask.get('text') or ask.get('question') or it.get('title')}",
                        "next": "ccx q ls"})
        elif it.get("status") != "done" or queue.awaiting_merge(it):
            state = "is done and not merged" if it.get("status") == "done" else f"is {it.get('status')}"
            out.append({"kind": "queue", "id": i, "text": f"{it.get('title') or i}: {state}", "next": "ccx q ls"})
    for w in got["worktrees"]["kept"]:
        if why := _WORK_LEFT.get(w["reason"]):
            out.append({"kind": "worktree", "id": w.get("branch") or w["path"], "text": f"{w['path']}: {why}",
                        "next": f'git -C "{w["path"]}" status'})
    for h in got["handoffs"]["kept"]:
        why = _WAITS.get(h["reason"]) or (f"waits for {', '.join(h['waits_for'])}" if h.get("waits_for") else
                                          "its reader has not answered" if h.get("handoff_id") else None)
        if why:
            out.append({"kind": "handoff", "id": h["name"], "text": why, "next": "ccx handoff --show"})
    return out


def _snapshots(root: Path) -> tuple[int, int, str]:
    """(how many, bytes, where): snapshots ccx keeps in the project's own git, which undo needs."""
    r = guardrails._git(root, "rev-parse", "--git-path", "objects/pack")
    if r.returncode != 0 or not r.stdout.strip():
        return 0, 0, ""
    where, n, size = root / r.stdout.strip(), 0, 0
    for keep in where.glob("pack-*.keep"):
        try:
            with keep.open("rb") as f:
                if not f.read(len(_SNAPSHOT)) == _SNAPSHOT:
                    continue
            size += keep.with_suffix(".pack").stat().st_size
            n += 1
        except OSError:
            continue
    return n, size, str(where)


def _reminders(root: Path) -> list[str]:
    """What the person's own git has that is nowhere else. Only said: closing touches none of it."""
    out = []
    st = guardrails._git(root, "status", "--porcelain")
    if st.returncode == 0 and (n := len(st.stdout.splitlines())):
        out.append(f"{n} files in the project are changed or new and not committed")
    ahead = guardrails._git(root, "log", "--branches", "--not", "--remotes", "--format=%h")
    if ahead.returncode == 0 and (n := len(ahead.stdout.split())):
        has = guardrails._git(root, "remote").stdout.strip()
        out.append(f"{n} commits are not pushed" if has else f"{n} commits are only on this computer: no remote is set")
    return out


def _chats(p: Paths, root: Path, here: list[dict]) -> tuple[list[dict], list[str]]:
    """(for each tool what will be done with its conversations, the runs whose conversations `ccx archive` takes)."""
    ids = {r["run_id"] for r in here}
    mine = [rid for rid in archive.finished_runs(p) if rid in ids]
    count: dict[str, int] = {}
    known: set[str] = set()
    for rid in ids:
        try:
            pairs = archive._sessions(p, rid)
        except (FileNotFoundError, archive.Unreadable):
            continue
        known.update(sid for _, sid in pairs)
        if rid in mine:
            for agent, _ in pairs:
                count[agent or "?"] = count.get(agent or "?", 0) + 1
    out = [{"tool": a, "whose": "ccx", "count": n, "action": "archive"} for a, n in sorted(count.items())]
    own = len({f.stem for d in claude_project_dirs(root) for f in d.glob("*.jsonl")} - known)
    out.append({"tool": "claude", "whose": "you", "count": own, "action": "by_hand",
                "how": "in the desktop app: Archive, on the conversation. Claude Code itself deletes conversations of its "
                       "command line that were not used for 30 days (its setting cleanupPeriodDays)"})
    out.append({"tool": "codex", "whose": "you", "count": None, "action": "by_hand",
                "how": "`codex archive <session>`, or in the app; `codex unarchive` brings one back"})
    out.append({"tool": "antigravity", "whose": "you", "count": None, "action": "by_hand",
                "how": "it has no archive that ccx knows of, only a delete: leave them"})
    return out, mine


def _size(root: Path, names: list[str]) -> int:
    total = 0
    for n in names:
        try:
            total += (root / n).stat().st_size
        except OSError:
            continue
    return total


def preview(root: Path, p: Paths, *, worktrees: bool = True, cwd: Path | None = None) -> dict:
    """The list the person says yes to. Reads only."""
    got, here = _look(root, p, cwd)
    return _said(root, p, got, here, worktrees)[0]


def _said(root: Path, p: Paths, got: dict, here: list[dict], worktrees: bool) -> tuple[dict, list[dict], list[str]]:
    running = _running(p, here)
    chats, mine = _chats(p, root, here)
    hs, rs, out = got["handoffs"]["candidates"], got["reports"]["candidates"], got["run_output"]["candidates"]
    wts = [Path(w["path"]) for w in got["worktrees"]["candidates"]]
    lost = sorted(r["run_id"] for r in here if worktrees and any(guardrails._same_or_inside(r["cwd"], w) for w in wts))
    undo = root / ".ccx" / "undo"
    snaps, snap_bytes, snap_dir = _snapshots(root)
    unfinished = _unfinished(root, got, running)
    groups = [
        {"id": "handoffs", "count": len(hs), "bytes": _size(root / ".ccx" / "handoffs", hs), "action": "pack",
         "why": "those that were read; the newest stays"},
        {"id": "reports", "count": len(rs), "bytes": sum(r["bytes"] for r in rs), "action": "pack",
         "why": "all but those in git"},
        {"id": "run_output", "count": len(out), "bytes": sum(r["bytes"] for r in out), "action": "pack",
         "why": "what the tools of finished runs printed"},
        {"id": "worktrees", "count": len(wts), "bytes": sum(guardrails._dir_size(w) for w in wts),
         "action": "clear" if worktrees else "keep", "why": "merged, nothing changed, nothing in them that git does not have"},
        {"id": "runs", "count": len(here), "bytes": got["runs"]["total_bytes"] - sum(r["bytes"] for r in out), "action": "keep",
         "why": "records, briefs, reviews and costs: choosing a model and `ccx stats` need them"},
    ]
    if undo.is_dir():
        groups.append({"id": "undo", "count": sum(1 for d in undo.iterdir()), "bytes": guardrails._dir_size(undo),
                       "action": "keep", "why": f"copies `ccx undo` made; nothing clears them yet: {undo}"})
    if snaps:
        groups.append({"id": "snapshots", "count": snaps, "bytes": snap_bytes, "action": "keep",
                       "why": f"`ccx undo` needs them: {snap_dir}"})
    kinds: dict[str, int] = {}
    for u in unfinished:
        kinds[u["kind"]] = kinds.get(u["kind"], 0) + 1
    said = {"schema": SCHEMA, "project": str(root), "mode": "preview"}
    if lost:
        said["cannot_be_taken_back"] = {
            "text": f"Clearing the {len(wts)} worktrees cannot be taken back: the {len(lost)} runs that worked in them can then "
                    "no longer be undone (`ccx undo`) or gone on with (`ccx resume`). Their work is merged and stays. "
                    "--no-worktrees leaves them.",
            "runs": lost[:_NAMED_MAX], "runs_total": len(lost)}
    said.update({
        "groups": groups, "unfinished": unfinished[:_NAMED_MAX], "unfinished_total": len(unfinished),
        **({"unfinished_by_kind": kinds} if unfinished else {}), "chats": chats,
        **({"reminders": r} if (r := _reminders(root)) else {}), **tidy.packs_of(root, _NAMED_MAX)})
    at_work = [r["run_id"] for r in running if r["at_work"]]
    said["next"] = (f"runs are at work: `ccx stop {at_work[0]}` first" if at_work else
                    "ccx project close --apply" + (" --anyway  (what is unfinished stays where it is)" if unfinished else ""))
    return said, running, mine


# ------------------------------------------------------------------ closing and opening again
def close(root: Path, p: Paths, *, anyway: bool = False, worktrees: bool = True, cwd: Path | None = None) -> dict:
    """Put the project away. {"mode": "refused", "why"} with nothing done while something is running, or when something is
    unfinished and nobody said `anyway`."""
    got, here = _look(root, p, cwd)
    said, running, mine = _said(root, p, got, here, worktrees)
    if any(r["at_work"] for r in running) or (said["unfinished_total"] and not anyway):
        return {**said, "mode": "refused", "why": "running" if any(r["at_work"] for r in running) else "unfinished"}
    old = marks(p).get(_key(root)) or {}
    # Written before anything goes: what a closing that was cut off did can then be taken back like any other.
    now = time.time()
    mark = {"at": now, "since": old.get("since", now), "path": str(root),
            "runs": sorted({*old.get("runs", []), *(r["run_id"] for r in got["run_output"]["candidates"])}),
            "chats": sorted({*old.get("chats", []), *mine})}
    _set_mark(p, root, mark)
    done = guardrails.prune_project(root, p, apply=True, prune_worktrees=worktrees, current_cwd=cwd, **_ALL)
    errors = [*done["handoffs"]["errors"], *done["reports"]["errors"], *done["run_output"]["errors"],
              *done["worktrees"]["errors"]]
    chats = {"archived": 0}
    try:
        got_chats = archive.archive(p, mine, apply=True, why="project_close") if mine else {"archived": 0, "failed": []}
        chats = {"archived": got_chats["archived"]}
        errors += [{"run_id": f.get("run_id"), "error": f.get("action")} for f in got_chats["failed"]]
    except (OSError, RuntimeError) as e:            # TimeoutError: another ccx is archiving
        errors.append({"name": "conversations", "error": str(e) or type(e).__name__})
    return {**{k: said[k] for k in ("schema", "project")}, "mode": "applied",
            "handoffs": len(done["handoffs"]["archived"]), "reports": len(done["reports"]["archived"]),
            "run_output": len(done["run_output"]["packed"]), "worktrees_cleared": len(done["worktrees"]["removed"]),
            "chats": chats, **({"pack": done["pack"]} if "pack" in done else {}),
            **{k: said[k] for k in ("unfinished", "unfinished_total", "reminders") if said.get(k)},
            **({"errors": errors[:_NAMED_MAX], "errors_total": len(errors)} if errors else {}),
            "archives": str(tidy.folder(root)),
            "note": "`ccx projects` no longer lists it (`--closed` does). ccx never deletes the packs: to be rid of them for "
                    "good, delete the archives folder yourself.",
            "bring_back": "ccx project reopen"}


def reopen(root: Path, p: Paths, *, anyway: bool = False) -> dict:
    """What `close` put away, back where it was; worktrees are not made again. When something cannot come back the
    project stays closed, so that it can be tried again; `anyway` lists it again all the same."""
    mark = marks(p).get(_key(root))
    if not mark:
        raise ValueError(f"{root} was not closed with `ccx project close`; `ccx project prune` lists its packs")
    since, errors = mark.get("since", mark["at"]) - 2, []              # a file system may keep times in steps of two seconds
    files, runs, chats = 0, 0, 0
    folder = tidy.folder(root)
    packs = [f for f in sorted(folder.glob("tidy-*.zip")) if f.stat().st_mtime >= since] if folder.is_dir() else []
    for f in packs:
        try:
            files += len(tidy.bring_back(root, p.runs, f.name)["restored"])
        except (OSError, ValueError, oslock.Busy) as e:
            errors.append({"name": f.name, "error": str(e)})
    for rid in mark.get("runs") or []:
        try:
            if any(f.stat().st_mtime >= since for f in tidy._raw_packs(p.runs / rid)):
                got = tidy.bring_back(None, p.runs, rid)
                runs += bool(got["restored"])
                errors += got["errors"]
        except (OSError, ValueError, oslock.Busy) as e:
            errors.append({"run_id": rid, "error": str(e)})
    had = archive.archived_ids(p)
    for rid in mark.get("chats") or []:
        if rid not in had:
            continue
        try:
            got = archive.restore(p, rid)
            chats += len(got["restored"])
            errors += [{"run_id": rid, "error": x["action"]} for x in got["failed"]]
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError) as e:
            errors.append({"run_id": rid, "error": str(e) or type(e).__name__})
    if anyway or not errors:
        _set_mark(p, root, None)
    return {"schema": SCHEMA, "project": str(root), "mode": "reopened" if anyway or not errors else "partly",
            "files": files, "run_output": runs, "chats": {"restored": chats},
            **({"errors": errors[:_NAMED_MAX], "errors_total": len(errors)} if errors else {}),
            **({"next": "some of it did not come back, so the project still counts as closed: run it again, or add --anyway"}
               if errors and not anyway else {})}
