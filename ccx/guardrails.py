"""#1500: storage and context guardrails — dry-run-first pruning for handoffs, reports, runs and ccx worktrees."""
from __future__ import annotations

import fnmatch
import math
import os
import re
import shlex
import socket
import subprocess
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable, NamedTuple

from . import (assessment, gitpaths, handoff_receipt, handoff_receipt_store, holds, ledger, oslock, owed, packs, project, readscope, recover, runners,
               tidy, workspace)
from .cliparts import left_of
from .config import Paths
from .fixrounds import NOTHING_RAN

DEFAULT_KEEP_HANDOFFS = 50
DEFAULT_KEEP_REPORTS_DAYS = 30.0
DEFAULT_KEEP_RUNS_DAYS = 30.0
_GIT_TIMEOUT = 15
_IN_PROGRESS_GIT_MARKERS = (
    "rebase-merge",
    "rebase-apply",
    "BISECT_LOG",
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
)
# Ignored by git and made again by a tool. A name people also use for their own things (build, dist, target, env) is
# not here: such a folder counts only with the tool's own mark in it (`_made_by_tool`).
_REGENERABLE = {"node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox",
                ".DS_Store", "Thumbs.db", "desktop.ini"}
_CACHE_TAG = b"Signature: 8a477f597d28d172789f06886806bc55"      # https://bford.info/cachedir/
_NAMED_MAX = 20
_HANDOFFS, _REPORTS = ".ccx/handoffs/", ".ccx/reports/"
DEFAULT_KEEP_OUTPUT_DAYS = 30.0
DEFAULT_MAX_OUTPUT_MB = 500.0
AUTO_MIN_HANDOFFS = 20
_VENV_PARTS = {"bin", "etc", "include", "lib", "lib64", "man", "scripts", "share", "pyvenv.cfg", ".gitignore", ".lock",
               "cachedir.tag"}
# of a worktree's own .ccx/: cursors, locks, saved command output
_CCX_OWN = ("cursors.json*", "board.cursors.json*", "handoff.seen.json*", "handoff.shown.json*", "*.lock", "sum", "seen")
_NOT_ASKED = "git did not say which of these it tracks; archived ones may show as deleted in `git status`"


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists() or gitpaths.is_link_or_reparse(path):
        return 0
    for root_str, dirs, files in os.walk(path, followlinks=False):
        rpath = Path(root_str)
        dirs[:] = [d for d in dirs if not gitpaths.is_link_or_reparse(rpath / d)]
        for name in files:
            item = rpath / name
            if gitpaths.is_link_or_reparse(item):
                continue
            try:
                total += item.stat().st_size
            except OSError:
                continue
    return total


def _seen_by_target(seen: dict, sender: str, target: str, name: str, stamp: str) -> bool:
    """True only when every required non-sender reader has already seen this handoff."""
    def _one(val) -> bool:
        if isinstance(val, list):
            return name in val
        if isinstance(val, str):
            return bool(stamp) and stamp <= val
        return False

    if target and target != "any":
        return _one(seen.get(target))
    # `from=X to=any` is never shown to X itself (project._for_me), so require at least one
    # non-sender recorded reader and that every recorded non-sender reader has seen it.
    readers = [k for k, v in seen.items() if k != sender and isinstance(v, (list, str))]
    return bool(readers) and all(_one(seen[k]) for k in readers)


def _not_received(entries: list[dict], seen: dict, sender: str, target: str, name: str, receipt: bool) -> dict | None:
    """Why a handoff that counts as shown must stay, and who it waits for: its reader has not really got it yet. None:
    nothing says so."""
    if receipt or any(e.get("kind") == "receipt" for e in entries):
        return None         # an answer cannot be answered; what it says is in the entry of the handoff it is about
    said = [h for e in entries for h in (e.get("history") if isinstance(e.get("history"), list) else [])
            if isinstance(h, dict) and h.get("state") in ("read", "accepted")]
    got = {h["by"] for h in said if isinstance(h.get("by"), str)}
    counted = seen.get("counted")
    readers = [target] if target != "any" else [k for k in counted if k != sender] if isinstance(counted, dict) else []
    only_counted = [r for r in readers if name in project.counted_only(seen, r) and r not in got]
    states = {str(e.get("state")) for e in entries}
    # One asked under two ids (an older ccx) was answered when either was; `blocked` under either still stands.
    waits = {handoff_receipt_store.owed(e) for e in entries} - {None}
    if "blocked" not in waits and any(e.get("acked_by") for e in entries):
        waits = set()
    if waits:
        why, who = min(waits), [target] if target != "any" else []
    elif only_counted:
        why, who = "only_counted", only_counted
    # Shown whole or in a line moves it on to `read`, except from a tool to itself, which is never marked.
    elif entries and not states & {"read", "accepted"} and sender != target:
        why, who = "not_marked_read", [target] if target != "any" else []
    else:
        return None
    hid = next((e["handoff_id"] for e in entries if handoff_receipt_store.owed(e)),
               entries[0]["handoff_id"] if entries else name[:-len(".md")])
    return {"reason": why, "handoff_id": hid, **({"waits_for": who} if who else {})}


def _tracked(folder: Path) -> set[str] | None:
    """Files of `folder` git has in its index, relative to it: moving one shows as deleted in `git status`. None: there
    is a repository, and git did not say."""
    r = _git(folder, "ls-files", "-z")
    if r.returncode == 0:
        return set(r.stdout.split("\0")) - {""}
    return None if any((d / ".git").exists() for d in folder.parents) else set()


def _plain(name: str) -> str:
    """macOS may spell an accented name otherwise than git does, Windows and macOS its capitals."""
    return unicodedata.normalize("NFC", name).casefold()


