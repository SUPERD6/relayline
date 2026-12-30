"""`ccx project close`: a project that is over is put away in one step, and `ccx project reopen` gives it back
(docs/tidy.md). It looks first and says what is unfinished; what goes, goes by what `ccx project prune` and
`ccx archive` do already. Nothing is deleted but clean worktrees whose commits are merged."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import NamedTuple

from . import archive, guardrails, ledger, oslock, project, queue, recover, tailread, tidy, workspace
from .config import Paths
from .transcript import claude_project_dirs, of_another_folder, redact_words

SCHEMA = "ccx.tidy.v1"
_NAMED_MAX = 20
_SNAPSHOT = b"ccx-snapshot 1"                       # first words of the .keep file beside a snapshot ccx packed
_WAITS = {"unseen": "nobody has read it", "receipts_unreadable": "whether it was received cannot be told",
          "unreadable": "it cannot be read", "unrecognized_header": "ccx cannot tell who it is for"}
_BLOCKED = {"check_broken": "is blocked because its check is broken",
            "check_baseline_failed": "is blocked because the check also fails on the baseline",
            "blocked": "is blocked but gave no question"}
_WORK_LEFT = {"dirty_working_tree": "changes that are not committed", "unmerged_commits": "commits that are not merged",
              "git_operation_in_progress": "a merge or rebase that is not finished",
              "ignored_files": "files git ignores, which exist only there", "locked": "it is locked",
              "unpushed_commits": "commits that are merged here and not pushed",
              "has_submodules": "it has a submodule, and git does not remove such a worktree",
              "hidden_from_status": "files git was told not to look at", "status_unreadable": "git cannot read it",
              "has_nested_worktree": "another worktree lies inside it",
              "current_working_directory": "this session works in it"}
_ALL = {"closing": True, "keep_handoffs": 0, "keep_reports_days": 0.0, "run_output": True, "keep_output_days": 0.0}


# ------------------------------------------------------------------ which projects are closed
def _marks_file(p: Paths) -> Path:
    return p.state / "closed-projects.json"


def _key(root: Path | str) -> str:
    return os.path.normcase(os.path.realpath(root))


def marks(p: Paths) -> dict[str, dict]:
    """{folder: {"at": when it was closed, "since": the first time, when it was closed again without `reopen`, "runs",
    "chats"}}. OSError when the file is there and cannot be read; what is no such mark in it is left out."""
    out = {}
    for k, v in tailread.read_json(_marks_file(p)).items():
        if isinstance(v, dict) and ledger.is_finite_num(v.get("at")) and 0 <= v["at"] < 1e10:     # a date there is
            since = v.get("since")
            out[k] = {"at": v["at"], "since": since if ledger.is_finite_num(since) else v["at"],
                      **{x: [i for i in v.get(x) or () if isinstance(i, str)] if isinstance(v.get(x), list) else []
                         for x in ("runs", "chats")}}
    return out


def _set_mark(p: Paths, root: Path, mark: dict | None) -> None:
    p.state.mkdir(parents=True, exist_ok=True)
    with oslock.hold(p.state / "closed-projects.os.lock", 10.0, "the list of closed projects"):
        rest = {k: v for k, v in marks(p).items() if k != _key(root)}
        tailread.save_json(_marks_file(p), {**rest, **({_key(root): mark} if mark else {})})


def closed(p: Paths, entries: list[dict]) -> dict[str, float]:
    """Of these projects (rows of the catalog): {path: when it was closed}. One where work went on since is not closed any
    more: a run was started there, or its files say so at the last scan. {} when the marks cannot be read."""
    out = {}
    try:
        had = marks(p)
        for e in entries if had else ():
            m = had.get(_key(e["path"]))
            if m and (e.get("last_active") or 0) <= m["at"] + 60:
                out[e["path"]] = m["at"]
    except (OSError, ValueError):
        return {}
    if not out or not p.runs.is_dir():
        return out
    first = min(out.values())
    for d in p.runs.iterdir():
        try:
            if d.stat().st_mtime < first - 2:           # nothing was written there since: no run that began later
                continue
            rec = ledger.read_record(d / "run.json") or {}
            cwd, ts = workspace.canonical(rec["cwd"]), float(rec["ts"])
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            continue
        for path, at in list(out.items()):
            if ts > at and guardrails.belongs(cwd, workspace.canonical(path)):
                out.pop(path)
    return out


# ------------------------------------------------------------------ what there is
def _runs(root: Path, p: Paths) -> list[dict]:
    return guardrails._scan_runs(workspace.canonical(root), p, keep_days=0, now_ts=time.time())[0]["here"]


def _starting(p: Paths) -> list[str]:
    """Runs that show life and have no record to read, as for a moment at the start: which project they are for is not
    known."""
    out = []
    for d in p.runs.iterdir() if p.runs.is_dir() else ():
        lately = recover._changed_lately(d) or recover._changed_lately(d / "beat")
        if lately and d.is_dir() and ledger.look_record(d / "run.json")[1]:
            out.append(d.name)
    return out


def _busy(p: Paths, here: list[dict]) -> str:
    """What is at work, with the way on; "" when nothing is."""
    if at_work := [r["run_id"] for r in here if r["at_work"]]:
        return f"runs are at work ({len(at_work)}): `ccx stop {at_work[0]}` first, or wait"
    if new := _starting(p):
        return f"a run is just starting ({new[0]}): try again in a moment"
    return ""


def _open_work(root: Path, p: Paths, here: list[dict], cwd: Path | None = None) -> tuple[list[dict], frozenset[Path], set[str]]:
    """(runs and pieces of the queue that are not finished; the worktrees, the runs whose conversation they need to be gone
    on with)."""
    out, needs, runs = [], [], set()
    look = command(root, cwd, "q ls")
    gone_on = guardrails.gone_on_with((r["run_id"], r["resumed_from"], r["only"]) for r in here)
    for r in here:
        if r["at_work"]:
            out.append({"kind": "run", "id": r["run_id"], "text": "is at work", "next": f"ccx stop {r['run_id']}"})
        elif r["state"] in ("running", "interrupted") and not r["settled"] and r["run_id"] not in gone_on:
            out.append({"kind": "run", "id": r["run_id"], "text": "was cut off and nobody went on with it",
                        "next": f"ccx resume {r['run_id']} --brief-file FILE; or, when it does not matter any more: "
                                f"ccx verify {r['run_id']} --dismiss"})
        elif r["review"] == "owed":                 # (the fix of what the review finds goes on in its conversation)
            out.append({"kind": "run", "id": r["run_id"], "text": "waits for its review (`ccx owed`)",
                        "next": (r["by_hand"] or f"ccx owed --run {r['run_id']}") + (
                            "; you said yes to it already: --anyway closes the project without that review" if r["judged"] else
                            f"; or, when it does not matter any more: ccx verify {r['run_id']} --dismiss")})
        elif r["review"] == "problems":             # (a run that went on from it may have failed, or only looked)
            out.append({"kind": "run", "id": r["run_id"], "text": "a later review found problems, and nobody has said yes "
                        "or no to this run since", "next": f"ccx show {r['run_id']}; when that is put right (ccx resume "
                        f"{r['run_id']} --brief-file FILE) or need not be: ccx verify {r['run_id']} --ok 1; to give it up: --ok 0"})
        elif r["waits_for"] and r["run_id"] not in gone_on and r["cwd"].is_dir():
            rid = r["run_id"]
            if text := _BLOCKED.get(r["waits_for"]):
                step = f"ccx show {rid} says what to fix before going on"
            elif r["answer"]:
                text = "stopped and waits for an answer"
                step = f"ccx show {rid} says what it asks; then {r['answer']} (FILE: your answer)"
            else:
                text = "ended before it was done or checked, by nobody's wish, and nobody went on with it"
                fixed = "--env-fixed " if r["waits_for"] == "env" else ""
                step = f'ccx show {rid} says what ended it; then ccx resume {rid} {fixed}"go on"'
            out.append({"kind": "run", "id": rid, "text": text,
                        "next": f"{step}; or, when it does not matter any more: ccx verify {rid} --dismiss"})
        else:
            continue
        needs.append(r["cwd"])
        runs.add(r["run_id"])
    try:
        pieces, places, theirs = _pieces(root, p)
        # (a queue file that was deleted takes nothing with it: ccx has the queue, and the pieces of it are here)
        waits = [w for w in queue.to_confirm(root) if w["what"] != "deleted"]
    except (OSError, ValueError) as e:
        out.append({"kind": "queue", "id": "", "text": f"the queue cannot be read: {e}", "next": look})
        pieces, places, theirs, waits = [], guardrails.checkouts(root), set(), []       # any of them may be needed
    for i, kind, text, repair in pieces:
        if repair:
            runs.add(repair)
            out.append({"kind": "run", "id": repair, "text": text,
                        "next": f"ccx show {repair}, then ccx verify {repair} --ok 1 if it is right; {look}"})
            continue
        out.append({"kind": kind, "id": i, "text": text,
                    "next": look if kind == "decision" else f"{look}; or, when it does not matter any more: "
                                                            + command(root, cwd, f"q done {i} --ok 0")})
    out += [{"kind": "decision", "id": w["id"], "text": "the queue may be the one of a folder that was moved here" if w["what"] == "moved"
             else "is in the queue file and ccx did not write it, so it does nothing until you say yes",
             "next": command(root, cwd, "q confirm")} for w in waits]
    return out, frozenset((*needs, *places)), runs | theirs


class _Piece(NamedTuple):
    item: str
    kind: str
    text: str
    repair: str | None = None


def _pieces(root: Path, p: Paths) -> tuple[list[_Piece], list[Path], set[str]]:
    """Unfinished pieces, the worktrees they need and their runs.
    OSError or ValueError when it cannot be read."""
    out, needs, runs = [], [], set()
    try:
        q = queue.judged(p, queue.load(root))
        unmerged = {u["id"] for u in queue.unmerged(q)}
    except (KeyError, TypeError, AttributeError) as e:          # an event of another shape (as `queue.items_or`)
        raise ValueError(f"an entry in it has a form this ccx does not know ({type(e).__name__}: {e})") from e
    for i in q["order"]:
        it = q["items"][i]
        title = redact_words(str(it.get("title") or ""), commits=True)
        if ask := queue.open_question(it):
            out.append(_Piece(i, "decision", f"asks: {ask.get('text') or title}"))
        elif it.get("status") != "done" and it.get("verdict") is not False:         # (False there: given up)
            out.append(_Piece(i, "queue", f"{title or i}: is {it.get('status')}"))
        elif it.get("status") == "done" and (it.get("rejected") or it.get("verdict") is False or i in unmerged
                                             or queue.awaiting_merge(it)):
            # Keep the piece in the retention set, but name the run to inspect.
            repair = queue.repair_to_judge(it) if it.get("verdict") is False and not it.get("merged") else None
            if repair:
                state = f"repair of {i} still needs a verdict"
            elif it.get("rejected"):
                state = "was rejected"
            elif it.get("verdict") is False:
                state = "was judged wrong and not put right"
            elif it.get("merged"):
                state = "was repaired after it was merged, and the repair is not merged"
            else:
                state = "is done and not merged"
            out.append(_Piece(i, "queue", f"{title or i}: {state}", repair))
        else:
            continue
        if isinstance(it.get("worktree"), str):
            needs.append(workspace.canonical(Path(it["worktree"])))
        if isinstance(it.get("run"), str):
            runs.add(it["run"])
    return out, needs, runs


def _left_over(root: Path, cwd: Path | None, got: dict, theirs: list[dict]) -> list[dict]:
    """Worktrees and handoffs that stay because something in them is not finished."""
    out, state = [], {w["path"]: w["state"] for w in theirs}
    for w in got["worktrees"]["kept"]:
        # one that stays for its name alone: is there work in it?
        if why := _WORK_LEFT.get(state.get(w["path"], "") if w["reason"] == "non_ccx_branch" else w.get("state", w["reason"])):
            at = guardrails.as_typed(w["path"])
            out.append({"kind": "worktree", "id": w.get("branch") or w["path"], "text": f"{w['path']}: {why}",
                        "next": f"git -C {at} status" if at else f"git status  (typed in {w['path']})"})
    for h in got["handoffs"]["kept"]:
        why = _WAITS.get(h["reason"]) or (f"waits for {', '.join(h['waits_for'])}" if h.get("waits_for") else
                                          "its reader has not answered" if h.get("handoff_id") else None)
        if why:
            out.append({"kind": "handoff", "id": h["name"], "text": why, "next": command(root, cwd, "handoff --show")})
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
    st = guardrails._git(root, "status", "--porcelain", "--", ".")
    if st.returncode == 0 and (n := len(st.stdout.splitlines())):
        out.append(f"{n} files in the project are changed or new and not committed")
    ahead = guardrails._git(root, "log", "--branches", "--not", "--remotes", "--format=%h")
    if ahead.returncode == 0 and (n := len(ahead.stdout.split())):
        has = guardrails._git(root, "remote").stdout.strip()
        out.append(f"{n} commits are not pushed" if has else f"{n} commits are only on this computer: no remote is set")
    return out


def _chats(p: Paths, root: Path, here: list[dict], going_on: set[str]) -> tuple[list[dict], list[str]]:
    """(for each tool what will be done with its conversations, the runs whose conversations `ccx archive` takes)."""
    said: dict[str, list[tuple[str, str]]] = {}
    for r in here:
        try:
            said[r["run_id"]] = archive._sessions(p, r["run_id"])
        except (FileNotFoundError, archive.Unreadable):
            said[r["run_id"]] = []
    # a run that was gone on with shares its conversation with the later one
    needed = {pair for rid in going_on for pair in said.get(rid, ())}
    mine = [rid for rid in archive.finished_runs(p) if rid in said and rid not in going_on and needed.isdisjoint(said[rid])]
    count: dict[str, int] = {}
    for rid in mine:
        for agent, _ in said[rid]:
            count[agent or "?"] = count.get(agent or "?", 0) + 1
    known = {sid for pairs in said.values() for _, sid in pairs}
    out = [{"tool": a, "whose": "ccx", "count": n, "action": "archive"} for a, n in sorted(count.items())]
    own = len({f.stem for d in claude_project_dirs(root) for f in d.glob("*.jsonl")
               if f.stem not in known and not of_another_folder(f, root)})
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
    return _look(root, p, worktrees, cwd)[0]


def _look(root: Path, p: Paths, worktrees: bool, cwd: Path | None) -> tuple[dict, frozenset[Path], list[str], list[str]]:
    """(the list, the worktrees that must stay, the runs with conversations to archive, those with output to pack)."""
    here = _runs(root, p)
    unfinished, leave, going_on = _open_work(root, p, here, cwd)
    places, _, later = needed(root, p)
    leave |= places
    going_on |= {r.run_id for r, _ in later}
    unfinished += [{"kind": "run", "id": r.run_id, "text": f"a later run in the worktree of {' and '.join(of)}, "
                    + ("judged wrong" if r.wrong else "with no yes of its own"),
                    "next": f"ccx resume {r.run_id} --brief-file FILE  (what to put right), then a yes to that run; or, to give up "
                            + ("the whole piece: " + command(root, cwd, f"q done {of[0]} --ok 0") if len(of) == 1 else
                               "all these pieces: " + command(root, cwd, "q done PIECE --ok 0", "for each")) if r.wrong else
                            f"ccx show {r.run_id}, then ccx verify {r.run_id} --ok 1; or, when it does not matter any more: "
                            f"ccx verify {r.run_id} --dismiss"} for r, of in later]
    got = guardrails.prune_project(root, p, current_cwd=cwd, leave=leave, **_ALL)
    theirs = guardrails.not_ccxs(root, cwd, leave) if worktrees else []      # (all stay then; looking takes a while)
    unfinished += _left_over(root, cwd, got, theirs)
    chats, mine = _chats(p, root, here, going_on)
    hs, rs, out = got["handoffs"]["candidates"], got["reports"]["candidates"], got["run_output"]["candidates"]
    wts = [Path(w["path"]) for w in got["worktrees"]["candidates"]]
    lost = sorted(r["run_id"] for r in here if worktrees and any(guardrails._same_or_inside(r["cwd"], w) for w in wts))
    undo = root / ".ccx" / "undo"
    snaps, snap_bytes, snap_dir = _snapshots(root)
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
        groups.append({"id": "undo", "count": sum(d.is_dir() for d in undo.iterdir()), "bytes": guardrails._dir_size(undo),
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
                    "no longer be undone (`ccx undo`) or gone on with (`ccx resume`). What they committed is merged and stays. "
                    "--no-worktrees leaves them.",
            "runs": lost[:_NAMED_MAX], "runs_total": len(lost)}
    said.update({
        "groups": groups, "unfinished": unfinished[:_NAMED_MAX], "unfinished_total": len(unfinished),
        **({"unfinished_by_kind": kinds} if unfinished else {}), "chats": chats,
        **({"worktrees_you_decide": guardrails.summed_up(theirs)} if theirs else {}),
        **({"reminders": r} if (r := _reminders(root)) else {}), **tidy.packs_of(root, _NAMED_MAX)})
    if errors := _errors(got):
        said.update(errors=errors[:_NAMED_MAX], errors_total=len(errors))
    said["next"] = _busy(p, here) or command(
        root, cwd, "project close --apply" + ("" if worktrees else " --no-worktrees") + (" --anyway" if unfinished else ""),
        "what is unfinished stays where it is" if unfinished else "")
    return said, leave, mine, [r["run_id"] for r in out]


def command(root: Path, cwd: Path | None, words: str, note: str = "") -> str:
    """`ccx` with these words, as it is typed in `cwd` and meant for this project."""
    if cwd is not None and (at := project.find_root(cwd)) != root and (
            at is None or workspace.canonical(at) != workspace.canonical(root)):
        if typed := guardrails.as_typed(root):
            words += f" --cwd {typed}"
        else:
            note = "; ".join(x for x in (f"typed in {root}", note) if x)
    return f"ccx {words}" + (f"  ({note})" if note else "")


def needed(root: Path, p: Paths) -> tuple[frozenset[Path], list[dict], list[tuple[guardrails.RunAt, list[str]]]]:
    """(the worktrees that something unfinished needs, whatever is in them; why all of them count as needed, when the
    queue of this project cannot be read; the later runs in the worktree of a finished piece that nobody said yes to, with
    the pieces of that worktree). Runs
    count of any project. The worktree of a piece of a queue is let go only when this project's queue noted a run there for a
    piece that is finished, and nothing after that waits for a word: ccx puts the worktrees of all projects in a repository
    into one place, and what another queue says is not known here. One whose run has no record to read stays too."""
    runs, trees = guardrails.runs_places(p), guardrails.checkouts(root)
    try:
        pieces, places, _ = _pieces(root, p)
        noted = queue.runs_named(root)
        given_up = {i for i, it in queue.load(root)["items"].items() if it.get("status") != "done" and it.get("verdict") is False}
    except (OSError, ValueError) as e:
        return (frozenset((*(r.cwd for r in runs if r.open), *trees)),
                [{"path": str(queue.qdir(root)), "error": f"the queue cannot be read, so all worktrees stay: {e}"}], [])
    unfinished = {piece.item for piece in pieces}
    linked = set(trees[1:])

    def tree(r):                                # (it may have been started in a folder of the worktree)
        return next((x for x in (r.cwd, *r.cwd.parents) if x in linked), r.cwd)
    # Whatever a later run there is called and whatever it came from: it worked in the folder of that piece.
    ours: dict[Path, set[str]] = {}             # (more than one: `ccx q run --lanes`)
    for r in runs:
        if (r.piece, r.run_id) in noted:
            ours.setdefault(tree(r), set()).add(r.piece)
    later = [r for r in runs if r.waits and tree(r) in ours and (r.piece, r.run_id) not in noted
             and not (r.wrong and ours[tree(r)] <= given_up)]
    places += [r.cwd for r in (*later, *(r for r in runs if r.open or r.piece and (r.piece in unfinished or tree(r) not in ours)))]
    # The record of the run it was made for, whose name it has, and at that place: in a project that was moved with its
    # worktrees the records name the places they had; that some other run looked in there says nothing.
    known = {(r.run_id, tree(r)) for r in runs}
    # (where ccx puts them, as it is spelled in `trees`: another name when one of these folders is a link)
    spots = {d for c in (*trees, workspace.canonical(root)) for d in workspace.worktree_places(c)}
    places += [t for t in trees if (workspace.made_by_ccx(t) or not spots.isdisjoint(t.parents)) and (t.name, t) not in known]
    return frozenset(places), [], [(r, sorted(ours[tree(r)])) for r in later
                                   if tree(r) in linked and not r.open and r.piece not in unfinished]


def with_way_back(pack: dict, root: Path, cwd: Path | None) -> dict:
    return {**pack, "bring_back": command(root, cwd, f"project prune --restore {pack['name']}")}


def _errors(got: dict) -> list[dict]:
    return [e for part in ("handoffs", "reports", "run_output", "worktrees") for e in got[part]["errors"]]


# ------------------------------------------------------------------ closing and opening again
def _lock(root: Path):
    """One closing or reopening of a project at a time, for as long as it takes. Raises oslock.Busy."""
    return oslock.hold(tidy._ready(root) / "close.os.lock", 0.0, "closing or reopening this project")


def close(root: Path, p: Paths, *, anyway: bool = False, worktrees: bool = True, cwd: Path | None = None) -> dict:
    """Put the project away. {"mode": "refused", "why"} with nothing done while something is running, or when something is
    unfinished and nobody said `anyway`."""
    with _lock(root):
        return _close(root, p, anyway, worktrees, cwd)


def _close(root: Path, p: Paths, anyway: bool, worktrees: bool, cwd: Path | None) -> dict:
    said, leave, mine, runs = _look(root, p, worktrees, cwd)
    # asked again: looking takes seconds in a big project, and a run may have begun meanwhile
    busy = _busy(p, _runs(root, p))
    if busy or (said["unfinished_total"] and not anyway):
        return {**said, "mode": "refused", "why": "running" if busy else "unfinished", **({"next": busy} if busy else {})}
    old = marks(p).get(_key(root)) or {}
    # Written before anything goes: what a closing that was cut off did can then be taken back like any other.
    now = time.time()
    mark = {"at": now, "since": old.get("since", now),
            "runs": sorted({*old.get("runs", []), *runs}),
            "chats": sorted({*old.get("chats", []), *mine})}
    _set_mark(p, root, mark)
    done = guardrails.prune_project(root, p, apply=True, prune_worktrees=worktrees, current_cwd=cwd, leave=leave,
                                    **_ALL)
    errors = _errors(done)
    chats = {"archived": 0}
    try:
        got_chats = archive.archive(p, mine, apply=True, why="project_close") if mine else {"archived": 0, "failed": []}
        chats = {"archived": got_chats["archived"]}
        errors += [{"run_id": f.get("run_id"), "error": f.get("action")} for f in got_chats["failed"]
                   if not str(f.get("action")).endswith(archive.NO_TRANSCRIPT)]     # nothing of it is left to put away
    except (OSError, RuntimeError) as e:            # TimeoutError: another ccx is archiving
        errors.append({"name": "conversations", "error": str(e) or type(e).__name__})
    return {**{k: said[k] for k in ("schema", "project")}, "mode": "applied",
            "handoffs": len(done["handoffs"]["archived"]), "reports": len(done["reports"]["archived"]),
            "run_output": len(done["run_output"]["packed"]), "worktrees_cleared": len(done["worktrees"]["removed"]),
            "chats": chats, **({"pack": with_way_back(done["pack"], root, cwd)} if "pack" in done else {}),
            **{k: said[k] for k in ("unfinished", "unfinished_total", "worktrees_you_decide", "reminders") if said.get(k)},
            **({"errors": errors[:_NAMED_MAX], "errors_total": len(errors)} if errors else {}),
            "archives": str(tidy.folder(root)),
            "note": "`ccx projects` no longer lists it (`--closed` does). ccx never deletes the packs: to be rid of them for "
                    "good, delete the archives folder yourself.",
            "bring_back": command(root, cwd, "project reopen")}


def _output_packed(p: Paths, rid: str) -> bool:
    return bool(tidy._raw_packs(p.runs / rid))


def _lost(root: Path, p: Paths, cwd: Path | None) -> str:
    """What to say when the list of closed projects was damaged, now or before; "" when it was not."""
    bad = tailread.damaged(_marks_file(p))
    if not bad:
        return ""
    runs = sorted((r["run_id"] for r in _runs(root, p) if _output_packed(p, r["run_id"])), reverse=True)
    said = f" (runs here with their output put away: {', '.join(runs[:20])}" + (" ...)" if runs[20:] else ")") if runs else ""
    return (
        f"the list of closed projects was damaged ({', '.join(map(str, bad))}). What was put away is still there: "
        f"`{command(root, cwd, 'project prune')}` lists the packs in {tidy.folder(root)}, and the same with `--restore NAME` gives "
        "one back, the newest first (with a run id: that run's output); `ccx archive --restore RUN_ID` gives a run's "
        f"conversations back{said}. That list is for all your projects: remove the damaged file, so that this is not said "
        "again, only when you have back what you want from each one you closed")


def reopen(root: Path, p: Paths, *, anyway: bool = False, cwd: Path | None = None) -> dict:
    """What `close` put away, back where it was; worktrees are not made again. When something cannot come back the
    project stays closed, so that it can be tried again; `anyway` lists it again all the same."""
    with _lock(root):
        mark = marks(p).get(_key(root))
        lost = _lost(root, p, cwd)
        if not mark:
            if lost:
                raise ValueError(f"whether {root} was closed is not known: {lost}")
            raise ValueError(f"{root} was not closed with `ccx project close`; `ccx project prune` lists its packs")
        errors: list[dict] = []
        out = {"files": _files_back(root, p, mark["since"], errors, anyway), "run_output": _output_back(p, mark["runs"], errors),
               "chats": {"restored": _chats_back(p, mark["chats"], errors)}}
        done = anyway or not errors
        if done:
            _set_mark(p, root, None)
    return {"schema": SCHEMA, "project": str(root), "mode": "reopened" if done else "partly", **out,
            **({"errors": errors[:_NAMED_MAX], "errors_total": len(errors)} if errors else {}),
            **({"note": f"it may have been closed before that too: {lost}"} if lost else {}),
            **({} if done else {"next": "some of it did not come back, so the project still counts as closed: run it again, or "
                                        "add --anyway"})}


def _files_back(root: Path, p: Paths, since: float, errors: list[dict], anyway: bool) -> int:
    folder, back, newer = tidy.folder(root), 0, set()
    try:
        # a file system may keep times in steps of two seconds
        packs = sorted((f for f in folder.glob("tidy-*.zip") if f.stat().st_mtime >= since - 2), key=tidy.made_order, reverse=True)
    except OSError as e:
        errors.append({"name": str(folder), "error": str(e)})
        return 0
    # The newest first: of two files of one name the later one. What a pack could not give must not come from an older one,
    # so those wait until it can, or until the person says `anyway`.
    for i, f in enumerate(packs):
        try:
            got = tidy.bring_back(root, p.runs, f.name)
        except (OSError, ValueError, oslock.Busy) as e:
            errors.append({"name": f.name, "error": str(e)})
            got = {"restored": [], "there": [], "kept": [{"name": "", "why": "failed"}]}
        back += len(got["restored"])
        errors += [{"name": k["name"], "error": f"{k['why']}: it is in {f.name}"} for k in got["kept"]
                   if k["name"] and k["name"] not in newer]
        newer.update(got["restored"], got["there"], (k["name"] for k in got["kept"]))
        if not anyway and any(k["why"] == "failed" for k in got["kept"]) and packs[i + 1:]:
            errors.append({"name": ", ".join(x.name for x in packs[i + 1:][:5]),
                           "error": f"older than {f.name}, so not opened before that one can be"})
            break
    return back


def _output_back(p: Paths, runs: list[str], errors: list[dict]) -> int:
    back = 0
    for rid in runs:
        try:
            if not _output_packed(p, rid):
                continue                                # it was named before anything went, and then never packed
            got = tidy.bring_back(None, p.runs, rid)
        except (OSError, ValueError, oslock.Busy) as e:
            errors.append({"run_id": rid, "error": str(e)})
            continue
        back += bool(got["restored"])
        errors += [{"run_id": rid, "error": f"{x['name']}: {x.get('why') or x.get('error')}"} for x in (*got["errors"], *got["kept"])]
    return back


def _chats_back(p: Paths, runs: list[str], errors: list[dict]) -> int:
    back = 0
    for rid in runs:
        try:
            got = archive.restore(p, rid)
            back += len(got["restored"])
            errors += [{"run_id": rid, "error": x["action"]} for x in got["failed"]]
        except FileNotFoundError:
            continue        # never archived (it was named before anything went), or it is back already
        except (OSError, RuntimeError) as e:
            errors.append({"run_id": rid, "error": str(e) or type(e).__name__})
    return back
