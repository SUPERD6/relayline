"""A run given by hand (`ccx run`, no `ccx q add`) that `ccx q accept <run id>` takes into the project.

It gets a row in the project's queue and goes the same way as every piece from there: one merge, one joint check, one
place that says what became of it (ccx/accept.py). The row is written right before the merge; a look or a refusal leaves
nothing behind. One worktree has one row: when a run went on from the one the row names, the row goes on with it."""
from __future__ import annotations

from pathlib import Path

from . import autonomy, ledger, notin, plan_check, queue as wq
from .printed import _is_run_id, folder
from .transcript import redact_words
from .verdicts import how_it_ended
from .workspace import canonical, worktree_repo

TITLE_MAX = 80


def runs_named(p, items: dict, ids) -> list[str]:
    """Which of the names given to `ccx q accept` are runs and not pieces of this queue."""
    return [str(x) for x in ids if wq.norm_id(x, items) not in items and _is_run_id(x) and (Path(p.runs) / str(x)).is_dir()]


def _asked(run_dir: Path) -> str:
    """What the run was asked to do."""
    try:
        text = (run_dir / "prompt.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text.partition("\n## Task\n")[2].partition("\n## Finish")[0].strip()


def _own(p, rec: dict, run: str) -> list[str]:
    """The run and those it went on from in the same work, latest first."""
    out = []
    for i in autonomy.run_chain(p, rec, run) or [run]:
        out.append(i)
        if (ledger.look_record(Path(p.runs) / i / "run.json")[0] or {}).get("continued"):      # other work before it
            break
    return out


def _row(p, root: Path, top: Path, q: dict, run: str) -> tuple[str | None, dict | None, str | None]:
    """-> (the piece this run is, the line its row needs before it can land, why it cannot)."""
    rec, why = ledger.look_record(Path(p.runs) / run / "run.json")
    if rec is None:
        return None, None, ledger.cannot_read(run) if why != ledger.MISSING else f"there is no run {run}"
    from . import named_worktree
    try:
        named_worktree.require(rec)
    except ValueError as exc:
        return None, None, str(exc)
    wt = Path(str(rec.get("cwd") or "."))
    if rec.get("mode") != "write":
        return None, None, "it was a read-only run: there is nothing to put into the project (只读的运行，没有改动)"
    if worktree_repo(wt) is None:
        return None, None, (f"it worked in the project folder itself, so its changes are there already: `ccx verify {run} "
                            "--ok 1` records that they are right (直接在项目文件夹里做的，改动已经在里面)")
    if not wt.is_dir():
        return None, None, f"its worktree is gone ({wt})"
    on_page = [notin.taken_in(Path(p.runs) / i) for i in _own(p, rec, run)]
    if "unclear" in on_page:
        return None, None, notin.CUT_OFF + " (放到一半断了，或者记录坏了)"
    if "in" in on_page:
        return None, None, ("its changes, or those of the run it went on from, were put into the project folder on the chat page, "
                            "where ccx commits nothing by itself: commit them, or take the rest in there too (改动已经收进项目文件夹了，ccx 没有替你提交)")
    owner = autonomy.repo_of(wt)
    if owner is None or canonical(owner) != canonical(top):
        return None, None, (
            f"it was given from {owner}, not from this project: `ccx q accept {run} --cwd {folder(owner)}` (不是这个项目的活)"
            if owner else f"ccx cannot tell which project it was given from ({wt}): merge its branch by hand")
    items, label, chain = q["items"], str(rec.get("label") or ""), _own(p, rec, run)
    if label.startswith("q:") and (it := items.get(label[2:])):       # the name alone proves nothing: the piece may have
        i, now = it["id"], [x for x in (it.get("run"), it.get("latest_run")) if x]        # been done anew, or be another one
        if any(x in chain or run in _own(p, ledger.look_record(Path(p.runs) / x / "run.json")[0] or {}, x) for x in now):
            return i, None, None                           # the queue knows which of its runs counts
        return None, None, (
            f"it was given for a piece named {i}, and {i} here is not about it any more: that is "
            f"{f'run {now[-1]}' if now else 'still to be done'} now. `ccx q accept {i}` is for that one; to have the change of "
            f"this run, look at it (`ccx show {run}`) and merge its branch by hand (这是旧的一版，{i} 现在说的是另一次)")
    rc, here = autonomy._git(wt, "rev-parse", "--show-toplevel")
    here = canonical(here if rc == 0 and here else wt)
    same = [it for it in items.values() if it.get("worktree") and it.get("run") and canonical(it["worktree"]) == here]
    piece = next((it for i in chain for it in same if i in (it["run"], it.get("latest_run"))), None)
    if piece is None:                                      # an earlier run of the work a row is about
        piece = next((it for it in same if run in _own(p, ledger.look_record(
            Path(p.runs) / it["run"] / "run.json")[0] or {}, it["run"])), None)
        recs = {i: ledger.look_record(Path(p.runs) / i / "run.json")[0] or {} for i in _own(
            p, ledger.look_record(Path(p.runs) / piece["run"] / "run.json")[0] or {}, piece["run"])} if piece else {}
        if piece and (piece.get("merged") or not piece.get("adopted")
                      or notin.speaks(Path(p.runs), recs, piece["run"], run, True)):
            return piece["id"], None, None                 # else the row goes back to this one
    piece = piece or next((it for i in chain for it in items.values() if it.get("adopted") and it.get("run") == i
                           and not it.get("worktree")), None)                        # left out before (queuerules.leave_out)
    if piece and piece.get("worktree") and (piece["run"] == run or not piece.get("adopted") and not piece.get("merged")):
        return piece["id"], None, None
    said = rec.get("verdict") or {}
    yes = said.get("ok") is True and not said.get("soft")
    status, why = ("done", None) if yes else how_it_ended(rec)
    if rec.get("state") == "running":
        return None, None, f"it is still running: wait for it (`ccx show {run} --wait`) or stop it (`ccx stop {run}`)"
    if status not in ("done", "unverified"):
        kind = rec.get("kind") or status
        return None, None, (f"it did not end well ({why or kind}): `ccx show {run}` says what is wrong; send it back (`ccx resume "
                            f"{run} --brief-file FILE`), or `ccx verify {run} --ok 1` when you looked and it is right")
    rc, branch = autonomy._git(wt, "rev-parse", "--abbrev-ref", "HEAD")
    new = {"run": run, "status": status, "worktree": str(here), "branch": branch if rc == 0 else None,
           "agent": rec.get("agent"), "why": None, "verdict": True if yes else None,
           **({"verdict_run": run, "verified_run": run} if yes else {})}
    if piece and not piece.get("merged"):
        return piece["id"], {"ev": "update", "id": piece["id"], "verified_run": None, **new}, None
    task = _asked(Path(p.runs) / run) or run
    it = wq.new_item(q, " ".join(redact_words(task, commits=True).split())[:TITLE_MAX], task, adopted=True, **new)
    return it["id"], {"ev": "add", **it}, None


def look(p, root: Path, top: Path, q: dict, runs: list[str]) -> tuple[dict[str, str], dict[str, dict], list[dict]]:
    """-> ({run: its piece}, {run: the line to write first}, [{"id": run, "why": why not}]). `q` gets the rows, in
    memory only."""
    ids, lines, refused = {}, {}, []
    for run in runs:
        i, line, why = _row(p, root, top, q, run)
        if why:
            refused.append({"id": run, "why": why})
            continue
        ids[run] = i
        if line is None:
            continue
        lines[run] = line
        fields = {k: v for k, v in line.items() if k != "ev"}
        if line["ev"] == "add":
            q["items"][i] = {"failures": 0, "added": 0.0, **fields}
            q["order"].append(i)
        else:
            q["items"][i].pop("verdict_run", None)
            q["items"][i].update(fields)
    return ids, lines, refused


def write(p, root: Path, top: Path, runs: list[str]) -> tuple[dict[str, str], list[dict]]:
    """The rows of these runs, in one write under the queue's lock -> ({run: its piece}, refusals). Looked at anew: the
    queue may have changed since `look`."""
    ids, lines, refused = {}, {}, []

    def make(q: dict) -> list[dict]:
        nonlocal ids, lines, refused
        ids, lines, refused = look(p, root, top, q, runs)
        return list(lines.values())
    if not wq.put(root, make):
        why = "ccx cannot write this project's queue from here (its rows wait for `ccx q confirm`): run it in a terminal"
        return {r: i for r, i in ids.items() if r not in lines}, refused + [{"id": r, "why": why} for r in lines]
    return ids, refused


def check_of(p, it: dict, cfg: dict) -> tuple[str | None, str | None, str, object]:
    """plan_check.for_item for a row made here, and the check's own words. They come from the run's record in the hub:
    the row is in the project, where a sub-agent can write."""
    rec = ledger.look_record(Path(p.runs) / str(it.get("run")) / "run.json")[0] or {}
    cmd, not_run = plan_check.from_record(rec, cfg)
    origin = rec.get("check_origin") or plan_check.PLAN
    return cmd, not_run, origin, rec.get("check_spec") if rec.get("check_origin") else rec.get("check_cmd")