def _prune_handoffs(root: Path, *, keep_handoffs: int, restored: set[str], auto: bool = False, closing: bool = False) -> dict:
    """`auto`: nobody looks at the list first, so what is in git and the newest of each two tools stay too. `closing`:
    what is in git stays, what was brought back lately does not."""
    hdir = root / ".ccx" / "handoffs"
    archive_dir = tidy.folder(root)
    if not gitpaths.path_stays_inside(hdir, root):
        return {"total": 0, "total_bytes": 0, "keep_handoffs": keep_handoffs,
                "candidates": [], "kept": [], "archived": [],
                "errors": [{"name": ".ccx/handoffs", "error": "unsafe_symlink_or_reparse"}]}
    if not gitpaths.path_stays_inside(archive_dir, root):
        return {"total": 0, "total_bytes": 0, "keep_handoffs": keep_handoffs,
                "candidates": [], "kept": [], "archived": [],
                "errors": [{"name": ".ccx/archives", "error": "unsafe_symlink_or_reparse"}]}
    if not hdir.exists():
        return {"total": 0, "total_bytes": 0, "keep_handoffs": keep_handoffs,
                "candidates": [], "kept": [], "archived": [], "errors": []}
    if not hdir.is_dir():
        return {"total": 0, "total_bytes": 0, "keep_handoffs": keep_handoffs,
                "candidates": [], "kept": [], "archived": [],
                "errors": [{"name": ".ccx/handoffs", "error": "unsafe_symlink_or_reparse"}]}

    files = sorted((f for f in hdir.glob("*.md") if not gitpaths.is_link_or_reparse(f) and f.is_file()), key=project._order)
    seen = project._seen(root)
    tracked = _tracked(hdir)
    keep_count = max(1, keep_handoffs) if keep_handoffs > 0 else 0
    protected_tail = {f.name for f in files[-keep_count:]} if keep_count else set()
    # Always keep at least the single newest handoff to avoid erasing the active baton.
    if files:
        protected_tail.add(files[-1].name)

    total_bytes = _dir_size(hdir)
    candidates: list[str] = []
    kept: list[dict] = []
    archived: list[dict] = []
    errors: list[dict] = []
    shown: dict[str, list[str]] = {}
    newest: dict[tuple[str, str], str] = {}
    try:
        receipts = handoff_receipt_store.by_filename(root)
    except (OSError, ValueError, RecursionError) as exc:
        receipts = None
        errors.append({"name": handoff_receipt_store.STORE_NAME, "error": str(exc)})

    if tracked is None:
        errors.append({"name": ".ccx/handoffs", "error": _NOT_ASKED})

    in_git = {_plain(n) for n in tracked or ()}
    if auto:
        for f in files:                         # oldest first, so the last one written stands
            if m := project._HEAD.match(project._read_doc(f)):
                newest[m.group(1), m.group(2)] = f.name

    for f in files:
        if f.name in protected_tail and not closing:
            kept.append({"name": f.name, "reason": "within_keep_limit"})
            continue
        try:
            doc = f.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            kept.append({"name": f.name, "reason": "unreadable"})
            errors.append({"name": f.name, "error": str(exc)})
            continue
        m = project._HEAD.match(doc)
        if not m:
            kept.append({"name": f.name, "reason": "unrecognized_header"})
            continue
        sender, target, stamp = m.group(1), m.group(2), m.group(3)
        if not _seen_by_target(seen, sender, target, f.name, stamp):
            kept.append({"name": f.name, "reason": "unseen"})
            continue
        waits = {"reason": "receipts_unreadable"} if receipts is None else \
            _not_received(receipts.get(f.name, []), seen, sender, target, f.name,
                          bool(handoff_receipt.RECEIPT_MARKER_RE.search(doc)))
        if waits:
            kept.append({"name": f.name, **waits})
            continue
        if _HANDOFFS + f.name in restored:
            kept.append({"name": f.name, "reason": "brought_back"})
            continue
        if (auto or closing) and (stays := "newest_of_pair" if newest.get((sender, target)) == f.name else
                     "git_did_not_answer" if tracked is None else
                     "in_git" if in_git & {_plain(f.name), _plain(f.stem + ".items.json")} else ""):
            kept.append({"name": f.name, "reason": stays})
            continue
        if f.name in protected_tail:            # closing: one nobody read has said so above
            kept.append({"name": f.name, "reason": "within_keep_limit"})
            continue
        candidates.append(f.name)
        for who in project.shown_to(seen, f.name, stamp):
            shown.setdefault(who, []).append(f.name)

    return {
        "shown": shown,                 # for the pack (prune_project takes it out)
        "total": len(files),
        "total_bytes": total_bytes,
        "keep_handoffs": keep_handoffs,
        "candidates": candidates,
        "kept": kept,
        "archived": archived,
        "errors": errors,
        **_in_git([n for n in candidates if n in (tracked or ())]),
        **({"kept_note": "one with a `handoff_id` here waits for its reader: once dealt with, `ccx handoff --ack "
                         "<handoff_id> --by <reader> --state accepted` lets it go (from each one in `waits_for`; any "
                         "reader but the sender where there is none)"}
           if any("handoff_id" in k for k in kept) else {}),
    }


def _in_git(names: list[str]) -> dict:
    return {"tracked_by_git": names,
            "tracked_note": "these are in git: once archived, `git status` shows them as deleted"} if names else {}


def _prune_reports(root: Path, *, keep_days: float, now_ts: float, restored: set[str], auto: bool = False,
                   closing: bool = False) -> dict:
    rdir = root / ".ccx" / "reports"
    archive_dir = tidy.folder(root)
    careful = auto or closing                   # leaves what is in a git
    if not gitpaths.path_stays_inside(rdir, root):
        return {"total_files": 0, "total_bytes": 0, "keep_reports_days": keep_days,
                "candidates": [], "kept_count": 0, "archived": [],
                "errors": [{"rel": ".ccx/reports", "error": "unsafe_symlink_or_reparse"}]}
    if not gitpaths.path_stays_inside(archive_dir, root):
        return {"total_files": 0, "total_bytes": 0, "keep_reports_days": keep_days,
                "candidates": [], "kept_count": 0, "archived": [],
                "errors": [{"rel": ".ccx/archives", "error": "unsafe_symlink_or_reparse"}]}
    if not rdir.exists():
        return {"total_files": 0, "total_bytes": 0, "keep_reports_days": keep_days,
                "candidates": [], "kept_count": 0, "archived": [], "errors": []}
    if not rdir.is_dir():
        return {"total_files": 0, "total_bytes": 0, "keep_reports_days": keep_days,
                "candidates": [], "kept_count": 0, "archived": [],
                "errors": [{"rel": ".ccx/reports", "error": "unsafe_symlink_or_reparse"}]}

    cutoff = now_ts - keep_days * 86400.0
    total_files = 0
    total_bytes = 0
    candidates: list[dict] = []
    kept_count = 0
    archived: list[dict] = []
    errors: list[dict] = []
    tracked = _tracked(rdir)
    if tracked is None:
        errors.append({"rel": ".ccx/reports", "error": _NOT_ASKED})

    in_git = {_plain(n) for n in tracked or ()}
    for cur_str, dirs, files in os.walk(rdir, followlinks=False):
        cur = Path(cur_str)
        if careful and (os.path.lexists(cur / ".git")      # a clone someone put here, or a bare one: git's own files
                     or {"objects", "refs"} <= {*dirs} and "HEAD" in files):
            dirs[:] = []
            continue
        safe_dirs = []
        for d in sorted(dirs):
            dp = cur / d
            if gitpaths.is_link_or_reparse(dp):
                errors.append({"rel": dp.relative_to(rdir).as_posix(), "error": "skipped_symlink_or_reparse"})
            else:
                safe_dirs.append(d)
        dirs[:] = safe_dirs
        for name in sorted(files):
            item = cur / name
            if gitpaths.is_link_or_reparse(item):
                errors.append({"rel": item.relative_to(rdir).as_posix(), "error": "skipped_symlink_or_reparse"})
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            total_files += 1
            total_bytes += st.st_size
            rel = item.relative_to(rdir).as_posix()
            if st.st_mtime < cutoff and _REPORTS + rel not in restored \
                    and not (careful and (tracked is None or _plain(rel) in in_git)):
                candidates.append({"rel": rel, "bytes": st.st_size})
            else:
                kept_count += 1

    return {
        "total_files": total_files,
        "total_bytes": total_bytes,
        "keep_reports_days": keep_days,
        "candidates": candidates,
        "kept_count": kept_count,
        "archived": archived,
        "errors": errors,
        **_in_git([c["rel"] for c in candidates if c["rel"] in (tracked or ())]),
    }


