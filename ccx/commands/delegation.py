"""Delegating work: run, ask, resume, batch, send, route, verify, A/B, task, plan."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import time

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from .. import (allowlist, alongside, beside, daymoney, diskroom, folders, grants, holds, jobcost, lanes, lead, learn, ledger, livecap, merge, onlyperson, remotemain,
               personcheck, pictures, plan_check, prepare, printed, quota, quotaprobe, router, usage, wholejob)
from ..agents import NAMES, reads_lead
from ..config import DELEGATE_AGENTS, LimitWrong, PROVIDER_AGENTS, TIER_ORDER, job_cap, load_config, paths, provider_of, require_hub, usual_cap
from ..tiermodels import tier_spec_safe
from ..assessment import exit_ok
from ..available import why_not_paid
from ..check_shell import refuse_unless_every_line_runs
from ..delegate import (BRANCH_NEEDS, ModelNotAllowed, ModuleHeld, NotInstalled, NotReadOnly, Request, can_start, check_left, check_listed,
                        depth_guard, refuse_if_busy, require_installed, require_space, run)
from ..gitpaths import worktree_repo
from ..gitstate import STALE_WHY, TURNS_WHY, clean, in_git, left_behind
from ..receipt import compact, human_summary, recap
from ..agents import find_bin
from ..rungs import split_rung
from ..takeover_run import itself_since
from ..stop import DispatchStopped, dispatch_guard
from ..workspace import BranchUnavailable, branch_has_path, branch_start, canonical, missing_test_paths, place_preview
from .common import (SIZE_SIGNALS, _brief, read_user_text, user_file, _caller, answer_out as _out, lead_out, _routing_args, human_tail, _spec_from_args, _target, find_continuable, claim_session,
    apply_mode, auto_agents, auto_pool, cash_ready, find_seat, installed_agents, lead_session_id, parse_quota,
    picked_tier,
    resolve, tier_policy)
from ..plan import NoRungLeft, routing_mode
from ..subagents import parse_spec as subagents_spec


def cmd_roles(a) -> int:
    from .. import roles
    p, cwd = paths(), Path(a.cwd or os.getcwd())
    if a.roles_cmd in ("set", "unset"):
        _out(roles.set_role(p, cwd, a.name, a.value if a.roles_cmd == "set" else None, project=a.project))
    elif a.ability:
        _out(roles.ability_table(p))
    else:
        table = roles.table(p, cwd)
        _out(table)
        if not table["roles"]:
            print('ccx roles set build codex:gpt-6.1-sol:auto\n'
                  'ccx roles set review other:auto\n'
                  'ccx run --role build "一句话"\n'
                  'Add --project to ccx roles set to save roles for this project.', file=sys.stderr)
    return 0


def _run_spec(a, text: str) -> dict:
    spec = _spec_from_args(a, text)
    if getattr(a, "role", None):
        spec.update(role=a.role, explicit=getattr(a, "_explicit", set()))
    return spec


def cmd_ab(a) -> int:
    """Close an A/B self-run sample: sum the lead's own usage since the sample opened."""
    from .. import context
    p = paths()
    f = p.state / "ab" / f"{a.ab_id}.json"
    if not f.exists():
        raise FileNotFoundError(f"no open A/B sample {a.ab_id}")
    s = json.loads(f.read_text(encoding="utf-8"))
    subs = ledger.run_sessions(ledger.rows(p))
    w = usage.window_usage(s["caller"], s["ts"], None, subs, s.get("lead_session"))
    model = w["model"] or load_config(p).get("lead", {}).get(s["caller"], "")
    # each request at its own model's price and length, as the lead's turns around a delegated task (ccx/trial.py)
    each = [context.request_usd(p, s["caller"], m, u) for m, u in w["requests"]]
    each = each if w["usage"] else [None]           # {}: unknown (#1564)
    ae = None if None in each else sum(each)
    row = {"type": "selfrun", "ab_id": s["id"], "agent": s["caller"], "model": model, "b": s["b"],
           "would_route": s["would_route"], "ok": bool(a.ok), "usage4": w["usage"],
           "messages": w["messages"], "ae_usd": None if ae is None else round(ae, 6), "by_request": True,
           "lead_session": s.get("lead_session"),
           **({"no_price": w["requests"][each.index(None)][0] or "unknown"} if w["usage"] and ae is None else {}),
           "seconds": round(time.time() - s["ts"], 1), "ts": time.time(),
           **{k: s[k] for k in ("trial", "bucket", "kind", *SIZE_SIGNALS) if s.get(k)}}
    if s.get("coupling") or s.get("clarity"):      # where scripts/eval/routing_calibration.py reads them for a run
        row["route"] = {"rubric": {k: s[k] for k in ("coupling", "clarity") if s.get(k)}}
    ledger.append_event(p, row)
    f.unlink()
    _out(row)
    return 0


# ---------------------------------------------------------------- commands
# a write run without --check: one line on stderr (PM review 2026-10-29); what ccx does is unchanged
# 2026-10-31 new-machine walkthrough: `--effort medium` without --model left the route's codex:gpt-6-luna:low as it
# was, and nothing said so. stderr only: the JSON a lead reads stays as it was.
EFFORT_ALONE_NOTE = ("ccx: --effort is used only together with --model (or --provider); without one the route picks the "
                     "model and its effort. To set the effort, name the model too (--model <m> --effort <e>), or pick "
                     "a tier (--tier T0..T4)")
NO_CHECK_NUDGE = ("ccx: tip: this run may edit files and has no --check; add --check \"<test command>\" so ccx re-runs "
                  "it and the result is checked, not only reported (best: a test of the new requirement that fails "
                  "before the change)")
# `ccx batch` runs every task at once and does not read `deps` / `depends_on` (#928); printed under "deps_ignored"
DEPS_IGNORED_WHY = ("`ccx batch` does not wait for dependencies: these tasks name `deps` / `depends_on`, which were "
                    "ignored, so they were not run after what they depend on. For tasks that must run in order use "
                    "`ccx q add --plan <plan.json>` and `ccx q run`, which wait for them (the queue does not keep a "
                    "task's `cwd`, `tier`, `model`, `effort`, `review` or `reviewer`: it routes each piece itself and leaves `review` at its default (auto))")


def _run_label(a) -> str:
    return f"seat:{a.seat}" if getattr(a, "seat", None) else getattr(a, "label", None) or ""


def _hidden_start(a, prev=None, *, after=None) -> bool:
    if prev is not None:  # a resume keeps the original label and route
        return ledger.hidden_on_list({**prev, "dismissed": None})      # that one was put away, not what goes on from it
    from .. import handover
    label = _run_label(a) or handover.label(after or {})
    # --no-ab is still a command-line switch here. The run stores it in its route.
    return ledger.hidden_on_list({**vars(a), "label": label, "route": {"no_ab": getattr(a, "no_ab", False)}})


def _background(argv: list[str], p, procs: list | None = None, piped: str | None = None, *,
                cwd=None, hidden=False, shown=(), base: dict | None = None) -> dict:
    """Re-run this exact command detached; the run id is fixed up front so the caller can poll it. `procs`, when
    given, gets the detached process (for `--bg --wait N`, which waits on it in the same call)."""
    from .common import detach
    given = os.environ.pop("CCX_BG_ID", "")      # drawn by a caller that must know the id whatever happens (mcp_jobs)
    if given and (not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", given) or not (p.runs / given).is_dir()
                  or any((p.runs / given / f).exists() for f in ("bg.log", "run.json"))):     # a stop.request may be there
        raise ValueError("CCX_BG_ID names no run id reserved here; nothing was started")
    run_id = given or ledger.new_run_id(p)       # its folder made here: no other run can draw the same id
    log = p.runs / run_id / "bg.log"
    pictures.leave(log.parent, shown)
    # its stdout is a log the waiting parent reads (_child_extras): always the whole result there; the parent hands
    # the lead the one line (ccx/leadview.py)
    word = personcheck.hand_on(p, [onlyperson.CAP_BG])
    pin = {"CCX_BG_BRANCH": json.dumps(base)} if base and base.get("worktree_base") == "branch" else {}
    try:
        proc = detach(_without_wait(argv), log, {"CCX_RUN_ID": run_id, "CCX_LEAD_VIEW": "full", **pin,
                                                 **({onlyperson.CAP_BG: word} if word != "1" else {})}, piped=piped)
    except OSError:
        # mcp_jobs still checks for this log when it supplied the ID. Drop only the newly
        # opened empty file after a failed detach. Lists rely on the marker, never on this.
        with suppress(OSError):
            if not log.is_symlink() and log.stat().st_size == 0:
                log.unlink()
        raise
    start = ledger.note_background(log.parent, cwd, hidden, getattr(proc, "pid", None))
    if run_id == given:
        if start:      # first: whoever finds the number finds whose it is too (#1866)
            (p.runs / run_id / "bg.start").write_text(start, encoding="ascii")
        (p.runs / run_id / "bg.pid").write_text(str(proc.pid), encoding="ascii")
    if procs is not None:
        procs.append(proc)
    # peek: a look now, without waiting (it follows a review fix round too). Named `check` earlier: renamed so it
    # is not read as the acceptance check, which the result reports under `check`
    return {"run_id": run_id, "state": "started", "peek": f"ccx show {run_id}", "log": str(log),
            "next": f"ccx show {run_id} --wait"}     # blocks until done, under a 10-minute tool-call limit


def _without_wait(argv: list[str]) -> list[str]:
    """argv without `--wait N` / `--wait=N`: the detached child runs the work itself and must not wait on itself.
    argparse also took the unique prefixes `--wa` / `--wai` for it (no other run/resume option starts with
    `--wa`), so those go too; after a bare `--` every word is a positional and stays."""
    out, skip, rest = [], False, False
    for x in argv:
        name = x.split("=", 1)[0]
        if skip:
            skip = False
        elif rest or name not in ("--wa", "--wai", "--wait"):
            rest = rest or x == "--"
            out.append(x)
        elif "=" not in x:
            skip = True
    return out


def _bg_base_preview(a) -> dict:
    """`ccx run --bg --worktree`: the worktree is made in the detached child, whose warnings only reach its log. Say
    here, before detaching, what it will start from and whether the local HEAD trails its upstream (local refs only;
    the child fetches when [worktree] fetch is on and records the real distance)."""
    if getattr(a, "_branch_preview", None):
        return a._branch_preview
    if not a.worktree or apply_mode(_run_spec(a, _brief(a)))["mode"] != "write":
        return {}            # (--base alone was noted in _cmd_run)
    from ..workspace import BASE_TIP, base_preview
    prev = base_preview(a.cwd or os.getcwd(), getattr(a, "base", None))
    if prev.get("warning"):
        print(f"ccx: warning: {prev['warning']}", file=sys.stderr, flush=True)
        if prev.get("worktree_base") == "head":
            print(BASE_TIP, file=sys.stderr, flush=True)
    elif prev.get("note"):
        print(f"ccx: note: base = upstream, but {prev['note']}", file=sys.stderr, flush=True)
    return prev


def _look_at_words(a) -> None:
    """Before --bg detaches: say here that the person's words cannot be read; the detached run tells only its log."""
    if a.user_words_file:
        from ..user_words import look
        look(a.user_words_file)


def _bg_maybe_wait(argv: list[str], p, wait: float | None, *, cwd, hidden=False, brief_warnings: list | None = None,
                   base: dict | None = None, piped: str | None = None, before: str | None = None, shown=()) -> int:
    """`--bg`: detach and print the run id. `--bg --wait N` (one call instead of `--bg` then `ccx show --wait`):
    the id goes to stderr at once (flushed: a lead whose tool call is cut off still has it), then this process waits
    up to N s. Finished: the final compact result on stdout (exit 0 / 2 as a foreground run). Not finished:
    exactly what plain --bg prints. A child that ends before its run started (an error, a crash) ends the wait at
    once with the end of its log; refusals write a finished record (_bg_refused /
    _bg_not_delegated) and end it the same way."""
    procs: list = []
    bg = _background(argv, p, procs, piped, cwd=cwd, hidden=hidden, shown=shown, base=base)
    if brief_warnings:
        bg["brief_warnings"] = brief_warnings
    if before:
        bg["done_before"] = before
    if base:
        bg["base_preview"] = base                # what the worktree starts from, said before the sub-agent starts
    if wait is None:
        _out(bg)
        return 0
    from .records import RunWaiter
    rid = bg["run_id"]
    print(f"ccx: started {rid} in the background; waiting up to {wait:g} s (else: ccx show {rid} --wait)",
          file=sys.stderr, flush=True)
    proc = procs[0] if procs else None
    waiter = RunWaiter(p, rid)                   # the same polling as `ccx show --wait` (follows a fix round)
    from ..wake import waiting
    with waiting(p, rid):                        # the run sends no notice while this call reads its result
        return _wait_loop(p, rid, bg, proc, waiter, wait)


def _wait_loop(p, rid: str, bg: dict, proc, waiter, wait: float) -> int:
    from .. import snapshots
    from .records import POLL_SEC, _result
    deadline = time.time() + max(0.0, wait)
    swept = time.time()
    while True:
        rec = waiter.poll()
        early = rec.get("log") if rec is not None else None       # it ended before its run started (_background_ended)
        if early and proc is not None:
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=30)            # what it still prints is in the tail
        elif rec is not None:
            res = _result(rec, rid, waiter.rid, False)
            extra = _child_extras(proc, p.runs / rid / "bg.log", deadline)
            if extra:                            # what the foreground run adds after run(): route, L2 merge, ...
                rc = res.pop("recap", None)
                res.update({k: v for k, v in extra.items() if k not in res})
                if rc is not None:
                    res["recap"] = rc            # last key: survives `| tail`
            lead_out({"done_before": bg["done_before"], **res} if bg.get("done_before") else res)
            return 0 if exit_ok(rec) else 2
        if time.time() - swept >= 20:            # a run whose ccx process died: interrupted, not running forever
            snapshots.sweep(p)
            swept = time.time()
        if proc is not None and (early or proc.poll() is not None and not (p.runs / rid / "run.json").exists()):
            from ..transcript import masked
            tail = ""
            try:
                tail = masked((p.runs / rid / "bg.log").read_text(encoding="utf-8", errors="replace"))[-2000:]
            except OSError:
                pass
            _out({"run_id": rid, "state": "failed", "ok": False, "exit": proc.returncode,
                  "error": "the background ccx process ended before the run started"
                           + (f": {rec['error']}" if early else ""), "log": bg["log"],
                  "log_tail": tail.strip()})
            return 2
        if time.time() >= deadline:
            _out(bg)                             # exactly what plain --bg prints: the lead goes on as it would
            return 0
        time.sleep(min(POLL_SEC / 4, max(0.0, deadline - time.time())))


_CHILD_EXTRAS = ("continued_from", "route", "project", "autonomy")


def _child_extras(proc, log: Path, deadline: float) -> dict:
    """The keys a foreground `ccx run` adds to its result after the run record is final (`route`, `continued_from`,
    `project`, `autonomy` with the L2 merge outcome), taken from the detached child's own result at the end of its
    log once it has exited (waiting for that until the deadline, at least 30 s). {} when it is not there."""
    if proc is None:
        return {}
    try:
        proc.wait(timeout=max(30.0, deadline - time.time()))
    except Exception:  # noqa: BLE001 — still running (a slow merge): the result goes out without these keys
        return {}
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    tops = list(re.finditer(r"(?m)^\{\r?$", text))   # _out's indent=2: only a top-level document starts a line
    if not tops:
        return {}
    try:
        doc = json.loads(text[tops[-1].start():])
    except ValueError:
        return {}
    return {k: doc[k] for k in _CHILD_EXTRAS if isinstance(doc, dict) and k in doc}


def _check_names_real_tests(check: str | None, cwd: Path, *, branch: dict | None = None) -> str | None:
    """Stop before any sub-agent is paid when --check names test files that are not there (pytest exit 4 later).
    A named branch needs an exact path at its commit. Otherwise a missing tests/X.py is swapped for the files
    tests/X_*.py that exist (a guessed short name; listed one by one, not
    a glob, so it works on Windows), else for its one near-identical match (a typo), with a one-line notice on stderr;
    otherwise the error lists the test files that do exist, so the lead can fix the check in one retry.
    A check of several lines that could not all be run is refused here too."""
    refuse_unless_every_line_runs(check)
    miss = missing_test_paths(check or "", cwd, base_sha=branch["base_sha"] if branch else None)
    if not miss:
        return check
    if branch:
        raise ValueError(f"--check names test files missing from {branch['base_ref']} at {branch['base_sha'][:12]}: "
                         + ", ".join(m["path"] for m in miss))
    if all(m["prefix"] or len(m["sure"]) == 1 for m in miss):
        for m in miss:
            use = " ".join(m["prefix"] or m["sure"])
            check = re.sub(r"(?<![\w./\\-])" + re.escape(m["path"]) + r"(?![\w./\\-])", lambda _: use, check)
            print(f"ccx: --check names {m['path']}, which does not exist; using {use}", file=sys.stderr)
        return check
    tests = cwd / "tests"
    known = sorted(q.relative_to(cwd).as_posix() for q in tests.rglob("test*.py")) if tests.is_dir() else []
    shown = ", ".join(known[:40]) + (f", ... (+{len(known) - 40} more)" if len(known) > 40 else "")
    raise ValueError("--check names test files that do not exist in " + str(cwd) + ": " + "; ".join(
        m["path"] + (" (close: " + ", ".join(m["close"]) + ")" if m["close"] else " (no close match)")
        for m in miss) + ". Existing test files: " + (shown or "none"))


def _refused_off(p, cfg: dict, a, what: str) -> bool:
    """routing.mode=off (P0-9) without --force: print the refusal (JSON + a plain tail) and say so. Nothing starts,
    so the detached half of --bg records it finished, as a refused proposal does."""
    from ..plan import off_refusal, routing_mode
    out = off_refusal(cfg, bool(getattr(a, "force", False)), what)
    if not out:
        if routing_mode(cfg) == "off":           # --force: stderr only, the JSON a lead reads stays as it was
            print(f"ccx: routing.mode is off; {what} --force delegates this one anyway", file=sys.stderr, flush=True)
        return False
    _bg_refused(p, a, _caller(getattr(a, "caller", None)), out["advice"], next_step=out["hint"])
    _out(out)
    human_tail([f"Not delegated: {out['advice']}", "Cost: $0 (nothing ran)", f"Next: do it yourself, or {out['hint']}"])
    return True


def _asker() -> dict:
    """Who asked for a run that did not start: without an approval, which it did not use up."""
    return {k: v for k, v in lead.behind().items() if k != "grant"}


INSIST = "name who does it, for example --to codex, to delegate anyway (or add --force)"


def _bg_not_delegated(p, a, route: dict, caller: str) -> None:
    """The detached half of `ccx run --bg` whose routing says "do it yourself": no sub-agent starts, so nothing
    would ever write the run.json `ccx show <id> --wait` polls, and the lead waited out its whole timeout. Write a
    finished record instead (ok false, kind not_delegated, the advice as its summary). Only for that detached
    process: its id came in CCX_RUN_ID and _background made its folder; a foreground refusal is unchanged."""
    rid = os.environ.get("CCX_RUN_ID")
    if not rid or not (p.runs / rid / "bg.log").exists() or (p.runs / rid / "run.json").exists():
        return
    advice = route.get("advice") or "routing advised against delegating this task"
    rec = {"run_id": rid, "ts": time.time(), "started_by": _asker(), "state": "finished", "ok": False, "kind": "not_delegated",
           "to": route.get("to") or "-", "tier": route.get("tier") or "-",
           "mode": (route.get("mode") or {}).get("mode"), "caller": caller,
           "cwd": str(Path(a.cwd or os.getcwd()).resolve()), "label": getattr(a, "label", None) or "",
           "attempts": [], "route": route, "error": advice,
           "ephemeral": True,                       # no session, no spend: not a piece of work in stats or the ui
           "result": {"status": "not_delegated", "summary": advice,
                      "next_step": "do it yourself, or " + (INSIST if route.get("insist") else "run it again with --force to delegate anyway")}}
    ledger.write_record(p.runs / rid, rec)


def _bg_refused(p, a, caller: str, error: str, cwd: str | None = None, to: str | None = None,
                next_step: str | None = None, *, run_id: str | None = None) -> None:
    """The detached half of `ccx run --bg` refused before any sub-agent starts (a pre-authorised proposal that is
    used up, sized smaller, or lapsed), or of `ccx resume --bg` / `ccx run --bg --seat` whose session another run
    is working in: write a finished record so `ccx show <id> --wait` ends at once instead of waiting out its
    timeout. Only for that detached process; a foreground refusal stays an error."""
    rid = run_id or os.environ.get("CCX_RUN_ID")
    if rid and (p.runs / rid / "bg.log").exists() and not (p.runs / rid / "run.json").exists():
        _write_refused(p, a, rid, caller, error, cwd, to, next_step)


def _write_refused(p, a, rid: str, caller: str, error: str, cwd: str | None = None, to: str | None = None,
                   next_step: str | None = None, **more) -> None:
    rec = {"run_id": rid, "ts": time.time(), "started_by": _asker(), "state": "finished", "ok": False, "kind": "refused",
           "to": to or getattr(a, "to", None) or "-", "tier": getattr(a, "tier", None) or "-", "mode": None,
           "caller": caller, "route": {"proposal": getattr(a, "proposal", None)},
           "cwd": str(Path(cwd or getattr(a, "cwd", None) or os.getcwd()).resolve()),
           "label": getattr(a, "label", None) or "",
           "attempts": [], "error": error, "proposal": getattr(a, "proposal", None),
           "ephemeral": True,                       # no session, no spend: not a piece of work in stats or the ui
           "result": {"status": "refused", "summary": error,
                      "next_step": next_step or "run `ccx propose` again for this task, then run it with the new id"},
           **more}
    ledger.write_record(p.runs / rid, rec)


NOT_LISTED_NEXT = ("name a model that security.allowed_models lists (--model), change the tier's model in tiers.toml, "
                   "or add this one to the list (`ccx config set security.allowed_models ...`)")

_BANDS = ("small", "medium", "large")


def _preauth_for_run(p, cfg: dict, proposal: str, spec: dict) -> dict | None:
    """The tier (as route["policy"]) when the person's picked tier pre-authorised `proposal` and this run may use
    it, else None. A pre-authorisation covers one run of that task: refused when the setting changed since, when a
    run already used it, or when this run is sized smaller than the proposal (its band would not have been sent out
    by the tier), and when the tier would not send this run's own brief out (its hard or uncertain rules plan it
    self). The returned policy keeps the proposal's tier and planned mode, with this run's band and estimate.
    Being used is claimed atomically when the run starts (proposals.claim), not here."""
    from .. import proposals
    pre = proposals.preauthorized(p, proposal)
    if not pre:
        return None
    if pre.get("tier") != picked_tier(cfg):
        raise ValueError(f"proposal {proposal} was pre-authorised by tier {pre.get('tier')}, which the "
                         "person's settings no longer pick (policy.picked): run `ccx propose` again and offer it")
    if proposals.answered(p, proposal) or proposals.claimed(p, proposal):
        raise ValueError(f"proposal {proposal} was pre-authorised for one run, which has already used it: run "
                         "`ccx propose` again for this task")
    own = tier_policy(p, cfg, {**spec, "files": int(spec.get("files") or 0)}, pre["tier"]) or {}
    if own.get("band") in _BANDS and pre.get("band") in _BANDS:
        if _BANDS.index(own["band"]) < _BANDS.index(pre["band"]):
            raise ValueError(f"proposal {proposal} was pre-authorised for a {pre['band']} task, but this run is "
                             f"sized {own['band']} (its --minutes / --files / brief): pass the estimate you proposed "
                             "with, or `ccx propose` this task on its own")
        pre = {**pre, "proposal_band": pre["band"], "band": own["band"], "signals": own.get("signals") or {}}
    if own.get("error") or (own.get("mode") and own["mode"] not in ("ccx2", "direct")):
        # re-plan this run's own brief: the tier's hard / uncertain rules apply to what is sent, not only its size
        why = own.get("error") or own.get("why") or ""
        raise ValueError(f"proposal {proposal} was pre-authorised by tier {pre['tier']}, but that tier plans this "
                         f"run's own task as {own.get('mode') or 'unplannable'}" + (f" ({why})" if why else "") +
                         ": a pre-authorisation covers the task it was proposed for; `ccx propose` this brief")
    return pre


@quota.reading_scope()
def cmd_run(a) -> int:
    rid = os.environ.get("CCX_RUN_ID")          # the detached child of --bg (run() takes the variable away)
    if rid:                                      # nobody reads its stdout: tell the lead, however it ends (wake.py)
        from ..wake import after_bg
        with after_bg(paths(), rid), _background_ended(paths(), a, rid):
            return _with_grant(a, _cmd_run)
    if getattr(a, "dry_run", False):
        # no quota probe (it may run a CLI and write quota readings): the pick uses the readings already saved
        old = os.environ.get("CCX_NO_QUOTA_PROBE")
        os.environ["CCX_NO_QUOTA_PROBE"] = "1"
        try:
            require_hub()
            return _cmd_run(a)
        finally:
            if old is None:
                os.environ.pop("CCX_NO_QUOTA_PROBE", None)
            else:
                os.environ["CCX_NO_QUOTA_PROBE"] = old
    return _with_grant(a, _cmd_run)


