"""A run that worked in a copy of its own (a ccx worktree) and was judged right, while its change is still only in that copy.
The lists keep it, with the command that puts it into the project, `ccx q accept <run id>`. Told from the run's own files,
no git: a branch that the person merged by hand is recognised when the verdict is given or by that command."""
from __future__ import annotations

import json
from pathlib import Path

from . import beside, events, ledger
from .gitpaths import worktree_repo
from .happened import UNDO_LISTS
from .jsonfile import atomic_json, read_json
from .printed import is_run_id


def project_of(rec: dict) -> Path | None:
    """The project the change of this write run goes into; None when it worked in the project itself."""
    cwd = rec.get("cwd")
    return worktree_repo(cwd) if rec.get("mode") == "write" and isinstance(cwd, str) and "worktrees" in cwd else None


def waits(run_dir: Path, rec: dict, verdict: dict | None = None) -> Path | None:
    """The project that this run, judged right, is not in yet. None too for one of an older ccx (no events.jsonl: they are
    not brought up again) and for a piece of a queue, which has its own row."""
    project = _right_in_its_copy(run_dir, rec, verdict)
    return None if project and (run_dir / "merge.json").exists() else project


def came_along(run_dir: Path, rec: dict) -> Path | None:
    """The project that this run, judged right only now, is in already: the automatic merge of a later run took it along."""
    row, _ = read_json(run_dir / "merge.json")
    along = isinstance(row, dict) and row.get("type") == "auto_merge" and row.get("with")
    return _right_in_its_copy(run_dir, rec, turned_down=True) if along else None


def _right_in_its_copy(run_dir: Path, rec: dict, verdict: dict | None = None, turned_down: bool = False) -> Path | None:
    """`turned_down`: also one that was dismissed before it was judged right."""
    said = verdict if verdict is not None else rec.get("verdict") or {}
    if (said.get("ok") is not True or said.get("soft") or rec.get("state") == "running" or rec.get("kind") == "no_changes"
            or aside(rec) and not turned_down or str(rec.get("label") or "").startswith("q:")):
        return None
    project = project_of(rec)
    if not project or not Path(rec["cwd"]).is_dir() or not (run_dir / events.NAME).is_file():
        return None
    return None if (run_dir / "undone.json").exists() or taken_in(run_dir) in ("in", "out") else project


def aside(rec: dict) -> dict | None:
    """What the person said when they did not want this change in the project (`ccx verify RUN --dismiss`, the page's button)."""
    return rec.get("left_out") or rec.get("dismissed") or None


def put_aside(recs) -> dict | None:
    """Of the runs whose changes are in one copy, the newest first: the one that the person did not want in the project. A yes to a
    later one, given after that, is one to all that is there."""
    yes = 0.0
    for rec in recs:
        out, said = aside(rec), rec.get("verdict") or {}
        if out and not (out.get("ts") or 0) < yes:
            return rec
        if said.get("ok") is True and not said.get("soft"):
            yes = max(yes, said.get("ts") or 0)
    return None


def merged(run_dir: Path) -> bool:
    """Did git merge its change into the project (autonomy.keep_merge)?"""
    return (run_dir / "merge.json").exists()


def merged_with(runs: Path, rid: str, of: str) -> None:
    """The merge that is written down for run `of` took along what `rid` did in the same copy after it."""
    said, _ = read_json(runs / of / "merge.json")
    if of != rid and isinstance(said, dict) and not merged(runs / rid):
        atomic_json(runs / rid / "merge.json", {**said, "with": of})


def including_merge(p, run_id: str, record: dict) -> dict | None:
    """An earlier run's link (also older merges), or the merge's own row if the link could not be saved."""
    merged, _ = read_json(p.runs / run_id / "merge.json")
    if merged and merged.get("type") == "auto_merge" and is_run_id(merged.get("with")) and merged["with"] == merged.get("run_id"):
        return merged
    if repo := project_of(record):
        for row in reversed(ledger.rows(p)):
            if (row.get("type") == "auto_merge" and is_run_id(row.get("run_id")) and row["run_id"] != run_id
                    and row.get("repo") == str(repo)
                    and isinstance(row.get("included_runs"), list) and run_id in row["included_runs"]):
                return row
    return None


def included_in(p, run_id: str, record: dict) -> str | None:
    """A historical merge, even if it has since been reverted. Dismissing a run cannot undo it."""
    return (including_merge(p, run_id, record) or {}).get("run_id")


def noted_merge(run_dir: Path, read) -> dict:
    """What is written down of its merge into the project ({} for nothing), with `taken_out` when `ccx undo` took that out again.
    `read`: gives what is in a JSON file. Whether that still holds: `stillthere.taken_out`."""
    said = read(run_dir / "merge.json")
    return said if isinstance(said, dict) else {}


CUT_OFF = ("ccx was cut off while it moved these files into or out of the project folder (the chat page has the button to finish that), only a part of "
           "them came in, or its note of that is damaged (the chat page says which it is and what to do)")