def _put_away(root: Path, handoffs: dict, reports: dict, look: Callable[[], tuple[dict, dict]]) -> dict:
    """The candidates of both into one pack; what went and what did not is written into both. The pack, for the report.
    `look` finds the candidates again: only what still is one when the pack is ready is removed."""
    hdir = root / ".ccx" / "handoffs"
    sides = {n: n[:-len(".md")] + ".items.json" for n in handoffs["candidates"]}
    sides = {n: s for n, s in sides.items() if (hdir / s).is_file() and not gitpaths.is_link_or_reparse(hdir / s)}
    # a handoff's items first: they are made again from its text, which goes only when they have gone (tidy._drop)
    names = [_HANDOFFS + x for n in handoffs["candidates"] for x in (sides.get(n), n) if x]
    names += [_REPORTS + r["rel"] for r in reports["candidates"]]
    if not names:
        return {}

    def still() -> set[str]:
        h, r = look()
        return {_HANDOFFS + x for n in h["candidates"] for x in (sides.get(n), n) if x} \
            | {_REPORTS + x["rel"] for x in r["candidates"]}
    try:
        got = tidy.put_away(root, names, {
            "kind": "prune", "handoffs": len(handoffs["candidates"]), "reports": len(reports["candidates"]),
            "shown": {who: [n for n in had if packs.packable(n)] for who, had in (handoffs.get("shown") or {}).items()}},
            still)
    except (OSError, ValueError, oslock.Busy) as exc:       # nothing was removed
        for part, key in ((handoffs, "name"), (reports, "rel")):
            if part["candidates"]:
                part["errors"].append({key: ".ccx/archives", "error": str(exc) or type(exc).__name__})
        return {}
    gone = set(got["removed"])
    for n in handoffs["candidates"]:
        if _HANDOFFS + n in gone:
            handoffs["archived"].append({"name": n, "to": got["pack"], **({"sidecar": got["pack"]} if n in sides else {})})
    for r in reports["candidates"]:
        if _REPORTS + r["rel"] in gone:
            reports["archived"].append({"rel": r["rel"], "to": got["pack"], "bytes": r["bytes"]})
    for k in got["kept"]:
        if k["name"].startswith(_REPORTS):
            reports["errors"].append({"rel": k["name"][len(_REPORTS):], "error": k["why"]})
        else:
            handoffs["errors"].append({"name": k["name"][len(_HANDOFFS):], "error": k["why"]})
    for part, key in ((handoffs, "name"), (reports, "rel")):
        if len(part["errors"]) > _NAMED_MAX:
            part["errors"][_NAMED_MAX:] = [{key: f"... and {len(part['errors']) - _NAMED_MAX} more", "error": "not_listed"}]
    if not got["pack"]:
        return {}
    name = Path(got["pack"]).name
    return {"pack": {"name": name, "path": got["pack"], "bytes": got["bytes"], "files": len(gone),
                     "bring_back": f"ccx project prune --restore {name}"}}


def _run_output(p: Paths, rows: list[dict], *, apply: bool, keep_days: float, max_mb: float, now_ts: float) -> dict:
    """What the tools of this project's finished runs printed (events.*.log, stderr.*.log), into a pack in each run's own
    folder. The record, the brief, reviews and what an undo needs stay as they are."""
    old = tidy.old_output(rows, keep_days=keep_days, max_bytes=int(max_mb * (1 << 20)), now_ts=now_ts)
    out: dict = {"total_bytes": sum(r["bytes"] for r in rows), "keep_output_days": keep_days, "max_output_mb": max_mb,
                 "candidates": [{k: r[k] for k in ("run_id", "bytes", "why")} for r in old], "packed": [], "errors": []}
    for r in old if apply else ():
        try:
            got = tidy.put_run_away(p.runs, r)
        except (OSError, ValueError, oslock.Busy) as exc:
            out["errors"].append({"run_id": r["run_id"], "error": str(exc) or type(exc).__name__})
            continue
        if got["removed"]:
            out["packed"].append({"run_id": r["run_id"], "bytes": r["bytes"], "pack_bytes": got["bytes"]})
        out["errors"] += [{"run_id": r["run_id"], "error": f"{k['name']}: {k['why']}"} for k in got["kept"]]
    return out


def _same_or_inside(child: Path, parent: Path) -> bool:
    c = workspace.canonical(child)
    p = workspace.canonical(parent)
    return c == p or c.is_relative_to(p)


def _strictly_inside(child: Path, parent: Path) -> bool:
    c = workspace.canonical(child)
    p = workspace.canonical(parent)
    return c != p and c.is_relative_to(p)


@readscope.once
def _scan_runs(root: Path, p: Paths, *, keep_days: float, now_ts: float) -> tuple[dict, list[Path], set[str], set[str]]:
    """Read-only inventory of hub runs tied to this project; returns active cwds, protected ids, and seen run dirs.
    `output` in the first (prune_project takes it out): the finished ones with raw output, for `_run_output`. `here`
    (taken out too): every run of the project, {run_id, cwd, state, at_work, resumed_from, settled, waits_for, only, review, by_hand, judged}
    (`review`: owed.unsettled). `uncertain`: active runs whose worktree might be ours, kept out of `here` and `output`.
    `no_review` (taken out too): where the runs of any project worked whose review is owed."""
    output: list[dict] = []
    here: list[dict] = []
    uncertain: list[str] = []
    no_review: list[Path] = []
    cutoff = now_ts - keep_days * 86400.0
    active_cwds: list[Path] = []
    protected_run_ids: set[str] = set()
    seen_run_dirs: set[str] = set()
    total_runs = 0
    total_bytes = 0
    old_finished = 0
    running = 0
    if not p.runs.is_dir():
        return {
            "action": "report_only",
            "total_runs": 0,
            "total_bytes": 0,
            "old_finished_count": 0,
            "running_count": 0,
            "keep_runs_days": keep_days,
            "output": output,
            "here": here,
            "uncertain": uncertain,
            "no_review": no_review,
        }, active_cwds, protected_run_ids, seen_run_dirs

    root_can = workspace.canonical(root)
    ours: dict[tuple[Path, str | None], bool | None] = {}  # one worktree path can have served different projects

    for d in p.runs.iterdir():
        if not d.is_dir() or gitpaths.is_link_or_reparse(d):
            continue
        seen_run_dirs.add(d.name)
        rf = d / "run.json"
        if not rf.exists():
            # `delegate.py` creates p.runs/<run_id> and its worktree before publishing run.json.
            protected_run_ids.add(d.name)
            continue
        try:
            rec = ledger.read_record(rf)
        except (OSError, ValueError, RecursionError):
            rec = None
        if not isinstance(rec, dict) or not rec:
            protected_run_ids.add(d.name)
            continue
        state = rec.get("state")
        if state == "running":
            protected_run_ids.add(d.name)
        raw_cwd = rec.get("cwd")
        if not isinstance(raw_cwd, str) or not raw_cwd:
            continue
        try:
            cwd_path = workspace.canonical(Path(raw_cwd))
        except (OSError, ValueError, RuntimeError):     # RuntimeError: links in a circle (Python 3.12 and older)
            continue
        if (review := owed.unsettled(p, rec)) == "owed":
            no_review.append(cwd_path)
        asked = rec.get("asked_in")
        if asked is not None and not isinstance(asked, str):
            asked = ""  # malformed, not the same as a record without this field
        key = (cwd_path, asked)
        if key not in ours:
            ours[key] = _ownership(cwd_path, root_can, asked)
        if ours[key] is False:
            continue
        at_work = _at_work(p, rec, d)
        if ours[key] is None:
            if at_work:
                uncertain.append(d.name)
                active_cwds.append(cwd_path)
                protected_run_ids.add(d.name)
            continue
        here.append({"run_id": d.name, "cwd": cwd_path, "state": state, "at_work": at_work,
                     "resumed_from": _went_on_from(p, rec),
                     "settled": bool(rec.get("verdict") or rec.get("dismissed")), "waits_for": waits_for(rec), "only": _only(rec),
                     "review": review, "by_hand": owed.left_to_you(rec) if review else "",
                     "judged": bool(review and (v := rec.get("verdict")) and isinstance(v, dict) and not v.get("soft"))})
        total_runs += 1
        total_bytes += _dir_size(d)
        if state == "running" or at_work:       # at work with a closed record: a sub-agent its ccx left behind
            running += 1
            active_cwds.append(cwd_path)
            protected_run_ids.add(d.name)
        else:
            ts = rec.get("ts")
            if ledger.is_finite_num(ts) and ts < cutoff:
                old_finished += 1
            if raw := tidy.raw_state(d, rec):
                output.append(raw)

    return {
        "action": "report_only",
        "total_runs": total_runs,
        "total_bytes": total_bytes,
        "old_finished_count": old_finished,
        "running_count": running,
        "keep_runs_days": keep_days,
        "output": output,
        "here": here,
        "uncertain": uncertain,
        "no_review": no_review,
    }, active_cwds, protected_run_ids, seen_run_dirs