def _self_check(p, cfg: dict, a) -> None:
    """routing.self_check: start one when a tool changed, and say so when the one named is known to be broken."""
    from .. import agents
    if not agents.self_check_on(cfg):
        return
    from .. import selfcheck
    try:
        if not dry_run_flag(a):
            selfcheck.check_later(p, cfg)
    except OSError as e:                         # a full disk: the run itself says it
        print(f"ccx: note: the AI tools were not checked ({e})", file=sys.stderr, flush=True)
    pv = provider_of(cfg, a.provider or a.to)
    cli = pv.get("agent", "claude") if pv else a.to
    if cli in agents.NAMES and (what := agents.broken(p, cfg, cli)):
        then = "it gets no read-only work" if what == "readonly" else "it still gets the work, you named it"
        print(f"ccx: warning: {agents.broken_line(cli, what)}; {then}", file=sys.stderr, flush=True)


def max_usd(a, cfg: dict) -> float | None:
    """P0-15: --max-usd, else [run] max_usd; 0 = no limit (None)."""
    if getattr(a, "budget", None) is not None and not 0 <= a.budget < math.inf:
        raise ValueError("--budget has to be an amount in dollars, 0 or more")
    if getattr(a, "max_usd", None) is not None:
        return jobcost.usd(a.max_usd)
    return jobcost.from_settings(cfg, connection=getattr(a, "usual_cap", False) and lead.by_connection())


def caps(a, cfg: dict) -> dict:
    """Those for a Request, and which of them this command names."""
    named = tuple(k for k in jobcost.CAPS if getattr(a, k, None) is not None)
    budget = getattr(a, "budget", None)                                              # of its own sub-agents
    usual = getattr(a, "usual_cap", False) and lead.by_connection()
    return {"max_usd": max_usd(a, cfg), "max_tokens": max_tokens(a, cfg), "budget_usd": budget,
            "caps_given": named, "caps_named": named + (("budget_usd",) if budget is not None else ()), "usual_cap": usual}


def max_tokens(a, cfg: dict) -> int | None:
    """#1616: --max-tokens, else [run] max_tokens; 0 = no limit (None). A negative one is an error."""
    typed = getattr(a, "max_tokens", None)
    return usual_cap(cfg, "max_tokens") if typed is None else job_cap("max_tokens", typed)


def dry_run_flag(a) -> bool:
    return bool(getattr(a, "dry_run", False))


def _asked(repo: Path, part: Path, listed: dict) -> tuple[list[Path], dict]:
    """The folders that have a say over a merge into `repo` of a run given in its folder `part` (relative; it may be gone by
    now), and those of them that `listed` (`projects.by_folder`) has: from there up to the top of the working tree and, for
    a linked worktree, the same in its main checkout. Where neither the working tree nor the main checkout has a listed
    one, on to the next repository or project around, which is asked likewise."""
    from .. import autonomy
    folders, known, todo, seen = [], {}, [(repo, part)], set()
    while todo:
        at, part = todo.pop()
        if at in seen:
            continue
        seen.add(at)
        tops = [x.resolve() for x in autonomy.git_tops(at)] or [at]
        if tops[0] in at.parents:              # a folder around, inside a repository of its own
            part = at.relative_to(tops[0])
        chains = [[top / x for x in (part, *part.parents)] for top in tops]
        found = [{f: e for f in chain if (e := listed.get(os.path.normcase(f)))} for chain in chains]
        for chain, has in zip(chains, found):
            folders += chain
            known.update(has)
            for f in chain[-1].parents if not has and not found[-1] else ():
                folders.append(f)
                if os.path.normcase(f) in listed or (f / ".git").exists():
                    todo.append((f, Path()))
                    break
    return list(dict.fromkeys(folders)), known


def merge_asking(p, run_id: str, cfg: dict, named: dict | None = None, flag: str | None = None,
                 apply: bool | None = None) -> tuple[dict, dict]:
    """The L2 merge of a run -> (the autonomy info it went by, what `automerge.merge` says). `named` (a catalog entry; none:
    the project of the repository it goes into) and every folder of `_asked` have to allow it: level, leave to merge, rules
    on approval. Asked are that repository, always, and the folder in it that the run was given in. A listed project has to
    be among them. `apply` None: when they allow it."""
    from .. import automerge, autonomy, projects
    rec = ledger.load_run(p, run_id)
    cat, lost = projects.look(p)
    if lost:                                     # whose word counts is not known, also with --autonomy
        return (autonomy.no_catalog(lost, named and named["name"]),
                {"run_id": run_id, "can_merge": False, "merged": False, "why_not": [lost]})
    at = Path(rec.get("cwd") or ".")
    repo = autonomy.repo_of(at) if at.is_dir() else None
    if not repo:                                 # gone: the merge says so
        info = {**autonomy.level_for(named, p, cfg, flag=flag), "auto_merge": False}
        return info, automerge.merge(p, run_id, info, cfg)
    repo = Path(repo).resolve()
    given = Path(rec.get("asked_in") or at)      # not resolved: what is there now may be a link to somewhere else
    part = given.relative_to(repo) if repo in given.parents else Path()
    folders, known = _asked(repo, part, projects.by_folder(cat))
    around = next(iter(known.values()), None)
    named = named or next((e for f, e in known.items() if f in {repo, *(x.resolve() for x in autonomy.git_tops(repo))}), None)

    def rules(e: dict, f) -> list[dict]:
        return projects.approval_rules(projects.with_rules_now(e, f, cat))
    asked = [(named["name"], autonomy.level_for(named, p, cfg, flag=flag), rules(named, named["path"])) if named else
             (None, autonomy.level_for(None, p, cfg, flag=flag), [])]
    for f in folders:
        if e := known.get(f):
            info = autonomy.level_for(autonomy.in_folder(e, f), p, cfg, flag=flag)
        else:                                  # not listed: what was set for it, or it says itself, can only take away
            e = {"name": None, "path": str(f)}
            info = autonomy.level_for(e, p, {"autonomy": {"level": "L2"}}, flag=flag)
            info["auto_merge"] = autonomy.leave_kept(p, e)
        asked.append((e["name"] or str(f), info, rules(e, f)))
    info = min((x for _, x, _ in asked), key=lambda x: (autonomy.LEVELS.index(x["level"]), x["auto_merge"]))
    info = {**info, "auto_merge": bool(known) and all(x["auto_merge"] for _, x, _ in asked)}
    out = automerge.merge(p, run_id, info, cfg, rules=[r for *_, said in asked for r in said],
                          apply=info["auto_merge"] if apply is None else apply)
    if out.get("why_not"):
        said = [f"{who}: {x['level']}, {'may' if x['auto_merge'] else 'no leave to'} merge"
                + "".join(f"; {r['file']}:{r['line']}" for r in quoted[:2])
                for who, x, quoted in asked if who and (x["level"] != "L2" or not x["auto_merge"] or quoted)]
        if not known:
            said.append(autonomy.gone(p, cat=cat) or
                        f"the list of projects has neither the repository of this run ({repo}) nor one around it: add the "
                        "folder it is in to projects.roots, then `ccx projects scan`")
        elif not named:
            said.append("the repository of this run is not in the list of projects itself: add "
                        f"--project {printed.folder(around['name'], 'PROJECT')}, the listed one it goes by")
        out["why_not"] += dict.fromkeys(said)
    return info, out


GRANT_HELP = ("one-use verified dispatch grant or recorded cli_dispatch grant. "
              "Never falls back to --approved")


def dispatch_op(a, root: Path, *, project: str | None = None, executor: str | None = None,
                mode: str | None = None, brief: str | None = None) -> dict:
    """Stable command identity, independent of approval flags, background handling and routing estimates."""
    cwd = str(canonical(root))
    if brief is None:
        executor = f"q {a.q_cmd}"
        payload = {"command": executor, "root": cwd}
        options = ("caller", "max", "once", "lanes", "gate", "force", "retry", "reason")
    else:
        payload = {"command": "run", "cwd": cwd, "mode": mode,
                   "brief_sha256": hashlib.sha256(brief.encode("utf-8")).hexdigest()}
        for key in ("user_words_file", "user_task_file"):
            if path := getattr(a, key, None):
                payload[key] = str(canonical(path))
        options = ("caller", "model", "effort", "tier", "check", "provider", "role", "review", "worktree", "base",
                   "budget", "max_usd", "no_escalate", "no_fallback", "no_subagents", "subagents", "parallel",
                   "mcp", "context", "seat", "new", "fork", "force", "autonomy", "task", "step", "risk", "namecheck")
    payload.update({key: getattr(a, key, None) for key in options})
    # Only when given: a yes from before the option existed stays valid.
    for key in ("reviewer", "max_tokens", "after", "max_usd", "from_branch", "branch"):
        if getattr(a, key, None) is not None:
            payload[key] = getattr(a, key)
    if getattr(a, "no_copy", False):
        payload["no_copy"] = True
    if getattr(a, "also", None):
        payload["also"] = str(canonical(a.also))
    if getattr(a, "image", None):
        payload["image"] = pictures.agreed(pictures.named(a))
    return {"kind": "cli_dispatch", "project": project or cwd, "executor": executor, "payload": payload}


def dispatch_grant(p, a, op: dict, proposal: str | None = None) -> dict | None:
    """An explicit ID takes precedence. Only the dispatching process records or spends a yes."""
    from .. import grants
    guard = grants.cli_guard(p)
    gid = a.grant
    try:
        if gid is None and not (a.approved or proposal):
            raise grants.Refused("not_approved")
        if a.bg:  # detach strips --bg, so the child checks again and consumes.
            if gid is not None:
                guard.peek(gid, expect=op)
            return None
        if gid is None:
            gid = guard.draft(**op, strength="recorded", ttl_s=900)["id"]
            guard.record(gid, "flag:--approved" if a.approved else f"proposal:{proposal}")
        guard.consume(gid, expect=op)
    except (grants.Refused, OSError) as exc:
        return {"delegated": False, **grants.refusal(p, gid, op["payload"].get("command"), exc, dispatch=True)}
    return None


def _with_grant(a, command) -> int:
    require_hub()                                # before anybody is asked, or a grant is used up
    if getattr(a, "grant", None) is None or dry_run_flag(a):
        return command(a)
    from ..grant_dispatch import prepare
    p = paths()
    try:
        admission = prepare(p, a)
        if admission:
            a._grant_files = admission.files
        with lead.acting_for(grant=a.grant):
            return command(a, admission)
    except grants.Refused as exc:
        out = grants.refusal(p, a.grant, a.cmd, exc, dispatch=True)
        _bg_grant_refused(p, a, out["why"])
        _out({"delegated": False, **out})
        return 0
    except ValueError as exc:
        # The parent already reserved a folder. A failed first plan must finish that record too.
        if hasattr(a, "_grant_files"):
            _bg_grant_refused(p, a, str(exc))
        raise


def _resumed(p, a) -> dict:
    """The record of the run that `ccx resume` or `ccx run --after` goes on with, {} for another command or when it is gone."""
    rid = getattr(a, "run_id", None) if getattr(a, "cmd", None) == "resume" else getattr(a, "after", None)
    if rid and Path(rid).name == rid and rid != "..":
        with suppress(ValueError, OSError):      # a refusal is still left if the previous record disappeared
            rec, named = ledger.load_run(p, rid), getattr(a, "to", None)
            return {**rec, "to": named} if named not in (None, "auto") else rec
    return {}


def _bg_grant_refused(p, a, error):
    if not os.environ.get("CCX_RUN_ID"):
        return
    prev = _resumed(p, a)
    _bg_refused(p, a, _caller(a.caller), error, cwd=prev.get("cwd"), to=prev.get("to"),
                next_step="check the grant and command before retrying")


def _user_task(a, default=None):
    if not getattr(a, "user_task_file", None):
        return default
    if hasattr(a, "_grant_files"):
        return a._grant_files["user_task_file"]
    return read_user_text(a.user_task_file, "--user-task-file")


def _cmd_run(a, admission=None) -> int:
    with ExitStack() as held:                    # what this run holds until it has ended (ccx/same_task.py)
        return _run_task(a, admission, held)


def _nothing_came(p, a, rid: str, error=None) -> None:
    """A run id was drawn: when no run came of it, its folder goes if it is empty. Else (its first files are there, or
    the mark of somebody who was told of it and waits, wake.waiting) a finished record says so: without one,
    `ccx show ID --wait` waits out its whole time."""
    folder = p.runs / rid
    try:
        folder.rmdir()                           # takes an empty one only
    except FileNotFoundError:
        pass
    except OSError:
        if not (folder / "run.json").exists():
            with suppress(Exception):            # what ended the run is said by the run itself
                log = folder / "bg.log"
                known = error is None or isinstance(error, (ValueError, OSError, RuntimeError))   # written for the reader
                why = str(error or "") if known else f"{type(error).__name__}: {error}"
                why = why.encode("utf-8", "replace").decode("utf-8")       # half a character would leave no record
                prev = _resumed(p, a)
                _write_refused(p, a, rid, _caller(a.caller), why or "it ended before a sub-agent was started",
                               cwd=prev.get("cwd"), to=prev.get("to"),
                               next_step="run the task again, after putting right what stopped it"
                               + (f" (all it printed: {log})" if log.exists() else ""),
                               **({"log": str(log)} if log.exists() else {}))


@contextmanager
def _background_ended(p, a, rid: str):
    """Around the detached half of `--bg`: it never ends without a record (#1613), or `ccx show ID --wait` in another
    call waits out its whole time while the reason stands only in bg.log."""
    error = None
    try:
        yield
    except BaseException as e:
        error = e
        raise
    finally:
        _nothing_came(p, a, rid, error)


DONE_BEFORE_S = 3600                             # a task given again within this time after it ended is remarked on


def done_before(p, before: tuple[str, float | None] | None) -> str | None:
    """One line, also given back, when the same task was given a moment ago (#1836), by what that run's record says now. It runs all the
    same: to do it again may be what is wanted."""
    if not before:
        return None
    from ..fixrounds import follow_chain
    from ..leadview import record_headline
    from ..recover import left_running
    from ..runners import ccx_alive
    first, ended = before
    rec, _ = ledger.look_record(p.runs / first / "run.json")
    if not rec or not rec.get("state"):
        return None                              # nothing came of it
    try:
        rec, rid = follow_chain(p, rec)          # a fix round's end is its end
        at = ended or max(f.stat().st_mtime for f in (p.runs / rid).iterdir())
        left, said = left_running(rec, p.runs / rid), record_headline(wholejob.Earlier(p)(rec))
        busy = rec.get("state") == "running" and ccx_alive(rec)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):     # a damaged record: a remark costs no run
        return None
    look = f"`ccx show {rid}`"
    if left:                                     # however long ago it was given
        how = (f"was given as run {rid}, whose ccx is gone while its AI {'still runs' if left[1] else 'may still run'} "
               f"(process {left[0]}; {look}" + (f"; `ccx stop {rid}` ends it)" if left[1] else ")"))
    elif time.time() - at > DONE_BEFORE_S or busy:
        return None
    elif rec["state"] == "running" or rec.get("kind") == "interrupted":         # the second: a look at it closed it since
        how = f"was cut off, as run {rid} (`ccx resume {rid}` goes on with it; {look})"
    else:
        how = f"already ran and ended {max(0, int((time.time() - at) // 60))} min ago as run {rid} ({said}; {look})"
    # said before the grant, the caps and the rest are looked at: it must not claim that this one starts
    said = f"this same task {how}. ccx does not hold this one back for that; if it was not meant, use that run"
    print(f"ccx: note: {said}", file=sys.stderr, flush=True)
    return said


def _inside(p, rid: str | None) -> bool:
    """Was this process started, however far down, by the sub-agent of that run?"""
    from ..stop import _ancestors
    return bool(rid) and rid in _ancestors(p, os.environ.get("CCX_PARENT_RUN"))


def _still_going(p, a, held) -> tuple[bool, str | None]:
    """Hold the task of this run until it has ended (#1588) -> (False, the run id drawn for it, when one was); (True,
    None) after telling the lead that another run is doing this same task."""
    from .. import same_task
    child = os.environ.get("CCX_RUN_ID")         # the detached half of --bg has its id already
    name = same_task.key(a, _brief(a))
    before = None if child or a.again else same_task.last(p, name)
    try:
        if a.bg:                                 # a look only: the detached child holds it
            if not a.again:
                with same_task.hold(p, name):
                    pass
            a.done_before = done_before(p, before)
            return False, None
        note = held.enter_context(same_task.hold(p, name))
        rid = child or ledger.new_run_id(p)      # drawn now, so that the next one is told whom to wait for
        if not child:
            held.push(lambda _type, error, _tb: _nothing_came(p, a, rid, error))
        note(rid)
        done_before(p, before)
        return False, None if child else rid
    except same_task.Going as e:
        first = e.run_id
        if a.again or _inside(p, first):
            return False, None                   # a sub-agent of that run: waiting for it would never end; depth_guard's
        _being_done(p, a, e)
        return True, None


def _being_done(p, a, e) -> None:
    """Tell the lead that another run is doing this, or did until now (`e`, same_task.Going): this one starts nothing."""
    first = e.run_id
    why = f"{e}; it was not given out a second time"
    nxt = f"ccx show {first} --wait" if first else "ccx now"       # it is listed there once it has started
    again = "to run it a second time all the same, add --again"
    if getattr(a, "grant", None) is not None:
        again += " (a grant is for one exact command: ask for a new one that has it)"
    _bg_refused(p, a, _caller(a.caller), why, next_step=f"`{nxt}`; {again}")
    # as `--bg` answers for a run it started, so that whoever asked goes on with that one
    _out({**({"run_id": first, "state": "finished" if e.ended else "running", "same_task": first} if first else {}), "delegated": False,
          "why": why, "again": again,
          "note": "it ended just now, `next` shows how" if e.ended else
          "no message comes to you when it ends (that goes to whoever started it): wait with `next`",
          "next": nxt})
    human_tail([f"{'Just done' if e.ended else 'Already being done'}: {why}", "Cost: $0 (nothing new ran)", f"Next: {nxt} ({again})"])


def _ask_the_person(p, a, cfg, before: dict | None, mode: str, *, cap: bool = False, agreed: bool = False) -> None:
    """What only the person decides about this run, asked here, where they may be, and not by its detached half: the first change
    of a project (ccx/firstchange.py) and, `cap`, a raised cap, unless the grant it came with has (`agreed`). Raises without a yes, and leaves a finished record under `--bg`."""
    try:
        if mode == "write" or cap:
            depth_guard(cfg, p)              # refused in any case: nobody is asked for that
        if mode == "write":
            first = (before or {}).get("cwd") or getattr(a, "cwd", None) or os.getcwd()
            _first_changes([first, *filter(None, [getattr(a, "also", None) or beside.second(before)])])
        if cap:
            jobcost.look(p, before, {**caps(a, cfg), "caps_agreed": agreed}, ask=True, after=a.cmd == "run")
    except (holds.Held, PermissionError, ValueError) as e:
        _bg_refused(p, a, _caller(a.caller), str(e), next_step="do what it says" if isinstance(e, PermissionError) else
                    "tell the person; after their yes run it again")
        raise


def _first_changes(folders: list) -> None:
    """onlyperson.first_change for each, so that whoever is to ask the person hears of both at once."""
    waits = []
    for x in folders:
        try:
            onlyperson.first_change(x)
        except holds.Held as e:
            if not str(e).startswith("held: "):           # they were asked, and it was no yes
                raise
            waits.append(str(e))
    if waits:
        raise holds.Held(". And ".join(waits))


PARTS = range(1, 9)             # so many runs of one step at once are seen; more of them run as well


def _step_key(task: str, step, cwd, part: int = 0) -> str:
    """`part`: 0 for a `ccx task resume`, which does the whole step, else for one of the runs of it."""
    from .. import same_task
    cwd = cwd or os.getcwd()
    root = _home_of(task, cwd) or canonical(learn.cp_root(Path(cwd)))
    return same_task.key_of({"brief": f"{f'part {part} of ' if part else ''}step {step} of {task}"}, root)


@contextmanager
def step_held(p, task: str, step, cwd, rid: str | None, *, again: bool = False, look: bool = False):
    """For the length of a run of this step, also while it is prepared and has no record yet: `ccx task resume` starts nothing then.
    A run beside another one of the same step goes on as well, it is a part of it. Beside a `ccx task resume`, which does
    the whole step, it does not (same_task.Going), but `again`, and what that one's own sub-agent gives out. `look`: only that."""
    from .. import same_task
    with ExitStack() as held:
        for part in () if look else PARTS:       # before the look, so that one of two that begin at once sees the other
            with suppress(same_task.Going):
                held.enter_context(same_task.hold_here(p, _step_key(task, step, cwd, part), rid, inside=True))
                break
        try:
            with same_task.hold(p, _step_key(task, step, cwd)):
                pass
        except same_task.Going as e:
            if not again and not _inside(p, e.run_id):
                raise
        yield


@contextmanager
def _step_of(p, prev: dict, req=None):
    """The same for `ccx resume` of a run that was given out for a step. `req`: what is to run, else only a look."""
    from ..delegate import SessionBusy
    from ..same_task import Going
    with ExitStack() as held:
        if prev.get("task") and prev.get("step"):
            rid = os.environ.get("CCX_RUN_ID")
            if req and not rid:                  # drawn now, so that whoever is turned away is told whom to wait for
                rid = req.run_id = ledger.new_run_id(p)
                held.callback(lambda: _drop_empty(p, rid))
            try:
                held.enter_context(step_held(p, prev["task"], prev["step"], prev.get("cwd"), rid, look=not req))
            except Going as e:
                raise SessionBusy(f"`ccx task resume {prev['task']}` {'went on until just now' if e.ended else 'is going on'} with step {prev['step']}, which this run was for"
                                  + (f": {'see' if e.ended else 'wait for'} it with `ccx show {e.run_id} --wait`" if e.run_id else ": `ccx now` lists its run")) from None
        yield


def _both(p, a, cfg: dict, auto: dict | None, text: str) -> dict | None:
    """--also FOLDER: refuse here, before the person is asked and before --bg detaches anything, what the run would refuse
    (alongside.of looks again). Gives the autonomy level that counts for both folders."""
    try:
        if apply_mode(_run_spec(a, text))["mode"] != "write":
            raise ValueError("--also is for a job that may change files (--mode write); one that only reads can read other folders already")
        if a.worktree or a.branch is not None or a.from_branch is not None:
            raise ValueError("--also does not go with --worktree yet, nor with --branch or --from-branch: both folders are worked on where they are")
        if (to := a.provider or a.to) != "auto" and (why := beside.cannot(to, cfg)):
            raise ValueError(why)
        at = alongside.newly(p, cfg, Path(a.cwd or os.getcwd()), a.also)
    except (OSError, ValueError) as e:           # under --bg a finished record too, for whoever waits for it
        _bg_refused(p, a, _caller(a.caller), str(e), next_step="put right what it names, then run it again")
        raise
    return auto if dry_run_flag(a) else alongside.stricter(p, cfg, auto, at)


def pictures_go(a, to: str | None, cfg: dict, p=None, before: dict | None = None) -> None:
    """Refuse here, before --bg detaches anything, what `--image` names and cannot go along, and an AI named for the work
    that cannot be shown a picture."""
    if a.image:
        now = pictures.named(a)
        if before:                                              # with those that the job has: not too many together
            pictures.gathered(p, Request(to="", brief="", pictures=now), before)
        if to and (to in NAMES or provider_of(cfg, to)):        # an unknown name: said where it is looked up
            pictures.refuse(Request(to=to, brief="", images=tuple(a.image)), to, cfg)


def _level(p, cfg, a, proj) -> dict | None:
    """The autonomy level that this run starts under, or None."""
    auto = None
    from .. import autonomy
    if proj or a.autonomy:                       # a manager's dispatch: its autonomy level decides (K4)
        auto = autonomy.level_for(proj, p, cfg, flag=a.autonomy)
        if proj and not a.autonomy:              # a linked worktree listed by itself: its repository's level too
            at = Path(proj["path"]).resolve()
            auto = min([auto, *autonomy.set_around(p, at, at)], key=lambda x: autonomy.LEVELS.index(x["level"]))
    elif not dry_run_flag(a):                    # a plain run: only L0 (propose only) applies; L1 and L2 leave it as it was
        auto = autonomy.plain_l0(p, cfg, a.cwd or os.getcwd())
    return auto