def taken_in(run_dir: Path) -> str | None:
    """Did the chat page put its change into the project folder, uncommitted (ccx/filemoves.py)? "in", "out" (it took it out
    again), "unclear" (cut off meanwhile, only a part of it is in, or the note cannot be read), None: never. A later round of the job took it along: what is said there."""
    along, _ = read_json(run_dir / "taken-with.json")
    rid = along.get("run") if isinstance(along, dict) else None
    for at in (*([run_dir.parent / rid] if isinstance(rid, str) and Path(rid).name == rid else []), run_dir):
        state, why = read_json(at / "taken.json")
        if state is not None or why:
            known = isinstance(state, dict) and "to" not in state and isinstance(state.get("in"), bool) and not (state["in"] and state.get("left"))
            if known and not state["in"] and any(merged(run_dir.parent / x) for x in (at.name, *(state.get("with") or []))):
                return None                                # git merged the copy after that
            return "unclear" if not known else "in" if state["in"] else "out"
    return None


def snapshot(run_dir: Path) -> dict:
    """The run's undo.json (workspace.keep_snapshot); {} without a usable one."""
    try:
        snap = json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return snap if isinstance(snap, dict) else {}


def undone(run_dir: Path) -> dict | None:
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
    taken back whole; when its records cannot tell, it did (as for one of an older ccx)."""
    if rec.get("mode") != "write":
        return False
    if rec.get("state") == "running":
        return True
    snap = snapshot(run_dir)         # not its diffstat: that counts from the start of the chain, the runs before it too
    if snap.get("began") and snap["began"] == snap.get("ended"):
        return False
    done = undone(run_dir)
    return done is None or "ts" not in done or any(done.get(k) for k in UNDO_LISTS)


def not_ccx(names) -> set[str]:
    return {n for n in names or [] if "/.ccx/" not in "/" + str(n).lstrip('"')}


def _left(snap: dict) -> tuple | None:
    """How the run of this snapshot left the files, but for ccx's own folder; None when that is not known of each of them."""
    after, seen = snap.get("after"), [snap.get("end_blobs") or {}, snap.get("end_stamps") or {}]
    if not isinstance(after, dict) or not after.get("tree") or not all(isinstance(x, dict) for x in seen):
        return None
    new = not_ccx(after.get("untracked"))
    if any(n not in seen[0] and n not in seen[1] for n in new):
        return None                                      # a link, a record of an older ccx: what is in there is not noted
    return {**after, "untracked": new}, [{n: x[n] for n in new if n in x} for x in seen]


def only_spoke(run_dir: Path, rec: dict) -> bool:
    """`_only_spoke`, of both folders of a job that has two."""
    there = run_dir.parent.parent / beside.FOLDER / run_dir.parent.name / run_dir.name
    return _only_spoke(run_dir, rec) and (not there.is_dir() or _only_spoke(there, rec, run_dir.parent))


def _only_spoke(run_dir: Path, rec: dict, runs: Path | None = None) -> bool:
    """Is it known that this write run changed nothing? As `stands`, for whoever tells how far work is: outside a ccx worktree nobody noted
    how the run found the files, so what it left is held against what the one before it left (workspace.chain_snapshot). It is
    nothing to put files into a project by."""
    snap = snapshot(run_dir)
    names = not_ccx((snap.get("after") or {}).get("untracked"))
    if (Path(str(snap.get("repo"))) / ".gitmodules").exists() or any(str(n).strip('"').endswith("/") for n in names):
        return False                                     # another repository is in there: git tells of its commits only
    if snap.get("began"):
        return snap["began"] == snap.get("ended")
    if isinstance(was := snap.get("began_as"), dict):    # the one before it was killed
        return (left := _left(was)) is not None and left == _left(snap)
    if not snap.get("chain_from"):
        return bool(snap) and rec.get("no_changes") is True
    for _ in range(5):                                   # one that only read has no snapshot
        up = rec.get("resumed_from") if isinstance(rec, dict) else None
        if not isinstance(up, str) or Path(up).name != up:
            return False
        if was := snapshot(run_dir.parent / up):
            return (left := _left(was)) is not None and left == _left(snap)
        try:
            rec = ledger.read_record((runs or run_dir.parent) / up / "run.json")
        except (OSError, ValueError, TypeError, RecursionError):
            return False
    return False


def undo_group(run_dir: Path) -> str:
    """`ccx undo` of a run takes back all the runs of its chain at once: the first of them (workspace.chain_snapshot)."""
    first = snapshot(run_dir).get("chain_from")
    return first if isinstance(first, str) else run_dir.name


def begins(run_dir: Path) -> str:
    """The run where the change of this one, and so its review and its undo, begins: not one in between that only read."""
    first = snapshot(run_dir).get("began_in")
    return first if isinstance(first, str) else undo_group(run_dir)


def taken_back(runs: Path, rec: dict, among) -> str | None:
    """The run whose `ccx undo` took the change of this one back: itself, or one of `among` in the same chain."""
    rid = rec["run_id"]
    for i in (rid, *(x for x in among if x != rid)):
        done = undone(runs / i)
        if done is None or i != rid and undo_group(runs / i) != undo_group(runs / rid) and begins(runs / i) != rid:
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
    if (rid not in earlier(recs, later) or undone(runs / later) is not None or rec.get("dismissed")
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
        events.append(run_dir, "accept", who, events.capped(data), job=ledger.job_of(run_dir))
    except (OSError, events.Refused) as e:                  # the ledger and merge.json have it too
        return f"not written down in the run's {events.NAME}: {e}"
    return None


def last_try(run_dir: Path) -> dict:
    """What became of the last try to put it into the project: the data of the `accept` line, {} when there was none."""
    return next((r["data"] for r in reversed(events.read(run_dir)[0])
                 if r["kind"] == "accept" and isinstance(r.get("data"), dict)), {})

