"""The runs of a queue piece: which ones it started, whether a result belongs to its latest start, and which `ccx q run`
works on the queue now. Read by the queue commands, the page and the workbench. Reads only."""
from __future__ import annotations

import functools
import json
import socket
import subprocess
import time
from pathlib import Path

from . import holds, ledger, queue as wq
from .fixrounds import FIX_ROUND_STEP
from .osproc import git_exe, pid_alive
from .printed import _is_run_id
from .runners import same_process
from .verdicts import receipt_matches
from .workspace import canonical, worktree_repo

RUNNER = "run.lock"                     # the live `q run` / `q resume` of this queue: {"pid", "pid_start", "started"}
LOCK_WAIT_S = 1.0                       # a scanner lets go, and a new owner has written who it is, well within this


def _current_receipt(p, it: dict, rec: dict) -> bool:
    """Bind the worker's result to its attempt and the run (including fix rounds) to this queue dispatch."""
    if rec.get("kind") == "stale_receipt":
        return False  # already logged by delegate
    if "dispatch_id" not in rec:
        return True  # pre-#1338
    rid = rec["run_id"]
    if it.get("live"):
        expected = {"task_id": it["id"], "dispatch_id": it["live"]}
        received = {"task_id": rec.get("task_id"), "dispatch_id": rec.get("queue_dispatch_id", rid)}
        if not receipt_matches(p, expected, received, rid):
            return False
    return rec.get("result") is None or receipt_matches(p, rec, rec["result"], rid)


def _names(rec: Path, iid: str) -> bool:
    """Does what is left of a damaged record name this piece? One of other work stays damaged, and must not hold this up for ever."""
    try:
        return f'"q:{iid}"'.encode() in rec.read_bytes()
    except OSError:
        return True


def _legacy_fix(rec: dict) -> bool:
    """A lead's resume says round zero. A receipt older than this field can still be a fix."""
    return bool(rec.get("review_of")) or rec.get("review_round", 1) not in (0, "0", None, "")


def _legacy_parent(rec: dict) -> str | None:
    """The best available link before receipts recorded the owning dispatch."""
    link = rec.get("review_of") or rec.get("resumed_from")
    return link if _is_run_id(link) else None


def _of_dispatch(rec: dict, live: str) -> bool:
    """An explicit queue owner takes precedence over links to an earlier conversation."""
    if "queue_dispatch_id" in rec:
        return rec["queue_dispatch_id"] == live
    return rec.get("run_id") == live or (
        "dispatch_id" not in rec and _legacy_fix(rec) and _legacy_parent(rec) == live)


def model_refused_fix(rec: dict) -> bool:
    """Only a final model decision about the fix stops retries of the reviewed piece."""
    gate = rec.get("model_allowlist")
    return (rec.get("kind") == "review_issues" and rec.get("state") == "finished"
            and isinstance(gate, dict) and gate.get("step") == FIX_ROUND_STEP and gate.get("action") == "stop")


def _fix_refused(parent: dict) -> bool:
    """Did the parent rule out a fix before it started? A stop or a verdict can come after a paid fix."""
    cap = parent.get("max_usd")
    if isinstance(cap, dict) and cap.get("stopped_before") == "fix round":
        return True
    review = parent.get("review") or {}
    if not isinstance(review, dict):
        return False
    if review.get("late"):
        # The reason alone can also mean that attaching a paid fix failed.
        return parent.get("late_fix_refused") is True and bool(parent.get("fix_round_not_started"))
    if parent.get("fix_round_not_started") or parent.get("repo_settings_not_compared"):
        return True
    if parent.get("state") == "finished" and "session_id" in parent and parent["session_id"] is None:
        return True  # delegate needs a session. Older records can omit the field even when a fix ran.
    earlier = parent.get("model_allowlist_earlier")
    stops = earlier if isinstance(earlier, list) else ()
    return any(isinstance(stop, dict) and stop.get("step") == FIX_ROUND_STEP
               for stop in (parent.get("model_allowlist"), *stops))


