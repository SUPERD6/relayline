"""The runs of a queue piece: which ones it started, whether a result belongs to its latest start, and which `ccx q run`
works on the queue now. Read by the queue commands, the page and the workbench. Reads only."""
from __future__ import annotations

import json
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from . import holds, ledger, queue as wq
from .fixrounds import check_fix
from .osproc import git_exe, pid_alive
from .printed import _is_run_id
from .runroot import queue_piece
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


def item_runs(p, root: Path, it: dict, unread: list[str] | None = None) -> list[dict]:
    """The ccx runs this item started since it last went 'doing' (label q:<id>, this project), oldest first: the
    first run and a review's fix round. Found from the runs folder because the item hears of them only when
    run() returns, which a killed `q run` never reaches. `unread` takes the ids of the runs whose record is there and
    could not be opened: whose they are is not known (#1632)."""
    if not p.runs.exists():
        return []
    since = time.strftime("%Y%m%d-%H%M%S", time.localtime(float(it.get("updated") or it.get("added") or 0) - 5))
    if it.get("live"):       # named before the row was written, which may have waited long for the queue (#1632)
        since = min(since, str(it["live"]))
    out, tops = [], {}
    for d in sorted(p.runs.iterdir()):
        if d.name < since or not (d / "run.json").exists():
            continue
        try:
            rec = ledger.read_record(d / "run.json")
            if not isinstance(rec, dict):
                raise ValueError("no record")
            if rec.get("label") == f"q:{it['id']}" and _here(Path(rec.get("cwd") or ""), root, tops):
                if _current_receipt(p, it, rec):
                    out.append(rec)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:                 # refused, or damaged: whose it is and how it ended is not known
            if unread is not None and (isinstance(e, OSError) or d.name == it.get("live") or _names(d / "run.json", it["id"])):
                unread.append(d.name)
    return _by_start(out)


def _by_start(recs: list[dict]) -> list[dict]:
    """Oldest first by the record's own start time (`ts`, with fractions). The run folder's name only has whole
    seconds and, in an id of an older ccx, 4 random digits, so a first run and its fix round begun in the same second came out in either order.
    Same or missing time: the run another one points to (review_of, resumed_from) goes first, then the folder name."""
    by_id = {r.get("run_id"): r for r in recs}

    def depth(r: dict) -> int:
        n, seen = 0, set()
        while True:
            up = by_id.get(r.get("review_of") or r.get("resumed_from"))
            if up is None or id(up) in seen:
                return n
            seen.add(id(r))
            n, r = n + 1, up

    def key(r: dict):
        ts = r.get("ts")
        return (float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0.0, depth(r),
                str(r.get("run_id") or ""))
    return sorted(recs, key=key)