def _branch_of(p, a, folder: Path, text: str, background_id) -> dict:
    """`--from-branch`: the branch that this run starts from, looked at before anything is detached or spent."""
    try:
        pin = os.environ.pop("CCX_BG_BRANCH", None) if background_id else None
        a._branch_preview = branch = branch_start(folder, a.from_branch, mode=apply_mode(_run_spec(a, text))["mode"],
                                                  worktree=a.worktree, expected=json.loads(pin) if pin else None)
        if a.check:
            _check_names_real_tests(a.check, folder, branch=branch)  # keep the exact command
        if not background_id and (left := left_behind(folder, branch["base_ref"])):
            print(f"ccx: warning: {left}", file=sys.stderr, flush=True)
    except ValueError as e:
        _bg_refused(p, a, _caller(a.caller), str(e), next_step="check the branch and files, then retry")
        raise
    return branch


def _place_ok(p, a, folder: Path, branch, before, text: str) -> None:
    """Refuse a place or a branch that the run itself would refuse."""
    named = getattr(a, "branch", None)
    if (copy := a.worktree and apply_mode(_run_spec(a, text))["mode"] == "write") or named is not None:
        try:                                     # the place and the branch, as the run itself would refuse them, before a yes is used up
            if named is not None and (before or not copy):
                raise ValueError(BRANCH_NEEDS)
            place_preview(folder, named, getattr(a, "base", None), branch)
            prepare.for_new(p, folder)
        except (ValueError, diskroom.NotStarted) as e:
            _bg_refused(p, a, _caller(a.caller), str(e), next_step="put right what it names, then run it again")
            raise


def _on_it(p, a, held, before) -> tuple:
    """This run's id, and whether the same work is going on already (then that is said, and nothing starts)."""
    going, own_id = _still_going(p, a, held)
    if going:
        return own_id, True
    of = before or {}                        # with --after it is a run of that one's step
    if (task := a.task or of.get("task")) and (step := a.step or of.get("step")):
        from ..same_task import Going
        try:                                 # under --bg a look only: the detached child holds it
            held.enter_context(step_held(p, task, step, a.cwd or of.get("cwd"), own_id or os.environ.get("CCX_RUN_ID"),
                                         again=a.again, look=a.bg))
        except Going as e:
            _being_done(p, a, e)
            return own_id, True
    return own_id, False


def _look_at_brief(p, a, cfg, text: str, carried, folder: Path, branch) -> tuple[list, bool]:
    """What is odd in the brief, and whether the run may start with it."""
    from .. import briefcheck
    pre = getattr(a, "preflight_files", None)
    if pre is None:
        pre = str((cfg.get("run") or {}).get("preflight_files", False)).strip().lower() in ("true", "on", "yes", "1")
    # what the person wrote now: a file named in a conversation of before may well be gone
    brief_warnings = briefcheck.check(carried["words"] if carried else text, apply_mode(_run_spec(a, text))["mode"],
                                     folder, a.check, named_files=bool(pre),
                                     path_exists=(lambda path: branch_has_path(folder, branch["base_sha"], path)) if branch else None)
    # The foreground dispatcher already printed these; keep them in the detached child's record only.
    if not os.environ.get("CCX_RUN_ID"):
        briefcheck.emit(brief_warnings)
    missing = [w for w in brief_warnings if w["code"] in ("missing_input", "missing_named_file")]
    if missing and pre and not getattr(a, "strict_brief", False):
        error = "named input file missing: " + "; ".join(
            f"{w['path']} (named in {'--check' if w.get('source') == '--check' else 'the brief'})" for w in missing)
        hint = "create or fix the path, or pass --no-preflight-files"
        _bg_refused(p, a, _caller(a.caller), error, next_step=hint)
        _out({"delegated": False, "error": error, "brief_warnings": brief_warnings, "hint": hint})
        return brief_warnings, False
    if brief_warnings and getattr(a, "strict_brief", False):
        _bg_refused(p, a, _caller(a.caller), "strict brief check failed: " + "; ".join(
            str(w.get("message") or w["code"]) for w in brief_warnings), next_step="put the brief right, or drop --strict-brief")
        _out({"delegated": False, "error": "strict brief check failed", "brief_warnings": brief_warnings})
        return brief_warnings, False
    return brief_warnings, True


def _better_by_hand(p, a, cfg, before, dry_run: bool) -> bool:
    """`routing.small_self_run`: a task so small that the lead does it itself, which is then said."""
    from ..small_tasks import enabled, run_advice
    if enabled(cfg, "small_self_run") and not before and not picked_tier(cfg):      # a picked tier: run it, as before
        text = _brief(a)
        # Cache stdin too: the ordinary foreground/background path still needs the same brief.
        a.brief, a.brief_file = [text], None
        advice = run_advice(p, cfg, a, text, _caller(a.caller), _small_self)
        if advice:
            if dry_run:
                _out({"dry_run": True, **advice})
                return True
            ledger.append_event(p, {"type": "small_self_run", **advice})
            _bg_not_delegated(p, a, advice, _caller(a.caller))
            _out(advice)
            return True
    return False


def _named_and_agreed(p, a, cfg, role, spec: dict, caller: str, dry_run: bool) -> tuple:
    """What the person named, and what the proposal says: a tier's yes for one run, or a plan of the tier's own."""
    # what the person named on the command line: the rung reasons say so (#379); it changes no choice
    given = {k: v for k, v in (("to", a.to if a.to != "auto" else None), ("model", a.model), ("effort", a.effort),
                               ("tier", a.tier if a.tier != "auto" else None), ("provider", a.provider)) if v}
    if role and hasattr(a, "_explicit"):          # a role's run defaults are not something the person named
        given = {k: v for k, v in given.items() if f"--{k}" in a._explicit}
    preauth, tier_self = None, False
    if a.proposal:
        from .. import proposals
        try:
            preauth = _preauth_for_run(p, cfg, a.proposal, spec)   # a tier the person picked, not a yes to it
        except ValueError as e:
            _bg_refused(p, a, caller, str(e))
            raise
        if preauth:
            spec["tier_preauth"] = True          # the tier decided who does it: no random A/B self-run, no trial
        else:
            # a proposal the picked tier planned "self", or a small task's, was never offered: sending it out is the lead's own call
            proposal = proposals.get(p, a.proposal)
            if not proposal and not dry_run:
                raise ValueError(f"no proposal {a.proposal!r} (`ccx propose` prints its id)")
            tier_self = proposals.tier_decided(proposal or {})
    return given, preauth, tier_self


def _pick(p, a, cfg, role, spec: dict, caller: str, not_taken) -> tuple:
    """Who does it (None: nobody, the lead itself) and why."""
    try:
        if role:
            from ..plan import resolve_role
            kw, route = resolve_role(spec, caller, p, cfg, resolve=resolve)
            if not_taken:
                route["role_notice"] = not_taken
        else:
            kw, route = resolve(spec, caller, p, cfg)
    except ModelNotAllowed as e:          # #1059: nothing the list allows for the pick; under --bg a finished record too
        _bg_refused(p, a, caller, str(e), next_step=NOT_LISTED_NEXT)
        raise
    except learn.SkillError as e:         # #1565: the installed skill is broken: the same
        _bg_refused(p, a, caller, str(e), next_step=f"fix that script ({learn.RELINK}), then run it again")
        raise
    return kw, route


def _yes_taken(p, a, cfg, proj, kw: dict, mode: dict, text: str, caller: str, person_proposal) -> bool:
    """Use the yes that this run was given; False when it does not fit, which is then said."""
    project = proj["name"] if proj else None
    op = dispatch_op(a, Path(a.cwd or os.getcwd()), project=project, executor=kw["to"],
                     mode=mode["mode"], brief=text)
    if a.grant is not None and not a.bg:
        try:
            folders.before_a_yes(p, cfg, mode["mode"], a.no_copy, Path(a.cwd or os.getcwd()).resolve())
        except diskroom.NotStarted as e:
            with suppress(OSError):
                _bg_refused(p, a, caller, str(e), next_step="see the error; the yes was not used")
            raise
    refusal = dispatch_grant(p, a, op, person_proposal)
    if refusal:
        _bg_refused(p, a, caller, refusal["why"], next_step="check the grant and command before retrying")
        _out(refusal)
        return False
    return True


def _not_sent(p, a, route: dict, caller: str, dry_run: bool) -> None:
    _bg_not_delegated(p, a, route, caller)
    ranked = route.get("quota_routing") or {}
    hint = (f"建议自己做或等重置到 {quota.reset_text(ranked.get('resets_at'))}" if ranked.get("all_tight")
            else INSIST if route.get("insist") else "add --force to delegate anyway")
    _out({**({"dry_run": True} if dry_run else {}), "delegated": False, "advice": route.get("advice"),
          "route": route, "hint": hint})
    human_tail([f"Not delegated: {route.get('advice')}", "Cost: $0 (nothing ran)",
                hint if ranked.get("all_tight") else f"Next: do it yourself, or {hint}"])


def _say_route(a, route: dict, mode: dict) -> None:
    if route.get("cheaper_self"):
        print(f"ccx: {route['cheaper_self']}", file=sys.stderr, flush=True)
    if route.get("auto_note"):                   # #1199: how to name an installed agent --to auto leaves out
        print(f"ccx: {route['auto_note']}", file=sys.stderr, flush=True)
    for line in _not_considered(route):
        print(f"ccx: {line}", file=sys.stderr, flush=True)
    if mode["mode"] == "write" and not a.check:  # stderr only: stdout (the JSON a lead reads) stays as it was
        print(NO_CHECK_NUDGE, file=sys.stderr, flush=True)


def _level_stops(p, a, auto: dict, mode: dict, approved: bool, kw: dict, route: dict, proj, before, caller: str) -> bool:
    """Whether the autonomy level stops this run, which is then said."""
    from .. import autonomy
    plan = {"to": kw["to"], "model": kw.get("model"), "effort": kw.get("effort"), "mode": mode["mode"],
            **{k: route[k] for k in ("rung", "p", "expected_usd") if route.get(k) is not None},
            **({"check": a.check} if a.check else {}), **({"budget_usd": a.budget} if a.budget else {}),
            **({"project": proj["name"]} if proj else {}),
            **({"second_folder": str(two)} if (two := canonical(a.also) if a.also else beside.second(before)) else {})}
    stop = autonomy.gate(auto, mode["mode"], approved, plan)
    if stop:
        _bg_refused(p, a, caller, stop["why"], cwd=str(Path(a.cwd or os.getcwd())), to=kw["to"], next_step=stop["next"])
        _out(stop)
        return True
    return False


def _someone_kept_out(p, before: dict | None, carried: dict | None) -> bool:
    """Only a job with exclusions needs its ladder checked before --bg detaches."""
    from .. import joblimits
    if carried and (last := jobcost.last_id(p, carried["session"])):
        before = joblimits.last_of(p, last)
    return bool(before and (joblimits.of(p, before) or {}).get("not_these"))


def _for_plan(p, cfg, req: Request, before: dict | None) -> tuple[Request, dict]:
    """Look with the job's limits before detaching or spending a yes. The run takes them up for itself."""
    from copy import deepcopy
    from dataclasses import replace
    from ..delegate import carried_on, hold_limits
    # carried_on writes into the route; the run still needs its own copy and the original earlier record.
    look = replace(req, route=deepcopy(req.route))
    if before:
        return look, hold_limits(p, look, deepcopy(before), cfg)
    return look, cfg if look.resume_run else carried_on(p, look, cfg)[1]


def _tier_yes_used(p, a, cfg, req: Request, caller: str, cwd: Path) -> None:
    """The run of a proposal that the picked tier agreed to starts now: its one yes is used up."""
    from .. import proposals
    try:         # #1059: before the one-run pre-authorisation is used up, not after run() refused the model
        check_listed(req, p, cfg)
        check_left(req, p, cfg, spends_yes=True)
    except (ValueError, OSError) as e:
        _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to,
                     next_step=NOT_LISTED_NEXT if isinstance(e, ModelNotAllowed) else str(e))
        raise
    # the run of a proposal the picked tier pre-authorised starts now: only now is it used (once), and only now
    # did it go out (actual_mode). Source "tier": not counted as a yes in proposals.stats. The claim is atomic:
    # of two runs started together, only one gets it
    if not proposals.claim(p, a.proposal):
        err = (f"proposal {a.proposal} was pre-authorised for one run, which has already used it: run "
               "`ccx propose` again for this task")
        _bg_refused(p, a, caller, err)
        raise ValueError(err)
    proposals.answer(p, a.proposal, True, source="tier")


def _go(p, a, req: Request, caller: str, cwd: Path, background_id) -> dict:
    """Run it. What stops it before it starts is on record too, for whoever waits for a run under --bg."""
    from ..delegate import SessionBusy
    try:
        rec = run(req, p)
    except BranchUnavailable as e:
        # run() consumes CCX_RUN_ID before it creates the worktree.
        _bg_refused(p, a, caller, str(e), run_id=background_id, next_step="check the branch and retry")
        raise
    except DispatchStopped as e:
        _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to, next_step=str(e))
        raise
    except SessionBusy as e:            # a busy --seat under --bg: a record, not a silent exit (as `ccx resume`)
        _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to,
                    next_step="wait for the run or process named in the error, then run this task again")
        raise
    except jobcost.JobSpent as e:
        _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to, next_step=e.how or jobcost.NEXT)
        raise
    except ModelNotAllowed as e:        # #1059: under --bg a finished record too, or `ccx show --wait` would wait it out
        _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to, next_step=NOT_LISTED_NEXT)
        raise
    except diskroom.NotStarted as e:
        with suppress(OSError):         # the full disk may be this one
            _bg_refused(p, a, caller, str(e), cwd=str(cwd), to=req.to, next_step="see the error; then run this task again")
        raise
    return rec


def _say_what_came(p, a, cfg, rec: dict, *, role, route: dict, prev, before, proj, auto) -> None:
    """The answer on stdout, and the lines for a person."""
    from .. import roles
    told = wholejob.whole(p, rec)
    res = compact(told)
    role_line = roles.receipt(route) if role else None
    if role_line:
        res = {"role": role, "role_receipt": role_line, **res}
    if prev and not before:
        res["continued_from"] = prev          # same sub-session: it remembers the earlier task(s)
    res["route"] = _shown_route(route)
    if proj:
        res["project"] = {k: proj[k] for k in ("name", "path", "approval_rules") if proj.get(k)}
    if auto:
        res["autonomy"] = {k: auto[k] for k in ("level", "source")}
        if auto["level"] == "L2" and rec["ok"] and res.get("worktree"):
            if proj:                             # as `ccx autonomy merge` asks: the repository around it too
                _, res["autonomy"]["merge"] = merge_asking(p, rec["run_id"], cfg, proj, a.autonomy)
            else:
                from .. import automerge
                res["autonomy"]["merge"] = automerge.merge(p, rec["run_id"], auto, cfg, apply=auto["auto_merge"])
    from ..leadview import mode
    if route.get("b") is None and mode(cfg) == "full":     # says nothing of this run: only where every field is wanted
        # an explicit pick with no size: its verdict reaches the ledger but not routing (seven-cores A/B, PR #30)
        res["route"]["learns"] = "no: give --minutes (or the rubric flags) so this run's verdict can teach routing"
    res["recap"] = recap(told, res)             # last key: survives `| tail`
    lead_out(res, {**cfg, "output": {**cfg.get("output", {}), "lead": "full"}} if role else cfg)
    from ..plan import reasons_text
    why_line = [f"Rung: {reasons_text(rec['rung_why'])}"] if rec.get("rung_why") else []
    human_tail(([role_line] if role_line else []) + why_line + human_summary(told, res))


def _detach(p, a, before, text, piped: bool, brief_warnings) -> int:
    """Start it in the background and say so."""
    return _bg_maybe_wait(sys.argv[1:], p, a.wait, cwd=a.cwd or os.getcwd(), hidden=_hidden_start(a, after=before), brief_warnings=brief_warnings,
                          base=_bg_base_preview(a), piped=text if piped else None,
                          before=getattr(a, "done_before", None), shown=pictures.named(a))


def _run_task(a, admission, held) -> int:
    from . import after, carry_on
    carry_on.check(a)
    after.check(a)
    p = paths()
    cfg = load_config(p)
    try:
        before = after.begin(p, a)
    except (OSError, ValueError) as e:           # under --bg a finished record too, for whoever waits for it
        _bg_refused(p, a, _caller(a.caller), str(e), next_step="put right what it names, then run it again")
        raise
    role = getattr(a, "role", None)
    if not role and getattr(a, "mode", None) != "read" and _refused_off(p, cfg, a, "ccx run"):
        return 0                                 # --mode read (a review, a second opinion) edits nothing: it runs
    max_usd(a, cfg), max_tokens(a, cfg)          # a bad cap fails here, before --bg detaches anything
    if getattr(a, "from_branch", None) is None:
        _self_check(p, cfg, a)
    proj = None
    if a.project:                                # into a project from the catalog (ccx/commands/projects.py)
        from .projects import for_run
        proj, stop = for_run(a)
        if stop:
            _out(stop)
            return 0
    if role:
        from .. import roles
        role_settings = roles.get(p, Path(a.cwd or os.getcwd()), role, cfg)
        if admission:
            role_settings["effective_defaults"] = admission.op["payload"]["effective_defaults"]
        roles.apply_defaults(a, role_settings)
        if getattr(a, "mode", None) != "read" and _refused_off(p, cfg, a, "ccx run"):
            return 0
    from .. import autonomy
    auto = _level(p, cfg, a, proj)
    typed = a.check
    if a.check and getattr(a, "from_branch", None) is None:
        a.check = _check_names_real_tests(a.check, Path(a.cwd or os.getcwd()))
    if a.bg and not a.brief and not a.brief_file and not getattr(a, "carry_on", None):
        raise ValueError("--bg needs the task as text, --brief-file FILE, or - to read it from stdin")
    if a.wait is not None and not a.bg:
        raise ValueError("--wait N goes with --bg (a foreground run already waits until it is done)")
    pictures_go(a, a.provider or (a.to if a.to != "auto" else None), cfg, p, before)
    dry_run = bool(getattr(a, "dry_run", False))
    if dry_run and a.bg:
        raise ValueError("--dry-run only shows the plan, in the foreground: drop --bg")
    from ..delegate import SessionBusy, refuse_if_busy
    if proj and not a.autonomy:                  # for a command that names another folder in its place: never more than L1
        a._level = lambda folder: "L0" if autonomy.plain_l0(p, cfg, folder) else min(auto["level"], "L1")
    try:
        carried = carry_on.begin(p, a, held)
        if before:
            if a.bg:                             # refused here, as the child would, instead of detaching one
                refuse_if_busy(p, {**before, "mode": a.mode}, claims=True, not_agent=tuple(a.not_agent or ()))
            if a.bg or dry_run:
                jobcost.look(p, before, caps(a, cfg))
            held.enter_context(carry_on.resumed(p, a, before, only_look=a.bg or dry_run))
    except (SessionBusy, ValueError) as e:       # under --bg a finished record too, for whoever waits for it
        _bg_refused(p, a, _caller(a.caller), str(e), next_step="put right what it names, then run it again")
        raise
    piped = a.brief == ["-"] and not a.brief_file
    text = _brief(a)
    # Cache stdin too; check the caller's task before role/project/context wrapping and before detaching.
    a.brief = [text]
    folder = Path(a.cwd or os.getcwd())
    branch = None
    background_id = os.environ.get("CCX_RUN_ID")
    if getattr(a, "from_branch", None) is not None and not a.also:           # _both refuses the two together
        branch = _branch_of(p, a, folder, text, background_id)
        _self_check(p, cfg, a)  # no tool probes for an invalid branch
    # what the project's role files ask for and this run does not do: said here, before --bg detaches
    runs_with = {**vars(a), "check": typed, "mode": apply_mode(_run_spec(a, text))["mode"]} if role else {}
    if not_taken := role and roles.notice(role_settings, runs_with):
        print(f"ccx: {not_taken}", file=sys.stderr, flush=True)
    if a.also:
        auto = _both(p, a, cfg, auto, text)
    elif (its := beside.second(before)) and not dry_run and apply_mode(_run_spec(a, text))["mode"] == "write":
        auto = alongside.stricter(p, cfg, auto, its)         # the next part of a job that has two folders
    _place_ok(p, a, folder, branch, before, text)
    own_id = None
    if not dry_run:
        own_id, on_it = _on_it(p, a, held, before)
        if on_it:
            return 0
    if getattr(a, "base", None) and not os.environ.get("CCX_RUN_ID") and not (a.worktree and apply_mode(_run_spec(a, _brief(a)))["mode"] == "write"):
        print("ccx: note: --base only applies to a write run with --worktree; ignored", file=sys.stderr, flush=True)
    brief_warnings, go = _look_at_brief(p, a, cfg, text, carried, folder, branch)
    if not go:
        return 2
    if _better_by_hand(p, a, cfg, before, dry_run):
        return 0
    if a.effort and not a.model and not a.provider and not role:
        print(EFFORT_ALONE_NOTE, file=sys.stderr, flush=True)
    if a.reviewer and role and a.review == "off" and "--review" not in getattr(a, "_explicit", ()):
        a.review = "on"                              # named now: it wins over the role's default
    _check_reviewer(p, a, cfg, _caller(a.caller), apply_mode(_run_spec(a, _brief(a)))["mode"],
                    a.provider or (a.to if a.to != "auto" else None), a.reviewer, a.review)
    if a.bg and not auto and a.grant is None and not _someone_kept_out(p, before, carried):
        _user_task(a)                            # a file that is not there fails here, not in the detached child (#1670)
        _look_at_words(a)
        if a.proposal:
            # refuse a used-up, smaller or lapsed pre-authorisation here, before detaching: the detached child's
            # refusal would leave `ccx show <id> --wait` waiting (it checks again, and records a refusal, below)
            _preauth_for_run(p, cfg, a.proposal, _run_spec(a, _brief(a)))
        if not a.check and apply_mode(_run_spec(a, _brief(a)))["mode"] == "write":
            print(NO_CHECK_NUDGE, file=sys.stderr, flush=True)     # here, where the person sees it
        _ask_the_person(p, a, cfg, before, apply_mode(_run_spec(a, _brief(a)))["mode"], cap=True, agreed=bool(admission))
        return _detach(p, a, before, text, piped, brief_warnings)
    text = _brief(a)
    user_task = _user_task(a, text)
    caller = _caller(a.caller)
    spec = _run_spec(a, text)
    if before:                                   # sized by the whole job, which was given out already
        spec.update(goes_on=True, brief=after.whole(p, before, text), also=bool(beside.second(before)),
                    pictures=spec["pictures"] or bool(pictures.rows_of(before)))
    if dry_run:
        spec["no_ab"] = True                     # a dry run opens no A/B self-run sample
    given, preauth, tier_self = _named_and_agreed(p, a, cfg, role, spec, caller, dry_run)
    mode = apply_mode(spec)                      # before routing: start-up cost depends on read/write
    kw, route = _pick(p, a, cfg, role, spec, caller, not_taken)
    route["mode"] = mode
    if carried:
        route["carried_on"] = {k: carried[k] for k in ("from", "session", "before", "tests", "began", "began_unsure") if carried[k]}
    # Validate the command before admission consumes a one-use grant.
    fork = None
    # Tier pre-authorisation and a tier's "self" plan are not a person's yes.
    person_proposal = a.proposal if not preauth and not tier_self else None
    if kw is not None:
        _check_reviewer(p, a, cfg, caller, mode["mode"], kw.get("provider") or kw["to"], a.reviewer, a.review)
        if a.fork:
            if kw["to"] != "claude" or caller != "claude" or not os.environ.get("CLAUDE_CODE_SESSION_ID"):
                raise ValueError("--fork works only from a Claude Code lead to a Claude sub-agent (a session can "
                                 "only be copied within the same tool); other directions get the context via the brief")
            fork = os.environ["CLAUDE_CODE_SESSION_ID"]
        subagents = "off" if a.no_subagents else subagents_spec(a.subagents)
        # all that decides where the run starts, for the look below and for the run itself
        asked = dict(mode=mode["mode"], mode_source=mode["source"], mode_why=mode["why"], cwd=Path(a.cwd or os.getcwd()), caller=caller,
                     escalate=False if a.no_escalate else None, label=_run_label(a),
                     fallback=not a.no_fallback, handover=bool(before), check=a.check, review=a.review, reviewer=a.reviewer,
                     risk=a.risk, given=given, **kw)
        if not dry_run:
            _ask_the_person(p, a, cfg, before, mode["mode"])
            to = kw.get("provider") or kw["to"]
            require_installed(cfg, to)       # #1658: also before a yes is used up
            require_space(cfg, p, Path(a.cwd or os.getcwd()))
            first = Request(brief=text, also=a.also and Path(a.also), images=tuple(a.image or ()),
                            resume_run=before["run_id"] if before else None, **asked)
            first, settings = _for_plan(p, cfg, first, before)
            can_start(first, to, settings)
            check_left(first, p, settings, spends_yes=not admission and bool(a.grant is not None or a.approved or person_proposal))
    approved = bool(admission or a.approved or person_proposal)
    if not admission and kw is not None and not dry_run and (a.grant is not None or (auto and approved)):
        if not _yes_taken(p, a, cfg, proj, kw, mode, text, caller, person_proposal):
            return 0
        approved = True
    if a.proposal and not dry_run:
        if preauth:
            # the run row keeps the proposal's tier and planned mode, with this run's own band and estimate. Its
            # answer (source "tier") is written only when the run really starts, below
            route["policy"] = preauth
        elif not a.bg:
            from .. import proposals
            # the person said yes to an offer (H12, written here as before); a tier-planned "self" sent out anyway
            # is the lead's (source "lead": not a yes in proposals.stats)
            proposals.answer(p, a.proposal, True, source="lead" if tier_self else "person")
        route["proposal"] = a.proposal
    if kw is None:
        _not_sent(p, a, route, caller, dry_run)
        return 0
    _say_route(a, route, mode)
    if auto and not dry_run and _level_stops(p, a, auto, mode, approved, kw, route, proj, before, caller):
        return 0
    if a.bg:
        _look_at_words(a)
        jobcost.look(p, before, {**caps(a, cfg), "caps_agreed": bool(admission)}, ask=True, after=True)
        return _detach(p, a, before, text, piped, brief_warnings)
    lead = lead_session_id(caller)
    cwd = Path(a.cwd or os.getcwd())
    if role and not a.brief_file:
        text = roles.brief(p, cwd, role, text, cfg, check=a.check or "")
    if a.seat:
        prev = None if (a.new or a.fork or a.worktree) else find_seat(p, a.seat, cwd, kw["to"], mode["mode"])
    else:
        prev = before["run_id"] if before else None if (a.new or a.fork or a.worktree) else find_continuable(p, lead, cwd, kw["to"], mode["mode"])
        busy = claim_session(p, prev) if prev and not before and not dry_run else None
        if busy:      # #839: the picked session is in use: this task gets a new one (an explicit resume still fails)
            msg = (f"the sub-session of {prev} is not continued ({busy}): this run starts a new "
                   "session and does not continue it (it re-reads the repo, like --new)")
            print(f"ccx: note: {msg}", file=sys.stderr, flush=True)
            brief_warnings = [*(brief_warnings or []), {"code": "continue_skipped_session_busy", "message": msg}]
            prev = None
    if proj:
        text = f"{proj['header']}\n\n{text}"
    req = Request(brief=text, user_task=_user_task(a) if before else user_task,
                  from_branch=getattr(a, "from_branch", None), branch_preview=branch, branch_name=getattr(a, "branch", None),
                  worktree=a.worktree, worktree_base=getattr(a, "base", None), task=a.task, step=a.step, mcp=True if a.mcp else None,
                  lead_session=lead, resume_run=prev, continued=bool(prev and not before), fork_lead=fork,
                  explicit_session=bool(a.seat or before), not_agent=tuple(a.not_agent or ()) if before else (),
                  allow_subagents=not a.no_subagents, namecheck=getattr(a, "namecheck", None), no_copy=a.no_copy,
                  brief_warnings=brief_warnings,
                  subagents=subagents,
                  **caps(a, cfg), parallel=True if a.parallel else None, share_context=a.context,
                  user_words_file=str(Path(a.user_words_file).resolve()) if a.user_words_file else None,
                  user_words_text=admission.files.get("user_words_file") if admission else None,
                  restart_task=admission.files.get("restart_task") if admission else None,
                  before_start=admission.start if admission else None, caps_agreed=bool(admission),
                  also=a.also and Path(a.also),
                  images=tuple(a.image or ()), pictures=pictures.named(a),
                  progress=not os.environ.get("CCX_RUN_ID"), **asked)    # not the detached child of --bg
    if dry_run or preauth:
        look, settings = _for_plan(p, cfg, req, before)
        if dry_run:
            look.pictures = pictures.gathered(p, look, before)
            return _dry_run(p, settings, look, look.route)
        _tier_yes_used(p, a, settings, look, caller, cwd)
    req.run_id = own_id
    rec = _go(p, a, req, caller, cwd, background_id)
    _say_what_came(p, a, cfg, rec, role=role, route=route, prev=prev, before=before, proj=proj, auto=auto)
    return 0 if exit_ok(rec) else 2