def item_runs(p, root: Path, it: dict, unread: list[str] | None = None) -> list[dict]:
    """The ccx runs this item started since it last went 'doing' (label q:<id>, this project), oldest first: the
    first run and a review's fix round. Found from the runs folder because the item hears of them only when
    run() returns, which a killed `q run` never reaches. `unread` takes the ids still needed for recovery,
    including a missing parent or a previously seen fix (#1632, #2258)."""
    since = time.strftime("%Y%m%d-%H%M%S", time.localtime(float(it.get("updated") or it.get("added") or 0) - 5))
    live = it.get("live")
    if live:       # named before the row was written, which may have waited long for the queue (#1632)
        since = min(since, str(live)[:15])  # include a fix in the same second with a smaller random suffix
    pending = live and it.get("pending_cost") == live
    pending_fixes = frozenset(it.get("pending_fixes") or ()) if pending else frozenset()
    waiting = set(pending_fixes)
    owned = set()
    refused = set()
    out = []
    for d in sorted(p.runs.iterdir()) if p.runs.exists() else ():
        if (d.name < since and d.name not in waiting) or not (d / "run.json").exists():
            continue
        try:
            rec = ledger.read_record(d / "run.json")
            if not isinstance(rec, dict):
                raise ValueError("no record")
            piece = rec.get("label") == f"q:{it['id']}"
            # A redirected checkout can hide *both* receipts. Record ownership before checking the path.
            if live and (d.name == live or piece and _of_dispatch(rec, live)):
                owned.add(d.name)
            elif not piece or rec.get("queue_dispatch_id", live) != live:
                # A refused file could have been another piece's. Once that is clear it no longer holds us up.
                waiting.discard(d.name)
            if piece and _here(Path(rec.get("cwd") or ""), root):
                # A malformed link is not the absence of a link. Neither accept this
                # answer by position nor close its review as though no fix had run.
                if (live and d.name != live and "dispatch_id" not in rec and "queue_dispatch_id" not in rec
                        and d.name not in (it.get("run"), it.get("again_of"))):
                    if not _legacy_fix(rec) or _legacy_parent(rec) is not None:
                        waiting.discard(d.name)
                    elif any(rec.get(k) not in (None, "") for k in ("review_of", "resumed_from")):
                        refused.add(d.name)
                        continue
                # The launcher can still vouch for its own session and spend after rejecting the answer.
                if (live and rec.get("kind") == "stale_receipt" and rec.get("state") == "finished"
                        and rec.get("run_id") == d.name and rec.get("task_id") == it["id"]
                        and rec.get("queue_dispatch_id", d.name) == live):
                    out.append({**rec, "ok": False, "result": None})
                elif _current_receipt(p, it, rec):
                    out.append(rec)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:                 # refused, or damaged: whose it is and how it ended is not known
            if unread is not None and (isinstance(e, OSError) or d.name == it.get("live") or _names(d / "run.json", it["id"])):
                refused.add(d.name)
    ordered = _by_start(out)
    if not live:
        if unread is not None:
            unread.extend(sorted(refused))
        return ordered
    # Pre-#1338 receipts do not name the dispatch. The time window can include a paid earlier try.
    # Start at the live run and follow its fixes, including old ones without an explicit parent.
    current = []
    for rec in ordered:
        if _of_dispatch(rec, live):
            current.append(rec)
        elif current and "dispatch_id" not in rec and "queue_dispatch_id" not in rec and _legacy_fix(rec):
            parent = rec.get("review_of") or rec.get("resumed_from")
            guess = (not parent and current[-1].get("kind") == "review_issues" and not _fix_refused(current[-1])
                     and rec.get("run_id") not in (it.get("run"), it.get("again_of"))
                     and (not pending or rec.get("run_id") in pending_fixes)
                     and not refused and not owned - {live} and not waiting - {rec.get("run_id")})
            if parent == current[-1]["run_id"] or guess:
                current.append(rec)
    current.sort(key=lambda rec: rec["run_id"] != live)  # the queue owner precedes its fixes even without timestamps
    if unread is not None:
        found = {r["run_id"] for r in current}
        parent = current[0] if live in found else {}
        if parent.get("kind") == "review_issues" and (_fix_refused(parent) or len(found & owned) == 2):
            # The only possible fix (fixrounds.fix_rounds) was explicitly refused or found by its link.
            # Drop guesses, not records known to belong to this dispatch.
            waiting.clear()
        elif current and current[-1].get("kind") == "review_issues":
            waiting.update(refused)  # a refused file might be the fix it started
        if pending or owned or live in refused:
            owned.add(live)  # a fix alone cannot prove which checkout and branch the queue dispatched
        unread.extend(sorted((owned | waiting) - found))
    return current