def _at_work(p: Paths, rec: dict, d: Path) -> bool:
    """The run, a late review of it with what comes of that, or a program that it left behind when it was stopped."""
    if recover.may_be_at_work(rec, d) or owed.being_made(p, d.name):
        return True
    if rec.get("host") not in (None, socket.gethostname()):
        return False
    told = left_of(ledger.attempts_of(rec))
    # (a stop that closed the record because the run's ccx was gone names them in its answer only)
    if not told and (rec.get("kind") != "user_stopped" or (ledger.final_holder(d) or (d, {"by": "run"}))[1].get("by") == "run"):
        return False
    left, whole = runners.still_at_work(d.name, told=told)
    return bool(left) or not whole and any(runners.pid_alive(n) for n, _, _ in told)


def belongs(cwd: Path, root: Path, *, asked_in: str | None = None) -> bool:
    """Is a run that worked in `cwd` one of the project at `root` (both canonical)? In it or in a worktree ccx made for it,
    and not in a project of its own that lies inside this one. Neither folder need exist any more."""
    return _ownership(cwd, root, asked_in) is True


def _ownership(cwd: Path, root: Path, asked_in: str | None) -> bool | None:
    """None: possibly a linked worktree of ours, but not enough evidence to put this run away."""
    if not _same_or_inside(cwd, root):
        # An external link can point at the usual sibling store. In that case the
        # requesting subproject still wins over the repository's directory name.
        beside = workspace.canonical(root.parent / workspace.SIBLING_WORKTREE_DIR / root.name)
        try:
            top, inside = readscope.held((_inside_store, root), lambda: _inside_store(root))
        except (OSError, RuntimeError):  # e.g. a circular link on Python 3.11
            inside = None
        if inside is not None and inside in cwd.parents and not inside.is_relative_to(top):
            try:
                return _linked_owner(cwd, root, top, inside, asked_in)
            except (OSError, RuntimeError, ValueError):
                return None
        if not _same_or_inside(cwd, beside):
            return False
    # A worktree holds a copy of its project's context file when that is in git: ask about the checkout it was made from.
    at = gitpaths.worktree_repo(cwd)
    if not (at and _same_or_inside(at, root)):
        linked = next((d for d in (cwd, *cwd.parents) if _strictly_inside(d, root) and (d / ".git").is_file()), None)
        at = gitpaths._group(linked) if linked else cwd
        at = cwd if at == linked else at                # a submodule is no worktree
    return not any((d / ".ccx" / "context.md").exists() for d in (at, *at.parents) if _strictly_inside(d, root))


def _inside_store(root: Path) -> tuple[Path, Path]:
    """make_worktree uses the checkout top even when the request is from a project below it."""
    # A damaged .git still marks a boundary. Its contents are checked separately, not used to skip the project.
    top = next((d for d in (root, *root.parents) if os.path.lexists(d / ".git")), root)
    return top, workspace.worktree_path(top, "", "inside")


def _project_scope(path: Path, root: Path) -> str:
    """Both paths were canonical when recorded. Stop at a project boundary before following any new link."""
    at = root
    for part in path.relative_to(root).parts:
        at = at / part
        if part == ".." or gitpaths.is_link_or_reparse(at):
            return "unknown"
        if (at / ".ccx" / "context.md").exists() or (at / ".git").exists():
            return "separate"
    return "here"


def _request_scope(asked_in: str | None, root: Path, top: Path) -> str:
    # A shared checkout says nothing about which subproject asked. Only an explicit request can select one.
    asked = Path(asked_in) if isinstance(asked_in, str) else None
    if asked and asked.is_absolute() and asked.is_relative_to(root):
        return _project_scope(asked, root)
    if root != top:
        return "separate"
    if asked_in is None:
        return "unspecified"
    if not asked or not asked.is_absolute() or ".." in asked.parts:
        return "unknown"
    return "outside"


def _tree_evidence(tree: Path, top: Path) -> str:
    """The registration survives a missing folder. An intact .git and backlink can also verify a checkout
    when the list is unavailable, even with a separate or linked common Git directory."""
    if os.path.lexists(top / ".git"):
        listed = readscope.held((checkouts, top), lambda: checkouts(top))
        registered = tree in listed if listed else None
    else:
        registered = False  # a project outside Git has no registrations, unlike a failed query
    try:
        tree.stat()
    except FileNotFoundError:
        if registered is None:
            return "uncertain"
        return "missing-registered" if registered else "missing"
    marker = tree / ".git"
    if marker.is_file():
        repo = readscope.held(("git-dirs", top), lambda: holds.repo_dirs(top))
        linked = holds.repo_dirs(tree)
        if not linked or linked[0] != tree or not repo or repo[0] != top:
            return "uncertain"
        _, common, own = linked
        if common == repo[1]:
            if own == common or registered is False or workspace.canonical(own / holds.path_in(own / "gitdir")) != marker:
                return "uncertain"
            return "verified"
    # No marker, a plain repository or one of somebody else's worktrees. A conflicting registration still counts.
    return "unregistered" if registered is False else "uncertain"


# An independent project is excluded before this table: Git registrations are shared across subprojects.
# Rows are the directory and Git evidence, columns the request. None: never archive, refuse close if active.
_LINKED_OWNER = {
    "verified":           {"here": True, "unspecified": True,  "outside": None,  "unknown": None},
    "missing-registered": {"here": True, "unspecified": None,  "outside": None,  "unknown": None},
    "missing":            {"here": True, "unspecified": None,  "outside": False, "unknown": None},
    "unregistered":       {"here": None, "unspecified": False, "outside": False, "unknown": None},
    "uncertain":          {"here": None, "unspecified": None,  "outside": None,  "unknown": None},
}


