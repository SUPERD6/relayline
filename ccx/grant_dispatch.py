"""Verified dispatch grants. Only admission, never the agent's work, runs as the grant executor."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

from . import fixrounds, grants, ledger, pictures, project, queue as wq, queuerules, snapshots, workspace
from .budget_hold import Holds
from .config import load_config
from .modes import resolve_mode
from .userfile import user_file

COMMANDS = {"run", "resume", "q run", "q resume"}
# Bind new options and new item fields unless explicitly exempted.
_TRANSPORT = {"fn", "job_caps", "grant", "approved", "bg", "wait", "help_all", "_explicit", "_queue_line"}
_PROGRESS = {"updated", "status", "blocked_by"}


class BatchNotReady(ValueError):
    """Fixed guidance safe to display when a queue has no batch to preview."""


def operation(p, a, files=None) -> dict:
    """Snapshot parsed arguments before role defaults, routing or background bookkeeping change them."""
    cmd = f"q {a.q_cmd}" if a.cmd == "q" else a.cmd
    payload = {k: v for k, v in vars(a).items() if k not in _TRANSPORT}
    if payload.get("also"):                  # as the person is shown it, wherever the command is typed again
        payload["also"] = str(workspace.canonical(payload["also"]))
    for key in ("reviewer", "max_tokens", "after", "also", "from_branch", "branch"):
        if payload.get(key) is None:
            payload.pop(key, None)           # not given: the same operation as before the option existed
    if not payload.get("no_copy"):
        payload.pop("no_copy", None)
    if not payload.get("image"):
        payload.pop("image", None)
    if getattr(a, "role", None):
        payload["explicit"] = sorted(a._explicit - {"--grant", "--approved", "--bg", "--wait"})
    kind = "spend"
    if a.cmd == "q":
        root = queuerules.root_of(a)
    else:
        if files is None:
            files = {}
        for key in ("brief_file", "user_task_file", "user_words_file"):
            if path := payload.get(key):
                with user_file(path, "--" + key.replace("_", "-"), or_text=key == "brief_file"):
                    raw = Path(path).read_bytes()
                text = raw.decode("utf-8-sig")
                files[key] = text if key == "user_words_file" else text.replace("\r\n", "\n").replace("\r", "\n")
                payload[key] = {"path": str(workspace.canonical(path)), "sha256": hashlib.sha256(raw).hexdigest()}
        if payload.get("image"):
            files["image"] = pictures.read(a.image)
            payload["image"] = pictures.agreed(files["image"])
        brief = files.get("brief_file", " ".join(a.brief) if a.brief != ["-"] else "")
        if not brief.strip():
            raise ValueError("--grant requires task text or --brief-file")
        if cmd == "resume":
            rid = a.run_id
            if not rid or Path(rid).name != rid or rid == "..":
                raise ValueError("invalid run ID")
            cwd = ledger.load_run(p, rid).get("cwd")
            if not cwd:
                raise ValueError("the run has no project folder")
            root = workspace.worktree_repo(cwd) or project.find_root(Path(cwd)) or cwd
        else:
            root = Path(a.cwd or (_before(p, a.after).get("cwd") if getattr(a, "after", None) else None) or ".")
            if a.project:
                from . import projects
                if lost := projects.problem(p):
                    raise ValueError(lost)
                root = Path(projects.resolve(projects.load(p), a.project)["path"])
            if a.mode == "write":
                kind = "write_mode"
            mode = a.mode
            if a.role:
                from . import roles
                defaults = roles.get(p, root, a.role, load_config(p))["effective_defaults"]
                payload["effective_defaults"] = defaults
                mode = mode or defaults.get("mode")
            if payload.get("after"):             # what is not given now is as the job has it (commands/after.py)
                mode = mode or _before(p, a.after).get("mode")
                if "--review" not in a._explicit:
                    payload.pop("review", None)
            payload["effective_mode"] = resolve_mode(mode, brief)["mode"]
    return dict(kind=kind, project=str(workspace.canonical(root)), executor=cmd, payload=payload)


def _before(p, rid):
    """The run that `--after` goes on from, as it is now."""
    if Path(rid).name != rid or rid == "..":
        raise ValueError("invalid run ID")
    return fixrounds.last_that_ran(p, {**ledger.load_run(p, rid), "run_id": rid})


def fingerprint(item):
    return grants.content_hash({}, {k: v for k, v in item.items() if k not in _PROGRESS})


def target(p, op, *, live=False, prev=None, files=None, preview=None):
    args, cmd = op["payload"], op["executor"]
    if cmd == "run":
        out = {"mode": args["effective_mode"]}
        if args.get("after"):
            from .delegate import task_so_far
            if not live:
                snapshots.sweep(p)
            rec = _before(p, args["after"])
            if prev is not None and prev != rec:
                return {"changed_during_resume": True}
            task = task_so_far(p, rec)
            if not task:                         # as below: nobody can be shown what would be sent
                if live:
                    return {"missing_task": True}
                raise ValueError("original brief unavailable, send the task again with ccx run")
            if files is not None:
                files["restart_task"] = task
            out.update(after=rec["run_id"], cwd=rec.get("cwd"), hash=grants.content_hash({}, rec),
                       brief_sha256=hashlib.sha256(task.encode("utf-8")).hexdigest())
            if "review" not in args:
                out["review"] = "on" if args.get("reviewer") else rec.get("review_mode") or "auto"
        return out
    if cmd == "resume":
        if not live:     # as `ccx resume` does first: a run whose ccx was killed is closed, which changes its record
            snapshots.sweep(p)
        rec = ledger.load_run(p, args["run_id"])
        if prev is not None and prev != rec:
            return {"changed_during_resume": True}
        result = {k: rec.get(k) for k in ("run_id", "to", "mode", "cwd")}
        result["hash"] = grants.content_hash({}, rec)
        if not rec.get("session_id"):
            from .delegate import task_so_far
            task = task_so_far(p, rec)
            if not task:
                if live:
                    return {"missing_task": True}
                raise ValueError("original brief unavailable, send the task again with ccx run")
            result["brief_sha256"] = hashlib.sha256(task.encode("utf-8")).hexdigest()
            if files is not None:
                files["restart_task"] = task
        return result

    q = wq.load(Path(op["project"]))
    limit = q["budget_usd"]
    if type(limit) not in (int, float) or not math.isfinite(limit):
        if live:
            return {"missing_budget": True}
        raise BatchNotReady("set a total limit first with ccx q budget USD")
    retry = args.get("retry")
    spent = wq.spent(q)
    if not live:
        queuerules._check_retry_options(retry, args.get("force"), args.get("reason"), q)
        if spent >= limit:
            raise BatchNotReady("queue budget reached, review the limit with ccx q budget USD before approving")
        if retry is not None:
            view = wq.view(wq.judged(p, q), wq.failure_limit(load_config(p)))
            try:
                queuerules._check_retry(view, wq.norm_id(retry, view["items"]), args.get("gate", False))
            except ValueError as exc:
                raise ValueError(f"{exc}. Check ccx q ls and retry only an eligible failed piece") from exc
    states = {"todo", "dep_blocked"}
    if cmd == "q resume":
        states.add("doing")
    pieces = {}
    for i in q["order"]:
        it = q["items"][i]
        if retry is not None:
            if i != wq.norm_id(retry, q["items"]):
                continue
        elif it["status"] not in states:
            continue
        pieces[i] = dict(title=it.get("title"), to=it.get("to") or "auto", status=it["status"],
                         mode=queuerules.mode_of(it)["mode"], hash=grants.content_hash({}, it), work=fingerprint(it))
    if not live and not pieces:
        raise BatchNotReady("no pieces in this batch, check ccx q ls or add work with ccx q add")
    if not live:
        ready, fit = 1, [q["items"][i] for i in pieces]  # a specific retry already passed _check_retry
        if retry is None:
            view = wq.view(wq.with_parents_closed(wq.judged(p, q)), wq.failure_limit(load_config(p)))
            fit = wq.ready(view, args.get("gate", False))
            ready = len(fit)
            if not ready and not any(it["status"] == "doing" for it in pieces.values()):
                raise BatchNotReady("no ready pieces, check ccx q ls for dependencies and unanswered questions")
        if (not any(it["status"] == "doing" for it in pieces.values())
                and Holds(p, lambda q: limit, lambda it: queuerules.mode_of(it)["mode"]).none_fits(q, fit)):
            raise BatchNotReady("what is left of the queue budget does not cover what a piece usually costs here, "
                                "review the limit with ccx q budget USD before approving")
        if preview is not None:  # advisory only, not part of the target rechecked at admission
            preview["ready_count"] = ready
            if n := wq.cost_open(q):        # `spent_usd` below leaves (a part of) their cost out (#1564)
                preview["spent_unknown"] = n
            # `q resume` puts these back to todo and starts them first
            preview["interrupted_count"] = sum(it["status"] == "doing" for it in pieces.values())
    return dict(order=list(pieces), pieces=pieces, budget_usd=limit, spent_usd=spent)


class Admission:
    def __init__(self, p, gid, op, files):
        self.p, self.gid, self.op, self.files = p, gid, op, files

    def check(self, *, peek=False, prev=None, held=None, foreground=False):
        snapshot = {}

        def read(op):
            snapshot.update(target(self.p, op, live=True, prev=prev, files=self.files if peek else None))
            if held and not held():
                raise grants.Refused("lock")
            return snapshot

        kind = grants.Kind(read, lambda payload: {"admitted": True})
        guard = grants.Guard(grants.ledger_path(self.p), {self.op["kind"]: kind})
        try:
            if peek:
                try:
                    guard.peek(self.gid, expect=self.op)
                except grants.Refused as exc:
                    # A foreground attempt still invalidates a changed target. The --bg parent is read-only.
                    if foreground and exc.code == "changed":
                        guard.recheck(self.gid, self.op)
                    raise
            else:
                guard.consume(self.gid, expect=self.op)
        except OSError as exc:
            raise grants.Refused("ledger_io", detail=str(exc)) from exc
        return snapshot

    def start(self, req, prev, not_held):
        if not_held:
            raise grants.Refused("lock", detail=str(not_held))
        if self.op["executor"] == "run":
            if str(workspace.canonical(req.cwd)) != self.op["project"] or req.mode != self.op["payload"]["effective_mode"]:
                raise grants.Refused("mismatch")
            if not self.op["payload"].get("after"):
                prev = None  # a warm session does not supply the new task's settings
        self.check(prev=prev)

    def batch(self, root):
        if str(workspace.canonical(root)) != self.op["project"]:
            raise grants.Refused("mismatch")
        try:
            with wq._lock(root) as held:
                return Batch(self.check(held=held), self.op["payload"].get("retry"))
        except (OSError, RuntimeError) as exc:
            raise grants.Refused("lock", detail=str(exc)) from exc


def prepare(p, a):
    """Preflight verified grants before routing. Admission still checks under lock before spending."""
    path = grants.ledger_path(p)
    try:
        with grants.ledger_lock(path):
            row = grants.read_rows(path).get(a.grant)
    except OSError as exc:
        raise grants.Refused("ledger_io", detail=str(exc)) from exc
    if not row:
        raise grants.Refused("no_such_grant")
    if row["op"]["kind"] == "cli_dispatch" and a.cmd != "resume":
        if getattr(a, "after", None):            # only a yes given at the page names the run it goes on from
            raise ValueError("--after does not go with a recorded --grant")
        return None
    files = {}
    try:
        op = operation(p, a, files)
        if grants.content_hash(op, {}) != grants.content_hash(row["op"], {}):
            raise grants.Refused("mismatch")
    except (ValueError, OSError) as exc:
        raise grants.Refused("invalid", detail=str(exc)) from exc
    admission = Admission(p, a.grant, op, files)
    admission.check(peek=True, foreground=not a.bg)
    return admission


class Batch:
    """The same approved work for both schedulers. Only recovery can set a new session to resume."""
    ask_budget = "approve a new batch with a sufficient budget"
    ask_more = "approve a new batch for {ids}"

    def __init__(self, snapshot, retry):
        self.pieces = snapshot["pieces"]
        self.limit = snapshot["budget_usd"]
        self.retry = retry

    def recovered(self, item, progress):
        # Trust only the fields q resume itself just wrote, never unrelated edits from a fresh read.
        self.pieces[item["id"]]["work"] = fingerprint({**item, **progress})

    def can_recover(self, item):
        return item["status"] == "doing" and self.allows(item) and self.pieces[item["id"]]["status"] == "doing"

    def allows(self, item):
        pin = self.pieces.get(item["id"])
        return pin is not None and pin["work"] == fingerprint(item)

    def over(self, q):
        """A yes used once is not taken back (nod.Nod.over)."""

    def budget(self, q):
        current = q["budget_usd"]
        return self.limit if current is None else min(self.limit, current)