ROUTE_KEYS = ("source", "b", "rung", "p", "chain_p", "tier", "stale", "mode", "trial", "cheaper_self", "role",
              "role_effort_auto", "role_fallback", "why", "rubric", "difficulty", "role_effort_reason",
              "strict_escalate", "self_first", "cold_start", "not_considered", "routing_error", "carried_on")


def _not_considered(route: dict) -> list[str]:
    """What an older installed task-routing copy could not take into account, one line per question asked (#1565)."""
    said = [(x or {}).get("not_considered") for x in (route, route.get("choice"), route.get("self_vs_delegate"))]
    return list(dict.fromkeys(filter(None, said)))


def _shown_route(route: dict) -> dict:
    """The route keys a run result shows. `unrated` only for a named agent that task-routing has no price rows for
    (#1235: source "tier"); the `--to auto` line of #1227 (source "keywords") is not shown here, as before."""
    keys = ROUTE_KEYS + (("unrated",) if route.get("source") == "tier" else ())
    return {k: v for k, v in route.items() if k in keys}


def _dry_run(p, cfg: dict, req: Request, route: dict) -> int:
    """`ccx run --dry-run` (#379): the rungs a run would try, the first one, and why; nothing starts, nothing is
    written to the ledger. The same steps as run() (delegate.first_plan), so the first rung is the run's."""
    from ..delegate import first_plan, max_escalations, rung_why
    from ..plan import reasons_text
    reviewer = None
    if req.reviewer:
        from ..review import check_reviewer
        reviewer = req.reviewer if req.reviewer_kept else check_reviewer(cfg, req)
    plan, requested, cheap, pv_env, before_budget = first_plan(req, p, cfg, max_escalations(req, cfg))
    if req.route and req.route.get("role_effort_auto"):        # as run() does before its reasons
        from ..roles import effort_receipt
        req.route["role_effort_reason"] = effort_receipt(req.route)
    why = rung_why(req, plan, requested, cheap, before_budget)
    minutes = int(cfg["defaults"].get("timeout_sec", 1800)) / 60
    unpriced = livecap.unpriced(p, req.max_usd, plan, minutes, req.max_tokens)
    late = livecap.late(req.max_usd, plan, {k: v[0] for k, v in pv_env.items()}, minutes, req.max_tokens, daymoney.held(cfg, plan))
    _out({"dry_run": True, "delegated": False, "to": plan[0]["agent"],
          "planned_first_rung": why["planned_first_rung"], "first_rung": why["first_rung"],
          "rungs": [x["rung"] for x in plan], "mode": req.mode, "rung_why": why,
          **({"also": str(req.also)} if req.also else {}),
          **({"reviewer": reviewer} if reviewer else {}), **({"job_limits": req.job_limits} if req.job_limits else {}),
          # #1059: only when security.allowed_models limits an agent (without it: no such key, the output as before)
          **({"model_allowlist": req.allowlist_note} if req.allowlist_note is not None else {}),
          # #1060: only with a cap and a rung that has no price (without: no such key, the output as before)
          **({"max_usd_unpriced": unpriced} if unpriced else {}),
          **({"max_usd_late": late} if late else {}),          # #1616: with a cap and a CLI that reports only at its end
          **({"pushing": pushing} if (pushing := remotemain.told(Path(req.cwd)) if req.mode == "write" else None) else {}),
          **({"worktree": {**place_preview(req.cwd, req.branch_name, req.worktree_base, req.branch_preview),
                           **({"prepare": x["cmd"]} if (x := prepare.agreed(paths(), req.cwd)) else {})}}
             if req.worktree and req.mode == "write" and not req.resume_run else {}),
          "route": _shown_route(route),
          "hint": "nothing ran; run the same command without --dry-run to delegate it"})
    human_tail([f"Rung: {reasons_text(why)}", "Cost: $0 (dry run, nothing ran)",
                *([f"Cap: {x['note']}" for x in (unpriced, late) if x]), *([f"Pushing: {pushing}"] if pushing else []),
                *([f"Second folder: {req.also}"] if req.also else []), "Next: run the same command without --dry-run"])
    return 0


