"""One-use verified grants. Only the command holding the business lock installs an executor."""
from __future__ import annotations

import argparse
import json
import math
import time
from contextlib import ExitStack
from pathlib import Path

from . import (accept, autonomy, grant_dispatch, grants, ledger, oslock, plan_check, project, queue as wq, unfinished,
               verdicts, workspace)
from .commands import workqueue
from .commands.common import _out
from .config import load_config
from .workspace import canonical

KINDS = {"verify": "verify", "undo": "undo", "q done": "accept", "q accept": "merge", "q budget": "budget_up"}
TREE_TIMEOUT_S = 60


class _SilentParser(argparse.ArgumentParser):
    """Subparsers inherit this class. Help, version and errors stay local to this request."""
    def _print_message(self, message, file=None):
        raise ValueError("invalid ccx command")

    def exit(self, status=0, message=None):
        raise ValueError("invalid ccx command")


def op_for(p, argv) -> dict:
    """Parse a dashboard command just as the acting process will. Never print argparse help/errors here."""
    from . import cli
    if not argv or argv[0] != "ccx" or not all(isinstance(word, str) for word in argv):
        raise ValueError("expected a ccx command")
    a = cli.parse(argv[1:], parser_class=_SilentParser)
    if _command(a) in grant_dispatch.COMMANDS:
        return grant_dispatch.operation(p, a)
    return _operation(p, a)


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
            raise ValueError(f"invalid run ID: {a.run_id!r}")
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
    try:
        snap = json.loads((p.runs / rid / "undo.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"run {rid} has no undo snapshot: {exc}") from exc
    if not isinstance(snap, dict) or not isinstance(snap.get("repo"), str) or not snap["repo"]:
        raise ValueError("invalid undo snapshot")
    return snap


def _record(p, rid, *, merge=False):
    try:
        rec = ledger.load_run(p, rid)
    except FileNotFoundError:
        if merge:  # The preflight refuses a missing run. Losing one also invalidates an earlier grant.
            return {"id": rid, "missing": True}
        raise
    return {"id": rid, "state": rec.get("state"), "verdict": rec.get("verdict"),
            "hash": grants.content_hash({}, rec)}


def _tree(root, *, include_ccx=False):
    start = time.monotonic()
    tree = workspace.full_tree(root, timeout=TREE_TIMEOUT_S, include_ccx=include_ccx)
    if not tree:
        if time.monotonic() - start >= TREE_TIMEOUT_S:
            raise ValueError(f"working tree read timed out after {TREE_TIMEOUT_S}s at {root}")
        raise ValueError(f"cannot read working tree at {root} (timeout {TREE_TIMEOUT_S}s)")
    return tree


def _metadata(p, it, merge):
    if it is None:
        return {"missing": True}
    runs = dict.fromkeys(filter(None, (it.get("run"), it.get("latest_run"))))
    return {"title": it.get("title"), "status": it["status"], "item": grants.content_hash({}, it),
            "runs": [_record(p, rid, merge=merge) for rid in runs]}


def _source(root, it, merge):
    if not it:
        return {}
    wt = Path(it.get("worktree") or root)
    if not wt.exists():
        return {"tree": "missing"}
    # A removed linked worktree inside a repository may have left an ordinary directory.
    folders = (wt,) if it.get("worktree") else (wt, *wt.parents)
    if not any((d / ".git").exists() for d in folders):
        return {"tree": "not_git"}
    data = {"tree": _tree(wt, include_ccx=merge and bool(it.get("worktree")))}
    if merge and it.get("worktree"):
        branch, _, head = accept._confirmed(wt)
        rc, dirty = autonomy._git(wt, "status", "--porcelain", "--untracked-files=all")
        if rc:
            raise ValueError("cannot read worktree status")
        data.update(branch=branch, head=head, dirty=bool(dirty))
    return data


def _items(p, root, ids, merge):
    items = wq.load(root)["items"]
    named = {i: items[i].copy() for i in ids if i in items}
    return items, wq.judged(p, {"items": named}, also=() if merge else ids)["items"]


def _undo_contents(root):
    index = workspace._index_tree(root)
    if not index:
        raise ValueError(f"cannot read the git index at {root}")
    return {"tree": _tree(root, include_ccx=True), "index": index}


def _prepare(p, op, queue=None):
    """All git work and previews run before taking the short-lived queue and ledger locks."""
    kind, root, args = op["kind"], Path(op["project"]), op["payload"]
    if kind == "undo":
        preview = workspace._undo(p, grant_preview=True, **args)
        return {"preview": preview, **_undo_contents(root)}
    if kind not in ("accept", "merge"):
        return {}
    merge = kind == "merge"
    ids = args["ids"]
    raw, items = queue or _items(p, root, ids, merge)
    pieces = {}
    for i in ids:
        it = items.get(i)
        pieces[i] = {**_metadata(p, it, merge), **_source(root, it, merge)}
        if it != raw.get(i):
            # judged() overlays the latest run and rejection. Keep the on-disk item for the locked read.
            pieces[i]["queue_item"] = grants.content_hash({}, raw[i])
    target = {"pieces": pieces}
    if merge:
        branch, ref, tip = accept._confirmed(root)
        target.update(branch=branch, ref=ref, tip=tip)
        if not args.get("check"):
            cfg = load_config(p)
            cut, _, _ = unfinished.look(p, root, accept._top(root), raw, ref, clear=False)
            for i, item in items.items():
                if item.get("worktree"):
                    step = accept.planned_check(p, cfg, root, item, cut, None)
                    if step.get("check"):
                        pieces[i]["check"] = step["check"]
                        if step.get("check_spec"):       # a file check runs as an encoded command nobody can read
                            pieces[i]["check_says"] = plan_check.describe(step["check_spec"])
                    elif why := step.get("check_not_run") or step.get("check_from"):
                        pieces[i]["check_says"] = f"NOT run: {why}"
    return target


def _target(p, op, prepared):
    """Only cheap re-reads here. Never attach one item's prepared tree to another item."""
    kind, root, args = op["kind"], Path(op["project"]), op["payload"]
    if kind == "verify":
        return _record(p, args["run_id"])
    if kind == "undo":
        return {**prepared, "snapshot": grants.content_hash({}, _snapshot(p, args["run_id"]))}
    if kind == "budget_up":
        current = wq.current_budget(root)
        if current is not None and (type(current) not in (float, int) or not math.isfinite(current)):
            raise ValueError("invalid current budget")
        return {"budget_usd": current}
    # judged() can scan the entire run history. Here re-read only the pinned records and raw queue items.
    items = wq.load(root)["items"]
    for i, pin in prepared["pieces"].items():
        current = grants.content_hash({}, items[i]) if i in items else None
        if (current != pin.get("queue_item", pin.get("item"))
                or any(_record(p, run["id"], merge=kind == "merge") != run for run in pin.get("runs", ()))):
            return {"changed_during_preview": i}
    return prepared


def merge_change(p, root, it, pin, *, check_source=False):
    """Compare only this piece: earlier landings advance the destination and settle dependencies."""
    i = it["id"]
    try:
        if grants.content_hash({}, it) != pin.get("item"):
            return "the planned queue item changed after approval"
        if check_source:
            source = _source(root, it, True)
            if not source.items() <= pin.items():
                return "the approved worktree contents or branch changed before landing"
        _, items = _items(p, root, [i], True)
        now = _metadata(p, items.get(i), True)
        if not now.items() <= pin.items():
            return "the approved queue item or run record changed"
    except (ValueError, OSError) as exc:
        return f"could not recheck the approved piece: {exc}"
    return None


def _dialog_fields(parts):
    """Escape literal separators, backslashes and controls before measuring the dialog."""
    def field(value):
        return "".join(json.dumps(c)[1:-1] if c in "\\·" or not c.isprintable() else c for c in str(value))

    return " · ".join(map(field, parts))


def _dialog_project(project: str) -> str:
    """Keep both ends and leave room for the action, budget and count after escaping."""
    # At most 90 characters, or 180 UTF-16 units once rendered. Measure complete fields
    # so the omission notice counts original characters and never splits an escape.
    for keep in range(min(len(project), 90), -1, -1):
        left = keep // 3
        right = len(project) - keep + left
        text = (project if keep == len(project) else
                f"{project[:left]}… ({len(project) - keep} characters omitted) …{project[right:]}")
        if len(_dialog_fields([text]).encode("utf-16-le")) <= 360:
            return text
    raise AssertionError("the omission notice alone must fit")


def _describe(op, target, *, ready_count=None, interrupted_count=0):
    """Keep the action, scope and cost ahead of free text. The page shows the complete list."""
    cmd, project, args = op["executor"], op["project"], op["payload"]
    parts = [f"ccx {cmd}", _dialog_project(project)]
    if "ok" in args:
        parts.append("accept" if args["ok"] else "reject")
    if "run_id" in args:
        parts.append(args["run_id"])
    if target.get("branch"):  # a merge: where it lands comes before the list of pieces
        parts.append(f"into {target['branch']} {str(target.get('tip') or '')[:8]}".rstrip())
    if args.get("into_protected"):
        parts.append("protected branch allowed")
    pieces = target.get("pieces", {})
    if pieces:
        ids = args.get("ids") or []          # named pieces stay readable when a long title does not fit
        more = f" and {len(ids) - 12} more" if len(ids) > 12 else ""
        parts.append(f"{len(pieces)} pieces" + (f": {', '.join(ids[:12])}{more}" if ids else ""))
        if ready_count is not None:
            parts.append(f"{ready_count} ready" + (f", {interrupted_count} interrupted start again first"
                                                  if interrupted_count else ""))
        if "budget_usd" in target:
            parts.append(f"limit ${target['budget_usd']}, spent ${target['spent_usd']}")
    elif cmd in ("run", "resume"):
        parts.append(f"{target.get('mode')} / {target.get('to') or args.get('to') or 'auto'}")
        if args.get("max_usd") is not None:
            parts.append(f"--max-usd {args['max_usd']}")
        if args.get("max_tokens") is not None:
            parts.append(f"--max-tokens {args['max_tokens']}")
        if args.get("budget") is not None:
            parts.append(f"--budget ${args['budget']} for its own sub-agents only")
    elif cmd == "q budget":
        parts.append(f"limit ${args['usd']}")
    elif cmd == "undo":
        parts.append("restore files" + (f" of piece {args['piece']}" if args.get("piece") is not None else "")
                     + (", mark the run wrong" if args.get("wrong") else ""))
    # Skip only structural fields and values already shown. New options count even if they do not fit.
    shown = {"cmd", "q_cmd", "cwd", "explicit", "run_id", "ok", "ids", "into_protected", "usd", "wrong",
             "piece", "mode", "effective_mode", "to", "budget", "max_usd", "max_tokens", "brief", "brief_file"}
    priority = ("model", "effort", "tier", "review", "role", "reason", "note", "notes", "check", "effective_defaults")
    # The page says why a check does not run. Here the fact alone must fit.
    options = [f"{i} check NOT run" for i, it in pieces.items() if it.get("check_says") and not it.get("check")]
    options += [f"{i} check {it.get('check_says') or it['check']}" for i, it in pieces.items() if it.get("check")]
    if cmd == "resume" and target.get("cwd") and str(workspace.canonical(target["cwd"])) != op["project"]:
        options.append(f"works in {target['cwd']}")          # a worktree of the project named above
    options += [flag for flag in args.get("explicit") or [] if flag.startswith("--no-")]    # over a role's default
    unset = {"files": 0, "tier": "auto", "subagents": "auto"}
    for key in dict.fromkeys((*priority, *args)):
        value = args.get(key)
        if key in shown or value is None or value is False or value in ("", [], {}) or unset.get(key) == value:
            continue
        if key == "notes":
            options.extend(f"--note {note}" for note in value)
            continue
        flag = {"caller": "--from", "effective_defaults": "role defaults"}.get(key, "--" + key.replace("_", "-"))
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        options.append(flag if value is True else f"{flag} {value}")

    def fits(extra):
        # A long brief can make _dialog trim at 450 units. Keep omission notices before that point.
        limit = 900 if cmd in ("run", "resume") else 996
        return len(_dialog_fields(parts + extra).encode("utf-16-le")) <= limit

    order = list(target.get("order", pieces))
    writes = sum(pieces[i].get("mode") == "write" for i in order)

    def omitted(count):
        can = f", {writes} can write" if any("mode" in it for it in pieces.values()) else ""
        return [f"{count} pieces omitted{can}"] if count else []

    skipped = 0
    for option in options:
        if fits([option, f"{len(options)} options omitted, see page", *omitted(len(order))]):
            parts.append(option)
        else:
            skipped += 1
    if skipped:
        parts.append(f"{skipped} option{'s' if skipped != 1 else ''} omitted, see page")
    for n, i in enumerate(order):
        item = pieces[i]
        label = " ".join(str(x) for x in (i, item.get("title"), item.get("mode"), item.get("to")) if x)
        if not fits([label, *omitted(len(order) - n - 1)]):
            parts.extend(omitted(len(order) - n))
            break
        parts.append(label)
        writes -= item.get("mode") == "write"
    if cmd in ("run", "resume"):
        parts.append(args["brief_file"]["path"] if args.get("brief_file") else " ".join(args["brief"]))
    return _dialog_fields(parts)


def guard(p, *, preview=None, undo_hash=None) -> grants.Guard:
    """Preview, approve or peek. Consuming needs the command's executor under its own lock."""
    def read(op):
        prepared = _prepare(p, op)
        if op["kind"] == "undo" and undo_hash is not None and grants.content_hash({}, prepared["preview"]) != undo_hash:
            # The page checked the whole dry run, including paths it must refuse. Never draft a different one.
            raise grants.Refused("changed", detail=prepared["preview"].get("refused") or "undo plan changed")
        return prepared if "pieces" in prepared else _target(p, op, prepared)

    if preview is None:
        preview = {}

    def describe_dispatch(op, target):
        return _describe(op, target, **preview)

    kinds = {k: grants.Kind(read, describe=_describe) for k in KINDS.values()}
    kinds.update({k: grants.Kind(lambda op: grant_dispatch.target(p, op, preview=preview), describe=describe_dispatch)
                  for k in ("spend", "write_mode")})
    return grants.Guard(grants.ledger_path(p), kinds)


def _consume(p, gid, op, act, *, prepared=None, check=None, blocked=None):
    """Share only the target actually rechecked by Guard and the payload read from its ledger."""
    live = {}
    result = None

    def recheck(frozen):
        if check:
            check()
        try:
            live.update(_target(p, frozen, prepared))
        except OSError as exc:
            raise grants.Refused("invalid", detail=str(exc)) from exc
        if check:
            check()
        return live

    def execute(payload):
        nonlocal result
        result = act(payload, live)
        return {"exit": result[1]}

    g = grants.Guard(grants.ledger_path(p), {op["kind"]: grants.Kind(recheck, execute)})
    try:
        if blocked is not None:
            g.recheck(gid, expect=op)
            return blocked, 2
        receipt = g.consume(gid, expect=op)
    except OSError as exc:
        raise grants.Refused("ledger_io", detail=str(exc)) from exc
    if receipt["state"] == "done_unrecorded":
        out, _ = result
        out["grant"] = {"id": gid, "state": "done_unrecorded"}
        out["grant_warning"] = "The grant was used. The action returned but its receipt could not be saved."
    return result


def _verify(p, gid, op):
    def act(args, live):
        result = verdicts.verify_locked(p, **args)
        waits = wq.record_run_verdict(ledger.load_run(p, args["run_id"]), granted=True)
        return ({**result, "not_merged": waits} if waits else result), 0

    with verdicts.verdict_lock(p, op["payload"]["run_id"], required=True):
        result = _consume(p, gid, op, act)
    from .ability import after_verdict
    after_verdict(p)
    return result


def _merge(p, gid, op):
    def authorize(not_locked, attempt):
        if not_locked:
            raise grants.Refused("lock")
        prepared = _prepare(p, op)
        preview, code = attempt(True, prepared)
        if code:
            # A failed preflight can itself have seen a change since the first read.
            prepared = _prepare(p, op)
        else:
            # Read the destination again after the potentially long preflight, still outside the ledger lock.
            branch, ref, tip = accept._confirmed(Path(op["project"]))
            prepared.update(branch=branch, ref=ref, tip=tip)

        def act(args, live):
            result = attempt(False, live)
            from .ability import after_verdict
            after_verdict(p)
            return result

        return _consume(p, gid, op, act, prepared=prepared, blocked=preview if code else None)

    return accept.accept(p, load_config(p), Path(op["project"]), **op["payload"], authorize=authorize)


def _undo(p, gid, op):
    def authorize(not_locked, repo):
        if not_locked or canonical(repo) != Path(op["project"]):
            raise grants.Refused("lock")
        rid = op["payload"]["run_id"]
        if busy := workspace.undo_blocked_by(p, rid):
            return {"run_id": rid, "applied": False, "running": busy[0],
                    "refused": "not applied, nothing was changed: " + workspace._undo_running_text(rid, *busy)}

        prepared = _prepare(p, op)

        def act(args, live):
            def check_plan(plan):
                keys = ("restore", "move_aside", "unstage", "aliases", "also_undone")
                try:
                    if (any(plan.get(k) != live["preview"].get(k) for k in keys)
                            or not _undo_contents(repo).items() <= live.items()):
                        raise grants.Refused("changed", detail="undo file list or contents changed")
                except (ValueError, OSError) as exc:
                    raise grants.Refused("invalid", detail=str(exc)) from exc

            result = workspace._undo(p, apply=True, expected_snapshot=live["snapshot"], check_plan=check_plan, **args)
            if result.get("refused"):
                raise grants.Refused("invalid", detail=result["refused"])
            return result, 0

        preview = prepared["preview"]
        return _consume(p, gid, op, act, prepared=prepared, blocked=preview if preview.get("refused") else None)[0]

    out = workspace.undo(p, apply=True, **op["payload"], authorize=authorize)
    if not out.get("refused") and op["payload"]["wrong"]:
        from .ability import after_verdict
        after_verdict(p)
    return out, 2 if out.get("refused") else 0


def _judge_then_queue(p, root, before, runs, ok, notes, updates):
    """The two writes of a granted `q done`, under the runs' verdict locks. `runs`: {piece: its run or None}. A failure
    says which half is there: the grant is used by now, so the person has to know what to give again."""
    written = []

    def half(what):
        done = f"verdicts written: {', '.join(written)}" if written else "no other verdict was written"
        return f"{what} ({done})"

    for i, rid in runs.items():
        if rid:
            try:
                verdicts.verify_locked(p, rid, ok, notes[i], "")
            except (OSError, ValueError, RuntimeError) as exc:
                raise grants.Refused("half", detail=half(f"the queue was not updated and the verdict of run {rid} may "
                                                         f"be missing or incomplete: {exc}")) from exc
            written.append(rid)
    writing = False
    try:
        with wq._lock(root) as held:
            now = wq.load(root)["items"]
            if moved := [i for i in runs if now.get(i) != before.get(i)]:
                raise grants.Refused("changed", detail=half(
                    f"the queue was not updated: {', '.join(moved)} changed meanwhile or cannot be read"))

            def check():
                nonlocal writing
                if not held():
                    raise RuntimeError("queue lock lost")
                writing = True

            wq._append_many(root, [{"ev": "update", "id": i, **updates[i]} for i in runs], check)
    except (RuntimeError, OSError, ValueError) as exc:      # a lock that stays busy is a PermissionError on Windows
        raise grants.Refused("half", detail=half(
            f"the queue {'may be only partly' if writing else 'was not'} updated: {exc}")) from exc


def _queue(p, gid, op):
    args, root = op["payload"], Path(op["project"])
    ids = args.get("ids", [])
    prepared, runs = None, {}
    if ids:
        raw, items = _items(p, root, ids, False)
        runs = {i: items[i].get("latest_run") or items[i]["run"] for i in ids if items[i].get("run")}
        notes = workqueue.done_notes(p, {"items": items}, ids, args["ok"], args["notes"])
        loose = []
        updates = {i: workqueue.settlement(root, items[i], args["ok"], loose) for i in ids}
        prepared = _prepare(p, op, (raw, items))

    with ExitStack() as judging, ExitStack() as held:
        for rid in sorted(set(runs.values())):      # the order of queue.decision_lock: verdicts first, then the queue
            try:
                judging.enter_context(verdicts.verdict_lock(p, rid, required=True))
            except oslock.Unlockable as exc:
                raise grants.Refused("lock", detail=f"cannot lock the verdict of run {rid}: {exc}. Nothing was "
                                                    "written and the grant was not used") from exc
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
            # The runs' verdicts first, then the queue, as `q done` without a grant. Cut off between the two, the queue
            # still asks; it never says accepted over a run nobody judged (#1623). A verdict can take long (archiving
            # its session waits for other archives) and a queue lock is good for seconds: let go of it meanwhile.
            # The verdict locks stay, so nobody judges these runs otherwise until the queue is written too.
            held.close()
            _judge_then_queue(p, root, raw, {i: runs.get(i) for i in payload["ids"]}, payload["ok"], notes, updates)
            judging.close()
            # no nested queue locks, including parent/dependency updates
            return workqueue.finish_done(root, payload["ids"], loose), 0

        return _consume(p, gid, op, act, prepared=prepared, check=check)


def run_action(p, a) -> int:
    try:
        op = _operation(p, a)
        handler = {"verify": _verify, "undo": _undo, "merge": _merge, "accept": _queue, "budget_up": _queue}
        out, code = handler[op["kind"]](p, a.grant, op)
    except (grants.Refused, oslock.Unlockable, OSError, ValueError) as exc:
        if isinstance(exc, grants.Refused) and exc.code == "outcome_unknown" and exc.__cause__:
            cause = exc.__cause__
            if not isinstance(cause, (grants.Refused, oslock.Unlockable)):
                raise cause
            reason = cause.info.get("detail", cause.code) if isinstance(cause, grants.Refused) else str(cause)
            detail = f"{reason}. The grant was used. Check the actual outcome first."
            exc = grants.Refused("outcome_unknown", detail=detail)
        elif isinstance(exc, oslock.Unlockable):
            exc = grants.Refused("lock")
        elif isinstance(exc, (ValueError, OSError)):
            exc = grants.Refused("invalid", detail=str(exc))
        out, code = grants.refusal(p, a.grant, _command(a), exc), 2
    _out(out)
    return code