def _linked_owner(cwd: Path, root: Path, top: Path, inside: Path, asked_in: str | None) -> bool | None:
    tree = inside / cwd.relative_to(inside).parts[0]
    scope = _project_scope(cwd, tree)
    source = _request_scope(asked_in, root, top)
    if "separate" in (scope, source):
        return False
    if scope == "unknown":
        return None
    evidence = readscope.held((_tree_evidence, top, tree), lambda: _tree_evidence(tree, top))
    return _LINKED_OWNER[evidence][source]


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    git_exe = "git"
    try:
        git_exe = runners.git_exe(cwd) or "git"
        # Without what names another repository or folder (git sets it for a hook): with GIT_WORK_TREE there, git answers
        # for that folder whatever -C says, and a worktree with work in it looks clean.
        env = {**runners.real_objects({k: v for k, v in os.environ.items() if k not in (*workspace._REPO_VARS, "GIT_GRAFT_FILE")}),
               "GIT_OPTIONAL_LOCKS": "0"}
        return subprocess.run(
            [git_exe, "-c", "core.fsmonitor=false", "-C", str(cwd), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env,
            timeout=_GIT_TIMEOUT,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return subprocess.CompletedProcess([git_exe, *args], 1, "", str(exc))


def _base_ref(root: Path) -> str:
    sym = _git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if sym.returncode == 0 and sym.stdout.strip():
        target = sym.stdout.strip()
        if _git(root, "rev-parse", "--verify", "--quiet", target).returncode == 0:
            return target
    for ref in ("refs/remotes/origin/main", "refs/heads/main", "refs/remotes/origin/master", "refs/heads/master"):
        if _git(root, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
            return ref
    return "HEAD"


def _pushed(root: Path, head: str, base: str) -> bool:
    """Is this commit, merged into `base`, on a remote as well? Yes too when there is no remote to push to."""
    if base.startswith("refs/remotes/"):
        return True
    on = _git(root, "for-each-ref", "--count=1", "--contains", head, "--format=%(refname)", "refs/remotes")
    if on.returncode == 0 and on.stdout.strip():
        return True
    remotes = _git(root, "remote")
    return on.returncode == 0 and remotes.returncode == 0 and not remotes.stdout.strip()


def _parse_worktrees(text: str) -> list[dict]:
    items: list[dict] = []
    cur: dict = {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):].strip()
        elif line.startswith("branch "):
            cur["branch"] = line[len("branch "):].strip()
        elif line == "detached":
            cur["detached"] = True
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = True
        elif line == "prunable" or line.startswith("prunable "):
            cur["prunable"] = True
    if cur:
        items.append(cur)
    return items


def _has_git_op_in_progress(wt_path: Path) -> bool | None:
    """True if rebase/merge/bisect/cherry-pick/revert is active; None if git-dir cannot be read."""
    r = _git(wt_path, "rev-parse", "--git-dir")
    if r.returncode != 0 or not r.stdout.strip():
        return None
    gdir = Path(r.stdout.strip())
    if not gdir.is_absolute():
        gdir = wt_path / gdir
    return any((gdir / m).exists() for m in _IN_PROGRESS_GIT_MARKERS)


def _made_by_tool(wt_path: Path, rel: str) -> bool:
    """An ignored path a tool makes again: by a name only tools use, or a virtual environment or cache folder that
    says so itself. Anything else may be the only copy of something (#1868)."""
    parts = Path(rel).parts
    if parts[0] == ".ccx" and len(parts) > 1 and any(fnmatch.fnmatch(parts[1], own) for own in _CCX_OWN):
        return True
    if any(x in _REGENERABLE or x.endswith((".pyc", ".pyo")) for x in parts):
        return True
    at = wt_path
    for x in parts:
        at = at / x
        if gitpaths.is_link_or_reparse(at) or not at.is_dir():
            return False
        try:
            if (at / "pyvenv.cfg").is_file():       # (some tag it too: that does not cover someone's own file in it)
                return {c.name.lower() for c in at.iterdir()} <= _VENV_PARTS
            with open(at / "CACHEDIR.TAG", "rb") as fh:
                if fh.read(len(_CACHE_TAG)) == _CACHE_TAG:
                    return True
        except OSError:
            pass
    return False


def _lost_with_it(wt_path: Path) -> dict | None:
    """What `git worktree remove` would delete without a word, as `git status` does not show it: files git ignores and no
    tool makes again (a folder ignored whole is one entry), and tracked ones git was told not to look at. Or a submodule:
    git does not remove a worktree that has one. None: nothing."""
    tags = _git(wt_path, "ls-files", "-v", "-s", "-z")
    r = _git(wt_path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory",
             "--no-empty-directory")
    if r.returncode != 0 or tags.returncode != 0:
        return {"reason": "status_unreadable"}
    # assume-unchanged is a small letter, skip-worktree an S (also every file a sparse checkout leaves out: not there)
    entries = [(x[0], *x[2:].split("\t", 1)) for x in tags.stdout.split("\0") if "\t" in x]    # letter, "mode id stage", name
    if any(info.startswith("160000 ") for _, info, _ in entries):
        return {"reason": "has_submodules"}
    hidden = [name for tag, _, name in entries if (tag.islower() or tag == "S") and os.path.lexists(wt_path / name)]
    if hidden:
        return {"reason": "hidden_from_status", "hidden": hidden[:_NAMED_MAX], "hidden_count": len(hidden)}
    found: list[str] = []
    try:
        for x in filter(None, r.stdout.split("\0")):
            # .ccx/ ignored whole: say what is in it, and leave out what ccx itself makes again
            found += [f".ccx/{c.name}" for c in sorted((wt_path / x).iterdir())] if x == ".ccx/" else [x]
    except OSError:
        return {"reason": "status_unreadable"}
    ignored = [x for x in found if not _made_by_tool(wt_path, x)]
    return {"reason": "ignored_files", "ignored": ignored[:_NAMED_MAX], "ignored_count": len(ignored)} if ignored else None


def _is_run_dir_active_or_starting(p: Paths, run_id: str) -> bool:
    """Re-check a single run directory right before removal to close cross-process startup races."""
    if not run_id or not p.runs.is_dir():
        return False
    d = p.runs / run_id
    if not d.exists():
        return False
    rf = d / "run.json"
    if not rf.exists():
        return True
    try:
        rec = ledger.read_record(rf)
    except (OSError, ValueError, RecursionError):
        return True
    return not isinstance(rec, dict) or not rec or rec.get("state") == "running"


def _has_concurrent_run_for_worktree(
    p: Paths,
    wt_path: Path,
    run_id_hint: str,
    known_run_dirs: set[str],
    scan_started_at: float,
) -> bool:
    """Re-check hub run dirs right before removal, catching both matching run ids and concurrent resume runs."""
    if (_is_run_dir_active_or_starting(p, wt_path.name)
            or (run_id_hint and _is_run_dir_active_or_starting(p, run_id_hint))):
        return True
    if not p.runs.is_dir():
        return False
    try:
        entries = list(p.runs.iterdir())
    except OSError:
        return True
    for d in entries:
        if not d.is_dir() or gitpaths.is_link_or_reparse(d):
            continue
        is_new = d.name not in known_run_dirs
        rf = d / "run.json"
        if not rf.exists():
            if is_new:
                return True
            continue
        if not is_new:
            try:
                if rf.stat().st_mtime < scan_started_at - 2.0:
                    continue
            except OSError:
                continue
        try:
            rec = ledger.read_record(rf)
        except (OSError, ValueError, RecursionError):
            if is_new:
                return True
            continue
        if not isinstance(rec, dict) or not rec:
            if is_new:
                return True
            continue
        if rec.get("state") != "running":
            continue
        raw_cwd = rec.get("cwd")
        if not isinstance(raw_cwd, str) or not raw_cwd:
            if is_new:
                return True
            continue
        try:
            cwd_path = workspace.canonical(Path(raw_cwd))
        except (OSError, ValueError, RuntimeError):
            if is_new:
                return True
            continue
        if _same_or_inside(cwd_path, wt_path):
            return True
    return False


def _prune_worktrees(
    root: Path,
    p: Paths,
    *,
    keep_runs_days: float,
    now_ts: float,
    apply: bool,
    current_cwd: Path | None,
    leave: frozenset[Path] = frozenset(),
) -> tuple[dict, dict]:
    if not (root / ".git").exists():
        runs, _, _, _ = _scan_runs(root, p, keep_days=keep_runs_days, now_ts=now_ts)
        return runs, {"candidates": [], "kept": [], "removed": [], "errors": []}

    try:
        wt_lock = workspace._worktree_lock(root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        runs, _, _, _ = _scan_runs(root, p, keep_days=keep_runs_days, now_ts=now_ts)
        return runs, {"candidates": [], "kept": [], "removed": [],
                      "errors": [{"error": str(exc) or "git worktree lock failed"}]}

    with wt_lock:
        listed = _git(root, "worktree", "list", "--porcelain")
        # Scan hub runs AFTER listing worktrees so a concurrent `ccx run --worktree`
        # (which creates p.runs/<id> before make_worktree) cannot slip between them.
        scan_started_at = time.time()
        runs, active_cwds, protected_run_ids, known_run_dirs = _scan_runs(
            root, p, keep_days=keep_runs_days, now_ts=now_ts,
        )
        if listed.returncode != 0:
            return runs, {"candidates": [], "kept": [], "removed": [],
                          "errors": [{"error": listed.stderr.strip() or "git worktree list failed"}]}

        root_can = workspace.canonical(root)
        cur_can = workspace.canonical(current_cwd) if current_cwd else None
        wt_sibling, wt_inside = workspace.worktree_places(root)
        base = _base_ref(root)

        parsed = _parse_worktrees(listed.stdout)
        all_wt_paths: list[Path] = []
        for entry in parsed:
            rp = entry.get("path")
            if not rp:
                continue
            try:
                all_wt_paths.append(workspace.canonical(Path(rp)))
            except OSError:
                continue

        candidates: list[dict] = []
        kept: list[dict] = []
        removed: list[dict] = []
        errors: list[dict] = []

        for item in parsed:
            raw_path = item.get("path")
            if not raw_path:
                continue
            try:
                wt_path = workspace.canonical(Path(raw_path))
            except OSError as exc:
                errors.append({"path": raw_path, "error": str(exc)})
                continue
            if wt_path == root_can:
                continue
            # Only inspect linked worktrees strictly inside ccx's own worktree roots.
            if not (_strictly_inside(wt_path, wt_sibling) or _strictly_inside(wt_path, wt_inside)):
                continue
            wt_str = str(wt_path)
            branch = item.get("branch", "")
            short_branch = branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else branch
            if cur_can and _same_or_inside(cur_can, wt_path):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "current_working_directory"})
                continue
            if item.get("locked"):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "locked"})
                continue
            if not item.get("detached") and not short_branch.startswith("ccx/"):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "non_ccx_branch"})
                continue
            if any(_strictly_inside(other, wt_path) for other in all_wt_paths):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "has_nested_worktree"})
                continue
            run_id_hint = short_branch[len("ccx/"):] if short_branch.startswith("ccx/") else ""
            if (any(_same_or_inside(a, wt_path) for a in active_cwds)
                    or wt_path.name in protected_run_ids
                    or (run_id_hint and run_id_hint in protected_run_ids)):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "active_run"})
                continue
            if any(_same_or_inside(x, wt_path) for x in runs["no_review"]):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "review_owed",
                             **({"state": _work_in(root, wt_path, base)} if wt_path.exists() else {})})
                continue
            if not wt_path.exists():
                kept.append({"path": wt_str, "branch": short_branch, "reason": "missing_path"})
                continue
            op = _has_git_op_in_progress(wt_path)
            if op is None:
                kept.append({"path": wt_str, "branch": short_branch, "reason": "status_unreadable"})
                continue
            if op:
                kept.append({"path": wt_str, "branch": short_branch, "reason": "git_operation_in_progress"})
                continue
            st = _git(wt_path, "status", "--porcelain", "--untracked-files=all")
            if st.returncode != 0:
                kept.append({"path": wt_str, "branch": short_branch, "reason": "status_unreadable"})
                continue
            if st.stdout.strip():
                kept.append({"path": wt_str, "branch": short_branch, "reason": "dirty_working_tree"})
                continue
            # Re-read HEAD after status check to close the TOCTOU window against concurrent commits.
            fresh_head = _git(wt_path, "rev-parse", "--verify", "HEAD")
            if fresh_head.returncode != 0 or not fresh_head.stdout.strip():
                kept.append({"path": wt_str, "branch": short_branch, "reason": "status_unreadable"})
                continue
            head = fresh_head.stdout.strip()
            if _git(root, "merge-base", "--is-ancestor", head, base).returncode != 0:
                kept.append({"path": wt_str, "branch": short_branch, "reason": "unmerged_commits"})
                continue
            if not _pushed(root, head, base):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "unpushed_commits"})
                continue
            if lost := _lost_with_it(wt_path):
                kept.append({"path": wt_str, "branch": short_branch, **lost})
                continue
            if any(_same_or_inside(x, wt_path) for x in leave):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "unfinished"})
                continue
            # Re-check hub run dirs right before removal (covers both matching run ids and concurrent resume runs).
            if _has_concurrent_run_for_worktree(p, wt_path, run_id_hint, known_run_dirs, scan_started_at):
                kept.append({"path": wt_str, "branch": short_branch, "reason": "active_run"})
                continue
            entry = {"path": wt_str, "branch": short_branch, "head": head}
            candidates.append(entry)
            if apply:
                rm = _git(root, "worktree", "remove", str(wt_path))
                if rm.returncode == 0:
                    removed.append(entry)
                else:
                    errors.append({"path": wt_str, "error": rm.stderr.strip() or "git worktree remove failed"})

        return runs, {
            "base": base,
            "candidates": candidates,
            "kept": kept,
            "removed": removed,
            "errors": errors,
        }