def _by_start(recs: list[dict]) -> list[dict]:
    """Oldest first by the record's own start time (`ts`, with fractions). The run folder's name only has whole
    seconds and, in an id of an older ccx, 4 random digits, so a first run and its fix round begun in the same second came out in either order.
    Same or missing time: the run another one points to (review_of, resumed_from) goes first, then the folder name."""
    by_id = {r.get("run_id"): r for r in recs}

    def depth(r: dict) -> int:
        n, seen = 0, set()
        while True:
            up = by_id.get(_legacy_parent(r))
            if up is None or id(up) in seen:
                return n
            seen.add(id(r))
            n, r = n + 1, up

    def key(r: dict):
        ts = r.get("ts")
        return (float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0.0, depth(r),
                str(r.get("run_id") or ""))
    return sorted(recs, key=key)


@functools.lru_cache(maxsize=64)
def _top(root: str) -> str | None:
    try:
        git = git_exe(root)
    except holds.Held:                                    # #1656: found without starting git
        return str(dirs[0]) if (dirs := holds.repo_dirs(root)) else None
    r = subprocess.run([git, "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _here(cwd: Path, root: Path) -> bool:
    """A run in this project: in its folder, or in a ccx worktree of it (workspace.make_worktree's layout, named
    after the repository's top folder, which is not the project folder when the queue lives in a subfolder)."""
    cwd, root = canonical(cwd), canonical(root)
    if cwd == root:
        return True
    tops = {root}
    top = _top(str(root))
    if top:
        tops.add(canonical(top))
    return worktree_repo(cwd) in tops


def runner(root: Path) -> dict | None:
    """The `q run` working on this queue now, or None (no lock, or the process it names is gone). A lock that is there
    and stays refused (Windows, another program has it open) is held by someone not known: {"pid": None, "unknown":
    why} (#1633). One that is still empty was made this moment, or its owner was killed right then: asked again too."""
    f = wq.qdir(root) / RUNNER
    for left in reversed(range(round(LOCK_WAIT_S / 0.05))):
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            if not left:
                return {"pid": None, "unknown": f"{f} cannot be read ({e.strerror or e})"}
        except ValueError:
            if not left:
                return None
        else:
            # its number may be another program's by now, after a restart most of all
            return info if (isinstance(info, dict) and pid_alive(info.get("pid"))
                            and same_process(info.get("pid"), info.get("pid_start"))) else None
        time.sleep(0.05)


def asked_to_stop(p, root: Path, *, gone: bool = False) -> list[Path]:
    """`ccx stop` on this queue that its runner has not noted on the queue: the request files. `gone`: only of runners that are
    not there any more and left it behind. PermissionError: a record is refused, whose it is is not known."""
    from .runners import same_process
    out = []
    for f in (p.state / "queue-runs").glob("q-*.stop"):
        try:
            rec = ledger.read_record(f.with_suffix(".json"))
            if (rec["host"] == socket.gethostname() and canonical(rec["root"]) == canonical(root)
                    and not (gone and pid_alive(rec["pid"]) and same_process(rec["pid"], rec.get("pid_start")))):
                out.append(f)
        except PermissionError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            continue                                        # the runner is through, and noted it; or no record of one
    return out
