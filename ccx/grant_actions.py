"""One-use verified grants. Only the command holding the business lock installs an executor."""
from __future__ import annotations

import io
import json
import math
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path

from . import accept, autonomy, grants, ledger, oslock, project, queue as wq, verdicts, workspace
from .commands import workqueue
from .commands.common import _out
from .config import load_config
from .workspace import canonical

KINDS = {"verify": "verify", "undo": "undo", "q done": "accept", "q accept": "merge", "q budget": "budget_up"}


def op_for(p, argv) -> dict:
    """Parse a dashboard command just as the acting process will. Never print argparse help/errors here."""
    from . import cli
    if not argv or argv[0] != "ccx" or not all(isinstance(word, str) for word in argv):
        raise ValueError("expected a ccx command")
    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
        try:
            args = cli.parse(argv[1:])
        except SystemExit:
            raise ValueError("invalid ccx command") from None
    return _operation(p, args)


def _command(a):
    return f"q {a.q_cmd}" if a.cmd == "q" else a.cmd


def _operation(p, a):
    cmd = _command(a)
    if cmd not in KINDS:
        raise ValueError(f"unsupported command: {cmd}")
    if cmd in ("verify", "undo"):
        if cmd == "verify":
            if (not a.run_id or a.ok is None or a.sweep or a.sample is not None or a.list
                    or a.dismiss or a.builtin is not None):
                raise ValueError("--grant requires verify RUN --ok 0|1 alone")
            payload = dict(run_id=a.run_id, ok=bool(a.ok), note=a.note, reason=a.reason or "")
        else:
            if not a.apply or (a.wrong and a.piece is not None):
                raise ValueError("--grant requires undo RUN --apply with at most one of --wrong and --piece")
            payload = dict(run_id=a.run_id, wrong=a.wrong, piece=a.piece)
        if not a.run_id or Path(a.run_id).name != a.run_id or a.run_id == "..":
            raise ValueError("invalid run ID")
        if cmd == "undo":
            root = _snapshot(p, a.run_id)["repo"]
        else:
            cwd = ledger.load_run(p, a.run_id).get("cwd")
            if not cwd:
                raise ValueError("the run has no project folder")
            root = workspace.worktree_repo(cwd) or project.find_root(Path(cwd)) or cwd
    else:
        root = workqueue._root(a)
        if cmd == "q budget":
            if a.lower_only or not math.isfinite(a.usd):
                raise ValueError("--grant requires a finite budget without --lower-only")
            payload = {"usd": a.usd}
        else:
            if cmd == "q accept" and (not a.ids or a.all_ready or a.dry_run):
                raise ValueError("--grant requires named pieces without --all-ready or --dry-run")
            items = wq.load(root)["items"]
            ids = list(dict.fromkeys(wq.norm_id(i, items) for i in (a.id if cmd == "q done" else a.ids)))
            if not all(ids):
                raise ValueError("--grant needs a piece ID")
            payload = (dict(ids=ids, ok=bool(a.ok), notes=a.note or []) if cmd == "q done" else
                       dict(ids=ids, check=a.check, into_protected=a.into_protected))
    return dict(kind=KINDS[cmd], project=str(canonical(root)), executor=cmd, payload=payload)


def _snapshot(p, rid):
    snap = json.loads((p.runs / rid / "undo.json").read_text(encoding="utf-8"))
    if not isinstance(snap, dict) or not isinstance(snap.get("repo"), str) or not snap["repo"]:
        raise ValueError("invalid undo snapshot")
    return snap


def _record(p, rid):
    rec = ledger.load_run(p, rid)
    return {"id": rid, "state": rec.get("state"), "verdict": rec.get("verdict"),
            "hash": grants.content_hash({}, rec)}


def _tree(root):
    tree = workspace.full_tree(root)
    if not tree:
        raise ValueError(f"cannot read working tree at {root}")
    return tree


def _piece(p, root, it, merge):
    if it is None:
        return {"missing": True}
    runs = dict.fromkeys(filter(None, (it.get("run"), it.get("latest_run"))))
    data = {"title": it.get("title"), "status": it["status"], "item": grants.content_hash({}, it),
            "runs": [_record(p, rid) for rid in runs]}
    if it.get("worktree"):
        wt = Path(it["worktree"])
        data["tree"] = _tree(wt)
        if merge:
            branch, _, head = accept._confirmed(wt)
            rc, dirty = autonomy._git(wt, "status", "--porcelain", "--untracked-files=all")
            if rc:
                raise ValueError("cannot read worktree status")
            data.update(branch=branch, head=head, dirty=bool(dirty))
    elif it.get("run"):
        data["tree"] = _tree(root)
    return data


def _target(p, op):
    kind, root, args = op["kind"], Path(op["project"]), op["payload"]
    if kind == "verify":
        return _record(p, args["run_id"])
    if kind == "undo":
        snap = _snapshot(p, args["run_id"])
        preview = workspace._undo(p, **args)
        return {"snapshot": grants.content_hash({}, snap), "preview": preview, "tree": _tree(root)}
    if kind == "budget_up":
        current = wq.current_budget(root)
        if current is not None and (type(current) not in (float, int) or not math.isfinite(current)):
            raise ValueError("invalid current budget")
        return {"budget_usd": current}
    merge = kind == "merge"
    ids = args["ids"]
    items = wq.judged(p, wq.load(root), also=() if merge else ids)["items"]
    target = {"pieces": {i: _piece(p, root, items.get(i), merge) for i in ids}}
    if merge:
        branch, ref, tip = accept._confirmed(root)
        target.update(branch=branch, ref=ref, tip=tip)
    return target