def prune_project(
    root: Path,
    p: Paths,
    *,
    apply: bool = False,
    keep_handoffs: int = DEFAULT_KEEP_HANDOFFS,
    keep_reports_days: float = DEFAULT_KEEP_REPORTS_DAYS,
    keep_runs_days: float = DEFAULT_KEEP_RUNS_DAYS,
    prune_worktrees: bool = True,
    current_cwd: Path | None = None,
    run_output: bool = False,
    keep_output_days: float = DEFAULT_KEEP_OUTPUT_DAYS,
    max_output_mb: float = DEFAULT_MAX_OUTPUT_MB,
    auto: bool = False,
    closing: bool = False,
    leave: frozenset[Path] = frozenset(),
) -> dict:
    """What of a project is old: with `apply`, stale handoffs and reports go into one pack and clean merged ccx worktrees
    are removed; with `run_output` too, what its finished runs' tools printed goes into a pack in each run's folder.
    `auto`: as `tidy_now` does it, with nobody looking at the list first. `closing`: as `ccx project close` does it.
    `leave`: folders whose worktree stays although it is clean and merged."""
    if isinstance(keep_handoffs, bool) or keep_handoffs < 0:
        raise ValueError("keep_handoffs must be >= 0")
    if isinstance(keep_reports_days, bool) or not math.isfinite(keep_reports_days) or keep_reports_days < 0:
        raise ValueError("keep_reports_days must be a finite number >= 0")
    if isinstance(keep_runs_days, bool) or not math.isfinite(keep_runs_days) or keep_runs_days < 0:
        raise ValueError("keep_runs_days must be a finite number >= 0")
    for name, x in (("keep_output_days", keep_output_days), ("max_output_mb", max_output_mb)):
        if isinstance(x, bool) or not math.isfinite(x) or x < 0:
            raise ValueError(f"{name} must be a finite number >= 0")

    root_can = workspace.canonical(root)
    now_ts = time.time()
    unknown: list[str] = []                     # why it is not known what was brought back lately

    def look() -> tuple[dict, dict]:
        restored, why = (set(), "") if closing else tidy.restored(root_can)     # read once for both, and judged by that
        if why:
            unknown.append(why)
            if auto:
                return {"candidates": []}, {"candidates": []}
        return (_prune_handoffs(root_can, keep_handoffs=keep_handoffs, restored=restored, auto=auto, closing=closing),
                _prune_reports(root_can, keep_days=keep_reports_days, now_ts=now_ts, restored=restored, auto=auto, closing=closing))
    handoffs, reports = look()
    if auto and unknown:
        raise ValueError(unknown[0])
    if auto and 0 < (few := len(handoffs["candidates"])) < AUTO_MIN_HANDOFFS:       # not a pack a day with one in it
        handoffs.update(candidates=[], waiting_for_more=few)
    pack = _put_away(root_can, handoffs, reports, look) if apply else {}
    handoffs.pop("shown", None)
    if unknown:                                 # by hand, where the list is looked at first, it goes on
        handoffs["errors"].append({"name": "restored.json", "error": unknown[0]})
    if prune_worktrees:
        runs, worktrees = _prune_worktrees(
            root_can, p, keep_runs_days=keep_runs_days, now_ts=now_ts, apply=apply, current_cwd=current_cwd,
            leave=leave,
        )
    else:
        runs, _, _, _ = _scan_runs(root_can, p, keep_days=keep_runs_days, now_ts=now_ts)
        worktrees = {"skipped": True, "candidates": [], "kept": [], "removed": [], "errors": []}
    runs.pop("here")
    runs.pop("uncertain")
    runs.pop("no_review")
    output = _run_output(p, runs.pop("output"), apply=apply and run_output, keep_days=keep_output_days,
                         max_mb=max_output_mb, now_ts=now_ts)
    return {
        "mode": "apply" if apply else "dry-run",
        "project": str(root_can),
        "handoffs": handoffs,
        "reports": reports,
        **pack,
        **tidy.packs_of(root_can, _NAMED_MAX),
        "runs": runs,
        "run_output": output,
        "worktrees": worktrees,
    }