def cmd_send(a) -> int:
    """Talk to a running *desktop/interactive* Codex session (the Codex app) instead of a headless one."""
    import subprocess
    codex = find_bin("codex")
    if not codex:
        raise FileNotFoundError("codex CLI not found")
    from ..agents import bin_argv
    if a.list or not a.thread:
        from ..usage import codex_threads
        unread: list = []
        threads = codex_threads(unread=unread)
        _out({"threads": threads, **({"codex_compressed_unread": len(unread)} if unread else {}),
              "next": "ccx send --to codex --thread <thread> \"message\" (pick one whose cwd is your project)"})
        return 0
    text = " ".join(a.message) if a.message else sys.stdin.read()
    dispatch_guard(paths())
    if why := why_not_paid(paths(), load_config(paths()), "codex"):      # the message starts a turn there
        _out({"ok": False, "thread": a.thread, "why": why})
        return 2
    if not a.force:
        # don't cut in while the person is working in that conversation (OpenRig's typing guard)
        import time as _t
        from ..usage import thread_activity
        waited, act = 0, thread_activity(a.thread)
        while act["busy"] and waited < a.wait:
            _t.sleep(min(10, a.wait - waited))
            waited += 10
            dispatch_guard(paths())  # a pause may have started while we waited
            act = thread_activity(a.thread)
        if act["busy"]:
            _out({"ok": False, "held": True, "thread": a.thread, "why": act["why"],
                  "next": "send again when the conversation is idle, or add --force to send now"})
            return 2
    from ..semantic_cli import direct_argv
    try:        # free text as an argument: never through a .cmd shim (cmd.exe would interpret it)
        argv = direct_argv([*bin_argv("codex"), "queue", "--thread", a.thread, "--message", text])
    except ValueError as x:
        _out({"ok": False, "thread": a.thread, "why": str(x),
              "next": "set CCX_CODEX_BIN to the native codex executable, or send from a shell where it is not a .cmd shim"})
        return 2
    r = subprocess.run(argv,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    from ..transcript import masked
    _out({"ok": r.returncode == 0, "thread": a.thread, "output": masked((r.stdout or r.stderr).strip())[-800:]})
    return 0 if r.returncode == 0 else 2


def _fit_to_answer(p, cfg: dict) -> list[str] | None:
    """Whom --to auto may ask, without the ones the self-check found broken; None: nobody is left, so ask as before."""
    from .. import agents
    return [ag for ag in auto_pool(cfg)[0] if not agents.broken(p, cfg, ag) and not agents.unsafe_to_read(p, cfg, ag)] or None


def cmd_ask(a) -> int:
    """Quick second opinion from another model: read-only, low effort, no escalation, not learned from."""
    require_hub()
    p = paths()
    cfg = load_config(p)
    caller = _caller(a.caller)
    from .common import _agent_of_model, default_effort
    pinned = (a.model or "").strip() or None
    # #1324: --model pins the model as `ccx run --model` does (--to auto: whose model it is); the allow-list is checked
    # where the run starts (first_plan), so a model outside security.allowed_models is refused before anything starts
    to = _agent_of_model(pinned, cfg) if pinned and a.to == "auto" else None
    fit = _fit_to_answer(p, cfg) if a.to == "auto" else None
    to = to or _target(a.to, caller, fit)
    first = to
    passed_over = why_not_paid(p, cfg, to) if a.to == "auto" and not pinned else ""
    if passed_over:                      # another one, if there is one
        to = _target("auto", caller, [x for x in fit or auto_pool(cfg)[0] if not why_not_paid(p, cfg, x)] or fit)
    if pinned:
        model = pinned
        effort = a.effort or default_effort(cfg, to, "low")
    else:
        if a.effort:
            print(EFFORT_ALONE_NOTE, file=sys.stderr, flush=True)
        from ..agents import model_hint, own_model
        row = tier_spec_safe(cfg, "T2", to)
        spec = row or own_model(to)
        if not spec:
            raise ValueError(f"no T2 model configured for {to}{model_hint(to)}")
        model = spec["model"]
        # takes no effort setting: said by its tier table (#1199); the account's own model keeps the account's effort
        effort = default_effort(cfg, to, "low") if row else spec["effort"]
    req = Request(to=to, brief=_brief(a), mode="read", cwd=Path(a.cwd or os.getcwd()), caller=caller,
                  escalate=0, label="ask", model=model, effort=effort, ephemeral=True,
                  # #1329: pinned = one rung as named, no model swap, no other vendor (the same switch `way` stages use)
                  **({"pinned": True, "fallback": False} if a.no_fallback else {}),
                  # #1324: the refusal then names `--model`, as `run` does, not "a model the caller or a role fixed"
                  **({"given": {"model": model, "to": to, **({"effort": a.effort} if a.effort else {})}}
                     if pinned else {}))
    from ..agents import same_vendor
    # #1199: with only one tool installed, --to auto asks that same tool (it used to fail on the missing one); say so,
    # so the answer is not taken for another vendor's view
    note = (f"same vendor as you: no other tool --to auto can use is installed, so this opinion is {to}'s own, "
            "not another vendor's" if a.to == "auto" and not pinned and caller in NAMES and same_vendor(to, caller, cfg)
            else None)
    if passed_over:
        own = same_vendor(to, caller, cfg) if caller in NAMES and to != first else False
        note = passed_over + (f". This opinion is {to}'s own, not another vendor's" if own else "")
    if note:
        print(f"ccx: {note}", file=sys.stderr, flush=True)
    rec = run(req, p)
    c = compact(rec)
    always = ("run_id", "agent", "model", "ok", "summary", "open_questions", "tokens")
    _out({**{k: c.get(k) for k in (*always, "kind", "hint", "for_the_person", "quota_no_switch", "takeover", "needs_login", "changed_meanwhile",
                                   "stay_in_folder",
                                   "git_config_changed", "git_held", "git_config_not_compared", "needs_lead",
                                  "disk_full", "offline", "not_saved", "paid_overflow", "agent_not_proven")
             if k in c or k in always},
          **({"note": note} if note else {}), **{k: c[k] for k in ("read_guard_unchecked",) if k in c}})
    human_tail(c.get("for_the_person", "").splitlines())
    return 0 if c["ok"] else 2


def _drop_empty(p, rid: str) -> None:
    """The folder of a run id that was drawn and not used."""
    with suppress(OSError):
        (p.runs / rid).rmdir()


def _run_records(p, unread: list):
    """Every run record that can be read; `unread` gets the names of the others (#1566)."""
    patience = ledger.Patience()
    for f in p.runs.glob("*/run.json") if p.runs.exists() else []:
        rec, why = ledger.look_record(f, patience=patience)
        if rec is not None:
            yield rec
        elif why != ledger.MISSING:
            unread.append(f.parent.name)


def _review_asked(p, cfg: dict, row: dict) -> dict:
    """The review and the risk a run was started with, for the run that goes on for it. From its record: a ledger row
    lacks them."""
    try:
        row = ledger.load_run(p, row["run_id"])
    except (OSError, ValueError, KeyError):
        pass
    from ..joblimits import reviewer_of
    return {"review": row.get("review_mode") or "auto", "reviewer": reviewer_of(cfg, row), "reviewer_kept": True,
            "risk": row.get("risk")}


def _restart_step(p, a, root: Path, step: dict, last: dict, brief: str, begin) -> int:
    f = p.runs / last["run_id"] / "brief.md"
    own = f.read_text(encoding="utf-8") if f.exists() else step["title"]
    text = (f"{own}\n\n(An earlier attempt at this step, run {last['run_id']}, was cut off before its session "
            "started. Look at `git diff` for anything it already changed; do not redo finished work.)\n\n" + brief)
    first = last.get("first_rung") or ""
    rung = split_rung(first) if first.count(":") >= 2 else ()      # #1223: a model name may hold ':'
    model, effort = (rung[1], rung[2]) if rung and rung[0] == last["to"] else (None, None)
    from ..joblimits import reviewer_of
    from ..takeover_run import inherit, provider
    req = Request(to=last["to"], brief=text, mode=last.get("mode") or "write", cwd=Path(last.get("cwd") or root),
                  caller=_caller(a.caller), task=a.task, step=step["n"],
                  label=last.get("label") or f"{a.task}#{step['n']}",    # the same step: keep its label
                  model=model, effort=effort, provider=provider(last),
                  pinned=bool(last.get("pinned")), model_named=bool(model),
                  review=last.get("review_mode") or "auto", reviewer=reviewer_of(load_config(p), last), reviewer_kept=True,
                  risk=last.get("risk"), also=(two := beside.second(last)) and last.get("mode") != "read" and Path(two) or None)
    # the earlier run's check: a typed one as it was, a plan's resolved again (ccx/plan_check.py::from_record)
    plan_check.take_from_record(req, last, load_config(p))
    inherit(req, last)
    rec = _run_step(req, p, last, begin)
    _out(compact(rec) | {"restarted": last["run_id"], "why": "the earlier run was cut off before its session "
                         "started, so there was nothing to resume"})
    return 0 if rec["ok"] else 2


def _weaker(p, last: dict, rec: dict, step: int) -> dict:
    """{"weaker": a sentence} when the agent a person's `ccx task resume` handed the step to is less able than the one
    that stopped, by the price table; a table that does not rate both says nothing."""
    try:
        before = (ledger.load_run(p, last["run_id"]).get("attempts") or [last])[-1]
    except (OSError, ValueError, KeyError):
        before = last
    now = (rec.get("attempts") or [{}])[-1]
    old, new = (split_rung(r) if r.count(":") >= 2 else () for r in (before.get("rung") or "", now.get("rung") or ""))
    if not old or not new or not learn.stronger(p, *old, now["rung"]):
        return {}
    return {"weaker": f"{now['rung']} did this step and is rated below {before['rung']}, which did it before: look at the "
                      f"result closely, or give it to a stronger one: ccx run --task {last['task']} --step {step} --to {new[0]} "
                      "--model ..."}


def _same_job(p, last: dict) -> dict:
    """What makes the hand-over of a step go on as the same job; nothing when that run's record or folder is gone."""
    try:
        rec = ledger.load_run(p, last["run_id"])
    except (OSError, ValueError):
        return {"mode": last.get("mode") or "write"}
    there = rec.get("cwd") and Path(rec["cwd"]).is_dir()
    # the same step goes on: the MCP tools it was given, or asked for, come with it (a hand-over leg does not inherit
    # them by itself, ccx/delegate.py)
    return {"mode": rec.get("mode") or "write", **({"resume_run": last["run_id"], "handover": True} if there else {}),
            **({"mcp": rec["mcp_asked"]} if rec.get("mcp_asked") else {})}


def _run_step(req, p, before: dict, begin=None) -> dict:
    """The step goes on as the same job: with its cap, and what it has cost. `begin`: draws its run id."""
    try:
        req.run_id = begin and begin()
        if not req.resume_run:                   # started anew from its brief: no record will tie the two
            try:
                before = {**ledger.load_run(p, before["run_id"]), "run_id": before["run_id"]}
            except (OSError, ValueError):
                pass                             # `run` below stops for a person (joblimits.last_of)
            refuse_if_busy(p, before, then=f"ccx task resume {req.task}")        # `run` asks it of a session that is resumed
            jobcost.take_over(p, req, before)
            req.route = {**(req.route or {}), "again_of": before["run_id"]}      # but for what its review goes by
        return run(req, p)
    except jobcost.JobSpent as e:                # `ccx task resume` has no option for it
        raise ValueError(str(e) if e.how else f"{e.used} To go on, give more than it has used: ccx resume {before['run_id']} {e.flag} N \"go on\" "
                         "(0 = no limit)") from None


def _home_of(task: str, cwd) -> Path | None | bool:
    """The nearest project at or above this folder that has the task; a worktree, also one of ccx that is gone, counts as its
    repository. None: none has it. False: that cannot be looked at."""
    def has(d: Path) -> bool:
        try:
            return stat.S_ISDIR(os.stat(d / ".ccx" / "tasks" / task).st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return False
    with suppress(OSError, ValueError, RuntimeError):
        at = canonical(worktree_repo(cwd) or cwd)
        top = canonical(learn.cp_root(at)) if at.is_dir() else at
        return next((d for d in (top, at, *at.parents) if has(d)), None)
    return False


def _of_project(root: Path, task: str, session: str | None = None):
    """Is this row or record a run of `task` in the project whose tasks are at `root` (`_home_of`)? Where none
    has it, the run whose session is noted with the step is ours. What cannot be looked at is not."""
    asked: dict[str, Path | None | bool] = {}
    home = canonical(root)

    def one(row: dict) -> bool:
        cwd = row.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            return False
        if cwd not in asked:
            asked[cwd] = _home_of(task, cwd)
        return asked[cwd] == home or asked[cwd] is None and bool(session) and row.get("session_id") == session
    return one


def cmd_task(a) -> int:
    """Long tasks (task-checkpoint): status, or continue an interrupted one with a single command."""
    with ExitStack() as held:                    # the step, until it has ended
        return _cmd_task(a, held)


def _cmd_task(a, held) -> int:
    p = paths()
    cp = learn.module(p, "checkpoint")
    root = learn.cp_root(Path(a.cwd or os.getcwd()))
    os.environ.setdefault("CHECKPOINT_ROOT", str(root))
    if a.task_cmd == "status":
        return int(cp.main(["status", *([a.task] if a.task else [])]) or 0)
    t = cp.Task(a.task, root)
    steps = t.plan["steps"]
    nxt = next((s for s in steps if s["status"] in ("doing", "failed")), None) or \
        next((s for s in steps if s["status"] == "todo"), None)
    if nxt is None:
        _out({"task": a.task, "state": "all steps done", "next": "verify, then checkpoint finish"})
        return 0
    here, elsewhere = _of_project(root, a.task, nxt.get("session")), {}

    def its(rows) -> list[dict]:
        found = [r for r in rows if not r.get("type") and r.get("task") == a.task and r.get("step") == nxt["n"]]
        elsewhere.update({r.get("run_id"): r.get("cwd") for r in found if not here(r)})
        return [r for r in found if here(r)]
    from .. import nested, same_task
    from ..delegate import refuse_if_busy
    try:
        note = held.enter_context(same_task.hold(p, _step_key(a.task, nxt["n"], root)))
        for part in PARTS:
            # a look: a run that begins from now on sees this one. At once: one that has begun is not to wait for this one's no
            with same_task.hold(p, _step_key(a.task, nxt["n"], root, part), at_once=True):
                pass
    except same_task.Going as e:
        raise ValueError(f"somebody {'went on with step' if e.ended else 'is going on with step'} {nxt['n']} of {a.task} "
                         f"{'until just now' if e.ended else 'right now'}"
                         + (f", run {e.run_id}: `ccx show {e.run_id} --wait`" if e.run_id else ": `ccx now` lists its run")) from None

    def begin() -> str:
        """The id of the run, drawn when it is sure that one starts, for whoever is turned away meanwhile."""
        rid = ledger.new_run_id(p)
        held.callback(lambda: _drop_empty(p, rid))
        note(rid)
        return rid
    for rec in its(nested.look(p)[0]):           # one that has just started has no session yet, and is no less at work
        refuse_if_busy(p, rec, then=f"ccx task resume {a.task}")
    runs = its(ledger.rows(p))
    unread: list[str] = []
    if not runs:
        # a run killed mid-way (closed window, crash) never reached the ledger; its record and session id are on disk
        started = sorted(its(_run_records(p, unread)), key=lambda r: r.get("ts") or 0)
        for rec in started:                      # one that wrote its record since that look above
            if rec.get("state") == "running":
                refuse_if_busy(p, rec, then=f"ccx task resume {a.task}")
        runs = [r for r in started if r.get("session_id")]
        if unread and started:
            print(f"ccx: going on from run {(runs or started)[-1]['run_id']}, but a later one may exist: the record of "
                  f"{', '.join(unread)} cannot be read", file=sys.stderr, flush=True)
    brief = cp.render_brief(t)
    if not runs and started:
        # killed before its agent session began (seen in a real run, killed after 12 s): there is no session to
        # resume, so start the step again from the person's brief instead of only printing advice
        return _restart_step(p, a, root, nxt, started[-1], brief, begin)
    if not runs:
        _out({"task": a.task, "step": nxt["n"], "title": nxt["title"], "delegated_before": None if unread else False,
              **({"unreadable_runs": unread, "why": "whether this step was delegated before is not known: the records "
                  "of these runs cannot be read; look at `git diff` and at runs/<id>/ first"} if unread else {}),
              **({"not_of_this_project": elsewhere} if elsewhere else {}),
              "next": f"do step {nxt['n']} yourself, or: ccx run --task {a.task} --step {nxt['n']} --brief-file FILE",
              "brief": brief})
        return 0
    last = runs[-1]
    asked = _review_asked(p, load_config(p), last)
    quota_out = last.get("kind") == "quota" and not a.same and not last.get("pinned")    # #917: no other agent
    if quota_out:
        # the old session's agent is (probably) still out of quota: a fresh session on the other agent,
        # handed the checkpoint brief + the diff, instead of waiting
        from ..agents import others
        from .. import joblimits
        try:
            rec = ledger.load_run(p, last["run_id"])
        except (OSError, ValueError, KeyError):
            rec = {"run_id": last.get("run_id")}
        barred = (joblimits.of(p, rec) or {}).get("not_these") or ()        # ccx's own pick is no word of the person that lets one in again
        there = pictures.able_first(rec, others(last["to"], cfg := load_config(p)), cfg)
        if beside.second(rec):
            there = beside.able(there, cfg)
        to = next((x for x in there if x not in barred), None)
        if to is None:          # no other tool installed: none is named (#1199 step 4)
            kept = [x for x in there if x in barred]
            why = (f"of the other tools only {', '.join(kept)} is installed, which was to take no part in this job; to let it in after all: "
                   f"ccx run --after {last['run_id']} --to {kept[0]} \"go on\". Else" if kept else
                   "no other tool is installed to continue on:")
            raise ValueError(f"{last['to']} stopped on its quota and {why} wait for its quota, or continue on it with --same")
        text =(f"Continue step {nxt['n']} ({nxt['title']}) of a task another agent started and was cut off "
                f"by its quota. Do not redo finished steps. Look at `git diff` for work already done.\n\n{brief}")
        from .. import sessions
        if last.get("session_id") and sessions.of(last["to"]) is not None:     # its sessions are read (#1199)
            # what the cut-off session itself had got to, read by code from its session file
            from .memory import transcript_handoff
            got = transcript_handoff(p, root, last["to"], last["session_id"], 3000, use_model=False)
            if got:
                text += "\n\n# Where the cut-off session stood\n" + got[1]
        req = Request(to=to, brief=text, tier="T2", caller=_caller(a.caller), **_same_job(p, last), cwd=root, task=a.task, step=nxt["n"], label=last.get("label") or f"{a.task}#{nxt['n']}",
                      **asked)
        rec = _run_step(req, p, last, begin)
        out = compact(rec) | {"handoff": f"{last['to']} -> {to} (quota)"} | _weaker(p, last, rec, nxt["n"])
    else:
        req = Request(to=last["to"], brief=f"Continue step {nxt['n']} ({nxt['title']}) from where you stopped. "
                      "Do not redo finished work.", resume_run=last["run_id"], caller=_caller(a.caller),
                      review=None)    # None: the run's own review setting (ccx/delegate.py run)
        rec = _run_step(req, p, last, begin)
        out = compact(wholejob.whole(p, rec)) | {"resumed": last["run_id"]}
    _out(out)
    return 0 if rec["ok"] else 2


def cmd_verify(a) -> int:
    if a.grant is not None:
        from ..grant_actions import run_action
        return run_action(paths(), a)
    result = _cmd_verify(a)
    if a.list and not a.sample and not a.sweep:
        return result
    from ..ability import after_verdict
    after_verdict(paths())
    return result


def _cmd_verify(a) -> int:
    if a.list and (a.run_id or a.ok is not None or a.dismiss):
        raise ValueError("--list cannot be combined with a run id, --ok or --dismiss")
    if a.sweep:
        from ..delegate import soft_verdicts
        from ..verdicts import learn_pending_sweep
        try:                                          # #1526: lead verdicts whose learning was left pending
            learned = learn_pending_sweep(paths())
        except Exception as e:  # noqa: BLE001 — a bad pending record never stops the probable verdicts
            import sys
            print(f"ccx: pending learning not done ({type(e).__name__}: {e})", file=sys.stderr)
            learned = []
        waiting: list[str] = []
        done = soft_verdicts(paths(), a.after_h, waiting=waiting)
        _out({**({"recorded": done, "note": "probable verdicts from the evidence (soft); `ccx verify RUN --ok 0|1` "
                  "overrides any of them"} if done else {"recorded": [], "note": "nothing old enough with clear evidence"}),
              **({"note": waiting[0]} if waiting and not done else {"waiting": waiting[0]} if waiting else {}),
              **({"learned_pending": learned} if learned else {})})
        return 0
    if a.sample:
        import sys
        from ..verdicts import review_sample, sample_soft
        picks = sample_soft(paths(), a.sample, days=a.days, include_evals=a.include_evals,
                            project=a.project, state=a.state)
        if not picks:
            _out({"sample": [], "note": "no probable verdict this week that nobody judged since" if a.days == 7
                  and not a.project and not a.state else "no probable verdict matching the filters"})
        elif sys.stdin.isatty() and not a.list:
            done = review_sample(paths(), picks)
            _out({"judged": done, "overturned": sum(d["overturned"] for d in done)})
        else:
            _out({"sample": picks, "how": "look at each, then `ccx verify RUN_ID --ok 1|0` (run this in a terminal "
                  "to answer one by one)"})
        return 0
    if a.list:
        from ..verify_list import pending
        counts = {}
        items = pending(paths(), a.days, a.project, a.state, a.include_evals, counts=counts)
        notes = []
        if counts.get("older"):
            when = f" (the oldest is {counts['oldest']})" if counts.get("oldest") else ""
            notes.append(f"{counts['older']} older unjudged run(s) are not shown{when}; "
                         f"`ccx verify --list --days 0` lists all")
        if counts["unreadable"]:
            notes.append(f"could not read {counts['unreadable']} run record(s)")
        _out({"pending": items, **counts, **({"note": "; ".join(notes)} if notes else {})})
        return 0
    if a.dismiss:
        if not a.run_id or a.ok is not None:
            raise ValueError("--dismiss takes a run id and no --ok: the run counts neither way")
        from .. import queuerules
        from ..verdicts import dismiss
        p = paths()
        said = dismiss(p, a.run_id, a.note)
        queuerules.leave_out(ledger.load_run(p, a.run_id))
        _out(said)
        return 0
    if a.ok is None:
        raise ValueError("give --ok 1 or --ok 0 (or --dismiss, --sweep, --sample N, --list)")
    if a.builtin:
        from ..delegate import verify_builtin
        if a.b is None:
            raise ValueError("--builtin needs --b (the difficulty ccx route used)")
        _out(verify_builtin(paths(), a.builtin, a.b, bool(a.ok), a.agent_id, a.note))
        return 0
    if not a.run_id:
        raise ValueError("give a run id, or --builtin <rung> --b <b> for work your own sub-agent did")
    from .. import queuerules, verdicts
    p = paths()
    with ledger.verdict_lock(p, a.run_id):           # both writes: a verdict given meanwhile comes before or after
        queuerules.check_run_verdict(ledger.load_run(p, a.run_id), p)
        result = verdicts.verify_locked(p, a.run_id, bool(a.ok), a.note, a.reason or "", strict=True)
        record = ledger.load_run(p, a.run_id)
        more = queuerules.record_run_verdict(record, p=p) or {}
    try:
        from .. import newmodels
        worse = newmodels.after_verdict(p, record)
    except Exception:  # noqa: BLE001 — a remark; the verdict is already recorded
        worse = None
    _out({**result, **more, **({"model_note": worse} if worse else {})})
    return 0


def cmd_plan(a) -> int:
    """Thin wrapper over the task-split skill (size / check / template / record / show)."""
    p = paths()
    sp = learn.module(p, "split")
    return int(sp.main(a.args) or 0)


def _namecheck_say(text: str) -> None:
    """A line of `ccx namecheck`'s text output: control characters as spaces, and what UTF-8 cannot hold in
    backslash form."""
    from ..printed import spaced
    print(spaced(text).encode("utf-8", "backslashreplace").decode("utf-8"))


def cmd_namecheck(a) -> int:
    """The static undefined-name check by hand: a run's changes (what fail mode ran), the working tree's changes
    since --base, or whole files. Exit 1 on a hit."""
    from .. import namecheck as nck
    from ..review import _git
    from ..workspace import run_snapshot
    if a.files:
        res: dict = {"hits": [], "files": 0}
        unread = failed = 0                      # as `scan` counts them (nck.scan's docstring)
        for f in a.files:
            try:
                data = Path(f).read_bytes()
            except OSError as e:
                res.setdefault("not_checked", []).append(f"{f}: {e.strerror or e}")
                unread += 1
                failed += 1
                continue
            res["files"] += 1
            hits, why = nck.check_source(data, f)
            res["hits"] += hits
            if why:
                res.setdefault("not_checked", []).append(f"{f}: {why}")
                failed += not isinstance(why, nck.ByDesign)
        if failed:
            res["could_not_check"] = failed
        if unread:
            res["not_read"] = unread
    elif a.run:
        p = paths()
        rec = ledger.load_run(p, a.run)
        res = nck.scan(Path(rec.get("cwd") or os.getcwd()), run_snapshot(p, rec))
    else:
        cwd = Path.cwd()
        top = _git(cwd, "rev-parse", "--show-toplevel").strip()
        if not top:
            print("ccx namecheck: not in a git repo; name the files to check", file=sys.stderr)
            return 2
        res = nck.scan(cwd, {"repo": top, "base": a.base, "untracked": []})
    if a.json:
        # the only thing on stdout, the hits are in it (#1188). A file name UTF-8 cannot hold becomes its JSON
        # escape (backslashreplace writes exactly that), not a crash that loses the result.
        print(json.dumps(res, ensure_ascii=False, indent=2).encode("utf-8", "backslashreplace").decode("utf-8"))
        return 1 if res["hits"] else 0
    for h in res["hits"]:
        _namecheck_say(nck.line(h))
    if res.get("skipped"):
        _namecheck_say(f"namecheck: not checked: {res['skipped']}")
    else:
        missed = res.get("not_checked") or []
        total = res.get("not_checked_total", len(missed))
        for m in missed:
            _namecheck_say(f"namecheck: not checked: {m}")
        if total > len(missed):
            print(f"namecheck: {total} files were not checked; only the first {len(missed)} are listed")
        if not res["hits"]:
            if not total:
                print(f"namecheck: no undefined names ({res['files']} file{'s' if res['files'] != 1 else ''})")
            elif res["files"] > total - res.get("not_read", 0):
                print("namecheck: no undefined names in the files that were checked")
    return 1 if res["hits"] else 0


def _resume_subagents(value: str) -> str:
    """On resume only an explicit auto may reset a limit. An empty value is not auto."""
    if not value.strip():
        raise argparse.ArgumentTypeError("give auto, off or a positive number")
    return subagents_spec(value)


def _pipeline_resume(a, p) -> int:
    """`ccx resume w-...` (experimental, #917 §6): go on with a `ccx way --preset` pipeline. Only --yes and --max-usd
    go with it; without --max-usd it keeps the cap it was started with (#1256)."""
    from .. import pipeline, pipeline_resume
    require_hub()
    given = [flag for flag, on in (
        ("the follow-up text", a.brief), ("--brief-file", a.brief_file), ("--image", a.image), ("--user-task-file", a.user_task_file),
        ("--bg", a.bg), ("--wait", a.wait is not None), ("--env-fixed", a.env_fixed), ("--not-agent", a.not_agent),
        ("--tier", a.tier != "auto"), ("--from", a.caller), ("--no-escalate", a.no_escalate), ("--no-fallback", a.no_fallback), ("--model", a.model),
        ("--auto-escalate", hasattr(a, "auto_escalate")), ("--subagents", hasattr(a, "subagents")), ("--context", hasattr(a, "context")),
        ("--effort", a.effort), ("--budget", a.budget is not None), ("--max-tokens", a.max_tokens is not None),
        ("--review", a.review), ("--reviewer", a.reviewer), ("--check", a.check), ("--namecheck", a.namecheck), ("--no-copy", a.no_copy)) if on]
    if given:
        raise ValueError(f"{', '.join(given)} can't go with a pipeline id: `ccx resume {a.run_id}` takes only --yes and "
                         "--max-usd (experimental); the stages keep what they were started with")
    cfg = load_config(p)
    cap = pipeline_resume.KEEP if a.max_usd is None else max_usd(a, cfg)        # 0: no cap
    res = pipeline_resume.resume(p, cfg, a.run_id, yes=a.yes, max_usd=cap, no_lift=getattr(a, "no_lift", False),
                                 say=lambda lines: print("\n".join(lines), file=sys.stderr, flush=True))
    _out(res)
    if "stages" in res and res.get("state"):
        human_tail(pipeline.receipt_lines(res))
    return 0 if res.get("state") == "done" else 1


def _check_reviewer(p, a, cfg: dict, caller: str, mode: str, to: str | None, spec: str | None, review: str | None) -> None:
    """A named reviewer that cannot be used is refused before --bg detaches and before a yes is used up; in the detached
    child also as a finished record, or `ccx show --wait` would wait it out."""
    from ..review import check_reviewer
    if not spec:
        return
    try:
        check_reviewer(cfg, Request(to=to or "", brief="", mode=mode, review=review, reviewer=spec))
    except ValueError as e:
        _bg_refused(p, a, caller, str(e), to=to, next_step="change --reviewer, or leave it out to let ccx pick one")
        raise


def cmd_resume(a) -> int:
    p = paths()
    from .. import pipeline_resume
    if pipeline_resume.is_id(p, a.run_id) and getattr(a, "grant", None) is None:
        return _pipeline_resume(a, p)
    if getattr(a, "yes", False):        # never ignored: it would look as if something had been agreed to
        raise ValueError("--yes goes only with a pipeline id (w-..., from `ccx way --preset`); a run is resumed "
                         "without it")
    rid = os.environ.get("CCX_RUN_ID")          # the detached child of --bg resume, as cmd_run's
    if rid:
        from ..wake import after_bg
        with after_bg(paths(), rid), _background_ended(paths(), a, rid):
            return _with_grant(a, _cmd_resume)
    return _with_grant(a, _cmd_resume)


def _cmd_resume(a, admission=None) -> int:
    p = paths()
    from ..snapshots import sweep
    if getattr(a, "wait", None) is not None and not getattr(a, "bg", False):
        raise ValueError("--wait N goes with --bg (a foreground resume already waits until it is done)")
    max_usd(a, load_config(p)), max_tokens(a, load_config(p))        # a bad cap fails before --bg detaches anything
    refused = _env_refused(p, a)                     # before --bg detaches anything: nothing is spent
    if refused is not None:
        return refused
    if getattr(a, "bg", False):
        if not a.brief and not a.brief_file:
            raise ValueError("--bg needs the follow-up as text, --brief-file FILE, or - to read it from stdin")
        if a.brief_file:                             # a file that is not there fails here, not in the detached child
            _brief(a)
        _user_task(a)
        prev = ledger.load_run(p, a.run_id)          # an unknown run id fails here, not in the detached child
        from ..takeover_run import provider
        cfg = load_config(p)
        pictures_go(a, provider(prev, p, cfg, a.model) or prev.get("to"), cfg, p, prev)
        if a.check:                                  # the same check the child makes, before anything detaches
            _check_names_real_tests(a.check, Path(prev.get("cwd") or os.getcwd()))
        sweep(p)
        # a session another run is still working in: refuse here, as the child would, instead of detaching a child
        # that exits without a record (plain --bg then printed `started` and `ccx show ID --wait` waited it out)
        from ..delegate import check_resumable, refuse_if_busy
        refuse_if_busy(p, prev, claims=True, not_agent=tuple(getattr(a, "not_agent", None) or ()))
        from . import carry_on
        with carry_on.resumed(p, a, prev, only_look=True), _step_of(p, prev):
            pass
        check_resumable(p, prev)                     # #1215: a run that never had a session, as the child would
        jobcost.look(p, prev, caps(a, load_config(p)))
        _check_reviewer(p, a, load_config(p), _caller(a.caller), prev.get("mode"), prev.get("to"),
                        a.reviewer, a.review)
        piped = _brief(a) if a.brief == ["-"] and not a.brief_file else None       # first: nobody is asked for a task that is not there
        _ask_the_person(p, a, load_config(p), prev, prev.get("mode"), cap=True, agreed=bool(admission))
        return _bg_maybe_wait(sys.argv[1:], p, a.wait, cwd=prev.get("cwd"), hidden=_hidden_start(a, prev), piped=piped,
                              shown=pictures.named(a))
    sweep(p)                            # closes it as interrupted first if its ccx process died mid-run
    req = Request(to="codex", brief=_brief(a), tier=a.tier, resume_run=a.run_id, explicit_session=True,
                  resume_overrides=tuple(k for k, said in (
                      ("subagents", hasattr(a, "subagents")), ("escalate", a.no_escalate or hasattr(a, "auto_escalate")),
                      ("share_context", hasattr(a, "context"))) if said),
                  subagents=getattr(a, "subagents", "auto"), share_context=getattr(a, "context", None),
                  not_agent=tuple(getattr(a, "not_agent", None) or ()),
                  images=tuple(a.image or ()), pictures=pictures.named(a),
                  user_task=_user_task(a), before_start=admission.start if admission else None, caps_agreed=bool(admission),
                  restart_task=admission.files.get("restart_task") if admission else None,
                  caller=_caller(a.caller), escalate=False if a.no_escalate else None,
                  fallback=not getattr(a, "no_fallback", False),
                  lead_session=lead_session_id(_caller(a.caller)),     # #1092: none around -> run() keeps the earlier one
                  model=a.model, effort=a.effort, review=a.review, reviewer=a.reviewer, check=a.check,
                  **caps(a, load_config(p)),
                  namecheck=getattr(a, "namecheck", None), no_copy=a.no_copy, progress=not os.environ.get("CCX_RUN_ID"))
    if a.check:                         # replaces the stored check (one that named a missing file, say)
        prev = ledger.load_run(p, a.run_id)
        req.check = _check_names_real_tests(a.check, Path(prev.get("cwd") or os.getcwd()))
    from ..delegate import ModelNotAllowed, NothingToResume, SessionBusy
    from . import carry_on
    try:
        with carry_on.resumed(p, a, before := _resumed(p, a)):
            _ask_the_person(p, a, load_config(p), before, before.get("mode"))
            with _step_of(p, before, req):
                rec = run(req, p)
    except DispatchStopped as e:
        _bg_refused(p, a, req.caller, str(e), cwd=str(req.cwd), to=req.to, next_step=str(e))
        raise
    except jobcost.JobSpent as e:       # used up meanwhile
        prev = ledger.load_run(p, a.run_id)
        _bg_refused(p, a, req.caller, str(e), cwd=prev.get("cwd"), to=prev.get("to"), next_step=e.how or jobcost.NEXT)
        raise
    except NothingToResume as e:        # #1215: started anew meanwhile, or its task text went: a record, as below
        prev = ledger.load_run(p, a.run_id)
        _bg_refused(p, a, req.caller, str(e), cwd=prev.get("cwd"), to=prev.get("to"),
                    next_step="see the error: continue the run it names, or send the task again with `ccx run`")
        raise
    except SessionBusy as e:            # busy after the parent of a --bg resume checked: a record, not a silent exit
        prev = ledger.load_run(p, a.run_id)
        _bg_refused(p, a, req.caller, str(e), cwd=prev.get("cwd"), to=prev.get("to"),
                    next_step=f"wait for the run or process named in the error, then `ccx resume {a.run_id}` again")
        raise
    except diskroom.NotStarted as e:
        prev = ledger.load_run(p, a.run_id)
        with suppress(OSError):         # the full disk may be this one
            _bg_refused(p, a, req.caller, str(e), cwd=prev.get("cwd"), to=prev.get("to"),
                        next_step=f"see the error; then `ccx resume {a.run_id}` again")
        raise
    except ModelNotAllowed as e:        # #1059: the model it keeps is not in the list (the list came after the run)
        prev = ledger.load_run(p, a.run_id)
        _bg_refused(p, a, req.caller, str(e), cwd=prev.get("cwd"), to=prev.get("to"), next_step=NOT_LISTED_NEXT)
        raise
    told = wholejob.whole(p, rec)
    res = compact(told)
    if not res["ok"] and _session_gone(rec):     # after compact's hint (check failed, cap...), not instead of it
        gone = (f"the sub-session of {a.run_id} is gone (\"No conversation found\"), so it cannot be resumed: "
                "send the task again as a fresh run with `ccx run --new ...`")
        res["hint"] = f"{res['hint']} Also: {gone}" if res.get("hint") else gone
    res["recap"] = recap(told, res)
    lead_out(res)
    human_tail(human_summary(told, res))
    return 0 if exit_ok(rec) else 2


def _env_refused(p, a) -> int | None:
    """A run that stopped on an environment failure (kind env) is not resumed unless the person fixed the machine
    and said so with --env-fixed: the same attempt would meet the same wall and be paid for again (2026-10-31 eval
    pg1). Prints the needs_lead record and returns exit 2; None when the resume may go on."""
    if getattr(a, "env_fixed", False):
        return None
    from ..envfail import env_refusal
    out = env_refusal(ledger.load_run(p, a.run_id))
    if out is None:
        return None
    _out(out)
    return 2


def _session_gone(rec: dict) -> bool:
    """Claude Code's errors[] says "No conversation found" when the session to resume no longer exists. Only the
    final cause counts: the run's error, else its last attempt's (an earlier attempt that fell back does not)."""
    last = (rec.get("attempts") or [{}])[-1]
    return "no conversation found" in str(rec.get("error") or last.get("error") or "").lower()


def cmd_stop(a) -> int:
    from .. import listwake, oslock, pipeline_resume
    from ..stop import NOT_RUNNING, lift, not_by_itself, stop_all, stop_for_cli
    p = paths()
    if a.yes and not a.lift:
        raise ValueError("--yes requires --lift")
    if a.abandon and not a.run_id:
        raise ValueError("--abandon requires a run id")
    if a.lift:
        _out(lift(p, a.yes))
        return 0

    def called_off(out: dict, run_id: str | None = None) -> dict:
        try:
            return not_by_itself(p, run_id)
        except (oslock.Busy, OSError) as e:
            out["go_on"] = f"it may still go on by itself, run this command again: {e}"
            return {}
        finally:
            listwake.called_off(p)

    if a.all:
        out = stop_all(p, a.wait)
        called_off(out)
        _out(out)
        return 2 if out["stop_unknown"] or "go_on" in out else 0
    if pipeline_resume.is_id(p, a.run_id):            # a `ccx way --preset` pipeline (experimental, #917 §6)
        if a.abandon:
            raise ValueError("--abandon requires a run id, not a pipeline id")
        out = pipeline_resume.stop(p, a.run_id, wait=a.wait)
    else:
        out = stop_for_cli(p, a.run_id, a.wait, abandon=a.abandon)
        waited = called_off(out, a.run_id).get(a.run_id)
        why = str(out.get("why") or "")
        if waited and (why == NOT_RUNNING or "left_running" in out and why.startswith(NOT_RUNNING)):
            goes_on = why[len(NOT_RUNNING) + 1:]                # what it had started, if that still runs
            if new := waited.get("new"):
                out["why"] = f"It had already ended, and goes on by itself right now: ccx stop {new}" + ("." if goes_on else "") + goes_on
            else:
                out.update(stopped=not goes_on, why="It had already ended. It will not go on by itself any more." + goes_on)
    _out(out)
    if out.get("status") == "abandoned":
        return 0
    if out.get("status") == "stop_unknown":
        return 2
    return 0 if out.get("stopped") or out.get("requested") else 2


def _batch_waits(p, cfg: dict, a, reqs: list, text: str) -> dict | None:
    """What to answer instead of starting, when a folder of the plan is at level L0: the rule of a plain `ccx run` there,
    for work that only reads too. One yes is for the whole plan, so none of it starts before: run again with `--approved`,
    it would do the rest twice."""
    from .. import autonomy
    levels = {f: autonomy.plain_l0(p, cfg, f) for f in dict.fromkeys(str(r.cwd.resolve()) for r in reqs)}
    if not any(levels.values()):
        return None
    if a.approved:
        a.grant, a.bg, cwd = None, False, str(canonical(Path.cwd()))
        return dispatch_grant(p, a, {"kind": "cli_dispatch", "project": cwd, "executor": "batch", "payload": {
            "command": "batch", "cwd": cwd, "folders": list(levels), "caller": a.caller, "lanes": a.lanes, "merge": a.merge,
            "plan_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}})
    wait = [r for r in reqs if levels[str(r.cwd.resolve())]]
    stop = autonomy.gate(levels[str(wait[0].cwd.resolve())], "write", False, {"tasks": [
        {k: v for k, v in (("id", r.label), ("to", r.to), ("model", r.model), ("effort", r.effort), ("mode", r.mode),
                           ("check", r.check), ("cwd", str(r.cwd))) if v} for r in wait]})
    if len(wait) < len(reqs):
        stop["why"] += (f". Nothing of this plan was started: {len(wait)} of its {len(reqs)} tasks wait for that yes. To start the "
                        "others now, take them out of this plan and put them in one of their own")
    return stop


def cmd_batch(a) -> int:
    """plan.json: {"tasks":[{"id", "brief", "to"?, "mode"?, "cwd"?, "worktree"?, "from_branch"?, "tier"? | "model"+"effort"? |
    rubric keys ("files","coupling","clarity","risk","novelty")?, "minutes"?, "task"?, "step"?, "check"?,
    "review"? (auto|on|off, as `ccx run --review`), "reviewer"? (as `ccx run --reviewer`)}]}
    Tasks are independent: "deps" / "depends_on" are not read (the output says which tasks named them, under
    "deps_ignored"); `ccx q add --plan` is the one that waits for dependencies."""
    require_hub()
    p = paths()
    cfg = load_config(p)
    if _refused_off(p, cfg, a, "ccx batch"):
        return 0
    with user_file(a.plan, "ccx batch"):
        text = Path(a.plan).read_text(encoding="utf-8")
        plan = json.loads(text)
    caller = _caller(a.caller)
    tasks = plan["tasks"]
    previews = {}
    for t in tasks:
        apply_mode(t)                            # a task without "mode" gets it from its brief
        if "from_branch" in t:
            previews[id(t)] = branch_start(Path(t.get("cwd") or os.getcwd()), t["from_branch"], mode=t["mode"],
                                           worktree=t.get("worktree", True))
            t["worktree"] = True
    twins, asked = {}, {}                        # {the number of a task that asks for the same as an earlier one: that one's name}
    for i, t in enumerate(tasks):
        work = json.dumps({k: v for k, v in t.items() if k not in ("id", "deps", "depends_on", "minutes", "again")}, sort_keys=True)
        if work in asked and not t.get("again"):
            twins[i] = asked[work]
        asked.setdefault(work, t.get("id") or f"#{i}")
    writers = [t for i, t in enumerate(tasks) if t["mode"] == "write" and i not in twins]
    seen: dict[str, tuple[bool, bool]] = {}      # folder -> (in git, clean), asked once per folder
    shared: list = []
    stale: list = []                             # asked for a worktree in a dirty project

    def state(t: dict) -> tuple[bool, bool]:
        cwd = Path(t.get("cwd") or os.getcwd())
        key = str(cwd.resolve())
        if key not in seen:
            git = in_git(cwd)
            seen[key] = (git, git and clean(cwd, ignore=(Path(a.plan),)))
        return seen[key]

    def isolate(i: int, t: dict) -> bool:
        """Parallel writers in one repo must not trample each other: each gets a worktree. Outside git there is
        none, and with uncommitted changes a worktree (made from the last commit) would miss them: then they share
        the folder and take turns (`given`; the latter are listed under shared_folder)."""
        if "worktree" in t:                      # an explicit choice stands; say when it misses uncommitted work
            if t["worktree"] and state(t) == (True, False):
                stale.append(t.get("id") or f"#{i}")
            return t["worktree"]
        if not (len(writers) > 1 and t in writers):
            return False
        git, tidy = state(t)
        if git and not tidy:
            shared.append(t.get("id") or f"#{i}")
        return git and tidy
    from .. import folderhold, same_task
    turns, names, before, mine, again = folderhold.Turns(), {}, {}, set(), set()
    no_net: list[str] = []                       # a run that met a computer without a network: nothing more is started
    env_hit: list[str] = []                      # in lanes: a piece whose sub-agent could not start a process on this machine

    def halted(r) -> dict | None:
        """Every later piece meets the same wall: start none (as `ccx q run`)."""
        if env_hit:
            return {"label": r.label, "ok": False, "skipped": f"environment problem in run {env_hit[0]}: "
                    "nothing new was started; tell the person, and after their fix run these pieces again"}
        return {"label": r.label, "ok": False, "skipped": f"no network on this computer in run {no_net[0]}: nothing new "
                "was started; run these pieces again once it is back"} if no_net else None

    def given(rs: list, do) -> tuple:
        """(what `do(these requests, the id for their run)` gives, {id of a request: Doing}): without those whose task somebody
        else is doing. Writers without a folder of their own wait for their turn first, and keep it until `do` is over."""
        with ExitStack() as held:
            if any(r.mode == "write" and not r.worktree for r in rs):
                held.enter_context(turns.of(rs[0].cwd))
                if halted(rs[0]):                # while they waited
                    return None, {id(r): NotNow(halted(r)) for r in rs}
            rid, free, doing = ledger.new_run_id(p), [], {}
            mine.add(rid)
            try:
                for r in rs:
                    name, shown = names[id(r)]
                    said = done_before(p, last) if (last := same_task.last(p, name)) and last[0] not in mine else None
                    try:
                        held.enter_context(same_task.hold_here(p, name, rid))
                        if r.task and r.step:
                            held.enter_context(step_held(p, r.task, r.step, r.cwd, rid, again=id(r) in again))
                    except same_task.Going as e:
                        doing[id(r)] = Doing(e)
                        continue
                    free.append(r)
                    if said:
                        before[shown] = said
                return do(free, rid) if free else None, doing
            finally:
                _drop_empty(p, rid)              # nothing came of it

    def run_as(r, rid: str) -> dict:
        r.run_id = rid
        rec = run(r, p)
        in_lanes = n and not use_merge                                 # noted before the next one's turn comes
        if rec.get("offline") or in_lanes and rec.get("kind") == "env":
            (env_hit if in_lanes else no_net).append(rec["run_id"])
        return rec

    def alone(r) -> dict:
        rec, doing = given([r], lambda rs, rid: run_as(r, rid))
        if doing:
            raise doing[id(r)]
        return rec
    reqs, skipped, req_tasks, older = [], [], [], []
    for i, t in enumerate(tasks):
        if i in twins:
            continue
        try:
            kw, route = resolve({**t, "_user_force": getattr(a, "_user_force", False)}, caller, p, cfg)
        except ModelNotAllowed as e:          # #1059: the pick has nothing the list allows: this task only
            skipped.append({"id": t.get("id"), "advice": str(e), "refused": "security.allowed_models"})
            continue
        older += _not_considered(route)
        if kw is None:
            skipped.append({"id": t.get("id"), "advice": route.get("advice"),
                            **({"hint": 'name who does it in the plan ("to": "codex", for example) to delegate anyway'} if route.get("insist") else {})})
            continue
        if route.get("cheaper_self"):
            print(f"ccx: {t.get('id')}: {route['cheaper_self']}", file=sys.stderr, flush=True)
        # a plan file's check is data: it runs only a command check.plan_commands lists (ccx/plan_check.py)
        check, not_run = plan_check.resolve(t.get("check"), cfg)
        r = Request(brief=t["brief"], mode=t["mode"], mode_source=t["mode_source"], mode_why=t["mode_why"],
                    from_branch=t.get("from_branch"), branch_preview=previews.get(id(t)),
                    check=check, check_not_run=not_run, check_origin=plan_check.PLAN, check_spec=t.get("check"),
                    review=t.get("review", "auto"), reviewer=t.get("reviewer"), risk=t.get("risk"),
                    cwd=Path(t.get("cwd") or os.getcwd()), caller=caller, label=t.get("id", ""),
                    task=t.get("task"), step=t.get("step"), model_named=bool(t.get("model")), **kw)
        try:       # #1059: a task the model list refuses is left out, said, and the others still run (not one
            check_listed(r, p, cfg)      # exception that ends the batch with no results)
        except ModelNotAllowed as e:
            skipped.append({"id": t.get("id"), "advice": str(e), "refused": "security.allowed_models"})
            continue
        except ModuleHeld as e:                  # ... that is off, or not started in this folder
            skipped.append({"id": t.get("id"), "advice": str(e), "refused": "module"})
            continue
        except NotInstalled as e:                # #1658: the same for one whose program is not here
            skipped.append({"id": t.get("id"), "advice": str(e), "refused": e.refused})
            continue
        try:
            refuse_unless_every_line_runs(check)
        except ValueError as e:
            skipped.append({"id": t.get("id"), "advice": str(e), "refused": "check"})
            continue
        if r.reviewer:
            from ..review import check_reviewer
            try:
                check_reviewer(cfg, r)
            except ValueError as e:
                skipped.append({"id": t.get("id"), "advice": str(e), "refused": "reviewer"})
                continue
        r.worktree = isolate(i, t)
        if t.get("again"):
            again.add(id(r))
        names[id(r)] = same_task.key_of(t, r.cwd), t.get("id") or f"#{i}"
        req_tasks.append(t)
        reqs.append(r)
    use_merge, why = merge.choose(getattr(a, "merge", None), getattr(a, "lanes", None), cfg)
    if why:
        _out({"error": why})
        return 2
    if stop := _batch_waits(p, cfg, a, reqs, text):
        _out({**stop, **({"do_yourself": skipped} if skipped else {})})
        return 0
    absent = _absent(skipped)                    # asked for and not run: exit 2 as before, also when the rest went well
    done_once = {t.get("id") or f"#{i}": twins[i] for i, t in enumerate(tasks) if i in twins}
    extra = {"done_before": before, **({"done_once": {"ids": done_once, "why": TWINS_WHY}} if twins else {}),
             **({"shared_folder": {"ids": shared, "why": TURNS_WHY}} if shared else {})}
    if stale:
        why = STALE_WHY
        if any("from_branch" in t and state(t) == (True, False) for t in req_tasks):
            why = ("these worktrees exclude uncommitted changes in the project. For tasks with from_branch, "
                   "choose a branch that contains the changes they need")
        extra["stale_base"] = {"ids": stale, "why": why}
    ignored = [t.get("id") or f"#{i}" for i, t in enumerate(tasks) if t.get("deps") or t.get("depends_on")]
    if ignored:                                  # said, not refused: whether to refuse is a separate decision (#928)
        extra["deps_ignored"] = {"ids": ignored, "why": DEPS_IGNORED_WHY}
    if older:
        extra["not_considered"] = "; ".join(dict.fromkeys(older))
    threads = int(cfg["defaults"].get("max_parallel", 3))
    n = lanes.width(getattr(a, "lanes", None), cfg)
    if use_merge:
        return _batch_merged(p, cfg, reqs, req_tasks, skipped, extra, threads, no_net, halted, given, run_as)
    if n:
        # warm lanes (ccx/lanes.py): same project + agent + mode share at most n sessions, piece after piece
        lane_list = lanes.split(reqs, n, lambda r: (str(r.cwd.resolve()), r.to, r.provider, r.mode, r.from_branch,
                                                    (r.branch_preview or {}).get("base_ref"), (r.branch_preview or {}).get("base_sha")))
        for lane in lane_list:                   # a lane works in one folder: its first piece's worktree (if any)
            for r in lane[1:]:
                r.worktree = lane[0].worktree

        bad: list[bool] = []                     # exit code as before compact's ok also said no to blocked/failed

        def step(r, warm):
            if wall := halted(r):
                bad.append(True)
                return wall, None
            own = {}
            try:
                if warm and ((last := ledger.load_run(p, warm)).get("to") != (r.provider or r.to) or itself_since(last)):
                    warm, own = None, {"warm": False}    # #1666: that session is another agent's by now (quota, escalation), or in use
                if warm:
                    r.resume_run, r.continued = warm, True
                rec = alone(r)
            except NotNow as e:
                bad.append(True)
                return {"label": r.label, **e.row}, None
            except Exception as e:  # noqa: BLE001 — one piece's error must not stop its lane
                bad.append(True)
                return {"label": r.label, "ok": False, "error": _why(e), **own}, None
            bad.append(not exit_ok(rec))
            return {**compact(rec, cfg), **own}, rec
        results = lanes.run_lanes(lane_list, step, lanes.limits(cfg), threads)
        _out({"results": _for_lead(results, cfg), "do_yourself": skipped, "lanes": len(lane_list), **_said(extra)})
        return 0 if not any(bad) and not absent else 2

    def one(r) -> dict:
        if wall := halted(r):
            return wall
        try:
            return alone(r)
        except NotNow as e:
            return {"label": r.label, **e.row}
        except (holds.Held, diskroom.NotStarted, NoRungLeft, BranchUnavailable, LimitWrong) as e:
            # #1656: this piece could not start. The others' receipts are still given.
            return {"label": r.label, "ok": False, "skipped": str(e)}
    if any(t.get("uses") for t in req_tasks):       # #1259: a port, database or file two tasks name: not at once
        from .. import resources
        recs, clash = resources.run_gated(p, req_tasks, reqs, one, threads)
        extra = {**extra, **({"resource_clash": clash} if clash else {})}
    else:
        with ThreadPoolExecutor(max_workers=threads) as ex:
            recs = list(ex.map(one, reqs))
    unrun = [r for r in recs if "run_id" not in r and r.get("skipped")]   # #1259: waited too long for a held resource
    results = [rec if rec in unrun else compact(rec, cfg) for rec in recs]       # the plan's order
    recs = [r for r in recs if r not in unrun]
    _out({"results": _for_lead(results, cfg), "do_yourself": skipped, **_said(extra)})
    return 0 if all(exit_ok(rec) for rec in recs) and not unrun and not absent else 2


def _said(extra: dict) -> dict:
    return {k: v for k, v in extra.items() if v}


TWINS_WHY = ('each asks for the same, word for word, as the earlier one named, so that one was done for both; `"again": true` in '
             "the plan has it done again")


class NotNow(Exception):
    """A task of a batch was not given out; `row`: what to say of it."""

    def __init__(self, row: dict):
        self.row = row
        super().__init__(row["skipped"])


class Doing(NotNow):
    """The same task is being done already (same_task.Going)."""

    def __init__(self, e):
        super().__init__({"ok": False, "skipped": f"{e}; it was not given out a second time: `" +
                    (f"ccx show {e.run_id} --wait`" if e.run_id else "ccx now` lists it") + "; `ccx run --again` runs it all the same",
                    **({"same_task": e.run_id} if e.run_id else {})})


def _absent(skipped: list[dict]) -> bool:
    """A task of the plan was left out because its agent's program is not on this machine (#1658), is a module not to start, or
    because its check cannot be run or its reviewer not be asked as written."""
    return any(s.get("refused") in (NotInstalled.refused, NotReadOnly.refused, "module", "check", "reviewer") for s in skipped)


def _why(e: Exception) -> str:
    """For a receipt; what a person has to do, about held git settings (#1656), a used-up quota or a run that did not start,
    is not cut off."""
    from ..transcript import masked
    return str(e) if isinstance(e, (holds.Held, diskroom.NotStarted, NoRungLeft)) else masked(f"{type(e).__name__}: {e}")[:300]


def _for_lead(results: list[dict], cfg: dict) -> list[dict]:
    """Each piece's receipt without its empty fields, as the whole one of `ccx run` is printed. That one has its `route`, where an
    agent without a price is named; here `rung_why` is the only place."""
    from ..leadview import whole
    out = []
    for r in results:
        unpriced = {k: v for k, v in (r.get("rung_why") or {}).items() if "no price rows" in str(v)}
        shown = whole(r, cfg)
        out.append({**shown, "rung_why": {**unpriced, **shown.get("rung_why", {})}} if unpriced else shown)
    return out


def _batch_merged(p, cfg: dict, reqs: list, tasks: list[dict], skipped: list, extra: dict, threads: int,
                  no_net: list[str], halted, given, run_as) -> int:
    """`ccx batch --merge` (ccx/merge.py): pieces that fit run as one; the rest as before. `results` keeps one entry
    per piece, in plan order; `merged` lists the merged runs."""
    groups = merge.groups(list(zip(reqs, tasks)), cfg)

    def together(idx: list[int], rid: str) -> list[tuple[int, dict, bool]]:
        if len(idx) == 1:
            rec = run_as(reqs[idx[0]], rid)
            return [(idx[0], compact(rec, cfg), exit_ok(rec))]
        rs, ts = [reqs[i] for i in idx], [tasks[i] for i in idx]
        got = merge.finish(run_as(merge.merged_request(rs, ts), rid), rs, ts, p, cfg)
        jobs_merged.append(got["merged"])
        if got["offline"]:
            no_net.append(got["offline"])
        return [(i, r, bool(r.get("ok"))) for i, r in zip(idx, got["results"])]

    def job(idx: list[int]) -> list[tuple[int, dict, bool]]:
        if halted(reqs[idx[0]]):
            return [(i, halted(reqs[i]), False) for i in idx]
        try:
            rows, doing = given([reqs[i] for i in idx], lambda rs, rid: together([i for i in idx if reqs[i] in rs], rid))
            return [*(rows or []), *((i, {"label": reqs[i].label, **doing[id(reqs[i])].row}, False) for i in idx if id(reqs[i]) in doing)]
        except Exception as e:  # noqa: BLE001 — one group's error must not hide the others' results
            why = _why(e)
            return [(i, {"label": reqs[i].label, "ok": False, "error": why}, False) for i in idx]

    jobs_merged: list[dict] = []
    with ThreadPoolExecutor(max_workers=threads) as ex:
        done = [x for part in ex.map(job, groups) for x in part]
    done.sort(key=lambda x: x[0])
    merged_runs = sorted(jobs_merged, key=lambda m: m["run_id"])
    _out({"results": _for_lead([r for _, r, _ in done], cfg), "do_yourself": skipped,
          **({"merged": merged_runs} if merged_runs else {}), **_said(extra)})
    return 0 if all(ok for _, _, ok in done) and not _absent(skipped) else 2


@quota.reading_scope()
def cmd_quota(a) -> int:
    from .. import quota
    p = paths()
    extra = {}
    if a.backfill:
        extra["backfilled"] = quota.backfill(p)
    if a.refresh:
        extra["refresh"] = quotaprobe.refresh(p)
        if a.probe:
            # the probe reads Claude Code's quota; without it installed there is nothing to probe (#1199)
            extra["probe_readings"] = (extra["refresh"].get("claude") or {}).get("readings", 0)
    elif a.probe:
        extra["probe_readings"] = quotaprobe.probe(p)
    pr = quota.pressure(p)
    lam = {}
    try:
        tr = learn.module(p, "routing")
        lam = {ag: round(tr.shadow_lambda(v), 2) for ag, v in pr["quota"].items()}
    except Exception:  # noqa: BLE001
        pass
    stops = quota.recent_stops(p)
    if stops:
        extra["recent_quota_stops"] = stops       # H2: why each was taken for a quota stop
    _out({"projected_at_reset": pr["quota"], "quota_price_share_of_api": lam, "windows": pr["pace"],
          "freshness": pr["freshness"], "sources": pr["sources"], **extra})
    return 0


def cmd_bench(a) -> int:
    """Thin wrapper over task_routing.py refresh / sources (the data lives next to the routing state)."""
    tr = learn.module(paths(), "routing")
    if not hasattr(tr, "bench"):
        raise ValueError("the installed task-routing skill is older than benchmark support: update it")
    b = tr.bench()
    if a.what == "refresh":
        _out(b.refresh(tr.bench_path(), plugin_dirs=tr.bench_plugin_dirs() if hasattr(tr, "bench_plugin_dirs") else ()))
    else:
        d = b.load(tr.bench_path())
        _out({"cache": str(tr.bench_path()), "age_days": b.age_days(tr.bench_path()), **b.summary(d)} if d
             else {"cache": str(tr.bench_path()), "empty": "run: ccx bench refresh"})
    return 0


def cmd_route(a) -> int:
    out = _route(a)
    from ..ability import route_summary
    out["ability"] = route_summary(paths(), out, " ".join(a.text or []), to=a.to, task_type=getattr(a, "kind", None))
    from .. import leadview
    _out(out if a.full or leadview.mode(load_config(paths())) == "full" else leadview.route(out))
    human_tail(_route_summary(out))
    return 0


def _route_summary(out: dict) -> list[str]:
    """Plain lines for a person at a terminal (human_tail): the pick, why, and the command that runs it."""
    ranked = out.get("quota_routing") or {}
    do_self = (any((out.get(key) or {}).get("applied") for key in ("self_first", "small_self"))
               or out.get("routing_mode") == "off")
    if ranked.get("all_tight"):
        return [out.get("quota_note") or ranked["message"],
                f"建议自己做或等重置到 {quota.reset_text(ranked.get('resets_at'))}"]
    if out.get("rung"):
        pick = out["rung"].replace(":", " ", 1).replace(":", "/")
        usd = out.get("expected_usd")
        lines = [f"Pick: {pick}" + (f", p(success) {out['p']:.2f}" if isinstance(out.get("p"), (int, float)) else "")
                 + (f", expected ~${usd:.4f}" if isinstance(usd, (int, float)) else "")]
        if out.get("role_note"):
            lines.insert(0, out["role_note"])
        if out.get("quota_note"):
            lines.append(out["quota_note"])
        if out.get("auto_note"):
            lines.append(out["auto_note"])
        lines += _not_considered(out)
        if out.get("advice"):
            lines.append(f"Advice: {out['advice']}")
        if do_self:
            return lines + ["Next: do it yourself"]
        return lines + [f"Next: ccx run --to {out['rung'].split(':')[0]} --brief-file FILE with the same flags"]
    tier, label = out.get("tier"), out.get("label")
    why = ", ".join(out.get("reasons") or [])
    if do_self:
        return [f"Tier: {tier} ({label})" + (f": {why}" if why else ""), f"Advice: {out['advice']}",
                "Next: do it yourself"]
    if out.get("quota_note"):
        why = "; ".join(x for x in (why, out["quota_note"]) if x)
    if tier == "T0":
        nxt = "do it yourself (`ccx run` turns it back; with `--to <agent>` it is delegated, on the cheapest rung)"
    else:
        nxt = f"ccx run --tier {tier} --brief-file FILE"
    return ([f"Tier: {tier} ({label})" + (f": {why}" if why else "")] + ([out["auto_note"]] if out.get("auto_note")
                                                                         else [])
            + ([out["unrated"]] if out.get("unrated") and out.get("source") == "tier" else []) + [f"Next: {nxt}"])


@quota.reading_scope()
def _route(a) -> dict:
    from ..self_first import advise
    out = _route_pick(a)
    spec = {**vars(a), "quota": parse_quota(a.quota)}
    # Reuse the context already read for the cost comparison; zero remains a known reading.
    sv = out.get("self_vs_delegate") or {}
    if spec.get("lead_ctx") is None and sv.get("ctx_source") in ("given", "lead_session"):
        spec["lead_ctx"] = sv.get("lead_ctx_tokens")
    advise(paths(), load_config(paths()), out, spec, _caller(None))
    return out


def _route_pick(a) -> dict:
    p = paths()
    cfg = load_config(p)
    if getattr(a, "role", None):
        from .. import roles
        from ..plan import resolve_role
        row = roles.get(p, Path(a.cwd or os.getcwd()), a.role, cfg)
        spec = {"role": a.role, "to": a.to, "brief": " ".join(a.text or []), "files": a.files,
                "b": a.b, "coupling": a.coupling, "clarity": a.clarity, "risk": a.risk,
                "novelty": a.novelty, "minutes": a.minutes, "tradeoff": a.tradeoff, "force": True,
                "mode": getattr(a, "mode", None) or row["effective_defaults"].get("mode"),
                "cwd": a.cwd, "kind": a.kind, "quota": parse_quota(a.quota),
                "explicit": getattr(a, "_explicit", set()), "_self_first_advisory": True}
        mode = apply_mode(spec)
        try:
            _, out = resolve_role(spec, _caller(None), p, cfg, resolve=resolve)
        except ModelNotAllowed as e:          # advice only: say it, do not fail
            out = {"advice": str(e), "refused": "security.allowed_models"}
        out["mode"] = mode
        if out.get("rung"):
            agent, model, effort = split_rung(out["rung"])
            out["role_note"] = (f"角色 {a.role} 指定 {agent}:{model}，强度按难度 → {effort}"
                                if out.get("role_effort_auto") else f"角色 {a.role} 指定 {agent}:{model}:{effort}")
            out["role_note"] += "；优先级：角色 > 配额 > 难度 > 能力表（建议）"
        if routing_mode(cfg) == "off":
            _routing_off(out)
        return out
    if a.coupling or a.clarity or a.risk or a.novelty or a.b is not None or a.minutes:
        spec = {"to": a.to, "files": a.files, "b": a.b, "coupling": a.coupling, "clarity": a.clarity,
                "risk": a.risk, "novelty": a.novelty, "tradeoff": a.tradeoff, "force": True,
                "minutes": a.minutes,
                "quota": parse_quota(a.quota),
                "brief": " ".join(a.text or []), "mode": getattr(a, "mode", None), "kind": a.kind,
                "_self_first_advisory": True}
        mode = apply_mode(spec)
        try:
            kw, route = resolve(spec, _caller(None), p, cfg)
        except ModelNotAllowed as e:          # #1059: advice only: say it, do not fail
            kw, route = None, {"advice": str(e), "refused": "security.allowed_models", "b": a.b}
        route["mode"] = mode            # recommended read/write and why; routing priced the start-up with it
        lead_ctx = a.lead_ctx or 0
        if a.lead and route.get("rung") and not (route.get("quota_routing") or {}).get("all_tight"):
            ctx = a.ctx_tokens
            for f in a.ctx_files or []:        # rough: 4 bytes per token
                try:
                    ctx += Path(f).stat().st_size // 4
                except OSError:
                    pass
            # what each of your own turns re-reads: given, else your conversation's last request (J5/H10)
            lead_agent, lead_ctx, src = a.lead.split(":")[0], a.lead_ctx, "given"
            if lead_ctx is None:
                from .. import context
                from .common import lead_session_id
                lead_ctx = context.lead_now(lead_agent, lead_session_id(lead_agent))
                src = "none" if lead_ctx is None else "lead_session"
                a.lead_ctx_read = True
            lead_ctx = lead_ctx or 0
            if route.get("policy") and lead_ctx:           # balanced: a big lead context sends medium tasks out
                tp = tier_policy(p, cfg, {**spec, "files": a.files, "lead_ctx": lead_ctx},
                                 route["policy"].get("tier") or route["tradeoff"])
                if tp:
                    route["policy"] = tp
            route["self_vs_delegate"] = learn.self_vs_delegate(p, route["b"], a.lead, route["rung"], ctx,
                                                               a.turns_left, route["tradeoff"], lead_ctx)
            route["self_vs_delegate"].update(ctx_tokens=ctx, lead_ctx_tokens=lead_ctx, ctx_source=src)
            others = ((auto_agents(cfg, installed_agents()) or auto_agents(cfg, list(DELEGATE_AGENTS)))
                      + cash_ready(p, cfg, parse_quota(a.quota))         # as the pick of `ccx run --to auto`
                      if a.to == "auto" else [a.to])
            from ..plan import auto_quota_agents, quota_candidates
            if a.to == "auto":
                others = auto_quota_agents(cfg, others) or auto_pool(cfg)[0]  # #1199: none of the usual ones
            ranked = quota_candidates(p, cfg, others, parse_quota(a.quota))
            others = ranked["eligible"] or others
            quota = parse_quota(a.quota)
            choice = learn.three_way(p, route["b"], a.lead, others, ctx, a.turns_left, route["tradeoff"],
                                     needs=tuple(x for x in (a.needs or "").split(",") if x), quota=quota,
                                     kind=learn.task_kind(mode["mode"], a.kind), risk=a.risk or "low",
                                     lead_ctx=lead_ctx, allow=allowlist.predicate(cfg))
            if choice:
                choice.update(lead_ctx_tokens=lead_ctx, ctx_source=src)
                route["choice"] = choice      # self / built-in sub-agent / ccx: see the agent-delegate skill
        if routing_mode(cfg) == "off":
            _routing_off(route)
        else:
            # a tier the person picked that says self has decided already; one that is only shown has not. An agent
            # with no price rows gets a tier and no rung (#1235): it would be sent out too
            tp = route.get("policy") or {}
            _small_self(p, cfg, route, a, lead_ctx,
                        delegates=(bool(route.get("rung")) or route.get("tier") not in (None, "T0"))
                        and not (tp.get("explicit") and tp.get("mode") == "self"))
        _lead_by_task(cfg, route, a)    # after `choice`: its built-in pick wins over builtin_model
        return route
    r = router.classify(" ".join(a.text), a.files)
    from .. import quota
    from ..plan import quota_candidates
    t = cfg["tiers"][r.tier]
    pool, pool_note = auto_pool(cfg)
    pool_note = pool_note if a.to == "auto" else None
    candidates = [ag for ag in pool if t.get(ag)] if a.to == "auto" else [a.to]
    given = parse_quota(a.quota)
    quotaprobe.maybe_refresh(p, cfg, quota.refresh_order() if a.to == "auto" else [a.to], given)
    out = r.as_dict() | {"label": tier_words(p, t, r.tier, "label"), "when": tier_words(p, t, r.tier, "when"),
                         "note": "keyword heuristic; give the rubric flags for a calibrated pick",
                         "mode": apply_mode({"brief": " ".join(a.text or []), "mode": getattr(a, "mode", None)})}
    ranked = quota_candidates(p, cfg, candidates, given)
    out["quota_routing"] = ranked
    if ranked.get("message"):
        out["quota_note"] = ranked["message"]
    if ranked["all_tight"]:
        out["advice"] = ranked["message"]
    elif ranked["tight"] and ranked["eligible"]:
        out["recommended_agent"] = ranked["eligible"][0]
    for ag in dict.fromkeys([*ranked["candidates"], *(ag for ag in pool if t.get(ag))]):
        if t.get(ag):
            out[ag] = t[ag]
    if pool_note:
        out["auto_note"] = pool_note
    if routing_mode(cfg) == "off":
        _routing_off(out)
    else:
        _small_self(p, cfg, out, a, a.lead_ctx or 0, delegates=r.tier != "T0")
    return out


def _small_self(p, cfg: dict, route: dict, a, lead_ctx: int, delegates: bool) -> None:
    """P0-6, `routing.small_self` (on as shipped): a task that would cost less to do yourself than delegating's
    fixed cost is advised as do-it-yourself instead of delegated. By `small_self_by`: files (default, #200's rule) =
    at most small_self_files source files; cost (experimental) = plan.self_cost (requests x your conversation's
    size, plus the files read) under `small_self_overhead_usd` (the lead's own share of a delegation: brief, wait,
    acceptance; pg1 ledger median $0.035), scaled to your conversation and model. --minutes below that does not gate it, so the agent-delegate offer path,
    which passes 15+ minutes, is covered. Advice only: `ccx run` and the rung, ladder and tier plan are unchanged; a self/ccx `choice`
    is turned to self, its pick kept as `recommend_before`. It holds whatever tier the person
    picked: one that sends small tasks out (save, cheapest) does so only when this rule is off or steps aside. It steps
    aside with an explicit --mode read, an estimate of [policy.bands] large_minutes or more, --needs for what only a
    ccx run gives, a large context of the lead's, or a tight quota of the lead's (docs/small-tasks.md)."""
    from ..plan import _rnum, self_cost
    rc = cfg.get("routing") or {}
    on = rc.get("small_self", False)
    if not (on is True or str(on).strip().lower() in ("on", "true", "yes", "1")) or not delegates:
        return
    by = "cost" if str(rc.get("small_self_by", "files")).strip().lower() == "cost" else "files"
    files, src = int(getattr(a, "files", 0) or 0), "--files"
    named = route.get("objective") or {}
    if not files and named.get("files_named") and not named.get("only_docs"):     # a plan it names is not its size
        files, src = int(named["files_named"]), "brief"
    requests = getattr(a, "requests", None)
    if requests is not None and requests <= 0:
        raise ValueError("--requests must be more than 0")
    if by == "files" and (not files or files > _rnum(rc, "small_self_files", 1)):
        return
    if by == "cost" and not files and not requests:
        return                                      # nothing to size it by: routing as before
    lead = (a.lead or "").split(":")[0] or _caller(None)
    bands = (cfg.get("policy") or {}).get("bands") or {}
    skip = None
    minutes, long = getattr(a, "minutes", None), _rnum(bands, "large_minutes", 45)
    if getattr(a, "mode", None) == "read":
        skip = "--mode read asks for a reader (a review, a second opinion), not for an edit"
    elif minutes and minutes >= long:
        skip = f"{minutes:g} minutes of work is not a small task (from {long:g} on, policy.bands.large_minutes)"
    elif set(x for x in (getattr(a, "needs", None) or "").split(",") if x) & {"undo", "worktree", "other-vendor",
                                                                             "resume"}:
        skip = "--needs asks for what only a ccx run gives"
    if (not skip and by == "cost" and not lead_ctx and getattr(a, "lead_ctx", None) is None and reads_lead(lead)
            and not getattr(a, "lead_ctx_read", False)):
        try:                                         # your conversation's size, as `ccx lead` reads it
            from .. import context
            lead_ctx = context.lead_now(lead, lead_session_id(lead)) or 0
        except Exception:  # noqa: BLE001 — no reading: self_cost uses a fresh conversation's size
            lead_ctx = 0
    if not skip and lead_ctx >= _rnum(bands, "lead_ctx_large", 150000):
        skip = f"your context is large ({lead_ctx} tokens): each turn of your own re-reads it"
    elif not skip:
        q = (route.get("choice") or {}).get("quota")       # three_way already read it
        if not isinstance(q, dict) and reads_lead(lead):
            try:
                q = learn.known_quota(parse_quota(getattr(a, "quota", None)), p)
            except Exception:  # noqa: BLE001 — no reading: the rule applies as if quota were fine
                q = None
        used = (q or {}).get(lead)
        limit = _rnum(rc, "small_self_quota", 0.9)
        limit = limit / 100 if limit > 1 else limit        # 90 means 90 %, like --quota
        if isinstance(used, (int, float)) and used >= limit:
            skip = f"your {lead} quota is tight ({used:.0%} projected)"
    row = {"by": by, "files": files, "files_from": src}
    est = None
    if by == "cost" and not skip:
        est = self_cost(p, cfg, a.lead or lead, files, requests, lead_ctx)
        if est is None:
            skip = "no price for your model nor the reference one: cannot tell what doing it yourself costs"
        else:
            row["self_cost"] = est
            if est["usd"] >= est["overhead_usd"]:
                skip = (f"doing it yourself costs about ${est['usd']:.3f} ({est['requests']:g} requests x "
                        f"~{est['ctx_tokens'] // 1000}k tokens on {est['model']}), not less than delegating's fixed "
                        f"${est['overhead_usd']:.3f}")
    if skip:
        route["small_self"] = {"applied": False, **row, "why": skip}
        return
    if by == "cost":
        why = (f"doing it yourself costs about ${est['usd']:.3f} ({est['requests']:g} requests x "
               f"~{est['ctx_tokens'] // 1000}k tokens on {est['model']}), less than delegating's fixed "
               f"${est['overhead_usd']:.3f} (your brief, the wait, your acceptance)")
    else:
        why = (f"small task ({files} file{'s' if files > 1 else ''} by {src}"
               + (f", {a.minutes:g} min" if a.minutes else "")
               + "): doing it yourself is quicker; delegating saves a little money and takes minutes")
    route["small_self"] = {"applied": True, **row, "why": why}
    if isinstance(route.get("choice"), dict) and route["choice"].get("recommend") != "self":
        route["choice"].update(recommend_before=route["choice"].get("recommend"), recommend="self",
                               why=f"routing.small_self: {why}")
    route["advice"] = (f"do-it-yourself: {why} (routing.small_self; `ccx run` still delegates it if you need ccx's "
                       "check, review or worktree)")


def _routing_off(route: dict) -> None:
    """P0-9, routing.mode=off: the route still shows its pick (rung, tier, estimates), but the advice is do it
    yourself; a self/ccx `choice` is turned to self, its pick kept as `recommend_before`."""
    from ..plan import OFF_HOW, OFF_WHY
    route["routing_mode"] = "off"
    route["advice"] = f"do-it-yourself: {OFF_WHY} ({OFF_HOW})"
    if isinstance(route.get("choice"), dict) and route["choice"].get("recommend") != "self":
        route["choice"].update(recommend_before=route["choice"].get("recommend"), recommend="self", why=OFF_WHY)


_CJK = re.compile(r"[　-〿一-鿿＀-￯]")


def tier_words(p, tier_cfg: dict, tier: str, key: str) -> str | None:
    """A tier's `label` / `when` in the person's language (`ccx config set ui.lang zh|en`, English when unset). The
    shipped tiers.toml words are Chinese; English output used them as they were (2026-10-29 new-user walkthrough).
    A label of the person's own in config is kept when it suits the language: any text in Chinese, text without
    Chinese characters in English."""
    from ..lang import current, say
    own = tier_cfg.get(key)
    lang = current(p)
    if own and (lang == "zh" or not _CJK.search(str(own))):
        return own
    try:
        return say(f"tier_{tier}_{key}", lang=lang)
    except KeyError:                       # a tier of the person's own: no shipped words for it
        return own


def _lead_by_task(cfg: dict, route: dict, a) -> None:
    """lead.model_by_task (opt-in, default off): the model for a NEW lead conversation on this task and for the lead's
    own built-in sub-agent, from the same b. Advice only; a running conversation keeps its model. `builtin_model` is
    only a fallback: when the calibrated `choice` recommends a built-in sub-agent, its `how` names that rung's model
    (one source; `ccx verify --builtin <rung>` then matches the model used) and builtin_model is left out."""
    from .. import leadmodel
    agent = a.lead.split(":")[0] if getattr(a, "lead", None) else _caller(None)
    lm = leadmodel.pick(cfg, agent, route.get("b"), getattr(a, "risk", None))
    if lm:
        note = ("for a new conversation on this task; never switch a running one" +
                ("" if lm["band"] == "easy" else "; the strong lead: start it on the model it normally runs on"))
        route["new_lead"] = {**lm, "note": note}
        bm = None if (route.get("choice") or {}).get("recommend") == "builtin" else leadmodel.builtin_model(lm)
        if bm:
            route["builtin_model"] = bm         # Claude Code's Agent tool `model` for your own sub-agent


def cmd_propose(a) -> int:
    """H12: estimate before offering to delegate, and record the offer and the person's answer."""
    from .. import proposals
    p = paths()
    if a.stats:
        _out(proposals.stats(p, a.days))
        return 0
    if a.no:
        _out(proposals.answer(p, a.no, False))
        return 0
    if not a.lead:
        raise ValueError("ccx propose needs --lead (your own rung, e.g. claude:opus:high) and the rubric or --minutes")
    route = _route(a)
    if "b" not in route:
        raise ValueError("ccx propose needs the rubric flags or --minutes, so the estimate has a difficulty")
    lead_agent = a.lead.split(":")[0]
    row = proposals.new(p, route, " ".join(a.text or []), lead_session_id(lead_agent))
    c = route.get("choice") or route.get("self_vs_delegate") or {}
    tp = route.get("policy") or {}
    def usd(x):
        return "?" if x is None else (f"${x:.4f}" if x < 0.01 else f"${x:.2f}")
    odds = "odds unknown" if row["p"] is None else f"about {row['p']:.0%} likely to work"
    out = {"proposal": row["proposal"]}
    if route.get("routing_mode") == "off":      # the master switch wins over a picked tier and small_self
        from ..plan import OFF_HOW, OFF_WHY
        out.update(worth_offering=False, authorized=False, recommend="self", why=OFF_WHY, say=None,
                   routing_mode="off", next=f"not worth offering: do it yourself, nothing to ask ({OFF_HOW})")
    elif (route.get("self_first") or {}).get("applied"):
        out.update(worth_offering=False, authorized=False, recommend="self", why=route["self_first"]["why"],
                   say=None, next="not worth offering: do it yourself (routing.default=self_first)")
    elif (route.get("small_self") or {}).get("applied"):      # before a picked tier: it holds in every tier
        out.update(worth_offering=False, authorized=False, recommend="self", why=route["small_self"]["why"],
                   say=None, next="not worth offering: do it yourself, nothing to ask (routing.small_self)")
    elif tp.get("explicit") and tp.get("mode"):
        # the person picked this tier in their settings (policy.picked): it pre-authorises what the tier delegates
        # (docs/DECISIONS.md, tiers). worth_offering agrees with authorized: true when the tier delegates (a skill
        # copy that predates `authorized` then asks with `say`, the conservative side), false when it says self
        mode = tp["mode"]
        out.update(worth_offering=mode != "self", authorized=mode != "self", recommend=mode, why=tp["why"])
        if mode != "self":
            out["say"] = (f"Your picked tier {tp['tier']} delegates this: about {usd(row['delegate_usd'])} delegated "
                          f"vs {usd(row['self_usd'])} here, {odds}.")
        if mode == "self":
            out["next"] = f"tier {tp['tier']}: do it yourself, nothing to ask"
        else:
            # the delegated part picks its model like save; the proposal row keeps the tier
            out["next"] = (f"tier {tp['tier']} pre-authorises this: ccx run --tradeoff save "
                           + ("--review off " if mode == "direct" else "")
                           + f"--proposal {row['proposal']} --minutes ... --files ... [--check \"CMD\"] --brief-file FILE"
                           + (", then take its --check result as it is (no review, no acceptance by you) and tell "
                              "the person the result may be wrong. Run through you, your own turns are still paid: "
                              "only a script or CI calling ccx run itself skips the lead's cost"
                              if mode == "direct" else
                              ", then accept by its check + review (on review_failed, its hint)"))
            if mode == "direct":
                out["may_be_wrong"] = True
    else:
        worth = (c.get("recommend") == "delegate")
        out.update(worth_offering=worth, recommend=c.get("recommend"), why=c.get("why"),
                   say=(f"This looks delegable: about {usd(row['delegate_usd'])} delegated vs {usd(row['self_usd'])} "
                        f"if I do it here, {odds}. Delegate it?") if worth else None,
                   next=(f"on yes: ccx run --proposal {row['proposal']} ... (no --no-ab), then ccx verify <run_id>; "
                         f"on no: ccx propose --no {row['proposal']}") if worth else
                   "not worth offering: do it yourself, nothing to ask")
    if route.get("new_lead"):
        from .. import leadmodel
        leadmodel.record(p, route["new_lead"], "propose", {"proposal": row["proposal"]})
        out["new_lead"] = route["new_lead"]
        if route.get("builtin_model"):
            out["builtin_model"] = route["builtin_model"]
    out.update(self_usd=row["self_usd"], delegate_usd=row["delegate_usd"], p=row["p"],
               lead_ctx_tokens=row["lead_ctx_tokens"], ctx_source=c.get("ctx_source"))
    if _not_considered(route):
        out["not_considered"] = "; ".join(_not_considered(route))
    if route.get("small_self"):
        out["small_self"] = route["small_self"]
    if route.get("self_first"):
        out["self_first"] = route["self_first"]
    if tp:
        out["tier"] = {k: tp.get(k) for k in ("tier", "band", "mode", "uncertain", "hard", "explicit", "provisional",
                                              "error") if k in tp}
        if route.get("routing_mode") == "off":
            out["tier"]["note"] = "informational: routing.mode is off, nothing is delegated"
        elif (route.get("small_self") or {}).get("applied"):
            out["tier"]["note"] = "informational: a small task stays with you in every tier (routing.small_self)"
        elif not tp.get("explicit"):
            out["tier"]["note"] = "informational: no tier picked, the offer-first rule above applies"
        elif not tp.get("mode"):
            out["tier"]["note"] = "the tier could not be planned: the offer-first rule above applies"
    _out(out)
    return 0


def _image_flag(ap) -> None:
    ap.add_argument("--image", metavar="FILE", action="append", help="a picture (PNG, JPEG, GIF, WebP) the AI is to see, a "
                    "screenshot or a drawing; once for each. Who takes the job over or reviews it sees it too; an AI that "
                    "cannot be given one is not started")


def _no_copy_flag(ap) -> None:
    ap.add_argument("--no-copy", action="store_true", help="with `[snapshots] no_git` on, in a folder that is not in git: "
                    "start without copying the folder first; what the run changes cannot be undone then")


def register(sub) -> None:
    for command in (
            _roles_args, _run_args, _ask_args, _task_args, _send_args, _verify_args, _plan_args,
            _resume_args, _namecheck_args, _stop_args, _batch_args, _route_and_propose_args,
            _bench_args, _quota_args, _ab_args):
        command(sub)


def _roles_args(sub) -> None:
    from ..roles import role_name
    hlp = "experimental: show or change opt-in role assignments (project overrides global)"
    roles = sub.add_parser("roles", help=hlp, description=hlp)
    roles.add_argument("--cwd")
    roles.add_argument("--ability", action="store_true", help="ability evidence grouped by role as a fourth dimension")
    roles.set_defaults(fn=cmd_roles, roles_cmd="show")
    role_cmds = roles.add_subparsers(dest="roles_cmd")
    show = role_cmds.add_parser("show", help="show the merged table and its sources")
    set_ = role_cmds.add_parser("set", help="assign agent:model:effort to a role")
    set_.add_argument("name", type=role_name)
    set_.add_argument("value")
    unset = role_cmds.add_parser("unset", help="remove an assignment at this scope (reveals any lower-priority one)")
    unset.add_argument("name", type=role_name)
    for cmd in (show, set_, unset):
        cmd.add_argument("--cwd", default=argparse.SUPPRESS)
    for cmd in (set_, unset):
        cmd.add_argument("--project", action="store_true")


def _run_args(sub) -> None:
    from ..roles import role_name
    r = sub.add_parser("run", help="delegate one task to the other agent")
    # `ccx run -h`: the options most runs use first; the routing rubric and the coordinator / lead-side flags
    # under one "advanced" heading (help layout only: every option parses as before)
    adv = r.add_argument_group("advanced (routing rubric, coordinator and lead-side options; most runs need none of them)")
    r.add_argument("brief", nargs="*", help="task text (or use --brief-file / stdin)")
    r.add_argument("--role", type=role_name,
                   help="experimental: configured role: agent/model/effort and optional run defaults")
    r.add_argument("--brief-file")
    _image_flag(r)
    r.add_argument("--strict-brief", action="store_true", help="experimental: refuse dispatch on static brief "
                   "warnings (default: warn on stderr and in the receipt, then continue)")
    r.add_argument("--preflight-files", action=argparse.BooleanOptionalAction, default=None,
                   help="refuse before any agent starts when a file the brief or --check names is missing "
                        "(default: run.preflight_files, off; --no-preflight-files skips it)")
    r.add_argument("--carry-on", metavar="TOOL[:SESSION]", help="the task is a conversation of TOOL's that stopped "
                   "midway in this folder (quota, crash, closed window): --to goes on with it. Only one at a time in a "
                   "folder; text given besides is added")
    r.add_argument("--after", metavar="RUN", help="the next leg of the job RUN is part of, by another agent (--to) or in "
                   "another mode: it works in the same folder and is told what was done so far, its review covers the "
                   "whole change, and the caps count the whole job (the same agent in its own session: `ccx resume`)")
    r.add_argument("--old-stopped", action="store_true", help="with --carry-on: you made sure that conversation is "
                   "stopped, although its file does not say so")
    adv.add_argument("--not-agent", type=int, action="append", metavar="PID", help="with --carry-on or --after: the process ccx "
                     "named when it refused is not at work here, you looked; once for each number")
    r.add_argument("--user-task-file", help="UTF-8 original task for test review, preferred over the worker brief")
    r.add_argument("--to", choices=["auto", *DELEGATE_AGENTS, *PROVIDER_AGENTS], default="auto", help="who starts it; when that one "
                   "runs out of quota or stops midway another may go on, unless --no-fallback")
    adv.add_argument("--from", dest="caller", choices=[*DELEGATE_AGENTS, *PROVIDER_AGENTS, "user"])
    adv.add_argument("--provider", help="model API behind an agent CLI, e.g. deepseek (see [providers] in config)")
    r.add_argument("--bg", action="store_true", help="run detached; wait for it with `ccx show <run_id> --wait`")
    r.add_argument("--wait", type=float, metavar="SECONDS", help="with --bg: wait up to this long in the same call "
                   "and print the final result (the run id goes to stderr at once); not done by then: exactly what "
                   "--bg prints. Keep it under your tool-call limit (e.g. 540)")
    adv.add_argument("--tier", choices=["auto", *TIER_ORDER], default="auto")
    r.add_argument("--mode", choices=["read", "write"],
                   help="read: analyse only; write: may edit files. Not given: inferred from the task text "
                        "(analysis verbs -> read, edit verbs -> write, unclear -> write); with --carry-on: read when that "
                        "conversation was only to read, else write")
    r.add_argument("--cwd")
    adv.add_argument("--project", help="run in a project from the catalog: its name, an alias or a sentence "
                                     "(`ccx where`); several fit -> an error listing them")
    adv.add_argument("--rules-ok", action="store_true", help="with --project: you read the project's approval rules "
                                                          "ccx showed and they allow this task")
    adv.add_argument("--autonomy", choices=["L0", "L1", "L2"], help="this run's autonomy level (default: the "
                   "project's, `ccx autonomy`): L0 proposes only, L1 stops before edits, L2 may merge a small branch")
    adv.add_argument("--approved", action="store_true", help="the person said yes to this dispatch (passes an "
                   "L0/L1 stop; never a spending cap, approval rules or a merge into a protected branch)")
    adv.add_argument("--grant", metavar="ID", help=GRANT_HELP)
    _routing_args(r, into=adv)
    r.add_argument("--model", help="explicit model (skips routing), e.g. gpt-6.1-sol or sonnet")
    r.add_argument("--effort", help="explicit reasoning effort with --model or --provider (alone it is "
                   "ignored: the route picks the effort): low|medium|high|xhigh|max")
    adv.add_argument("--minutes", type=float, help="how long a skilled engineer would need, in minutes: the standard "
                   "difficulty unit (b = log2 minutes, blended 60/40 with the rubric); task-split learns from it too")
    adv.add_argument("--task", help="task-checkpoint task id: the session id is saved into it at once")
    adv.add_argument("--step", type=int, help="task-checkpoint step number")
    adv.add_argument("--force", action="store_true", help="delegate even when routing says do it yourself/split, or routing.mode is off")
    adv.add_argument("--no-ab", action="store_true", help="never pick this task as an A/B self-run sample")
    adv.add_argument("--proposal", help="the `ccx propose` id the person said yes to (H12)")
    adv.add_argument("--mcp", action="store_true", help="also load MCP tools (bigger start-up): a Claude sub-agent gets its MCP schemas, a Codex one keeps the MCP servers of ~/.codex/config.toml. Add it when the work needs a tool only an MCP server gives (looking up papers, reverse engineering a program, driving a browser or the desktop), not because the code mentions one")
    adv.add_argument("--new", action="store_true", help="always a fresh sub-session (default: continue the last "
                   "one from this conversation, same folder and agent, if under 1 h old)")
    adv.add_argument("--again", action="store_true", help="run it although a run of this same task is still going, or "
                   "with --carry-on has gone on with that conversation already (default: nothing starts and that run is "
                   "named)")
    adv.add_argument("--fork", action="store_true", help="Claude lead -> Claude sub only: start from a copy of "
                   "your whole conversation (full context, costs more per turn)")
    r.add_argument("--also", metavar="FOLDER", help="a second repository that this one job may change too (Claude Code or "
                   "Codex): the result names what changed in both, `ccx undo` puts both back, or neither. The check runs in the "
                   "first one. Not with --worktree")
    r.add_argument("--worktree", action="store_true", help="isolate write task in a git worktree")
    r.add_argument("--no-worktree", dest="worktree", action="store_false", help="override a role's worktree default")
    base = r.add_mutually_exclusive_group()
    base.add_argument("--base", choices=("head", "upstream"), help="with --worktree: start it from the local HEAD "
                   "(default, or [worktree] base) or from the current branch's upstream (@{upstream}; no upstream = "
                   "HEAD with a note). ccx fetches only that upstream first when [worktree] fetch is on (default)")
    base.add_argument("--from-branch", metavar="NAME", help="experimental; with --worktree: start a write run from an existing "
                      "local or remote-tracking branch (e.g. topic or origin/topic), without fetching")
    r.add_argument("--branch", metavar="START", help="experimental; with --worktree: what the name of its new branch starts "
                   "with, then comes the run id (team/ gives team/20300131-093000-1a2b; default ccx/). --dry-run shows folder and branch")
    adv.add_argument("--quota", action="append", metavar="AGENT=USED",
                   help="share of a subscription's quota already used (claude=0.8; default: read by ccx, "
                        "`ccx quota`); the fuller it is, the dearer that quota is priced, so pay-per-token "
                        "providers such as deepseek win more often (with routing.auto_paid on)")
    adv.add_argument("--seat", metavar="NAME", help="experimental: a named long-lived role (e.g. reviewer): its "
                   "sub-session is kept for a week and reused by the next --seat NAME task here; --new starts it over")
    r.add_argument("--check", metavar="CMD", help="acceptance command (e.g. 'python -m pytest -q tests/test_x.py'): "
                   "the sub-agent runs it before finishing, then ccx runs it again; a failure counts as a failure. For a "
                   "task that adds or fixes behaviour it should fail before the change: test the new requirement, "
                   "since the existing suite already passes and cannot see it")
    _no_copy_flag(adv)
    adv.add_argument("--allow-subagents", action="store_true", help="experimental: (the default) the sub-agent may "
                   "use its own sub-agents: one level, counted, stopped over the budget")
    adv.add_argument("--no-subagents", action="store_true", help="the sub-agent may not start its own sub-agents "
                   "(same as --subagents off)")
    adv.add_argument("--subagents", default="auto", metavar="auto|off|N", help="experimental: how many of its own at "
                   "once: auto = the tool's default, fewer when quota is tight (default); off; or a number "
                   "(passed only to native Codex; Claude gets an on/off switch)")
    adv.add_argument("--budget", type=float, metavar="USD", help="experimental: spending cap for its own sub-agents on "
                   "this piece (default [subagents] max_usd, $2); over it the run stops and can go on with "
                   "ccx resume --budget")
    adv.add_argument("--usual-cap", action="store_true", help=argparse.SUPPRESS)     # from an MCP connection (Request.usual_cap)
    adv.add_argument("--max-usd", type=float, metavar="USD", help="stop this whole job (rungs, review, fix "
                     "round, and whatever goes on with it: `ccx resume`, --after, --carry-on) once it has spent USD, API-equivalent; a running attempt is stopped after the "
                     "request that reaches it (its changes stay), except with a CLI that reports its usage only at the "
                     "end, which is said before it starts; a running review finishes (default [run] max_usd, 0 = "
                     "no limit); an attempt with no price that used "
                     "tokens, or ran and reported no usage, counts as unknown, not stopped: the cap then holds for "
                     "the known part only, and the preview and receipt say so")
    adv.add_argument("--max-tokens", type=int, metavar="N", help="the same cap counted in tokens: fresh input, cache "
                     "writes, cache reads and output, each once; it also holds for a model without a price. Whichever cap "
                     "is reached first stops it (default [run] max_tokens, 0 = no limit)")
    adv.add_argument("--parallel", action="store_true", help="tell it explicitly to use sub-agents for independent "
                   "parts (only with this flag: a brief that lists several items does not add it)")
    r.add_argument("--review", choices=["auto", "on", "off"], default="auto", help="independent review of the diff "
                   "by another vendor's cheap model: auto = only when --risk is visible/critical, the sub-agent is "
                   "unsure, or its claimed files don't match the diff (default); on = every write run; off")
    r.add_argument("--reviewer", metavar="AGENT[:MODEL[:EFFORT]]", help="who reviews this run's diff, e.g. claude or "
                   "antigravity:MODEL; turns the review on. Only that one is asked, and the receipt says so when it is of "
                   "the writer's own vendor (not an independent review). Default: ccx picks another vendor's cheap model")
    adv.add_argument("--namecheck", choices=["warn", "fail", "off"], help="static check for names no scope "
                   "defines in the functions the run changed: warn = shown to you and the reviewer (default, "
                   "[defaults] namecheck); fail = a hit fails the work like a failed --check; off")
    adv.add_argument("--no-escalate", action="store_true", help="no stronger model or more effort of this agent after a failure: for \"X only "
                   "with this model\". Another agent may still go on (a model the account lacks is still swapped)")
    adv.add_argument("--no-fallback", action="store_true", help="only this agent, or the job waits: for when the person said so "
                   "(\"only this model, or wait\": --no-escalate too). A name does not mean that, nor does a named model. "
                   "When its quota runs out or it stops without a result, stop "
                   "instead of going on with another agent (it does not stop a model swap when the account cannot use "
                   "the model; `ccx ask --no-fallback` does)")
    r.add_argument("--context", choices=["auto", "on", "off"], help="shared work context: attach what your "
                   "conversation has been about lately (the person's recent asks, what was settled, your plan, files "
                   "you changed), read by code from your session file. auto = write tasks only (default, "
                   "[shared_context] run)")
    adv.add_argument("--user-words-file", metavar="PATH", help="experimental: attach original user wording from a UTF-8 file")
    adv.add_argument("--label")
    r.add_argument("--dry-run", action="store_true", help="show the rungs it would try, the first one and why "
                   "(vendor, model, effort); runs nothing")
    r.set_defaults(fn=cmd_run, job_caps=jobcost.caps_now)


def _ask_args(sub) -> None:
    ak = sub.add_parser("ask", help="quick read-only second opinion from the other agent (low effort)")
    ak.add_argument("brief", nargs="*"); ak.add_argument("--brief-file")
    ak.add_argument("--to", choices=["auto", *DELEGATE_AGENTS, *PROVIDER_AGENTS], default="auto")
    ak.add_argument("--from", dest="caller", choices=[*DELEGATE_AGENTS, *PROVIDER_AGENTS, "user"]); ak.add_argument("--cwd")
    ak.add_argument("--model", help="name the model (default: the agent's T2 model), e.g. gpt-6.3-astra; same as `ccx run --model`: checked "
                    "against security.allowed_models, but ccx may still swap it if the account cannot use it (unless --no-fallback)")
    ak.add_argument("--effort", help="reasoning effort, used only together with --model (default: low)")
    ak.add_argument("--no-fallback", action="store_true", help="hard-pin: if the account cannot use the model, or the "
                    "agent's quota is used up, stop with an error instead of swapping the model or handing the ask "
                    "to the other vendor (default off: ccx may do either)")
    ak.set_defaults(fn=cmd_ask)


def _task_args(sub) -> None:
    tk = sub.add_parser("task", help="long tasks: status, or resume an interrupted one (task-checkpoint)")
    tks = tk.add_subparsers(dest="task_cmd", required=True)
    tst = tks.add_parser("status"); tst.add_argument("task", nargs="?")
    trs = tks.add_parser("resume"); trs.add_argument("task")
    trs.add_argument("--same", action="store_true", help="resume the same session even after a quota stop")
    trs.add_argument("--from", dest="caller", choices=[*DELEGATE_AGENTS, *PROVIDER_AGENTS, "user"])
    for x in (tst, trs):
        x.add_argument("--cwd")
    tk.set_defaults(fn=cmd_task)


def _send_args(sub) -> None:
    se = sub.add_parser("send", help="send a message into one chosen Codex desktop/interactive session (usually: ccx say --to codex --now)",
                        epilog="See also `ccx say --to codex --now`: it also keeps the message on the project board, "
                        "pushes it wrapped as a board message (data to the receiver), is held to the board's "
                        "machine-turn limit when an agent writes it, and picks this project's newest conversation "
                        "(no --list or --force there). `send` pushes your text as it is, with no board entry. In "
                        "the Codex desktop app `say --now` is experimental (not verified): to reach a desktop app "
                        "window, use `send`.")
    se.add_argument("message", nargs="*")
    # Codex only: `codex queue` is the one way in from outside. A Claude Code session (terminal or desktop app) has no
    # entrance for another program's message; a Claude sub-agent is followed up with `ccx resume <run_id>`
    se.add_argument("--to", choices=["codex"], default="codex",
                    help="codex (the only one: Claude sessions take no message from outside; use ccx resume)")
    se.add_argument("--thread", help="Codex thread id (see --list)")
    se.add_argument("--list", action="store_true", help="list live sessions (codex agents)")
    se.add_argument("--wait", type=int, default=120, help="seconds to wait for the conversation to go idle (120)")
    se.add_argument("--force", action="store_true", help="send even while you are working in that conversation")
    se.set_defaults(fn=cmd_send)


def _verify_args(sub) -> None:
    v = sub.add_parser("verify", help="record your verdict on a run (calibrates routing and splitting)")
    v.add_argument("run_id", nargs="?")
    v.add_argument("--grant", metavar="ID", help="one-use verified grant for verify RUN --ok 0|1")
    v.add_argument("--ok", type=int, choices=[0, 1], help="your verdict: 1 = right, 0 = wrong (on a run that reported partial, 1 accepts "
                                                           "the work but does not count it as done right)")
    v.add_argument("--note", default="", help="why (kept with the verdict)")
    v.add_argument("--reason", choices=["unfinished", "wrong", "overreach", "other"],
                   help="with --ok 0: what was wrong (not finished / done wrong / changed what it shouldn't / other)")
    v.add_argument("--dismiss", action="store_true", help="a test, probe or leftover, not real work: it leaves "
                   "'waits for you', counts neither right nor wrong and is never learned from (a later --ok undoes it)")
    vadv = v.add_argument_group("advanced (hooks, spot checks, built-in sub-agents)")
    vadv.add_argument("--sweep", action="store_true", help="record 'probably right' for finished runs nobody judged "
                      "whose check or self-check passed and review (if any) passed (undone ones wait for you); also "
                      "runs quietly at session start (at most once every 10 minutes). Your own verdict always overrides these")
    vadv.add_argument("--after-h", type=float, default=12.0, help="with --sweep: only runs at least this old (hours)")
    vadv.add_argument("--sample", type=int, metavar="N", help="spot-check N random probable verdicts of this week: "
                      "shows what changed and asks ok / wrong (J7: tells how far probable verdicts can be trusted)")
    vadv.add_argument("--include-evals", action="store_true", help="with --list or --sample: evaluation runs too")
    vadv.add_argument("--list", action="store_true", help="list unjudged runs as JSON; with --sample: print picks instead of asking")
    vadv.add_argument("--days", type=float, default=7, help="with --list or --sample: last N days (default 7; 0 = all history)")
    vadv.add_argument("--project", help="with --list or --sample: exact project folder name or path")
    vadv.add_argument("--state", help="with --list or --sample: result status, e.g. done, partial, blocked, failed")
    vadv.add_argument("--builtin", metavar="RUNG", help="work your own built-in sub-agent did, e.g. "
                      "claude-builtin:haiku:low")
    vadv.add_argument("--b", type=float, help="with --builtin: the difficulty ccx route used")
    vadv.add_argument("--agent-id", help="with --builtin: the sub-agent's id, so its real cost is read and learned")
    v.set_defaults(fn=cmd_verify)


def _plan_args(sub) -> None:
    pl = sub.add_parser("plan", help="task-split: size / check / template / record / show",
                        epilog="Everything from the first word on goes to task-split: `ccx plan size -h` (or check / "
                        "record) lists that command's options.")
    pl.add_argument("args", nargs=argparse.REMAINDER,
                    help="size / check / template / record / show, then its options")
    pl.set_defaults(fn=cmd_plan)


def _resume_args(sub) -> None:
    rs = sub.add_parser("resume", help="follow up in the same sub-session (it keeps its context)")
    _no_copy_flag(rs)
    rs.add_argument("run_id", help="a run id, or a pipeline id (w-..., from `ccx way --preset`; experimental): go on "
                    "from the stage it stopped at, the stages that passed not run again. With a pipeline id only "
                    "--yes and --max-usd are taken")
    rs.add_argument("brief", nargs="*")
    rs.add_argument("--brief-file")
    _image_flag(rs)
    rs.add_argument("--grant", metavar="ID", help="one-use verified spend grant for this run and follow-up")
    rs.add_argument("--user-task-file", help="UTF-8 original task for test review; otherwise keep the saved task")
    rs.add_argument("--bg", action="store_true", help="run detached, as ccx run --bg (needs the text, "
                    "--brief-file, or - for stdin); wait for it with `ccx show <run_id> --wait`")
    rs.add_argument("--wait", type=float, metavar="SECONDS", help="with --bg: wait up to this long in the same call "
                    "and print the final result, as ccx run --bg --wait")
    rs.add_argument("--env-fixed", action="store_true", help="resume a run that stopped on an environment problem "
                    "(kind env) after the person fixed it; without it such a resume is refused and nothing is spent")
    rs.add_argument("--not-agent", type=int, action="append", metavar="PID", help="the process ccx named when it "
                    "refused because the run's sub-agent may still be running (its start could not be checked): you "
                    "looked, and it is not the sub-agent (#1213); give it once for each number")
    radv = rs.add_argument_group("advanced (routing, caller and limits; most follow-ups need none)")
    radv.add_argument("--tier", choices=["auto", *TIER_ORDER], default="auto")
    radv.add_argument("--from", dest="caller", choices=[*DELEGATE_AGENTS, *PROVIDER_AGENTS, "user"])
    esc = radv.add_mutually_exclusive_group()
    esc.add_argument("--no-escalate", action="store_true", help="keep this agent from trying a stronger model or more "
                     "effort after failure; kept on later resumes too")
    esc.add_argument("--auto-escalate", action="store_true", default=argparse.SUPPRESS,
                     help="return to [defaults] auto_escalate after --no-escalate")
    subs = radv.add_mutually_exclusive_group()
    subs.add_argument("--subagents", type=_resume_subagents, metavar="auto|off|N", default=argparse.SUPPRESS,
                      help="experimental: replace the previous limit on its own sub-agents; auto restores the usual policy. "
                      "Only native Codex gets N; Claude gets an on/off switch")
    subs.add_argument("--no-subagents", dest="subagents", action="store_const", const="off", default=argparse.SUPPRESS,
                      help="same as --subagents off; kept on later resumes too")
    radv.add_argument("--context", choices=["auto", "on", "off"], default=argparse.SUPPRESS,
                      help="share the lead's recent work if starting over without a session; off is kept until changed")
    radv.add_argument("--no-fallback", action="store_true", help="stay with this agent when its quota runs out or it "
                      "stops without a result (also so when the resumed run was started with --no-fallback)")
    rs.add_argument("--model")
    rs.add_argument("--effort")
    radv.add_argument("--budget", type=float, metavar="USD", help="a new spending cap for its own sub-agents (after "
                      "an over_budget stop; default: the one it had)")
    radv.add_argument("--usual-cap", action="store_true", help=argparse.SUPPRESS)
    radv.add_argument("--max-usd", type=float, metavar="USD", help="cap on the whole job, what it spent so far "
                      "included, as for ccx run (default: the cap it was started with, else [run] max_usd; 0 = no limit). "
                      "A cap already used up starts nothing. With a pipeline id: the same for the whole pipeline")
    radv.add_argument("--max-tokens", type=int, metavar="N", help="the same cap in tokens, as for ccx run (default: "
                      "the cap it was started with, else [run] max_tokens; 0 = no limit); not with a pipeline id")
    rs.add_argument("--review", choices=["auto", "on", "off"], default=None, help="independent review of what this "
                    "follow-up changed, as for ccx run (default: the resumed run's own setting, auto for older runs)")
    rs.add_argument("--reviewer", metavar="AGENT[:MODEL[:EFFORT]]", help="who reviews it, as for ccx run (default: the "
                    "one named for the resumed run)")
    rs.add_argument("--check", metavar="CMD", help="replace the run's acceptance command from here on (e.g. one "
                    "that named a missing file or ran no tests)")
    radv.add_argument("--namecheck", choices=["warn", "fail", "off"], help="static check for names no scope "
                      "defines in the functions the run changed: warn = shown to you and the reviewer (default, "
                      "[defaults] namecheck); fail = a hit fails the work like a failed --check; off")
    rs.add_argument("--yes", action="store_true", help="experimental, only with a pipeline id (w-..., from `ccx way "
                    "--preset`): go on although the working tree, HEAD or the branch changed since it stopped (or "
                    "cannot be compared), a stage still to come would now be done by another agent or model, its last "
                    "stage stopped on a machine problem (kind env), or a snapshot the docs check needs is gone; "
                    "without --yes it lists them and runs nothing")
    rs.set_defaults(fn=cmd_resume, job_caps=jobcost.caps_now)


def _namecheck_args(sub) -> None:
    nc = sub.add_parser("namecheck", help="static check for names no scope defines (NameError waiting to happen) "
                        "in changed Python functions; exit 1 on a hit")
    nc.add_argument("files", nargs="*", help="check these whole files instead of changed functions")
    nc.add_argument("--run", metavar="RUN_ID", help="the changes of that ccx run (what its namecheck saw)")
    nc.add_argument("--base", default="HEAD", help="without --run or files: changes since this commit "
                    "(default HEAD; untracked .py files count as new)")
    nc.add_argument("--json", action="store_true")
    nc.set_defaults(fn=cmd_namecheck)


def _stop_args(sub) -> None:
    sp = sub.add_parser("stop", help="stop one delegation tree or pause all dispatch in this hub")
    target = sp.add_mutually_exclusive_group(required=True)
    target.add_argument("run_id", nargs="?", help="a run id, queue runner id (q-...), or pipeline id (w-..., "
                        "from `ccx way --preset`; experimental): stops the stage running now and starts no further stage")
    target.add_argument("--all", action="store_true", help="pause new dispatch, then stop all delegations and queues")
    target.add_argument("--lift", action="store_true", help="allow new dispatch again (person only)")
    sp.add_argument("--yes", action="store_true", help="confirm --lift without a terminal prompt")
    sp.add_argument("--wait", type=float, default=15.0, help="seconds to wait for the run to record the stop (15)")
    sp.add_argument("--abandon", action="store_true", help="mark a run abandoned. Cancel a pending launch and end "
                    "a child whose PID is not yet recorded. Leave a registered agent running.")
    sp.set_defaults(fn=cmd_stop)


def _batch_args(sub) -> None:
    b = sub.add_parser("batch", help="run independent tasks in parallel from plan.json",
                       epilog="A write task's from_branch names a local or remote-tracking branch and implies worktree=true. "
                       "See also `ccx q add --plan` + `ccx q run` (experimental): a queue kept on disk that "
                       "waits for `deps`, which batch ignores; it does not keep per-task cwd, tier, model, effort or "
                       "review, and has no --merge (small pieces as one run). Its worktree pieces land with "
                       "`ccx q accept`.")
    b.add_argument("plan")
    b.add_argument("--from", dest="caller", choices=[*DELEGATE_AGENTS, *PROVIDER_AGENTS, "user"])
    b.add_argument("--lanes", type=int, metavar="N", help="warm lanes: pieces for the same project and agent share "
                   "at most N sub-sessions, one piece after another (each still its own run, check and ledger row); "
                   "0 = every piece its own session (default: [lanes] default, 0)")
    b.add_argument("--merge", dest="merge", action="store_const", const=1, default=None,
                   help="experimental: small write pieces (minutes <= 5) for the same folder, agent, model and mode "
                   "run as one run; each keeps its own check, result line and `ccx undo --piece`; a piece not done "
                   "gets one follow-up, then a run of its own (default: [merge] default, off)")
    b.add_argument("--no-merge", dest="merge", action="store_const", const=0, help="off, whatever [merge] default says")
    b.add_argument("--force", action="store_true", help="delegate even with routing.mode off")
    b.add_argument("--approved", action="store_true", help="the person said yes to this plan (passes the stop of a folder at "
                   "autonomy level L0)")
    b.set_defaults(fn=cmd_batch)


def _route_and_propose_args(sub) -> None:
    from ..roles import role_name
    ro = sub.add_parser("route", help="which agent/model/effort for a task (rubric -> task-routing)",
                        epilog="See also `ccx propose`: the same estimate, but it needs --lead and the rubric or "
                        "--minutes, records an offer to delegate and prints that offer instead of the full route.")
    # `ccx route -h` / `ccx propose -h`, as for run: the options most calls use first, the rest under "advanced"
    adv_title = "advanced (rubric: turns on the calibrated pick; --ctx-files, --ctx-tokens, --turns-left need --lead)"
    adv = ro.add_argument_group(adv_title)
    ro.add_argument("text", nargs="*", help="the task description (used to recommend read or write)")
    adv.add_argument("--role", type=role_name, help="constrain the pick to a configured role")
    adv.add_argument("--cwd", help="project whose role overrides to read")
    adv.add_argument("--mode", choices=["read", "write"], help="explicit read/write (else inferred from the text)")
    ro.add_argument("--minutes", type=float, help="how long a skilled engineer would need (standard difficulty unit)")
    adv.add_argument("--to", choices=["auto", *DELEGATE_AGENTS, *PROVIDER_AGENTS], default="auto")
    adv.add_argument("--parallel", action="store_true",
                     help="describe sub-agent parallel execution; does not establish self_first eligibility")
    _routing_args(ro, into=adv)
    ro.add_argument("--lead", help="your own rung, e.g. claude:opus:high")
    adv.add_argument("--ctx-files", nargs="*", help="files you would have to read yourself")
    adv.add_argument("--ctx-tokens", type=int, default=0, help="or the token count directly")
    adv.add_argument("--lead-ctx", type=int, help="tokens each of your requests re-reads (your conversation's size); "
                     "default: read from your conversation's last request")
    adv.add_argument("--turns-left", type=int, default=10, help="turns this session will still run")
    adv.add_argument("--requests", type=float, help="requests you expect the task takes if you do it yourself "
                     "(routing.small_self_by cost; default: 2 + 1.5 per --files)")
    adv.add_argument("--needs", help="comma list that only a ccx run gives: undo,worktree,other-vendor,resume")
    adv.add_argument("--quota", action="append", metavar="AGENT=USED",
                     help="share of an agent's quota already used, e.g. claude=0.4 (Codex's is read automatically)")
    full = adv.add_argument("--full", action="store_true", help="print every field, also the models with no record here")
    ro.set_defaults(fn=cmd_route)
    pr = sub.add_parser("propose", help="before offering to delegate a large, checkable task: the estimate, one "
                        "line to say, and a record of the offer (H12)",
                        epilog="See also `ccx route` (propose takes route's options plus --no/--stats/--days): the "
                        "same estimate, the full route, no offer recorded.")
    padv = pr.add_argument_group(adv_title)
    for act in ro._actions:                    # the same flags as `ccx route`, in the same help sections
        if act.dest != "help" and act is not full:
            (padv if act in adv._group_actions else pr)._add_action(act)
    pr.add_argument("--no", metavar="PROPOSAL", help="the person said no to this offer")
    pr.add_argument("--stats", action="store_true",
                    help="proposed -> agreed -> delegated -> judged, and the share of real runs with a verdict")
    padv.add_argument("--days", type=float, default=7.0, help="with --stats: the window in days")
    pr.set_defaults(fn=cmd_propose)


def _bench_args(sub) -> None:
    bn = sub.add_parser("bench", help="public benchmark data for routing: refresh (weekly by itself) or show sources")
    bn.add_argument("what", choices=["sources", "refresh"], nargs="?", default="sources")
    bn.set_defaults(fn=cmd_bench)


def _quota_args(sub) -> None:
    qu = sub.add_parser("quota", help="subscription quota by pace: projected use of each window at its reset")
    qu.add_argument("--probe", action="store_true", help="one tiny Claude request now, to read its windows")
    qu.add_argument("--refresh", action="store_true", help="refresh both subscriptions; probe only when needed")
    qu.add_argument("--backfill", action="store_true", help="read Claude windows from past run logs (once)")
    qu.set_defaults(fn=cmd_quota)


def _ab_args(sub) -> None:
    ab = sub.add_parser("ab", help="close an A/B self-run sample")
    abs_ = ab.add_subparsers(dest="ab_cmd", required=True)
    abd = abs_.add_parser("done"); abd.add_argument("ab_id"); abd.add_argument("--ok", type=int, choices=[0, 1],
                                                                               required=True)
    ab.set_defaults(fn=cmd_ab)