def _top(root: str) -> str | None:
    try:
        git = git_exe(root)
    except holds.Held:                                    # #1656: found without starting git
        return str(dirs[0]) if (dirs := holds.repo_dirs(root)) else None
    try:
        r = subprocess.run([git, "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=20)
    except subprocess.TimeoutExpired:
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _checkout(root: Path, tops: dict | None) -> Path | None:
    """Cache successes and failures only for this read. A refresh sees new repositories and retries Git."""
    if tops is None:
        tops = {}
    if root not in tops:
        try:
            top = _top(str(root))
            tops[root] = canonical(top) if top else None
        except (OSError, RuntimeError):
            tops[root] = None
    return tops[root]


def _here(cwd: Path, root: Path, tops: dict | None = None) -> bool:
    """A run in this project: in its folder, or in a ccx worktree of it (workspace.make_worktree's layout, named
    after the repository's top folder, which is not the project folder when the queue lives in a subfolder)."""
    cwd, root = canonical(cwd), canonical(root)
    if cwd == root:
        return True
    repo = worktree_repo(cwd)
    if repo is None or repo == root:
        return repo == root
    top = _checkout(root, tops)
    if top is None and repo in root.parents:
        # Failure to identify a possible parent checkout is not evidence that
        # the worker ran elsewhere. item_runs marks it unread for q resume.
        raise ValueError("cannot check which checkout owns the queue")
    return top == repo


def _given_below(home: Path, rec: dict, tops: dict | None = None) -> Path | None:
    """A private copy given from a subfolder of its checkout, never a sibling or a nested repository."""
    asked = rec.get("asked_in")
    if not isinstance(asked, str):
        return None
    folder = Path(asked)
    try:
        if (home in folder.parents and canonical(folder) == folder and folder.is_dir() and not worktree_repo(folder)
                and worktree_repo(rec["cwd"]) == home and _here(Path(rec["cwd"]), folder, tops)):
            return folder
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _check_dispatch(rec: dict, previous: dict | None = None) -> None:
    """Check the recorded launches without logging a stale receipt on a read. The queue's
    dispatch stays fixed through retries, and a review round keeps the earlier queue launch."""
    rid = rec["run_id"]
    if "parent_run" in rec and (not _is_run_id(rec["parent_run"]) or rec["parent_run"] == "q-"):
        raise ValueError("invalid parent run")
    if rec.get("review_round"):
        if previous is None:
            raise ValueError("invalid queue fix round")
        check_fix(previous, rec)
    elif rec.get("queue_dispatch_id", rid) != rid:
        raise ValueError("invalid queue dispatch")
    if "dispatch_id" not in rec:           # pre-#1338
        return
    attempts = rec.get("attempts", [])
    if not isinstance(attempts, list):
        raise ValueError("invalid queue attempts")
    latest = rid
    for n, attempt in enumerate(attempts, 1):
        latest = rid if n == 1 else f"{rid}.{n}"
        if not isinstance(attempt, dict) or attempt.get("dispatch_id", latest) != latest:
            raise ValueError("invalid attempt dispatch")
    # As in recover.close_dead, current.n counts the attempts saved when this one began.
    current = rec.get("current")
    n = current.get("n") if isinstance(current, dict) else None
    if attempts and rec.get("state") == "running" and type(n) is int and n == len(attempts):
        latest = f"{rid}.{len(attempts) + 1}"
    if rec["dispatch_id"] != latest:
        raise ValueError("invalid worker dispatch")


def _resumes_older_run(previous: dict, resumed: dict) -> bool:
    """An upgrade can occur in place or in a worktree. Check the exact folder and
    dispatch below as for any other continuation. This alone cannot identify its owner."""
    if previous.get("parent_run") or previous.get("asked_in"):
        return False
    if resumed.get("review_round") or resumed.get("review_of") or resumed.get("went_on_from"):
        return False
    item = resumed.get("task_id")
    return (isinstance(item, str) and wq.PIECE.fullmatch(item) is not None
            and previous.get("label") == resumed.get("label") == f"q:{item}"
            and "dispatch_id" in resumed and resumed.get("queue_dispatch_id") == resumed["run_id"])


def piece_origin(rec: dict, previous: Callable[[str], dict]) -> str | None:
    """Which queue piece started this work? A terminal resume loses the queue runner, and
    an explicit `run --after` may change the label. Trace those links within the same copy.
    Only the dispatch identifies the piece. A hand-written label sets task and dispatch ids too."""
    seen, later = {rec["run_id"]}, []
    # A queue that picks up a piece again has a new dispatch. It still
    # continues the same copy, just like a terminal resume or a fix round.
    while True:
        piece = queue_piece(rec)
        before = rec.get("resumed_from")
        if rec.get("review_of") and rec.get("review_of") != before and (piece or rec.get("review_round")):
            raise ValueError("conflicting queue resume links")
        if before is None or rec.get("continued"):
            break
        # Old copies have no asked_in. Even a non-queue label can be the
        # result of a handoff, followed by any number of terminal resumes.
        if (not rec.get("asked_in") and not str(rec.get("label") or "").startswith("q:")
                and not worktree_repo(rec["cwd"])):
            return None
        if not _is_run_id(before) or before in seen or rec.get("resume_chain") == 0:
            raise ValueError("invalid queue resume link")
        seen.add(before)
        later.append(rec)
        rec = previous(before)
        if not isinstance(rec, dict) or rec.get("run_id") != before:
            raise ValueError("invalid earlier run")
        if piece and not queue_piece(rec) and not _resumes_older_run(rec, later[-1]):
            raise ValueError("a queue follow-up needs its queue launch")

    label = rec.get("label") or ""
    item = label[2:] if isinstance(label, str) and label.startswith("q:") else ""
    if not wq.PIECE.fullmatch(item):
        if str(rec.get("parent_run") or "").startswith("q-") and worktree_repo(rec["cwd"]):
            raise ValueError("invalid queue piece")
        return None
    _check_dispatch(rec)
    if rec.get("task_id", item) != item or rec.get("resume_chain") or rec.get("review_round"):
        raise ValueError("invalid queue origin")
    origin = item
    if not piece:
        # A copy predating both parent_run and asked_in needs a matching
        # queue entry. A modern hand label is independent.
        if rec.get("asked_in"):
            if "dispatch_id" not in rec or rec.get("queue_dispatch_id") != rec["run_id"]:
                raise ValueError("incomplete queue origin")
            origin = None

    for child in reversed(later):
        _check_dispatch(child, rec)
        if child.get("cwd") != rec["cwd"] or child.get("asked_in") != rec.get("asked_in"):
            raise ValueError("cannot verify the original queue dispatch")
        handoff = child.get("went_on_from")
        if handoff is not None:
            if not isinstance(handoff, dict) or handoff.get("run") != rec["run_id"]:
                raise ValueError("invalid handoff")
        elif child.get("label") != rec.get("label"):
            raise ValueError("no handoff for a changed label")
        label = str(child.get("label") or "")
        task = label[2:] if label.startswith("q:") else child.get("task") or rec.get("task_id")
        if task and child.get("task_id", task) != task:
            raise ValueError("invalid task in queue follow-up")
        rec = child
    return origin


def subproject_run(p, rid: str, project: Path, *, older: Callable[[dict, Path], bool] | None = None) -> bool:
    """Can the subproject continue this run in its copy of the enclosing checkout?"""
    def original(before: str) -> dict:
        directory = p.runs / before
        if directory.is_symlink() or (directory / "run.json").is_symlink():
            raise ValueError("unverified resume link")
        return ledger.load_run(p, before)

    if not _is_run_id(rid):
        return False
    rec = original(rid)
    home = worktree_repo(rec["cwd"])
    if rec.get("run_id") != rid or not home or home not in project.parents:
        return False
    piece = piece_origin(rec, original)
    if piece and not rec.get("asked_in"):
        return bool(older and older(rec, project))
    return bool(piece and piece_home(home, rec, piece=piece) == project)


def piece_home(home: Path, rec: dict, tops: dict | None = None, *, piece: str | None) -> Path:
    """A queue that started a run owns it in its own folder. Later adoption does not change who sees it."""
    asked = rec.get("asked_in")
    if piece and asked and Path(asked) != home and worktree_repo(rec["cwd"]) == home:
        if folder := _given_below(home, rec, tops):
            return folder
        # The checkout alone does not entitle its caller to see the subproject's job.
        raise ValueError("cannot verify the queue folder of this copy")
    return home


def queue_folders(home: Path, rec: dict, tops: dict, listed=(), *, piece: str | None) -> tuple[Path, ...]:
    """Look along the recorded path of a manual copy and at claims already found by the catalog.
    An old queue copy without asked_in also needs those claims to identify its folder.
    Never discover other folders by scanning the checkout. An empty tuple means ownership is unknown."""
    asked = rec.get("asked_in")
    if (rec.get("mode") != "write" or piece and asked
            or not listed and (not asked or Path(asked) == home)
            or worktree_repo(rec["cwd"]) != home):
        return (home,)
    roots = {home}
    if asked and Path(asked) != home:
        if not (folder := _given_below(home, rec, tops)):
            return ()
        roots.update((folder, *folder.parents[:len(folder.relative_to(home).parts)]))
    for root in listed:
        if root in roots or home not in root.parents:
            continue
        try:
            if canonical(root) != root or not root.is_dir() or not (top := _checkout(root, tops)):
                return ()
            if top == home and not worktree_repo(root):
                roots.add(root)
        except (OSError, RuntimeError):
            return ()
    return tuple(sorted(roots))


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