# ------------------------------------------------------------------ worktrees that are the person's to decide on
def not_ccxs(root: Path, cwd: Path | None = None, leave: frozenset[Path] = frozenset()) -> list[dict]:
    """The linked worktrees of this repository that ccx never clears from here, whatever is in them, because the branch or
    the place is not one it made, or the project is only a folder of the repository: {"path", "branch", "bytes", "state"}.
    `state`: `merged` (nothing in it that is not elsewhere; another program may still be at work in it), `unfinished`
    (something in `leave` lies in it), or a reason as in `kept`. Reads only."""
    root = workspace.canonical(root)
    top = root if (root / ".git").exists() else _top(root)
    listed = _git(top, "worktree", "list", "--porcelain") if top else None
    if listed is None or listed.returncode != 0:
        return []
    items = []
    for item in _parse_worktrees(listed.stdout):
        try:
            items.append((workspace.canonical(Path(item["path"])), item))
        except (KeyError, OSError):
            continue
    # ccx's own, of this checkout and of any other: those are for `ccx project prune` there
    # (`root` by itself: for a submodule git names its git folder as the first one)
    ccxs = {d for c in ([root, *(c for c, _ in items)] if top == root else ()) for d in workspace.worktree_places(c)}
    found = []
    # The first one is the main checkout, also when the project is a linked worktree itself.
    for wt, item in items[1:]:
        branch = (item.get("branch") or "").removeprefix("refs/heads/")
        ours = not ccxs.isdisjoint(wt.parents) and (item.get("detached") or branch.startswith("ccx/"))
        if not ours and wt != top and os.path.lexists(wt):
            found.append((wt, branch, item))
    if not found:
        return []
    base = _base_ref(top)

    def look(one: tuple[Path, str, dict]) -> dict:
        wt, branch, item = one
        state = ("current_working_directory" if cwd and _same_or_inside(workspace.canonical(cwd), wt)
                 else "locked" if item.get("locked")
                 else "has_nested_worktree" if any(wt in other.parents for other, _ in items)
                 else _work_in(top, wt, base))
        if state == "merged" and any(_same_or_inside(x, wt) for x in leave):
            state = "unfinished"
        try:
            size = _dir_size(wt)
        except OSError:                 # a folder this user may not look into
            size = 0
        return {"path": str(wt), "branch": branch, "bytes": size, "state": state}
    with ThreadPoolExecutor(max_workers=8) as pool:         # git is asked five times for each
        out = list(pool.map(look, found))
    return sorted(out, key=lambda w: (w["state"] != "merged", -w["bytes"]))


def _top(folder: Path) -> Path | None:
    r = _git(folder, "rev-parse", "--show-toplevel")
    return workspace.canonical(Path(r.stdout.strip())) if r.returncode == 0 and r.stdout.strip() else None


def checkouts(root: Path) -> list[Path]:
    """The main checkout of the repository `root` is in and all linked worktrees; [] without git or an answer."""
    root = workspace.canonical(root)
    top = root if (root / ".git").exists() else _top(root)
    listed = _git(top, "worktree", "list", "--porcelain") if top else None
    if listed is None or listed.returncode != 0:
        return []
    out = [top]
    for item in _parse_worktrees(listed.stdout):
        try:
            out.append(workspace.canonical(Path(item["path"])))
        except (KeyError, OSError):
            continue
    return list(dict.fromkeys(out))


class RunAt(NamedTuple):
    run_id: str
    cwd: Path
    piece: str          # of a queue; "": it was for none
    open: bool          # at work; cut off or waiting (waits_for) and nobody went on with it or set it aside; its review unsettled
    waits: bool         # it could change files, and nobody said yes to it, set it aside or took it over
    wrong: bool         # judged wrong


def _is_answer(rec: dict) -> bool:
    """An answer to a message in the conversation of an earlier run: it has that run's label, and is none of its work."""
    return bool(rec.get("resumed_from")) and not rec.get("continued") and rec.get("resume_chain") == 0


def _went_on_from(p: Paths, rec: dict) -> str | None:
    """The run whose work this one took over. None also for a new piece of work in the same conversation (`continued`), an
    answer to a message and one that was set aside: what those came from waits as before."""
    up, route = rec.get("resumed_from"), rec.get("route")
    if not up and isinstance(route, dict) and route.get("carried_on"):
        from . import jobcost
        try:
            up = jobcost.carried_from(p, rec)
        except (OSError, ValueError, KeyError, TypeError):      # not known: then that one still waits
            up = None
    return up if isinstance(up, str) and not (rec.get("continued") or rec.get("dismissed") or _is_answer(rec)) else None


def _only(rec: dict) -> str:
    """What keeps it from having changed files: "idle" (its AI never began), "look" (it was to change none), both, or ""."""
    look = "look" if rec.get("mode") == "read" else ""
    if rec.get("kind") in NOTHING_RAN or rec.get("kind") in ("env", "user_stopped") and not ledger.attempts_of(rec):
        return "idle " + look
    return look


