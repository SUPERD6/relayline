"""A run that worked in a copy of its own (a ccx worktree) and was judged right, while its change is still only in that copy.
The lists keep it, with the command that puts it into the project, `ccx q accept <run id>`. Told from the run's own files,
no git: a branch that the person merged by hand is recognised when the verdict is given or by that command."""
from __future__ import annotations

import json
from pathlib import Path

from . import events
from .gitpaths import worktree_repo

# what undone.json says was not taken back
UNDO_LISTS = ("not_undone", "not_moved", "not_restored", "new_left", "left_untracked", "left_ignored")


def project_of(rec: dict) -> Path | None:
    """The project the change of this write run goes into; None when it worked in the project itself."""
    cwd = rec.get("cwd")
    return worktree_repo(cwd) if rec.get("mode") == "write" and isinstance(cwd, str) and "worktrees" in cwd else None


def waits(run_dir: Path, rec: dict, verdict: dict | None = None) -> Path | None:
    """The project that this run, judged right, is not in yet. None too for one of an older ccx (no events.jsonl: they are
    not brought up again) and for a piece of a queue, which has its own row."""
    said = verdict if verdict is not None else rec.get("verdict") or {}
    if (said.get("ok") is not True or said.get("soft") or rec.get("state") == "running" or rec.get("kind") == "no_changes"
            or rec.get("left_out") or rec.get("dismissed") or str(rec.get("label") or "").startswith("q:")):
        return None
    project = project_of(rec)
    if not project or not Path(rec["cwd"]).is_dir() or not (run_dir / events.NAME).is_file():
        return None
    return None if any((run_dir / x).exists() for x in ("merge.json", "undone.json")) else project


def snapshot(run_dir: Path) -> dict:
    """The run's undo.json (workspace.keep_snapshot); {} without a usable one."""
    try:
        snap = json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return snap if isinstance(snap, dict) else {}


def _end(run_dir: Path) -> tuple | None:
    """How the run left the files (workspace.mark_run_end); None when that is not known of every one of them."""
    snap = snapshot(run_dir)
    try:
        after, new = snap["after"], snap.get("end_blobs") or {}
        whole = after["tree"] and not after.get("big") and len(new) == len(after["untracked"])
        return (after["head"], after["tree"], new) if whole else None
    except (KeyError, TypeError, AttributeError):
        return None


def _undone(run_dir: Path) -> dict | None:
    """What undone.json says; {} when it cannot be read, None when there is none."""
    try:
        done = json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        return {}
    return done if isinstance(done, dict) else {}


def stands(run_dir: Path, rec: dict) -> bool:
    """Did this run leave a change of its own in its files? Not when it changed nothing (stopped on a quota, say) or was
    taken back whole; when its records cannot tell, it did. For what the lists show: `ccx q accept` looks at the files."""
    if rec.get("mode") != "write":
        return False
    if rec.get("state") == "running":
        return True
    if rec.get("no_changes") or rec.get("diffstat") == "no changes":
        return False
    # In a chain it began from just what the run before it left, and what it says it changed counts from the chain's start.
    # Outside one it counts from its own start: files like those of an older run can be a change (it put them back)
    before = rec.get("resumed_from") if undo_group(run_dir) != run_dir.name else None
    if isinstance(before, str) and (end := _end(run_dir)) and end == _end(run_dir.parent / before):
        return False
    done = _undone(run_dir)
    return done is None or "ts" not in done or any(done.get(k) for k in UNDO_LISTS)


def undo_group(run_dir: Path) -> str:
    """`ccx undo` of a run takes back all the runs of its chain at once: the first of them (workspace.chain_snapshot)."""
    first = snapshot(run_dir).get("chain_from")
    return first if isinstance(first, str) else run_dir.name


def taken_back(runs: Path, rec: dict, among) -> str | None:
    """The run whose `ccx undo` took the change of this one back: itself, or one of `among` in the same chain."""
    rid = rec["run_id"]
    for i in (rid, *(x for x in among if x != rid)):
        done = _undone(runs / i)
        if done is None or i != rid and undo_group(runs / i) != undo_group(runs / rid):
            continue
        at, began = done.get("ts"), rec.get("ts")
        if not isinstance(at, (int, float)) or not isinstance(began, (int, float)) or at > began:       # else before it began
            return i
    return None


def earlier(recs: dict, run: str) -> set[str]:
    """The runs that `run` went on from in the same work: a row made here speaks for all of them."""
    out: set[str] = set()
    while (rec := recs.get(run) or {}) and not rec.get("continued") and (run := rec.get("resumed_from")) and run not in out:
        out.add(run)
    return out


def speaks(runs: Path, recs: dict, later: str, rid: str, latest: bool) -> bool:
    """Do the lists show `later` in the place of `rid`, whose work it went on with? Judged right, or the latest and still to
    be looked at. One judged wrong, taken back, dismissed, or that changed nothing leaves `rid` as good as it was."""
    rec, said = recs[later], recs[later].get("verdict") or {}
    if (rid not in earlier(recs, later) or _undone(runs / later) is not None or rec.get("dismissed")
            or rec.get("kind") == "no_changes" or rec.get("mode") != "write"):
        return False
    if type(said.get("ok")) is bool and not said.get("soft"):
        return said["ok"]                            # both are in the same copy: this one is listed, or was settled
    return latest and stands(runs / later, rec)


def kept(runs: Path, recs: dict[str, dict], rid: str, group, latest: str | None) -> bool:
    """Of several runs of one work (`group`) the lists show the latest. Does `rid` stay as well: judged right, not in the
    project yet, and no later run speaks for it? Another version, in a copy of its own, never does."""
    return bool(waits(runs / rid, recs[rid]) and not taken_back(runs, recs[rid], group)
                and not any(speaks(runs, recs, i, rid, i == latest) for i in group if i != rid))


def set_aside(it: dict) -> bool:
    """A row made for a run that `ccx verify RUN --dismiss` took out again: it is about nothing any more."""
    return bool(it.get("adopted") and not it.get("worktree") and not it.get("merged"))


def tried(run_dir: Path, who: str, data: dict) -> str | None:
    """Write down what became of a try to put it into the project. -> why it could not be written, None when it is."""
    try:
        events.append(run_dir, "accept", who, events.capped(data))
    except (OSError, events.Refused) as e:                  # the ledger and merge.json have it too
        return f"not written down in the run's {events.NAME}: {e}"
    return None


def last_try(run_dir: Path) -> dict:
    """What became of the last try to put it into the project: the data of the `accept` line, {} when there was none."""
    return next((r["data"] for r in reversed(events.read(run_dir)[0])
                 if r["kind"] == "accept" and isinstance(r.get("data"), dict)), {})