def check_merge_inputs(p, root, items, ids, ref, tip, pinned):
    """The plan must still name the same items after the durable claim, even before a local verdict."""
    if (ref != pinned["ref"] or tip != pinned["tip"] or
            {i: _piece(p, root, items.get(i), True) for i in ids} != pinned["pieces"]):
        raise ValueError("the approved merge target changed before landing")


def guard(p) -> grants.Guard:
    """Preview, approve or peek. Consuming needs the command's executor under its own lock."""
    return grants.Guard(grants.ledger_path(p), {k: grants.Kind(lambda op: _target(p, op)) for k in KINDS.values()})


def _consume(p, gid, op, act, check=None):
    """Share only the target actually rechecked by Guard and the payload read from its ledger."""
    g = guard(p)
    kind = g.kinds[op["kind"]]
    read = kind.read_target
    live = {}
    result = None

    def recheck(frozen):
        if check:
            check()
        live.update(read(frozen))
        if check:
            check()
        return live

    def execute(payload):
        nonlocal result
        result = act(payload, live)
        return {"exit": result[1]}

    kind.read_target = recheck
    kind.execute = execute
    g.consume(gid, expect=op)
    return result


def _verify(p, gid, op):
    def act(args, live):
        result = verdicts.verify_locked(p, **args)
        wq.record_run_verdict(ledger.load_run(p, args["run_id"]))
        return result, 0

    with verdicts.verdict_lock(p, op["payload"]["run_id"], required=True):
        result = _consume(p, gid, op, act)
    from .ability import after_verdict
    after_verdict(p)
    return result


def _merge(p, gid, op):
    def authorize(not_locked, attempt):
        if not_locked:
            raise grants.Refused("lock")
        preview, code = attempt(True)
        if code:
            # A replay after a successful merge must still say 'used', not just 'already accepted'.
            guard(p).peek(gid, expect=op)
            return preview, code

        def act(args, live):
            result = attempt(False, live)
            from .ability import after_verdict
            after_verdict(p)
            return result

        return _consume(p, gid, op, act)

    return accept.accept(p, load_config(p), Path(op["project"]), **op["payload"], authorize=authorize)


def _undo(p, gid, op):
    def authorize(not_locked, repo):
        if not_locked or canonical(repo) != Path(op["project"]):
            raise grants.Refused("lock")
        rid = op["payload"]["run_id"]
        if busy := workspace.undo_blocked_by(p, rid):
            return {"run_id": rid, "applied": False, "running": busy[0],
                    "refused": "not applied, nothing was changed: " + workspace._undo_running_text(rid, *busy)}

        def act(args, live):
            result = workspace._undo(p, apply=True, expected_snapshot=live["snapshot"], **args)
            return result, 2 if result.get("refused") else 0

        return _consume(p, gid, op, act)[0]

    out = workspace.undo(p, apply=True, **op["payload"], authorize=authorize)
    if not out.get("refused") and op["payload"]["wrong"]:
        from .ability import after_verdict
        after_verdict(p)
    return out, 2 if out.get("refused") else 0


def _queue(p, gid, op):
    args, root = op["payload"], Path(op["project"])
    ids = args.get("ids", [])
    if ids:
        items = wq.judged(p, wq.load(root), also=ids)["items"]
        notes = workqueue.done_notes(p, {"items": items}, ids, args["ok"], args["notes"])
        loose = []
        updates = {i: workqueue.settlement(root, items[i], args["ok"], loose) for i in ids}

    with ExitStack() as held:
        try:
            still_held = held.enter_context(wq._lock(root))
        except (RuntimeError, OSError) as exc:
            raise grants.Refused("lock") from exc

        def check():
            if not still_held():
                raise grants.Refused("lock")

        def act(payload, live):
            check()
            if not ids:
                wq._append_many(root, [{"ev": "meta", "budget_usd": payload["usd"]}], check)
                return {"budget_usd": payload["usd"]}, 0
            for i in payload["ids"]:
                if grants.content_hash({}, items[i]) != live["pieces"][i]["item"]:
                    raise ValueError("queue changed while preparing the verdict")
            events = [{"ev": "update", "id": i, **updates[i]} for i in payload["ids"]]
            wq._append_many(root, events, check)
            held.close()  # no nested queue locks, including parent/dependency updates
            for i in payload["ids"]:
                it = items[i]
                if it.get("run"):
                    verdicts.verify(p, it.get("latest_run") or it["run"], payload["ok"], notes[i])
            return workqueue.finish_done(root, payload["ids"], loose), 0

        return _consume(p, gid, op, act, check)


def run_action(p, a) -> int:
    try:
        op = _operation(p, a)
        handler = {"verify": _verify, "undo": _undo, "merge": _merge, "accept": _queue, "budget_up": _queue}
        out, code = handler[op["kind"]](p, a.grant, op)
    except (grants.Refused, oslock.Unlockable, OSError, ValueError) as exc:
        if isinstance(exc, grants.Refused) and exc.code == "outcome_unknown" and exc.__cause__:
            if not isinstance(exc.__cause__, grants.Refused):
                raise exc.__cause__
            exc = exc.__cause__
        if isinstance(exc, oslock.Unlockable):
            exc = grants.Refused("lock")
        elif isinstance(exc, ValueError):
            exc = grants.Refused("invalid", detail=str(exc))
        out, code = grants.refusal(p, a.grant, _command(a), exc), 2
    _out(out)
    return code