def waits_for(rec: dict) -> str:
    """What a run that is over waits for, to be gone on with where it stopped: "answer" (it says that it cannot go on
    without one), "env" (something on this computer to be put right, or a tool too new for this ccx), "limit" (quota, a model that is full or not there, a
    login, budget, time, a crash); "" for nothing. Not one that the person stopped, a one-shot question, a review or another run of ccx's own; and not a
    piece of a queue: the queue says what becomes of that."""
    if (rec.get("state") == "running" or rec.get("verdict") or rec.get("dismissed") or rec.get("ephemeral") or _is_answer(rec)
            or str(rec.get("label") or "").startswith((*ledger.OWN_LABELS, "q:"))):
        return ""
    kind, said = rec.get("kind"), rec.get("result")
    if kind == "env":
        return "env"
    if rec.get("auth_problem") or rec.get("stopped_midway") or kind in (
            "quota", "capacity", "model", "auth", "over_budget", "max_usd", "timeout"):
        return "limit"
    # (needs_write: it only looked, and what it asks for is another run)
    return "answer" if isinstance(said, dict) and said.get("status") == "blocked" and kind != "needs_write" else ""


def gone_on_with(runs: Iterable[tuple[str, str | None, str]]) -> set[str]:
    """The runs that a later one went on with, of (run, the one it went on from, `_only`). One that only looked at work that
    could change files took over nothing, one whose AI never began took over nothing at all; what went on from such a one
    went on from the work before it too."""
    ups, only, out = {}, {}, set()
    for rid, up, what in runs:
        ups[rid], only[rid] = up, what
    for rid, up in ups.items():
        seen: set[str] = set()
        while up and up not in seen and "idle" not in only[rid]:
            seen.add(up)
            if only[rid] != "look" or "look" in only.get(up, ""):
                out.add(up)
            up = ups.get(up) if only.get(up) else None
    return out


@readscope.once
def runs_places(p: Paths) -> list[RunAt]:
    """The runs of all projects whose record can be read, and where each worked."""
    seen, went_on, taken_over, looks = [], [], set(), {}
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        try:
            rec = ledger.read_record(d / "run.json")
            cwd = workspace.canonical(Path(rec["cwd"]))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):        # RuntimeError: too deep, or links in a circle
            continue
        cut_off = waits_for(rec) or rec.get("state") in ("running", "interrupted") and not (rec.get("verdict") or rec.get("dismissed"))
        review = owed.unsettled(p, rec)
        label = str(rec.get("label") or "")
        said = assessment.assess(rec)["decision"]
        piece = label[2:] if label.startswith("q:") and not _is_answer(rec) else ""
        only = _only(rec)
        work = not _is_answer(rec) and not only
        went_on.append((d.name, up := _went_on_from(p, rec), only))
        if work:                                # one that only looked at it took over nothing
            taken_over.add(up)
        elif up:
            looks[d.name] = up
        seen.append((RunAt(d.name, cwd, piece, bool(review) or _at_work(p, rec, d),
                           work and not (rec.get("dismissed") or said == "accepted"), said == "rejected"), cut_off))
    for run in [*taken_over]:                   # what went on from a look went on from what that looked at
        while run := looks.pop(run, None):
            taken_over.add(run)
    gone_on = gone_on_with(went_on)
    return [r._replace(open=r.open or (cut_off and r.run_id not in gone_on), waits=r.waits and r.run_id not in taken_over)
            for r, cut_off in seen]


def as_typed(path: Path | str) -> str | None:
    """A path as a word of a command that a person may paste into a shell. None: on Windows there is no way to write it
    that cmd and PowerShell both read as this path."""
    s = str(path)
    if os.name == "nt":
        return None if re.search("[$`%&|<>^;\u201c-\u201f]|\\\\$", s) else f'"{s}"'    # (PowerShell takes the curly ones for quotes)
    return shlex.quote(s) if re.search("[$`!\"\\\\\n]", s) else f'"{s}"'


def _work_in(root: Path, wt: Path, base: str) -> str:
    busy = _has_git_op_in_progress(wt)
    st = _git(wt, "status", "--porcelain", "--untracked-files=all")
    head = _git(wt, "rev-parse", "--verify", "HEAD").stdout.strip()
    if busy is None or st.returncode != 0 or not head:
        return "status_unreadable"
    if busy:
        return "git_operation_in_progress"
    if st.stdout.strip():
        return "dirty_working_tree"
    if _git(root, "merge-base", "--is-ancestor", head, base).returncode != 0:
        return "unmerged_commits"
    if not _pushed(root, head, base):
        return "unpushed_commits"
    return (_lost_with_it(wt) or {"reason": "merged"})["reason"]


def summed_up(worktrees: list[dict]) -> dict:
    """What to show of `not_ccxs`: how much there is of each kind, and the first ones by name."""
    kinds: dict[str, dict] = {}
    for w in worktrees:
        k = kinds.setdefault(w["state"], {"count": 0, "bytes": 0})
        k["count"] += 1
        k["bytes"] += w["bytes"]
    return {"count": len(worktrees), "bytes": sum(w["bytes"] for w in worktrees), "by_state": kinds,
            "list": worktrees[:_NAMED_MAX],
            "note": "ccx clears none of these from here: it did not make the branch or the folder, or the project is only a "
                    "folder of the repository. Those that are `merged` hold nothing that is not in git elsewhere, and no "
                    "run of ccx needs them. Whether another program is still at work there ccx cannot tell: remove them in "
                    "the program that opened them."}


# ------------------------------------------------------------------ by itself, once a day
def tidy_now(p: Paths, cwd: Path, cfg: dict) -> dict | None:
    """What a session start sets off in the background (ccx/archive_worker.py), with `tidy.auto` on: `prune_project` for
    the project `cwd` is in, once a day. Packs only, worktrees stay. None: off, no project here, done today, or another
    start is at it."""
    if not auto_on(cfg) or any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        return None                 # (git would answer for the repository named there: another day then)
    git = project.git_dirs(cwd)
    root = project.find_root(git=git)
    # not in a linked worktree with a .ccx of its own: an archives folder there would keep it from being removed
    if root is None or (git.own != git.common and git.common is not None and root != git.common.parent) or not tidy.auto_due(root):
        return None
    try:
        with tidy.auto_lock(root):
            return _tidy_now(p, root) if tidy.auto_due(root) else None
    except oslock.Busy:
        return None


def _tidy_now(p: Paths, root: Path) -> dict:
    tidy.note_auto(root, {"state": "started"})          # before the work: one cut off is not begun again at each start
    try:
        got = prune_project(root, p, apply=True, prune_worktrees=False, run_output=True, auto=True)
    except Exception as e:  # noqa: BLE001 — in the background: said in the list `ccx project prune` shows
        return tidy.note_auto(root, {"state": "failed", "error": str(e) or type(e).__name__})
    errors = [*got["handoffs"]["errors"], *got["reports"]["errors"], *got["run_output"]["errors"]]
    return tidy.note_auto(root, {
        "state": "done", "handoffs": len(got["handoffs"]["archived"]), "reports": len(got["reports"]["archived"]),
        "runs": len(got["run_output"]["packed"]), **({"pack": got["pack"]["name"]} if "pack" in got else {}),
        **({"errors": errors[:5], "errors_total": len(errors)} if errors else {})})


def auto_on(cfg: dict) -> bool:
    opts = cfg.get("tidy")
    return isinstance(opts, dict) and opts.get("auto") is True
