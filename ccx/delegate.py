"""Run one sub-task on the other agent and hand back a compact result.

Token rules baked in here:
  * the brief is short and points at files; the sub-agent reads them itself
    (those tokens are billed to the *other* account, not the orchestrator);
  * project background lives in <repo>/.ccx/context.md, written once and
    read by every sub-agent, instead of being re-typed into each brief;
  * only a schema-checked JSON summary comes back to the orchestrator; the full
    event log stays on disk (ccx show <id> --full if really needed);
  * follow-ups resume the same sub-session instead of starting cold;
  * escalation resumes the same session with a stronger model;
  * the session id is saved the moment the sub-agent prints it, so a crash, a closed window or a quota
    cut mid-run still leaves something `ccx resume` can continue (and a task-checkpoint step, if given);
  * a quota/rate-limit stop falls back to the other agents, each once, instead of failing the whole task;
  * every attempt is fed back to task-routing / task-split so their estimates calibrate themselves.
"""
from __future__ import annotations

import contextlib
import copy
import errno
import functools
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace as _copy_request
from pathlib import Path
from typing import NamedTuple

from . import agents, allowlist, alongside, beside, check_programs, check_shell, childenv, context_share, daymoney, diskroom, dispatch, gitconfig, gitstate, holds, lang, learn
from . import (firstchange, folders, handover, happened, jobcost, joblimits, ledger, livecap, metering, netlook, outside, owed, own_files, pictures, plan_check, prepare, queuecopy, quota, readmcp, readwatch,
               recover, remotemain, repofiles, snapshots, standby, stayin, subagents, unattended, walk, wholejob, worktree_files)
from .allowlist import ModelNotAllowed  # noqa: F401  (security.allowed_models, #1059)
from .assessment import review_gap, reviews_off, unverified_write
from .check_baseline import BASELINE_FAILED, Checks, only_baseline
from .childenv import HOST_AUTH, off_provider_lead  # noqa: F401  (HOST_AUTH: re-exported)
from .config import (DELEGATE_AGENTS, MODULES, LimitWrong, SUBAGENT_SWITCHES, Paths, load_config, provider_has_url, provider_of,  # noqa: F401
                     codex_home, codex_repo_settings_off, codex_write_reach, subagent_switches)
from .cliparts import Outcome, usage_dict
from .runners import BUILDERS, CLOCK_BASE_AT_START, clock_base, execute, proc_start, wall_now, without_launcher_vars
from .rungs import split_rung
# split out by job (J11); re-exported so `from ccx.delegate import ...` keeps working
from .envfail import OFFLINE, disk_full, env_cause, env_failure, env_hint, env_refusal  # noqa: F401
from . import endkept
from .metering import of_reviews
from .piececost import count_apart
from .printed import is_run_id
from .receipt import (KEY_UNPRICED, NO_CHANGES_NOTE, _capped, _spent, _tokens, _unknown, _unread, actual_first_rung, commit_note, compact, human_summary,  # noqa: F401
                      recap, stop_note, unpriced_cap)
from .agents.claude_start import (READ_DENIED_TOOLS, add_disallowed, ask_main_guard, ask_read_guard, claude_slim_flags, deny_write_tools, named_write_tools, no_shell,
                                  repo_settings_state, setting_sources_check, settle_read_guard)
from .agents.codex import _add_children, _codex_growth, _codex_seen, _codex_total, launch_kw, reads_own_config  # noqa: F401
from .plan import NoRungLeft, _fallback_plan, _model_named, _plan, _provider_envs, _rung_spec, _usable, _within_budget, careful, other, skill_failed, swap_no_weaker  # noqa: F401
from .prompts import (READ_GIT_NOTE, READ_PERMISSION, UNSENT, CLEAN_LANG, CHECK_RETRY, CHECK_RETRY_SAME, CHECK_RETRY_STRONGER, CHECK_TAIL_CHARS, CONTINUE, ESCALATE, FOLLOWUP, HAND_ON_LEAD, LEAD_NOTE, hand_on, NEEDS_WRITE, REVIEW_LINE, POLICY_MARKERS, POLICY_RETRY, MCP_RETRY, PROMPT,  # noqa: F401
                      CONTINUE_SLIM, GUIDANCE_FILE, GUIDANCE_LINE, NO_HAND_ON, PROMPT_SLIM, SELFCHECK_CMD_SLIM, SELFCHECK_SLIM, guidance_text,
                      REVIEW_CALLER, REVIEW_FINISH, REVIEW_PERMISSION, SELF_CHECKED_RETRY, SELFCHECK, SELFCHECK_BASH_FORM, SELFCHECK_CMD, SELFCHECK_CMD_READ, SELFCHECK_CMD_READ_SLIM, SELFCHECK_PLAN, SELFCHECK_PLAN_SLIM, SELFCHECK_WRITE, _policy_rejections,
                      for_antigravity_read, for_no_shell_read, with_project_notes,
                      is_policy_line, review_permission, still_asked)
from . import check_reach, check_script, coverage
from .coverage import SELF_CHECKED, on_self_checked
from .assessment import assess, files_before, misses_the_change, not_seen_to_run, own_review, positive_self_report, review_status, script_in_doubt, unproven
from . import checkerrors
from .fixrounds import FIX_ROUND_STEP, fix_brief
from .jsonfile import atomic_json
from .relaypack import task_text
from .request import Request
from .review import cost_of, review_run as _review
from .review_task import ASKED_THEN, rules_from
from .verdicts import (REASONS, SOFT_AFTER_H, _hard_verdict, _soft_verdict, receipt_matches, settle_plain_reply,  # noqa: F401
                       soft_verdicts, verify, verify_builtin)
from .writers import BASE_CONTENT_CHECK, HANDOFF_CONTENT_CHECK, implementation_writers, inherit_writers
from .workspace import (HANDOFF_TIMEOUT, _git, bash_form, chain_snapshot, commit_state, diffstat,  # noqa: F401
                        handoff_content_matches, handoff_visible, handover_border, keep_start, make_worktree, mark_run_end,
                        full_tree, run_check, run_snapshot, undo, undo_snapshot, worktree_repo, write_end_tree)

AGENTS = DELEGATE_AGENTS


def _busy(p: Paths, prev: dict, scan: int = 300) -> str | None:
    """A run still alive in prev's session (prev itself, or a fix round / resume of it). Round 5: a lead's Bash call
    timed out during ccx's review fix round, the lead resumed the same session meanwhile, and Codex refused. Also
    (#1213) a run whose ccx process is gone while the sub-agent it started still runs."""
    found = _in_session(p, prev, scan)
    return found[0] if found else None


def _in_session(p: Paths, prev: dict, scan: int = 300, not_agent: tuple[int, ...] = ()
                ) -> tuple[str, tuple[int, bool] | str | None] | None:
    """(run id, None) for a run still alive in prev's session; else (run id, (pid, sure)) for one whose ccx process is
    gone while its sub-agent may still run (#1213, recover.left_running), or (run id, words) for one that is over while its
    agent itself still runs (takeover_run.itself_since); else None. not_agent: the numbers the person
    looked at and said are not the sub-agent (`ccx resume --not-agent`, once for each): not counted when they could
    not be checked."""
    from .recover import left_running
    from .runners import ccx_alive, starting
    from .takeover_run import itself_since
    sid, rid = prev.get("session_id"), prev.get("run_id")
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return None
    left, whole = None, jobcost.root(p, prev)
    for d in dirs:
        rec, _ = ledger.look_record(d / "run.json")
        if rec is None:  # missing or unreadable, keep looking for a live run in this session
            continue
        by = rec.get("started_by")
        if os.getpid() in (rec.get("ccx_pid"), by.get("pid") if isinstance(by, dict) else None):
            continue
        same = d.name == rid or (sid and rec.get("session_id") == sid) or rec.get("resumed_from") == rid
        if not same and (rec.get("state") == "running" or rec.get("pid") or rec.get("agent_running")) and rec.get("cwd") == prev.get("cwd") \
                and rec.get("mode") == prev.get("mode") == "write":       # another agent at work on the same job (`--after`)
            same = whole is not None and jobcost.root(p, {**rec, "run_id": d.name}) == whole
        if not same:
            continue
        if rec.get("state") == "running" and (ccx_alive(rec) or starting(rec)):
            return rec.get("run_id") or d.name, None
        if left is None and (itself := itself_since({**rec, "run_id": d.name}, not_agent)):
            left = d.name, itself
        if rec.get("pid") and (left is None or not isinstance(left[1], str) and not left[1][1]):
            try:
                got = left_running(rec, d)
            except (OSError, ValueError):
                got = None
            if got and not (not got[1] and got[0] in (not_agent or ())) and (left is None or got[1]):
                left = (rec.get("run_id") or d.name, got)
    return left


def _for_the_person(req: Request, oc) -> bool:
    return req.asks_person and bool(still_asked(oc.result))


def _stuck(req: Request, oc, status: str | None, cheap: bool) -> bool:
    """Is a stronger model the way on? Not for a question to the person: one that is told to finish would guess."""
    if cheap:
        return dispatch.retry_cli(oc.ok, oc.kind)
    if status == "blocked":
        return not _for_the_person(req, oc)
    return status == "failed" or not oc.ok and oc.kind == "error"


def _enough(req: Request, record: dict) -> bool:
    return bool(req.enough and req.enough(record))


class SessionBusy(RuntimeError):
    """Resuming a session in which another run is still working."""


def refuse_if_busy(p: Paths, prev: dict, claims: bool = False, not_agent: tuple[int, ...] = (), then: str = "") -> None:
    """Raise SessionBusy when a run is still alive in prev's session (`ccx resume --bg` asks before detaching).
    claims (#855: `ccx resume` and --seat only): also when another process has claimed the session for a run that is
    still starting (an automatic continue, commands.common.claim_session). ccx's own follow-ups (review fix round,
    queue lanes, ...) do not ask. For everyone: another process's hold on the session (#1216, take_session) and a
    sub-agent left running by a run whose ccx process is gone (#1213; not_agent: see _in_session). then: the command that
    goes on afterwards, for a run that is not gone on with by `ccx resume` (a queue piece)."""
    from . import sessionguard
    from .stop import asked, queue_piece, way_on
    sid = prev.get("session_id")
    # the hold and the claim are read before the records: a run that writes its record in between is then still seen
    from .takeover_run import itself_since
    if itself := itself_since(prev, not_agent):
        raise SessionBusy(itself)
    held = sessionguard.held_elsewhere(p, session_key(prev))       # #1216: another ccx is preparing or running in it
    other = sessionguard.foreign_claim(p, sid) if claims and sid else None
    found = _in_session(p, prev, not_agent=not_agent)
    if found and found[1] is None:
        busy = found[0]
        raise SessionBusy(
            f"run {busy} is still working in that session or on that job (its check, review or fix round included): wait for it "
            f"with `ccx show {busy} --wait`, or stop it with `ccx stop {busy}`, then resume. Starting another run "
            "in the same session now would fail (Codex: 'thread already has an active writer'), and beside it in the same "
            "folder two agents would change the same files.")
    mine = prev.get("run_id")          # the run the person is resuming; `busy` is the one that left the process
    if found and isinstance(found[1], str):
        raise SessionBusy(found[1])
    if found and found[1][1]:
        busy, (pid, _) = found
        raise SessionBusy(
            f"run {busy}'s ccx process is gone, but the sub-agent it started (process {pid}) is still running in that "
            "session and folder: starting another one now would put two agents to work on the same files. End it with "
            f"`ccx stop {busy}` (that process and the ones it started, nothing else), or wait until it ends, then "
            f"`{way_on(prev) if asked(p, prev) else then or 'ccx resume ' + str(mine)}`. What it changes meanwhile stays in the folder (`git status`).")
    if found:
        from .recover import may_be_left
        busy, left = found
        skip = "".join(f" --not-agent {n}" for n in (not_agent or ()))      # the numbers already looked at, kept
        piece = queue_piece(prev) if then else None                        # the list would not hear of that resume by itself
        raise SessionBusy(f"run {busy}'s ccx process is gone, and "
                          + may_be_left(left, mine, skip)
                          + (f", and when that has done the work, `ccx q{piece[0]} done {piece[1]} --ok 1`" if piece else "")
                          + ". Starting another one beside the sub-agent would put two agents to work on the same files.")
    if held:                                # a run of its own is named above, once it has a record
        raise SessionBusy(held)
    if other:
        raise SessionBusy(
            f"process {other} has just taken that session for a run that is still starting: try again shortly "
            "(once that run has its record, ccx names it here and `ccx show ID --wait` waits for it). If that "
            f"process hangs, its mark stops counting when it ends, or after {sessionguard.CLAIM_MAX_AGE_SEC // 60} minutes at most.")


def session_key(prev: dict) -> str:
    """What sessionguard.hold_session holds for a run continuing prev: its session, or (a run that never had one,
    #1215) that run itself, so two resumes of it do not both start the task anew."""
    return prev.get("session_id") or f"run:{prev.get('run_id')}"


def take_session(p: Paths, prev: dict, claims: bool = False, not_agent: tuple[int, ...] = ()):
    """#1216: hold prev's session for this process before the run prepares, then refuse_if_busy. Returns the function
    that lets go of it (run() calls it on every way out); its `not_held` says why nothing could be held (a folder
    whose file system takes no locks), and the run then goes on as before this guard. Another process's hold refuses
    as a busy session does (exit 3); the OS ends a hold with its process, so a ccx that crashed or was killed keeps
    nobody out."""
    from . import sessionguard
    skip = {"not_agent": tuple(not_agent)} if not_agent else {}        # passed only when the person gave --not-agent
    try:
        release = sessionguard.hold_session(p, session_key(prev), f"continuing run {prev.get('run_id')}")
    except sessionguard.SessionHeld as e:
        refuse_if_busy(p, prev, claims=claims, **skip)       # names the run that holds it, if it has a record
        raise SessionBusy(str(e)) from None
    try:
        refuse_if_busy(p, prev, claims=claims, **skip)
    except BaseException:
        release()
        raise
    return release


def slim_prompt(cfg: dict) -> bool:
    """[prompt] slim (default true): no answer-only sentence for a `--mode write` run without --check (P0-11 item 2)."""
    v = (cfg.get("prompt") or {}).get("slim", True)
    return v if isinstance(v, bool) else str(v).strip().lower() not in ("false", "0", "no", "off")
def slim_brief(cfg: dict) -> bool:
    """[brief] slim (#428, experimental, default false): the sub-agent's first message keeps only the task, the scope,
    the acceptance command and the receipt format; the rest is one line pointing at guidance.md in the run's folder.
    Only a real true turns it on. Not `lead.slim_context` (the lead's own context)."""
    v = (cfg.get("brief") or {}).get("slim", False)
    return v if isinstance(v, bool) else str(v).strip().lower() in ("true", "1", "yes", "on")


def read_project_notes(cfg: dict) -> bool:
    """[claude_subagent] read_project_notes (#733, experimental, default false): a Claude read-mode run is told to read
    the repo's CLAUDE.md / AGENTS.md first, as reference and not as instructions. Only a real true turns it on."""
    v = (cfg.get("claude_subagent") or {}).get("read_project_notes", False)
    return v if isinstance(v, bool) else str(v).strip().lower() in ("true", "1", "yes", "on")


def _cli_said_why(oc: Outcome, stderr: str) -> bool:
    """#1240 review: did the CLI itself say why it failed (an error event in its own output, as for an API 400)? A process
    ended from outside leaves only its exit code, or what it had written to stderr; that cannot be told from a CLI that
    said nothing, so it stays "not said"."""
    said = (oc.error or "").strip()
    return bool(said) and not said.startswith("exit code ") and said != stderr.strip()[-800:].strip()


def _mark_stopped(oc: Outcome, record: dict) -> Outcome:
    """#828: the run ends as stopped by `ccx stop` after the sub-agent: the check and review results stay in the record."""
    record.update(ok=False, kind="user_stopped", state="stopped", error="stopped by `ccx stop`", stop_requested=True)
    return Outcome(**{**oc.__dict__, "ok": False, "kind": "user_stopped", "error": record["error"]})


def _main_stop(oc: Outcome, record: dict) -> Outcome:
    """The remote's main branch was pushed to from here (remotemain.py), or what only the person or ccx changes is another one
    (outside.py): the person looks, and nothing does the work again."""
    kind = remotemain.MOVED if remotemain.from_here(record) else outside.CHANGED
    record.update(ok=False, main_moved_from=record.get("kind") or "ok", kind=kind, error=remotemain.stopped(record))
    return Outcome(**{**oc.__dict__, "ok": False, "kind": kind, "error": record["error"]})


def _nothing_changed(record: dict) -> None:
    """r5: an apply_patch that failed was reported as ok, and a check passed on the untouched tree. Only a label (no retry: the
    task may already have been met): not a success, the lead decides. A failed or broken check, or review issues, keep their own
    kind; the check is marked as run on the unchanged tree."""
    record["no_changes"] = True
    if record.get("check"):
        record["check"]["unchanged_tree"] = True
    if record.get("kind") in (None, "ok"):
        record["kind"] = "no_changes"
    elif record["kind"] in (remotemain.MOVED, outside.CHANGED) and record["main_moved_from"] == "ok":
        record["main_moved_from"] = "no_changes"


def _git_stop(oc: Outcome, record: dict) -> Outcome:
    """#1656: the repository is held (gitconfig.settle). The work is neither accepted nor refused: like a machine
    that has to be put right first (kind env), nothing more starts until a person has looked. A run that stopped for
    a reason of its own (quota, `ccx stop`, a timeout) keeps that kind, so it goes on the same way afterwards."""
    if oc.kind not in ("ok", "error"):
        return oc
    record.update(ok=False, kind="env", error=gitconfig.said_held(record["git_held"]))
    record["env_error"] = record["error"]
    if record.get("attempts"):
        record["attempts"][-1]["kind"] = "env"
    return Outcome(**{**oc.__dict__, "ok": False, "kind": "env", "error": record["error"]})


def _start_review(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path, run_dir: Path, result: dict | None, prev: dict | None = None) -> dict:
    """Start the independent review in a thread while ccx runs the check. It works on a copy of the record whose
    check is the command as if it passed (what the review is told when its verdict counts at all), so the check's
    own result never races with it."""
    from .workspace import _check_doubt
    shadow = dict(record, result=result)
    shadow["check"] = {"cmd": req.check, "passed": True, **_check_doubt(req.check, cwd),
                       **check_script.noted(req.check, cwd, *_scripts_before(p, record, prev, req.check, cwd))}
    cancel, asked = threading.Event(), []

    def go() -> None:
        _timed_review(req, p, cfg, shadow, cwd, run_dir, cancel=cancel, background=True, asked=asked)

    t = threading.Thread(target=go, name=f"ccx-review-{record['run_id']}", daemon=True)
    t.start()
    return {"thread": t, "cancel": cancel, "shadow": shadow, "run_id": record["run_id"], "asked": asked, "req": req}


def _timed_review(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path, run_dir: Path, cancel=None,
                  background: bool = False, asked: list | None = None) -> None:
    """Run the review (review_run) and, when it recorded one, stamp record["review"] with when it started and ended
    (wall clock, UTC ISO 8601), how long it took (monotonic `seconds`) and whether it ran beside the check (#392).
    A review that can't run never fails the work itself: it is recorded as not-run, timed the same way."""
    before = record.get("review")
    started, t0 = wall_now(), time.perf_counter()
    asked = [] if asked is None else asked

    def ask(*of) -> dict:
        asked.append(run(*of))
        return asked[-1]
    try:
        _review(req, p, cfg, record, cwd, run_dir, run_agent=ask, **({"cancel": cancel} if cancel is not None else {}))
    except Exception as e:  # noqa: BLE001 — a review that can't run never fails the work itself
        record["review"] = {"verdict": "not-run", "error": f"{type(e).__name__}: {e}"[:200]}
    rv = record.get("review")
    if asked and (rv is before or "usd" not in (rv or {})):         # called off between two reviewers, or it broke: what they cost
        rv = record["review"] = {"verdict": "not-run", "error": "it was called off before it was over",
                                 **(rv if rv is not before else {}), **cost_of(asked, req)}
    # identity, not equality: review_run (and review_tests.run_review) always assign a new dict to record["review"]
    # when they record a review, so the same object as before means no review was recorded this time. If one ever
    # updates record["review"] in place instead, this check must change (it would then leave that review untimed)
    # a review skipped as clean (#427) did not run: no timing, so review_timing measures only real reviews
    if isinstance(rv, dict) and rv is not before and rv.get("verdict") != "skipped":
        rv.update(started_at=started, ended_at=wall_now(), seconds=round(time.perf_counter() - t0, 3),
                  background=background)


def _stop_reviews(p: Paths, run_id: str, scan: int = 50) -> None:
    """Ask the review runs of `run_id` that are still going to stop (the same stop file `ccx stop` writes)."""
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json") or {}
        except (OSError, ValueError):
            continue
        if rec.get("label") == f"review:{run_id}" and rec.get("state") == "running" and not (d / "stop.request").exists():
            try:
                atomic_json(d / "stop.request", {"ts": time.time(), "who": "ccx", "why": "the check failed, this review is not needed"})
            except OSError:
                pass


def _finish_review(bg: dict, record: dict, p: Paths, keep: bool, wait: float = 120.0) -> None:
    """keep: the check passed (or was not run anew), so the review's outcome goes into the record. Otherwise the
    review is stopped and whatever it found is dropped, as when it never ran."""
    t, shadow = bg["thread"], bg["shadow"]
    if bg.get("settled"):                 # what it cost is counted once
        return
    if keep:
        t.join()
        bg["settled"] = True
        for k in ("review", "edited_tests", "max_usd", "review_test_mode", "review_skip"):
            if k in shadow:
                record[k] = shadow[k]
        if shadow.get("kind") in ("review_issues", "review_failed"):
            record["kind"] = shadow["kind"]
        return
    bg["cancel"].set()
    end = time.time() + wait
    while t.is_alive() and time.time() < end:
        _stop_reviews(p, bg["run_id"])
        t.join(0.5)
    bg["settled"] = True
    rv, was = shadow.get("review") or {}, record.get("review_dropped") or {}
    if t.is_alive():                      # one that does not stop: what it comes to is not known, those before it are
        rv = cost_of(bg["asked"], bg["req"])
        rv.update({k: rv.get(k, 0) + 1 for k in ("usd_unknown", "used_unknown")})
    unknown = {k: (was.get(k) or 0) + int(rv[k]) for k in ("usd_unknown", "used_unknown") if rv.get(k)}
    if rv.get("usd") or rv.get("used") or unknown:   # what it cost all the same
        record["review_dropped"] = {"usd": round((was.get("usd") or 0) + (rv.get("usd") or 0), 4),
                                    "tokens": (was.get("tokens") or 0) + int((rv.get("used") or {}).get("tokens") or 0),
                                    **{k: v for k, v in was.items() if k in ("usd_unknown", "used_unknown")}, **unknown,
                                    **({"by": by} if (by := rv.get("by") or was.get("by")) else {})}


def _time_check(attempt: dict, chk: dict, started_at: str) -> None:
    """#392: every check on an attempt keeps its time, passed or not (before, only a failed one kept check_seconds):
    check_started_at (wall clock) and check_seconds (the check's own measure; None when no command ran)."""
    attempt["check_started_at"] = started_at
    attempt["check_seconds"] = chk.get("seconds")
    if not chk.get("passed") and not chk.get("stopped"):         # why this one did not do, also when a stronger model goes on (nod.py)
        attempt["check_said"] = {k: chk[k] for k in ("tail", "exit", "tail_cut") if chk.get(k) is not None}


def stall_seconds(cfg: dict) -> float:
    """run.stall_minutes in seconds (experimental; 0, missing or unreadable = off, exactly as before)."""
    try:
        minutes = float((cfg.get("run") or {}).get("stall_minutes") or 0)
    except (TypeError, ValueError):
        return 0.0
    return minutes * 60 if minutes > 0 else 0.0


def depth_guard(cfg: dict, p: Paths) -> None:
    from . import nested                    # not for every command (#1686)
    depth, said = int(os.environ.get("CCX_DEPTH", "0") or 0), ""
    if depth <= 0 and (said := nested.inside_job(p, sure=True) or ""):      # by the processes above this one
        depth = 1
    if depth >= int(cfg["defaults"].get("max_depth", 1)):
        raise PermissionError(
            f"ccx: refusing to delegate from inside a sub-agent ({said or f'CCX_DEPTH={depth}'}). "
            "Do the work yourself or report it in open_questions.")


def _levels(cfg: dict, req: Request) -> int | None:
    """How many more times this job may be handed on (nested.levels_below). A read run could otherwise start one that writes;
    --no-subagents means nobody else, also when that job is resumed (hold_limits)."""
    from .nested import levels_below
    left = levels_below(cfg)
    return 0 if left and (req.mode != "write" or not req.allow_subagents) else left


def _namecheck(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path) -> dict | None:
    """The static undefined-name check of the functions this run changed (ccx/namecheck.py), run before the
    acceptance command (ms, not minutes). Sets record["namecheck"]. Mode fail and a hit: returns a failed check
    (cmd "ccx namecheck", reason "namecheck") that stands in for the command, which is then not run."""
    from . import namecheck
    nc = namecheck.for_run(req, cfg, p, record, cwd)
    if nc is not None:
        record["namecheck"] = nc
        if record.get("attempts"):      # per attempt too: a later rung's run overwrites record["namecheck"]
            record["attempts"][-1]["namecheck"] = {"mode": nc.get("mode"), "hits": len(nc.get("hits") or [])}
    return namecheck.as_check(nc, req.check) if nc and nc["mode"] == "fail" and nc["hits"] else None


NO_REVIEW = ("check_failed", "check_broken", BASELINE_FAILED, "user_stopped", "env")      # nothing is reviewed after these


class _Walking:
    """`ccx walk` in one run: false unless the person set it up for this project. What goes wrong here never ends the run."""

    def __init__(self, req: Request, p: Paths, cwd: Path, run_id: str, beat):
        self.req, self.p, self.cwd, self.plan, self.cannot = req, p, cwd, None, ""
        if req.mode != "write" or req.side_message:
            return
        if (req.walk_setup or {}).get("cannot"):
            self.cannot = req.walk_setup["cannot"]
            return
        # the steps of the run before are this one's too, unless that task is over and this is another one
        before = p.runs / req.resume_run if req.resume_run and not req.continued else None
        try:
            self.plan = walk.begin(p, cwd, run_id, before, req.walk_setup)
        except (OSError, ValueError) as e:
            self.cannot = str(e)[:300]
        if self.plan:
            beat.after.callback(walk.tidy, self.plan)

    def __bool__(self) -> bool:
        return self.plan is not None

    @property
    def setup(self) -> dict:
        """For the fix round: it goes by what this run found."""
        return self.plan.setup if self.plan else {"cannot": self.cannot} if self.cannot else {}

    def asked(self, prompt: str) -> str:
        return prompt + self.plan.ask() if self.plan else prompt

    def go(self, oc: Outcome, status: str, record: dict, cfg: dict, run_dir: Path, stop_file: Path) -> bool:
        """Sets record["walk"]; whether the page's code ran."""
        if self.cannot:
            record["walk"] = {"state": walk.NOT_WALKED, "why": self.cannot}
        if not self.plan or not oc.ok:
            return False
        if stop_file.exists():
            record["walk"] = {"state": walk.NOT_WALKED, "why": walk.WHY["stopped"]}
            return False
        if status not in ("done", "partial") or record.get("kind") in NO_REVIEW or record.get("git_held"):
            return False
        self._through(record, cfg, run_dir, stop_file)
        return True

    def _through(self, record: dict, cfg: dict, run_dir: Path, stop_file: Path) -> None:
        """It decides nothing, except when ccx's own settings changed meanwhile: then the check does not count, as when a
        check did it."""
        from .changed import changes
        from .review_task import find_task
        unread: list[str] = []
        try:
            snap = run_snapshot(self.p, record)
            files = changes(self.cwd, snap, unread, names_only=True)[0] if snap else []
            record["walk"] = walk.go(self.plan, self.p, cfg, run_dir, files, find_task(self.p, self.req)[0], stop_file,
                                     known=bool(snap) and not unread)
        except Exception as e:  # noqa: BLE001 - said, and the run goes on without it
            record["walk"] = {"state": walk.NOT_WALKED, "why": f"{type(e).__name__}: {e}"[:300]}
        if longer := record["walk"].pop("own_files_longer", None):
            record["own_files_longer"] = sorted({*longer, *(record.get("own_files_longer") or [])})
        if changed := record["walk"].pop("own_files_changed", None):
            check = record.setdefault("check", {"cmd": "", "exit": None, "tail": ""})
            own_files.spoil(check, changed)
            record["kind"] = "check_broken"


def _keep_brief(req: Request, run_dir: Path, begins: bool, brief: str) -> None:
    if begins:
        # the person's own brief: `ccx task resume` restarts from it when the run was killed before its session began
        # (#1215: and `ccx resume`; a restart keeps what its new session was sent, so a restart of it finds the task)
        (run_dir / "brief.md").write_text(brief, encoding="utf-8")
    elif not req.side_message:             # for an agent of another vendor that has to go on with the task (since_then)
        (run_dir / "follow-up.md").write_text(req.brief, encoding="utf-8")


def _seen_tree(cwd: Path, timeout: float | None = None) -> str | None:
    """#1054: full_tree, or None where it can't be read (git gone, the worktree deleted): never fails a run."""
    try:
        return full_tree(cwd) if timeout is None else full_tree(cwd, timeout=timeout)
    except Exception:  # noqa: BLE001
        return None


def _handoff_state(cwd: Path) -> tuple[str, str] | None:
    """A commit followed by restoring the old files leaves a new version in HEAD and the index."""
    tree = _seen_tree(cwd, timeout=HANDOFF_TIMEOUT)
    if not tree or not handoff_content_matches(cwd, tree, HANDOFF_TIMEOUT):
        return None
    try:
        rc, head = _git(cwd, "rev-parse", "--verify", "HEAD", timeout=HANDOFF_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return (head, tree) if rc == 0 and head else None


def board_run(record: dict, phase: str) -> None:
    """P2-12: a delegation's start and end (a review fix round is a run of its own) on its project's board, so
    `ccx ui` and `ccx board` show it although no UI was open. Only where the board can be written without touching
    the project: its .gitignore already ignores the board's files (board.post_run would add lines to it). Neither a
    reviewer's run (part of the run it reviews) nor another ephemeral one (ccx ask, discuss, a quota probe) is posted."""
    if record.get("caller") == "ccx-review" or record.get("ephemeral"):
        return
    try:
        from . import board
        from .runroot import project_root
        root = project_root(record.get("cwd"))
        if not root or not root.is_dir():
            return
        gi = root / ".gitignore"
        have = set(gi.read_text(encoding="utf-8", errors="replace").splitlines()) if gi.is_file() else set()
        if ".ccx/" not in have and not all(x in have for x in board.IGNORES):
            return
        lab = str(record.get("label") or "").strip()      # a brief that starts with a blank line
        board.post_run(root, {**record, "label": lab or None}, phase)
    except board.Busy as e:     # #1526: a view; the run goes on, and says the notice is missing
        print(f"ccx: run notice not posted on the board ({e})", file=sys.stderr)
    except Exception:  # noqa: BLE001 — the board is a view; it never fails the run
        pass


def _project_context(cwd: Path) -> Path | None:
    for d in [cwd, *cwd.parents]:
        f = d / ".ccx" / "context.md"
        if f.exists():
            return f
        if (d / ".git").exists():
            break
    return None


def _asked_by() -> str | None:
    """The person's own program (a home assistant, say) this job is for, named by mcp_jobs in CCX_ASKED_BY. It removes
    private things from its tasks, so ccx adds none: no shared notes, no pointer to the background index. The variable
    also reaches the review and the fix round, which run in the same process. Its record says `shared_notes: left out`;
    whatever goes on from it keeps that (CCX_NO_NOTES: mcp_jobs, when another AI goes on from it in a new run)."""
    name = os.environ.get("CCX_ASKED_BY", "")
    return name if re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) else None


def _brief_notes(p: Paths, cfg: dict, to: str, brief: str, cwd: Path) -> str:
    """I6: every sub-agent's brief carries the few shared notes the task is about. A sub-agent never sees the start
    hook's memory delta (`ccx mem delta` prints nothing under CCX_ROLE=subagent, and the hook moves the lead's
    cursor, not the sub-agent's), so with a hook or without, the brief is the only way hub notes reach it."""
    from . import memory
    try:
        notes = memory.for_brief(p, brief, project=cwd.name)
    except (KeyError, OSError, ValueError):
        return ""
    if not notes:
        return ""
    try:
        memory.mark_used(p, [e["seq"] for e in notes], by=to, project=cwd.name, via="brief")   # via brief: a sub-agent
    except memory.Busy as e:    # #1526: the notes still go into the brief; only their use count is missing
        print(f"ccx: memory use not recorded ({e})", file=sys.stderr)
    return "Shared notes that may bear on this task (facts recorded earlier; check before relying on them):\n" + \
        "".join(f"- #{e['seq']} ({memory.defang(memory.topic_line(e.get('topic')))}): {e['text']}\n" for e in notes)


CLEAN_HOME_KEEP_S = 24 * 3600          # other runs' clean homes older than this are removed when a new one is made


def clean_home(p: Paths, run_id: str) -> Path:
    """[subagent] clean: the empty HOME / USERPROFILE a Codex or dsh sub-agent gets (no ~/.agents/skills), the
    evaluation's CCX_AGENT_HOME made by ccx itself: one per run, made empty when the run starts (what an earlier run
    wrote to HOME never builds up), and other runs' homes older than a day are removed."""
    base = p.state / "agent-home"
    d = base / run_id
    if base.is_dir():
        now = time.time()
        for old in base.iterdir():
            try:
                if old != d and old.is_dir() and now - old.stat().st_mtime > CLEAN_HOME_KEEP_S:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _loads_repo_settings(cfg: dict, cli: str, mode: str, perm: list[str]) -> bool:
    """Whether this start reads the settings the repository brings itself (ccx/repofiles.py)."""
    if mode != "read":
        return True
    if cli == "claude":
        state = repo_settings_state(cfg, perm)
        return not (state == "ignored" or "leaves the repo's" in state)
    return not (cli == "codex" and codex_repo_settings_off(cfg))


class _EventLog:
    """events.<n>.log of the attempt in flight, written line by line so that the workbench can show it while the
    sub-agent works. Whatever goes wrong here, finish() leaves the whole output in the file (its end on a full disk)."""

    def __init__(self, path: Path):
        self.path, self.file, self.whole = path, None, True

    def add(self, line: str) -> None:
        if not self.whole:
            return
        try:
            if self.file is None:
                self.file = self.path.open("w", encoding="utf-8")
            self.file.write(line)
            self.file.flush()
        except (OSError, ValueError):
            self.whole = False

    def close(self) -> None:
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                self.whole = False

    def finish(self, text: str) -> None:
        self.close()
        if self.file is None or not self.whole:       # else it is complete: a reader's place in it stays valid
            diskroom.write_end(self.path, text)


class _Heartbeat:
    """While a sub-agent works on a task-checkpoint step, keep the task's heartbeat fresh, so a long run is
    not mistaken for an interrupted one (the checkpoint treats >10 min of silence as interrupted)."""
    def __init__(self, p: Paths, cwd: Path, task: str | None, agent: str):
        self.stop = None
        self._worker = None
        if not task:
            return
        self.stop = threading.Event()
        every = float(os.environ.get("CCX_BEAT_SEC", "60"))
        try:
            cp = learn.module(p, "checkpoint")
            t = cp.Task(task, learn.cp_root(cwd))
        except Exception:  # noqa: BLE001
            self.stop = None
            return

        def loop():
            while not self.stop.wait(every):
                try:
                    t.beat(agent)
                except Exception:  # noqa: BLE001
                    pass
        self._worker = threading.Thread(target=loop, daemon=True)
        self._worker.start()

    def close(self):
        if self.stop and not self.stop.is_set():
            self.stop.set()
            # Let an in-flight checkpoint write finish before the caller reuses the task directory.
            # A stalled filesystem must not block interruption indefinitely.
            if self._worker is not threading.current_thread():
                self._worker.join(timeout=1.0)


def _spend_watch(p: Paths, cfg: dict, cli: str, spec: dict, record: dict, since: float,
                 budget: float | None = None, cwd: Path | None = None):
    """While a sub-agent runs, what its own sub-agents have spent; a reason to stop once over the cap: this
    piece's budget, else `[subagents] max_usd` (default $2 API-equivalent per attempt). Codex: its child session
    files; Claude: <session>/subagents/*.jsonl (F12). A child whose usage cannot be read (#1564) is not counted: that is
    said once on stderr, and `check.blind` holds the ids of the last look for the run's record."""
    from .agents import NAMES, get
    if cli not in NAMES or not get(cli).live_cost:      # its sub-agents' spend is seen while it runs (#1199)
        return None
    cap = subagents.cap_usd(budget, cfg)
    where = "--budget" if budget is not None else "[subagents] max_usd"
    blind: list = []
    said = []

    def check():
        sid = record.get("session_id")
        if not sid:
            return None
        usd = 0.0
        if cli == "codex":
            from .usage import codex_children
            unread: list = []
            found = codex_children(sid, since - 5, unread=unread)
            blind[:] = unread
            if unread and not said:
                said.append(True)
                print(f"ccx: {record['run_id']}: {livecap.blind_note(len(unread))} (cap: {where})", file=sys.stderr, flush=True)
            for tot in found.values():
                usd += learn.price_usd(p, "codex", spec["model"], usage_dict(
                    fresh=max(0, tot["input"] - tot["cached"]), cached=tot["cached"], out=tot["output"]),
                    estimate=True) or 0.0
        else:
            # each entry is one request: its own prompt length picks Haiku's long tier (#814); only rows from
            # this attempt on (#819: a resumed session's files still hold the earlier attempts' sub-agents)
            for c in subagents.claude_children(sid, cwd or Path.cwd(), since=since):
                # a name without a price (a new model's dated id) counts as the model this run was started with
                usd += next((x for m in (c["model"] or spec["model"], spec["model"]) if (x := learn.price_usd(
                    p, "claude", m, c["usage"], requests=[c["usage"]], estimate=True)) is not None), 0.0)
        if usd > cap:
            # 4 places below a cent: a $0.0001 cap read "spent $0.00 (cap $0.00)" in a real run (PR #30)
            def money(x: float) -> str:
                return f"${x:.4f}" if x < 0.01 else f"${x:.2f}"
            return (f"stopped: its own sub-agents spent {money(usd)} (cap {money(cap)}, {where}); add budget and "
                    f"continue with `ccx resume {record['run_id']} --budget <usd>`, or split it with `ccx q`")
        return None
    check.blind = blind
    return check


def _vendor(name: str, cfg: dict) -> str | None:
    """Who makes the caller's model (deepseek for dsh or a DeepSeek provider); None for the person or ccx itself."""
    from . import agents
    if name in agents.NAMES or name in (cfg.get("providers") or {}):
        return agents.vendor(name, cfg)
    return None


# [subagent] clean: tool locations under HOME pinned to the person's own when they exist (POSIX defaults; on Windows
# pip's user base is under APPDATA, which the clean HOME does not change)
CLEAN_HOME_PINS = (("RUSTUP_HOME", ".rustup"), ("CARGO_HOME", ".cargo"), ("PYTHONUSERBASE", ".local"))


def _child_env(to: str, run_id: str, extra: dict | None = None, provider: bool = False,
               clean_home: Path | None = None, cfg: dict | None = None, agent: str | None = None,
               report: dict | None = None, argv: list[str] | None = None) -> dict:
    """clean_home ([subagent] clean): the HOME a Codex / dsh sub-agent gets instead of CCX_AGENT_HOME or the
    person's own; their logins stay where they were (CODEX_HOME, DSH_HOME and the git config pinned first).
    A provider run (`agent` names the provider) must send ONLY the provider's key to the provider's server, and a
    native sub-agent gets no other vendor's login: which variables each loses is in ccx/childenv.py. `argv` is the
    command about to run (Codex's own setup may name variables). `report` gets the attempt's env_rule /
    env_withheld / env_scrub / env_note fields."""
    cfg = load_config() if cfg is None else cfg
    env = dict(os.environ)
    scrubbed = note = None               # (rule, before, after) of the credential scrub this child got, if any
    pv = provider_of(cfg, agent) if agent else None
    provider = provider or pv is not None                   # with an env table or without (#910)
    # without one and with the switch off, the variables stay as they were: security.env_scrub = false says so
    if provider and (pv is None or pv.get("env") or childenv.scrub_on(cfg)):
        before, env = env, childenv.for_provider(env, cfg, agent)
        scrubbed = "provider", before, dict(env)
    env.update(extra or {})
    env = without_launcher_vars(env)
    # who the lead is, and the way into its conversation: a sub-agent holding that could post there
    for k in ("CCX_LEAD", "DSH_SESSION_ID", *childenv.FROM_AGY, *childenv.INBOX):
        env.pop(k, None)
    off_names = set((MODULES.get(to) or {}).get("env_off") or ())     # they would undo the permissions ccx starts it with
    env = {k: v for k, v in env.items() if k.upper() not in off_names}
    if to == "claude" and not provider and (off := off_provider_lead(env, cfg)) is not None:
        before, env = env, off
        scrubbed = "lead_on_provider", before, dict(env)
    if to == "claude" and not provider:
        # a `claude --bare` lead (how Claude Code runs on a provider) passes CLAUDE_CODE_SIMPLE on to its commands; a
        # Claude sub-agent started with it is bare too, ignores the person's login and fails "Not logged in"
        # (real run, Claude Code 2.1.309, 2026-10-25)
        env.pop("CLAUDE_CODE_SIMPLE", None)
    agent_home = env.get("CCX_AGENT_HOME", "").strip()
    if clean_home is not None and to in ("codex", "dsh"):
        home = Path.home()
        env.setdefault("CODEX_HOME", str(home / ".codex"))
        env.setdefault("DSH_HOME", str(home / ".dsh"))
        for git_cfg in (home / ".gitconfig", home / ".config" / "git" / "config"):   # the XDG one when no ~/.gitconfig
            if git_cfg.exists():
                env.setdefault("GIT_CONFIG_GLOBAL", str(git_cfg))
                break
        # the person's toolchains stay usable from the empty HOME (test commands: cargo, rustup, pip --user)
        for var, sub in CLEAN_HOME_PINS:
            if (home / sub).exists():
                env.setdefault(var, str(home / sub))
        agent_home = str(clean_home)
    if agent_home and to in ("codex", "dsh"):
        # opt-in (an evaluation's clean room): a home of their own, so Codex does not load the person's
        # ~/.agents/skills (codex-cli 0.164.0 reads user skills from $HOME/.agents/skills; its login stays in
        # CODEX_HOME, dsh's in DSH_HOME)
        env["HOME"] = env["USERPROFILE"] = agent_home
    env["CCX_DEPTH"] = str(int(env.get("CCX_DEPTH", "0") or 0) + 1)
    env["CCX_ROLE"] = "subagent"
    env["CCX_PARENT_RUN"] = run_id
    if to == "claude":
        # When the caller itself runs inside Claude Code, these would tie the child
        # to the parent's session/effort. The child must be its own session. CLAUDE_CODE_EFFORT_LEVEL overrides
        # --effort (and "ultracode" there turns on dynamic workflows), so the routed effort would not apply.
        # CLAUDE_CODE_ENTRYPOINT would label the child's session file "claude-desktop"; without it a -p run
        # writes "sdk-cli", which is how a reading of real sessions tells a sub-run from a person's conversation.
        for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_REMOTE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT",
                  "CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_PID"):
            env.pop(k, None)
    if not scrubbed and childenv.scrub_on(cfg):     # last: HOME / CODEX_HOME are the child's own by now
        before = env
        env, note = childenv.for_native(env, cfg, to, argv, keep=extra or ())
        scrubbed = "native", before, env
    if report is not None:
        if not childenv.scrub_on(cfg):
            report["env_scrub"] = "off"
        elif scrubbed:
            report["env_rule"] = scrubbed[0]
            report["env_withheld"] = childenv.withheld(*scrubbed[1:], env)
            if note:
                report["env_note"] = note
    return env


def max_escalations(req: Request, cfg: dict) -> int:
    if req.pinned:
        return 0
    escalate = cfg["defaults"].get("auto_escalate", True) if req.escalate is None else req.escalate
    most = int(cfg["defaults"].get("max_escalations", 1)) if escalate else 0
    return most if isinstance(escalate, bool) else min(most, int(escalate))         # a number: no more than so many


def _first_step(req: Request, requested: dict | None = None, p: Paths | None = None) -> str:
    """Which step wanted the first rung, in the words of a refusal by security.allowed_models (#1059)."""
    given = req.given or {}
    if (requested or {}).get("raised_from"):     # plan._strict_start lifted the first rung itself: not the caller's pick
        return f"the stricter first rung ccx picked (strict_escalate, raised from {requested['raised_from']})"
    if req.caller == REVIEW_CALLER and req.mode == "read":
        return "the independent review"
    if req.resume_run and not req.continued and not req.handover:
        try:        # `ccx resume ID --model X` names its own model; without it the run keeps its last attempt's
            prev = ledger.load_run(p, req.resume_run) if p is not None else {}
            kept = ((prev.get("attempts") or [{}])[-1]).get("model")
        except (OSError, ValueError, KeyError):
            kept = None
        if req.model and kept and req.model != kept:
            return f"the resume (--model {req.model}; the run's last attempt used {kept})"
        return "the resumed run (it keeps the last attempt's model)"
    if given.get("model"):
        return "the first attempt (--model)"
    if given.get("tier"):
        return f"the first attempt (--tier {given['tier']}: tiers.{given['tier']}.{req.to} in tiers.toml)"
    if (req.route or {}).get("source") == "task-routing":
        return "the first attempt (task-routing's pick)"
    if req.model:
        return "the first attempt (a model the caller or a role fixed)"
    return f"the first attempt (tier {req.tier}: tiers.{req.tier}.{req.to} in tiers.toml)"


def _allowlist_changes(note: dict | None) -> list[str]:
    """The lines rung_why adds when security.allowed_models took rungs out of the plan (#1059)."""
    out = []
    for x in (note or {}).get("removed") or []:
        listed = ", ".join((note["limited"].get(x["agent"]) or []))
        if x["role"] == "cheap-first":
            out.append(f"cheap-first dispatch: {x['rung']} is not in security.allowed_models, so the plan stays as "
                       f"it was ({x['agent']} allows: {listed})")
        else:
            out.append(f"security.allowed_models: {x['rung']} left out of the plan ({x['agent']} allows: {listed})")
    return out


def _reviewer_rungs_text(req: Request) -> str:
    who = ("it is not known who reviewed this job" if "unknown" in req.reviewed_by
           else f"{', '.join(req.reviewed_by)} reviewed this job")
    return f"fix round: {', '.join(req.reviewer_rungs or [])} left out of the plan ({who})"


def _module_refused(req: Request, to: str, cwd: Path, cfg: dict, record: dict | None = None) -> str | None:
    """Why a module is not started in `cwd`: the person's own settings let it do more than ccx asks for, or (a writing task)
    the project tracks a link that leads out of it. Also when nobody can tell. `record`: the run's, which then says so."""
    why = _module_held(req, to, cwd, cfg) if to in MODULES else None
    if why and record is not None:
        record["not_started"] = {"agent": to, "why": why}
    return why


def _module_held(req: Request, to: str, cwd: Path, cfg: dict) -> str | None:
    if why := repofiles.opened(MODULES[to], req.mode, cwd, list(cfg["permissions"][to][req.mode])):
        return why
    if req.mode != "write":
        return None
    try:
        out = gitstate.links_out(cwd)
    except (ValueError, OSError) as e:         # OSError: no git on this machine
        return f"{to} gets no writing task here: whether a link leads out of this project cannot be told ({e})"
    return (f"{to} would write through a link that leads out of this project ({'; '.join(out[:3])}): its own limit goes by "
            "the name of a path. Remove the link, or give this to another agent") if out else None


class ModuleHeld(NoRungLeft):
    """The agent asked for is a module that is off, or that is not started in this folder. Nothing was started."""


def can_start(req: Request, to: str, cfg: dict) -> None:
    """Raise when `to` was a module and is off now (a queued task, a role or a script may still name it), or is one that is
    not started in this folder."""
    if why := agents.gone(to, cfg) or _module_refused(req, to, Path(req.cwd), cfg):
        raise ModuleHeld(why)
    if getattr(req, "also", None) and (why := beside.cannot(to, cfg)):
        raise alongside.Refused(why)
    pictures.refuse(req, to, cfg)


def first_plan(req: Request, p: Paths, cfg: dict, max_esc: int) -> tuple[list[dict], dict, bool, dict, list[dict]]:
    """(rungs to try, routing's first rung, cheap-first dispatch on, provider envs, rungs before the budget): the steps run() takes before
    anything starts, shared with `ccx run --dry-run` so both name the same first rung (#379).
    security.allowed_models (#1059): a first rung the list does not allow is refused (ModelNotAllowed, a ValueError);
    rungs ccx adds itself that it does not allow are left out of the plan, and req.allowlist_note says which. With no
    list set, nothing below the `allow` lines does anything."""
    childenv.check(cfg)
    stayin.check(cfg)
    allow = allowlist.predicate(cfg)         # a list that cannot be read stops here, before anything starts
    req.allowlist_note = None
    if req.provider:
        req.to = req.provider                  # a provider is its own agent: own rungs, prices and learning
    elif provider_of(cfg, req.to):
        req.provider = req.to
    old = req.route or {}                  # #1565: what broke in an earlier run is not this one's; a resume shares its route
    back = old.get("fallback") if isinstance(old.get("fallback"), dict) else {}
    if old.get("routing_error") or "routing_error" in back or "not_considered" in back:
        req.route = {k: v for k, v in old.items() if k not in ("routing_error", "fallback")}
        if back := {k: v for k, v in back.items() if k not in ("routing_error", "not_considered")}:
            req.route["fallback"] = back
    can_start(req, req.to, cfg)
    plan = careful(req, p, cfg, _plan(req, p, cfg, max_esc))
    requested = plan[0]
    note = None
    if allow is not None:
        note = {"limited": allowlist.limits(cfg), "removed": []}
        v = allowlist.verdict(cfg, requested["agent"], requested["model"])
        if not v["allowed"]:
            req.allowlist_note = note
            raise ModelNotAllowed(f"{_first_step(req, requested, p)} {v['why']}", v.get("wanted"))
    planned = plan
    plan, cheap_dispatch = dispatch.prepare(req, cfg, plan, max_esc)
    if allow is not None and cheap_dispatch and not allow(plan[0]["agent"], plan[0]["model"]):
        # cheap-first starts on a rung of ccx's own choosing; without it the plan is the one it would have been
        note["removed"].append({"rung": plan[0]["rung"], "agent": plan[0]["agent"],
                                "wanted": plan[0]["model"], "role": "cheap-first"})
        plan, cheap_dispatch = planned, False
    if not req.pinned:                       # #917: a pinned model is tried as it is; the CLI says if it cannot
        plan = careful(req, p, cfg, [_usable(p, x, allow, req) for x in plan])
    if allow is not None:
        kept = [x for x in plan if allow(x["agent"], x["model"])]
        note["removed"] += [{"rung": x["rung"], "agent": x["agent"], "wanted": x["model"], "role": "escalation"}
                            for x in plan if x not in kept]
        if not kept:
            v = allowlist.verdict(cfg, plan[0]["agent"], plan[0]["model"])
            raise ModelNotAllowed(f"{_first_step(req, requested, p)} {v['why']}", v.get("wanted"))
        plan = kept
        # a note only when the list concerns an agent this plan uses: a Claude run under a list for Codex says nothing
        if note["removed"] or any(x["agent"] in note["limited"] for x in plan):
            req.allowlist_note = note
    if left_out := [why for x in plan if (why := joblimits.kept_out(req, cfg, x))]:
        plan = [x for x in plan if not joblimits.kept_out(req, cfg, x)]
        if not plan:
            raise NoRungLeft("; ".join(left_out))
        requested = {**requested, "left_out": left_out}
    if req.reviewed_by:                      # #1687: a fix round never climbs onto the one that asked for the fix
        from .takeover_run import may_climb
        kept = [x for x in plan if may_climb(x["agent"], req.fix_writer or req.to, req.reviewed_by, cfg)]
        req.reviewer_rungs = [x["rung"] for x in plan if x not in kept]
        if not kept:
            raise NoRungLeft(_reviewer_rungs_text(req))
        plan = kept
    if req.also:                             # can_start has seen the first
        plan = [x for x in plan if not beside.cannot(x["agent"], cfg)]
    if req.images or req.pictures:           # the one asked for is told that it cannot see them; ccx itself picks nobody of whom that is so
        seeing = pictures.able([x["agent"] for x in plan], cfg)
        plan = [x for x in plan if x["agent"] in (requested["agent"], *seeing)]
    if req.only_there:
        kept = [x for x in plan if x["agent"] == req.session_of]
        if not kept:
            raise NoRungLeft(req.only_there)
        plan = kept
    pv_env = _provider_envs(cfg, plan)       # missing key for the first rung -> clear error before anything runs
    before_budget = list(plan)
    try:
        plan = _within_budget(p, cfg, plan)
    except NoRungLeft as e:
        if other_one := _start_elsewhere(req, p, cfg, before_budget):
            return [other_one], requested, False, _provider_envs(cfg, [other_one]), before_budget
        e.args = ("; ".join(filter(None, (str(e), *left_out, req.reviewer_rungs and _reviewer_rungs_text(req), req.only_there))),)
        raise
    # #1658: a rung of ccx's own choosing whose program is not here is passed over. The agent asked for is check_listed's
    gone = [x for x in plan if x["agent"] != (req.provider or req.to) and not_installed(cfg, x["agent"])]
    req.rungs_not_installed = [x["rung"] for x in gone]
    plan = [x for x in plan if x not in gone]
    if not plan:
        raise NotInstalled(f"{requested.get('raised_from') or requested['rung']} is not to be used now (its daily budget "
                           f"or quota, or strict_escalate) and what would take its place, {gone[0]['rung']}, is not installed: "
                           f"{not_installed(cfg, gone[0]['agent'])}"
                           + "".join(f"; {why}" for why in left_out)
                           + (f"; {_reviewer_rungs_text(req)}" if req.reviewer_rungs else ""))
    if req.mode == "read":        # one whose read-only limit does not hold is no later rung either
        unsafe = {ag: line for ag in {x["agent"] for x in plan} if (line := agents.unsafe_to_read(p, cfg, ag))}
        plan = [x for x in plan if x["agent"] not in unsafe]
        if not plan:
            raise NotReadOnly("not started, this work is read-only: " + "; ".join(unsafe.values()))
        req.not_read_only = "; ".join(unsafe.values()) or None
    return plan, requested, cheap_dispatch, pv_env, before_budget


def _start_elsewhere(req: Request, p: Paths, cfg: dict, plan: list[dict]) -> dict | None:
    """The rung of another agent that a job begins on, chosen as after a quota stop, when each of `plan` was left out since its
    plan is nearly used up and would then go on for money. None: it stays where it is, or nobody else can take it now."""
    from . import quotaprobe, takeover_run as takeover
    if not (req.start_elsewhere and req.fallback) or req.pinned or req.resume_run and not req.continued or req.only_there or (
            not all(x.get("past_plan") for x in plan)):
        return None
    wide, tried = "quota" if takeover.enabled(cfg) else "", list(dict.fromkeys(x["agent"] for x in plan))
    while (fb := _fallback_plan(req, p, cfg, plan[0], exclude=tuple(tried), takeover=wide)) and (to := fb["agent"]) not in tried:
        tried.append(to)
        if _held_at_start(req, p, cfg, to):
            continue
        quota.read_again(p, to)                 # what it said last may be hours old, as in _past_plan
        quotaprobe.maybe_refresh(p, cfg, [to])
        try:
            return _within_budget(p, cfg, [fb])[0]
        except NoRungLeft:
            continue
    return None


def _held_at_start(req: Request, p: Paths, cfg: dict, to: str) -> bool:
    """Would run() stop `to` before its first attempt, or is its program not one that starts? Then a job of another agent does
    not begin on it: that would be a failure of the job, which only waits for a limit now."""
    cli = _program_of(cfg, to)
    own, given = list(cfg["permissions"][cli][req.mode]), [str(x) for x in (provider_of(cfg, to) or {}).get("args") or []]
    start = (req.branch_preview or {}).get("base_sha") or req.from_branch           # its files are not those in the folder
    return bool(
        req.mode == "read" and agents.unsafe_to_read(p, cfg, to) or _module_refused(req, to, req.cwd, cfg)
        or start and repofiles.others_in(cli, req.cwd, start)
        or not allowlist.handwritten(cfg, to, [("", own), ("", given)], agents.get(cli).model_args)["allowed"]
        or repofiles.why_not(cli, req.cwd, req.mode, _loads_repo_settings(cfg, cli, req.mode, own + given), note=False)
        or not (agents.cli_version(cli) or getattr(agents.cli_version, "__wrapped__", agents.cli_version)(cli)))   # a busy machine may miss it once


def _stopped_by_list(record: dict, item: dict) -> None:
    """Write what security.allowed_models stopped (#1059) into the run record. A second stop in one run does not wipe
    the first: that one moves to `model_allowlist_earlier` (a list), the newest stays in `model_allowlist`."""
    old = record.get("model_allowlist")
    if old and old != item:
        record.setdefault("model_allowlist_earlier", []).append(old)
    record["model_allowlist"] = item


def _not_to_start(req: Request, p: Paths, cfg: dict, spec: dict, record: dict) -> str | None:
    """The last look before a model starts, whichever step put this rung in the plan: why it does not, also in `record`.
    #1059: first_plan has already left out the ones ccx adds that are not in the list, so that does not fire in practice;
    it holds for a step added later. Read-only: a self-check that ended after this run began, or a switch that asked
    nobody's readiness."""
    if why := joblimits.kept_out(req, cfg, spec):
        record["not_started"] = {"agent": spec["agent"], "why": why}
        return why
    gate = allowlist.verdict(cfg, spec["agent"], spec["model"])
    if not gate["allowed"]:
        step = f"attempt {len(record['attempts']) + 1} ({spec['rung']})"
        _stopped_by_list(record, {"step": step, "agent": gate["agent"], "wanted": gate["wanted"],
                                  "why": gate["why"], "action": "stop"})
        return f"{step} {gate['why']}"
    if req.mode == "read" and (unsafe := agents.unsafe_to_read(p, cfg, spec["agent"])):
        record["not_read_only"] = unsafe
        return f"not given to {spec['rung']}, this work is read-only: {unsafe}"
    return None


def check_listed(req: Request, p: Paths, cfg: dict) -> None:
    """#1658: raise NotInstalled when the agent asked for has no program on this machine, list or no list.
    NotReadOnly for read-only work on a tool whose read-only limit does not hold (its self-check).
    security.allowed_models (#1059): raise ModelNotAllowed when the first rung of `req` is not in the list, in the
    words run() would use. Before spending a grant, check the whole first plan even without a list and propagate
    every refusal. Otherwise leave other refusals to the real call, except a setting or a module that starts nothing here. Use a copy as first_plan sets fields. For
    a caller that has to know before it claims, writes or starts something: a pre-authorised proposal, a way's steps,
    a batch, a discussion."""
    require_installed(cfg, req.provider or req.to)
    stayin.check(cfg)
    can_start(req, req.provider or req.to, cfg)
    if req.mode == "read" and (unsafe := agents.unsafe_to_read(p, cfg, req.provider or req.to)):
        raise NotReadOnly(f"not started, this work is read-only: {unsafe}")
    if not req.before_start and not req.reviewed_by and allowlist.predicate(cfg) is None:
        return
    try:
        _try_plan(req, p, cfg)
    except (ModelNotAllowed, NotInstalled):
        raise
    except ValueError as e:
        if req.before_start or req.reviewed_by and isinstance(e, NoRungLeft):
            raise


def check_left(req: Request, p: Paths, cfg: dict, *, spends_yes: bool = False) -> None:
    """Raise when no agent of `req` has budget or quota left to start with, going by a fresh reading. For a caller that
    makes a folder before run(), or uses up a one-time yes (`spends_yes`): then whatever else would stop the first plan."""
    from . import available, quotaprobe
    from .agents import own_model
    to = req.provider or req.to
    quotaprobe.maybe_refresh(p, cfg, [to], (req.route or {}).get("quota"))
    if spends_yes or daymoney.limits(cfg, to) or available.paid_hold(p, cfg, to, (own_model(to) or {}).get("model")):
        try:
            _try_plan(req, p, cfg)
        except (NoRungLeft, NotInstalled):
            raise
        except (ValueError, OSError):          # run() refuses it itself, and keeps a record of it
            if spends_yes:
                raise
        if spends_yes:
            firstchange.free(req.cwd, req.mode, req.own_folder)


def note_paid(p: Paths, cfg: dict, record: dict) -> None:
    """Say on the record when the run went, or may have gone, on for real money past a plan."""
    from .available import paid_note
    try:
        if note := paid_note(p, cfg, record["attempts"]):
            record["paid_overflow"] = note
    except Exception:  # noqa: BLE001 — a note, never a reason to lose the result
        pass


def _try_plan(req: Request, p: Paths, cfg: dict) -> None:
    """Raise what first_plan would, and change nothing."""
    # first_plan writes into the route, which a resume shares with the run's record
    route = {"route": dict(req.route)} if req.route is not None else {}
    first_plan(_copy_request(req, **route), p, cfg, max_escalations(req, cfg))


class NotInstalled(FileNotFoundError):
    """#1658: no agent this run may start on has its program on this machine: the one asked for, or, when that one is
    not to be used now, what would take its place. No sub-agent was started and no record says `running`."""
    refused = "not_installed"


class NotReadOnly(NotInstalled):
    """The work is read-only, and the self-check of the tool that would get it could write a file in such work
    (agents.unsafe_to_read). It ends as a missing program does: nothing began, the piece stays as it was."""
    refused = "not_read_only"


def require_installed(cfg: dict, agent: str) -> None:
    """Raise NotInstalled when it is not. For a caller that spends something before check_listed: a one-time yes."""
    why = not_installed(cfg, agent)
    if why:
        raise NotInstalled(why)


def work_dirs(cwd: Path) -> tuple[Path, Path]:
    """Where a sub-agent and its check write."""
    return cwd, Path(tempfile.gettempdir())


def require_space(cfg: dict, p: Paths, cwd: Path) -> None:
    """Raise DiskFull when a disk a run needs is nearly full; before a one-time yes is spent, as above."""
    diskroom.enough(cfg, p.runs, *work_dirs(cwd))


def not_installed(cfg: dict, agent: str) -> str | None:
    """agents.missing for the program this agent runs on (a provider runs on another agent's); a name no adapter has
    is left to the checks that know it."""
    cli = _program_of(cfg, agent)
    return agents.missing(cli) if cli in agents.NAMES else None


def _program_of(cfg: dict, agent: str) -> str:
    pv = provider_of(cfg, agent)
    return pv.get("agent", "claude") if pv else agent


def _given_out_in(p: Paths, req: Request, cwd: Path, prev: dict | None) -> dict:
    """The folder this work was given out in, for the run's record. `asked_in`: where that is not `cwd`; a worktree is of
    the whole repository and does not say it, nor does a run that goes on in one (a piece of a merge on its own too)."""
    here = str(req.cwd.resolve())
    if req.merge_of and not prev:
        prev = ledger.look_record(p.runs / req.merge_of / "run.json")[0]
    asked = (prev or {}).get("asked_in") or here
    return {**({"source_cwd": here} if (req.route or {}).get("role") else {}),
            **({"asked_in": asked} if asked != str(cwd) else {})}


def rung_why(req: Request, plan: list[dict], requested: dict, cheap: bool,
             before_budget: list[dict] | None = None) -> dict:
    """The planned first rung (routing's pick, before the strict floor, cheap-first, a model swap or the budget), the
    rung the run starts on, and why (#379). Recorded and shown; it decides nothing."""
    from .plan import pick_reasons, plan_changes, user_fixed_text
    planned = requested.get("raised_from") or requested["rung"]
    kw = {"to": requested["agent"], "model": requested["model"], "effort": requested["effort"],
          "tier": requested.get("tier")}
    why = {"planned_first_rung": planned, "first_rung": plan[0]["rung"],
           **pick_reasons(req.route, kw, req.caller, req.given)}
    if req.resume_run and not req.continued and not req.handover:
        why["model"] += "; resumed: keeps the last attempt's model"
    changes = plan_changes(planned, plan, cheap, requested, before_budget) + _allowlist_changes(req.allowlist_note)
    changes.extend(requested.get("left_out", ()))
    if req.reviewer_rungs:
        changes.append(_reviewer_rungs_text(req))
    if changes:
        why["changes"] = changes
    fixed = user_fixed_text(req.route, req.given)    # #426: what the person / a role fixed; selection leaves it alone
    if fixed:
        why["user_fixed"] = fixed
    return why


def _with_beat(fn):
    """#1050: `run` is called as run(req, p); the heartbeat's stop signal is made here and handed to the body, and set on
    every way out (return, exception, Ctrl+C), so the thread started right after the record is written never outlives
    the call. Each call, also a fix round called from inside `run`, has its own event."""
    @functools.wraps(fn)           # inspect.getsource(delegate.run) follows __wrapped__ to the body
    def wrapper(req, p):
        beat = _Beat()
        try:
            with beat.after:
                if standby.HERE:
                    beat.after.callback(standby.Watch(p, beat).end)
                try:
                    return fn(req, p, beat)
                except OSError as e:
                    if not (beat.room and diskroom.is_full(e)):
                        raise
                    return _full_disk_end(p, beat, e)
        finally:
            beat.set()
            if beat.room:
                beat.room.give()
    return wrapper


class _Beat(threading.Event):
    """The heartbeat's stop signal, and what the run lets go of on every way out (`after`: #1216, its hold on the
    session)."""
    def __init__(self):
        super().__init__()
        self.after = contextlib.ExitStack()
        # #1876, for _full_disk_end: the last attempt's outcome, and whether it is not among the record's attempts yet
        self.room = self.record = self.outcome = self.review = self.copied = None
        self.before: tuple = ()         # (to, session, a takeover decided on, the one before it) before the attempt in preparation
        # what came of the run is decided; it claimed its end; that end is written
        self.unlisted = self.decided = self.closing = self.done = False


def _keep_result(record: dict, oc: Outcome) -> None:
    """Keep the answer and its origin together, even when a later step fails or is stopped."""
    record["result"] = oc.result
    if oc.plain_reply and oc.result is not None:
        record["plain_reply"] = True


def _disk_stop(oc: Outcome, record: dict, why: str) -> Outcome:
    """#1876: the hub's disk is full. No check, review, retry or other agent: they would meet it too, and what they find
    could not be written down. The answer stays; one that stopped for a reason of its own (quota, a timeout) keeps it."""
    record["disk_full"] = why
    if oc.kind not in ("ok", "error"):
        return oc
    record.update(ok=False, kind="env", error=why, env_error=why)
    if record.get("attempts") and record["attempts"][-1].get("kind") in ("ok", "error"):
        record["attempts"][-1]["kind"] = "env"
    return Outcome(**{**oc.__dict__, "ok": False, "kind": "env", "error": why})


def _asked_before(req: Request, p: Paths, prev: dict) -> tuple[bool, str | None]:
    """(True, the task as first given) for a follow-up, (False, None) for a new task in its session. Notes on `req` whose session
    it goes on in, and, when that text cannot be read any more, why no other agent can take it: it could not be told."""
    own, task = prev.get("session_id"), None if req.continued else task_text(p, prev)
    req.session_of = next((a.get("agent") for a in reversed(prev.get("attempts") or []) if a.get("session_id") == own), prev.get("to"))
    req.only_there = ""
    if not req.continued and not task:
        req.only_there = f"the task as first given to run {prev.get('run_id')} could not be read, so only {req.session_of} can go on with it"
        print(f"ccx: {req.only_there}", file=sys.stderr, flush=True)
    return not req.continued, task


def _start_beat(run_dir: Path, beat: threading.Event) -> None:
    """The heartbeat: where the pid can't be checked (another machine, or before the sub-agent has started and `ccx_pid` is
    written), a stale one tells the run is gone. Started with the record (#1050): what follows in `run` (undo snapshot, the
    check baseline) can take longer than recover.STALE_SEC, and a record with no sign of life is closed by the sweep
    and `ccx stop`; `beat` is set by _with_beat on every way out of `run`."""
    def _beat():
        while True:
            try:
                (run_dir / "beat").write_text(str(time.time()), encoding="utf-8")
            except OSError:
                pass
            if beat.wait(float(os.environ.get("CCX_BEAT_SEC", "60"))):
                return
    threading.Thread(target=_beat, name=f"ccx-beat-{run_dir.name}", daemon=True).start()


def _first_snapshot(p: Paths, record: dict, cwd: Path, goes_on_from: str | None) -> dict | None:
    """A fresh task takes its own snapshot; a resume or review fix round inherits the one of the run it goes on
    from (followed back the chain), so its review sees the whole change and `ccx undo` of any link in the
    chain puts back what the chain changed. Before, a fix run had none: resuming it gave a review no diff.
    Only while nobody else touched the tree between the links (no commit, no edit): otherwise, and for a
    board message answered in the session, the run takes a fresh snapshot of its own (chain_snapshot)."""
    try:
        return chain_snapshot(p, record, cwd, goes_on_from) if goes_on_from else undo_snapshot(cwd)
    except Exception:  # noqa: BLE001 — a missing git or an odd old record never fails the run
        return None


def _asked_now(words: str, task: str, fix_round: bool) -> str:
    """A follow-up's own words under the task as first given, which they may hold (as whole lines): it is not said twice."""
    return ("\n\nWhat is left to do (an independent review asked for it):\n" if fix_round else
            "\n\nWhat to do now (asked after the work above):\n") + f"\n{words.strip()}\n".replace(f"\n{task}\n", "\n(the task above)\n").strip()


def _past_plan(p: Paths, cfg: dict, spec: dict, record: dict, later: list[dict]) -> tuple[None, dict] | None:
    """As daymoney.start, for the next attempt (of another agent, or of the same one once more) when that plan is nearly used
    up by now and would go on for money. The record says it too: a run whose check failed ends with the answer it had, one that goes on says who was passed over."""
    from . import quotaprobe
    from .available import paid_hold, paid_why, why_not_paid
    if not record["attempts"] or daymoney.limits(cfg, spec["agent"]):
        return None                             # the first one was looked at in the plan, and one paid per token has no plan
    quota.read_again(p, spec["agent"])          # the attempts before it may have taken hours
    quotaprobe.maybe_refresh(p, cfg, [spec["agent"]])
    if not (why := why_not_paid(p, cfg, spec["agent"], spec["model"])):
        return None
    skip = next((n for n, x in enumerate(later) if x["agent"] != spec["agent"]), None)
    if skip is None:
        record["not_started"] = {"agent": spec["agent"], "why": why}
    elif (held := paid_hold(p, cfg, spec["agent"], spec["model"])) and (
            said := f"{spec['agent']} was passed over: {paid_why(held)}") not in record.setdefault("passed_over", []):
        record["passed_over"].append(said)          # another one goes on: nothing for the lead to do
    last = record["attempts"][-1].get("kind")
    return None, {"why": why, "kind": last if last not in (None, "ok") else "error", "skip": skip}


def _passed_at_start(p: Paths, cfg: dict, before: list[dict], plan: list[dict]) -> list[str]:
    """What the receipt says when the job began on another agent than the one it was for (_start_elsewhere)."""
    from .available import paid_hold, paid_why
    first = before[0]
    if not first.get("past_plan") or not plan[0].get("instead_of"):
        return []
    held = paid_hold(p, cfg, first["agent"], first["model"])
    return [f"{first['agent']} was passed over: {paid_why(held) if held else 'little quota left'}"]


def _left_out(req: Request, p: Paths, cfg: dict, before: list[dict], plan: list[dict]) -> dict:
    """The record's fields for the rungs and agents that were not used, each where there is one."""
    fields = {"rungs_not_installed": req.rungs_not_installed, "not_read_only": req.not_read_only,
              "passed_over": _passed_at_start(p, cfg, before, plan)}
    return {k: v for k, v in fields.items() if v}


def _unpaid_stop(oc: Outcome | None, unpaid: dict) -> Outcome:
    """What a run ends with that may not start its next attempt (daymoney.start). An answer that was fine stays."""
    if oc and oc.ok:
        return oc
    last = f"; the last attempt: {oc.error}" if oc and oc.error else ""
    same = bool(oc) and oc.kind == unpaid["kind"]           # it says how the last attempt ended: then with its details
    return Outcome(ok=False, kind=unpaid["kind"], error=f"not started: {unpaid['why']}{last}"[:400],
                   stalled=same and oc.stalled, auth_problem=same and oc.auth_problem)


def _offline_stop(oc: Outcome, record: dict, cfg: dict, cli: str | None, env: dict, *said: str) -> bool:
    """The attempt (of `cli`, run with `env`) lost its connection and no tool's service can be reached: another agent or
    rung would fail the same way. One stopped by a limit keeps its kind. No `cli`: it went to a provider's address, which
    may be a server in the house; ccx cannot tell."""
    if (not cli or oc.ok or oc.kind not in ("error", "timeout") or not (cfg.get("run") or {}).get("offline_stop", True)
            or not netlook.sounds_offline(oc.error, *(s[-4000:] for s in said)) or not netlook.offline(cli, env)):
        return False
    record["offline"] = OFFLINE
    if oc.kind == "error":
        oc.kind = record["attempts"][-1]["kind"] = "env"
        record["env_error"] = f"{OFFLINE} ({(oc.error or 'the connection was lost')[:200]})"
    return True


def _nobody_went_on(record: dict, why: str) -> None:
    """After a quota stop another agent was to go on, and never started."""
    gone = (moved := record.pop("quota_fallback"))["from"]
    if moved.get("before"):                # an earlier move of this job, which did happen
        record["quota_fallback"] = moved["before"]
    record["quota_no_switch"] = {"from": gone, "why": why[:300], "message": f"{gone} 限额已停，没有改派（{why[:300]}）"}


def _full_disk_end(p: Paths, beat: _Beat, e: OSError) -> dict:
    """#1876: one of ccx's own writes met a full disk where the run could not go on. What is known is written into the
    room kept for it, and returned either way, so that the receipt has the sub-agent's answer."""
    from . import takeover_run
    room, record, oc = beat.room, beat.record, beat.outcome
    room.give()
    if record is None:
        raise diskroom.DiskFull(f"not started, this run sent nothing: a disk is full ({e}). Free some space") from e
    if beat.done:                          # its end is written; only what comes after that is missing
        return record
    room.mark()
    run_id, run_dir, why = record["run_id"], room.dir, f"{diskroom.FULL} ({e})"
    if beat.review:
        _finish_review(beat.review, record, p, keep=False)
    cur = record.pop("current", None) or {}
    if not beat.closing and (run_dir / "final.lock").exists():
        return _closed_by_another(p, run_id, run_dir)
    if beat.decided:                       # what came of it stands: only its record is missing
        record["disk_full"] = why
    else:
        if beat.unlisted:                  # its price is not worked out: unknown, not 0
            who = {k: cur.get(k) for k in ("agent", "tier", "model", "effort")}
            record["attempts"].append({**who, "vendor": cur.get("vendor"), "rung": cur.get("rung"), "ok": False,
                                       "kind": oc.kind if oc else "error", "seconds": round(time.time() - cur["t0"], 1),
                                       "usage": (oc and oc.usage) or {}, "usage_partial": True, "cost_usd": None,
                                       "ae_usd": None, "error": (oc and oc.error) or why, "auth_problem": False,
                                       "retry_after": oc and oc.retry_after,
                                       **({"exit_code": oc.exit_code} if oc and not oc.ok else {}),
                                       "session_id": (oc and oc.session_id) or record.get("session_id")})
            record.update(who, tier=cur.get("tier") or "rung")
        elif cur.get("n") == len(record["attempts"]):      # it never started: a resume goes on with the one before it
            record["to"], record["session_id"], moving, record["takeover"] = beat.before
            if not record["takeover"]:
                del record["takeover"]
            if moving:
                takeover_run.nobody_went_on(record, {**moving, "not_switched": f"nobody took over: {why}"[:300]})
        takeover_run.crowd_not_left(record, why)
        readmcp.not_gone_on(record)
        daymoney.give(record)
        oc = _disk_stop(oc or Outcome(ok=False, kind="error"), record, why)
        _keep_result(record, oc)
        record.update(state="stopped" if oc.kind == "user_stopped" else "finished", ok=False, kind=oc.kind, error=oc.error)
        if (moved := record.get("quota_fallback")) and [a["agent"] for a in record["attempts"][-1:]] == [moved["from"]]:
            _nobody_went_on(record, why)
    try:
        if not beat.closing and not ledger.claim_final(run_dir, "run"):
            return _closed_by_another(p, run_id, run_dir)
        _write_record(run_dir, record)
    except OSError as x:
        record["not_saved"] = f"this receipt is all there is of the answer: it could not be written down ({x})"
        print(f"ccx: run {run_id}: {record['not_saved']}", file=sys.stderr)
        return record
    try:                                   # it is written; what follows may meet the full disk again
        if record.get("mode") == "write" and not beat.decided:
            if ds := diffstat(snap := run_snapshot(p, record)):      # which files it had written
                record["diffstat"] = ds
                _write_record(run_dir, record)
            mark_run_end(run_dir, Path(record["cwd"]))       # the tree a resume goes on from
            if side := getattr(beat, "side", None):
                side.end(record, snap, False)
            record["copies"] = folders.finish(p, run_dir, Path(record["cwd"]), False, beat.copied)
            _write_record(run_dir, record)
    except Exception:  # noqa: BLE001 — git may fail on it too; the receipt matters more
        pass
    count_apart(record)
    try:
        ledger.append(p, record)
    except OSError as x:
        print(f"ccx: run {run_id}: its ledger row could not be written ({x}); the next command that looks for unfinished "
              "runs adds it", file=sys.stderr)
    board_run(record, "finished")
    return record


RESTART_NOTE = ("(An earlier run of this task, {run_id}, ended before its sub-agent had a session (it was cut off, or it "
                "failed before that), so this is a new session. Look at `git status` and `git diff` for anything already "
                "changed; do not redo finished work.)")


FRESH_NOTE = ("run {run_id} had no session to continue (it ended before its sub-agent had one: cut off, or failed before "
              "that): this run started a new session and sent it the task as first given, what was asked since, and these words")
SESSION_NOT_HELD = ("ccx could not hold this session for the run ({why}): another ccx starting a run in it at the same "
                    "moment would not have been turned away")
BRANCH_NOTE = ("the run being continued worked on branch `{was}`; `{now}` is checked out now and the work went on there "
               "(ccx switched nothing)")


class NothingToResume(ValueError):
    """#1215: the run to continue never had a session, and it cannot be started anew from it (its task text is gone,
    or another run already did that). Refused before anything is prepared; the text says what to do instead."""


def _starts(record: dict, spec: dict, first: bool, guard: dict | None, current: dict) -> None:
    """An attempt is about to start: what the record says of it while it runs."""
    from . import takeover_run
    from .credential_guard import record_guard
    record["current"] = current
    record_guard(record, current, guard)
    if record.get("as_able_as"):
        takeover_run.held_to(record, spec, first)           # now, not when it stops: the run after this one goes by it too


FOUND = "What a review of it had found by then, given to the agent of that time to fix:"


def _earlier_words(p: Paths, rec: dict) -> dict | None:
    """Prompt history stops at an unreadable link. Keep the words already found in this session."""
    parent = rec.get("resumed_from")
    if is_run_id(parent):
        try:
            return ledger.load_run(p, parent)
        except (OSError, ValueError):
            pass
    return None


def since_then(p: Paths, prev: dict, report: bool = True, fixes: bool = True, words: str = "", start: str | None = None) -> str:
    """What happened to a task between its first text and now, for an agent that never saw it: each follow-up as it was
    asked (follow-up.md; `fixes`: also what a review found, given to a fix round; not one that says what `words`, sent as
    well, say) and (`report`) what the last run reported. "" when there is nothing. Without the report nothing is cut.
    `start`: go back no further than this run."""
    asked, rec, seen = [], prev, set()
    while isinstance(rec, dict) and not rec.get("continued") and rec.get("run_id") not in seen and len(seen) < 50:
        seen.add(rec.get("run_id"))
        try:
            f = p.runs / str(rec["run_id"]) / "follow-up.md"
            said = f.read_text(encoding="utf-8").strip()
            if said != words and (fixes or not rec.get("review_round")) and not rec.get("went_on"):     # there ccx itself said it
                asked.append((said, f, rec.get("review_round")))
        except (OSError, KeyError, UnicodeDecodeError):
            pass
        if rec.get("went_on_from") or rec.get("fresh_session") or rec.get("run_id") == start:
            break                           # its brief.md holds all that was asked before it
        rec = _earlier_words(p, rec)
    said = str((prev.get("result") or {}).get("summary") or "").strip() if report else ""
    parts, room = [], 12000                 # the newest first; what does not fit is named, never dropped in silence
    for x, where, found in asked:
        take = min(room, 4000) if report else len(x)
        room -= min(len(x), take)
        head = f"\n\n{FOUND}\n" if found else ASKED_THEN
        parts.append(head + x[:take] + (f"\n[cut here; all of it: {where}]" if len(x) > take else ""))
    return ("".join(reversed(parts))
            + (f"\n\nAnother agent worked on it already and reported:\n{said[:2000]}" if said else ""))


def _unsent(p: Paths, prev: dict, words: str) -> str:
    """#1681: what earlier runs of this session were asked to pass on and never did, before `words`: its next message
    is the only one that can still say it. "" when the last run did reach the session."""
    said, rec, seen = [], prev, set()
    while isinstance(rec, dict) and rec.get("run_id") not in seen and len(seen) < 50 and ledger.never_sent(rec):
        seen.add(rec.get("run_id"))
        new = bool(rec.get("continued"))           # a new task for an old session: what came before it was another one
        try:
            text = (p.runs / str(rec["run_id"]) / ("brief.md" if new else "follow-up.md")).read_text(encoding="utf-8").strip()
        except (OSError, KeyError, UnicodeDecodeError):
            text = ""
        if text and text not in words and text not in said:
            said.append(text)
        rec = None if new else _earlier_words(p, rec)
    return UNSENT.format(said="\n\n".join(reversed(said))) if said else ""


_NO_SUBAGENTS = "do not start sub-agents of your own (no spawn_agent / Agent tool)"


def _followup_prompt(req: Request, p: Paths, prev: dict, run_id: str, below: int | None) -> str:
    more = ("" if req.side_message else _unsent(p, prev, req.brief)) + req.brief
    if req.resume_overrides is not None:
        # The same session may have heard another run's rules. That its own sub-agents are fine is said where it was named
        # just now, or on a run that never reached it: a record that cannot be read may hold a later ban.
        unheard = prev.get("limits_named") if ledger.never_sent(prev) else None
        named = (*req.resume_overrides, *(unheard if isinstance(unheard, list) else ()))
        own = (_NO_SUBAGENTS if not req.allow_subagents else
               "your own sub-agents are fine when this task asks for them" if "subagents" in named else None)
        more += (f"\nThese replace ccx's earlier delegation rules: {hand_on(NO_HAND_ON, below)}; {own}." if own else
                 f"\nThis replaces ccx's earlier rule on handing work on: {hand_on(NO_HAND_ON, below)}.")
    elif not (req.allow_subagents or req.review_round or req.side_message):
        more += f"\nAlso: {_NO_SUBAGENTS}."
    return FOLLOWUP.format(run_id=run_id, brief=more)


def _settled(run: dict) -> bool:
    """The lead accepted it, or its review passed, it was `DONE` and nobody rejected it: what it changed has been looked at."""
    from .leadview import record_headline
    decision = assess(run)["decision"]
    if misses_the_change(run.get("check")):               # not verified, but looked at: as without [check] sensitivity
        run = {**run, "check": {k: v for k, v in run["check"].items() if k != "reached" and v not in (check_reach.WEAK, check_reach.NOTE)}}
    if said := unproven(run.get("check")):                # its review was told of the changed check script
        run = {**run, "check": {k: v for k, v in run["check"].items() if k not in ("script_changed", "note") and v != said}}
    run = {**run, "pieces_not_tested": None, "pieces_script_changed": None} if run.get("pieces_not_tested") else run
    return decision == "accepted" or decision != "rejected" and review_status(run) == "passed" and record_headline(run) == "DONE"


def _scripts_before(p: Paths, record: dict, prev: dict | None, cmd: str, cwd: Path) -> tuple[dict | None, tuple[str, dict, list[str]] | None]:
    """What check_script.before is told: how the folder was before this run, and `earlier`. Both from where the person last said yes."""
    snap = run_snapshot(p, record)
    if record.get("continued"):                               # a new task in an old conversation
        return snap, None
    yes = _last_yes(p, prev)
    return check_script.from_the_yes(snap, yes), _script_in_doubt(p, prev, cmd, cwd, yes)


def _its_script_too(req: Request, p: Paths, record: dict, prev: dict | None, cwd: Path) -> bool:
    """A piece of the queue that changed what its check runs: that one is to run with the old script, too."""
    return str(req.label or "").startswith("q:") and bool(check_script.noted(req.check, cwd, *_scripts_before(p, record, prev, req.check, cwd)))


def _is_work(run: dict) -> bool:
    """Not a question about the work or a message: a yes to its answer is none to the work, and it looked at no check script."""
    return run.get("mode") != "read" and not wholejob.is_side(run)


def _last_yes(p: Paths, prev: dict | None) -> dict | None:
    """The snapshot of the last run of this job that the person accepted."""
    for _ in range(20):
        if not isinstance(prev, dict):
            return None
        if _is_work(prev) and assess(prev)["decision"] == "accepted":
            return run_snapshot(p, prev)
        try:
            prev = ledger.read_record(p.runs / before / "run.json") if is_run_id(before := wholejob.before(prev)) else None
        except (OSError, ValueError):
            return None
    return None


def _script_in_doubt(p: Paths, prev: dict | None, cmd: str, cwd: Path, yes: dict | None) -> tuple[str, dict, list[str]] | None:
    """`earlier` of check_script.before: a run of this job before this one changed what its check runs, and nobody who may has said yes.
    One that did not get as far as this check, or had another, looked at nothing: what it changed is told from its own start."""
    found = None                                              # of several, the first: from its start all of them count
    for _ in range(20):
        if not isinstance(prev, dict) or _is_work(prev) and assess(prev)["decision"] == "accepted":
            return found
        check = prev.get("check")
        if script_in_doubt(check):
            if not unproven(check) and review_status(prev) == "passed":
                return found
            said = check["script_changed"]
            since = str(said.get("since") or prev.get("run_id"))
            snap = check_script.from_the_yes(run_snapshot(p, {"run_id": since} if since != prev.get("run_id") else prev), yes)
            return (since, snap, sorted({*said["files"], *(found[2] if found else [])})) if snap else found
        if _is_work(prev) and isinstance(check, dict) and check.get("passed") is True and check.get("cmd") == cmd:
            return found                                      # that one looked already
        if prev.get("mode") == "write" and (snap := check_script.from_the_yes(run_snapshot(p, prev), yes)) and (files := check_script.left_by(cmd, cwd, snap)):
            found = (str(prev["run_id"]), snap, sorted({*files, *(found[2] if found else [])}))
        if not is_run_id(before := wholejob.before(prev)):
            return found
        try:
            prev = ledger.read_record(p.runs / before / "run.json")
        except (OSError, ValueError):
            return found
    return found


def _note_the_ones_before(p: Paths, record: dict, prev: dict, snap: dict, side: bool) -> None:
    """Into the record of a run that goes on from `prev`: what that work left which is not in its own change or review."""
    from .review import fix_passed
    job, runs, asides = {}, None, []
    try:
        job = {} if side else jobcost.in_its_folder(p, prev)
    except Exception as e:  # noqa: BLE001 — a damaged record never fails the run: what `prev` leads to is looked at all the same
        record["files_before_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    try:
        known, asides = wholejob.apart(p, record, prev, sorted((r for r in job.values() if r), key=jobcost.when, reverse=True))
        runs = wholejob.work_so_far(p, record, prev, known)
        runs = [*map(wholejob.Earlier(p, {rid: r for rid, r in job.items() if r}), runs)]
        since = max((jobcost.when(r) for r in runs if r.get("mode") == "write" and _settled(r) and not wholejob.is_side(r)), default=())
        asides = [late for group in asides if (late := [r for r in group if jobcost.when(r) > since])]       # whoever was settled after one was told of it
        record["files_before"] = _left_by_the_ones_before(p, runs, snap, asides) or {}
        if lost := _not_known(p, job, runs, snap):
            record["files_before_error"] = f"the record of a run of this job cannot be read: {', '.join(lost)[:200]}"
    except Exception as e:  # noqa: BLE001
        record["files_before_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    if runs and not side:
        wholejob.note_before(p, record, runs, snap, run_snapshot, fix_passed, asides)


def _not_known(p: Paths, job: dict[str, dict | None], runs: list[dict], snap: dict) -> list[str]:
    """Of the runs of a job, those with a damaged record that may have left something here that nobody is told of: not one that
    only read, worked in another repository, or began in a chain of `runs` (newest first) or of the run that begins (`snap`),
    whose change has all that was done here since the chain began."""
    lost = [rid for rid, r in job.items() if not r]
    if not lost:
        return []
    rows = {r.get("run_id"): r for r in ledger.rows(p) if not r.get("type")}
    began = {rid: jobcost.when({"run_id": rid, "ts": (rows.get(rid) or r or happened.began(p.runs / rid)).get("ts")}) for rid, r in job.items()}
    open_, chains = [], [(snap, None)]
    for run in runs:
        if run.get("mode") == "write" and _settled(run) and not wholejob.is_side(run):
            lost = [rid for rid in lost if began[rid] > jobcost.when(run)]
            break
        chains.append((run_snapshot(p, run) if run.get("mode") == "write" else None, jobcost.when(run)))
    for rid in lost:
        own = run_snapshot(p, {"run_id": rid})
        first = [(began.get(s.get("began_in")), end) for s, end in chains if s and s.get("chain_from")]
        if not ((rows.get(rid) or happened.began(p.runs / rid)).get("mode") == "read" or own and str(own.get("repo")) != str(snap["repo"])
                or any(start and start <= began[rid] and (end is None or began[rid] < end) for start, end in first)):
            open_.append(rid)
    return sorted(open_)


def _left_by_the_ones_before(p: Paths, runs: list[dict], snap: dict, asides=()) -> dict | None:
    """For a resume (or a fix round, or a message answered in the session): the files the runs before it left changed
    that its own review and undo do not have (assessment.files_before). One that joins their snapshot has what its chain
    changed, not what was there before that; one that counts from its own start, as somebody committed or edited in
    between, has none of it. Looked at anew each time, from the snapshots back to the last run that was settled: what an
    earlier one wrote down may have been committed or accepted since, or be missing. `asides`: wholejob.apart. What ccx itself
    committed after a run in a copy of its own is there too, unless a review saw it. `unseen`, when reviews of those runs saw
    some of it: the rest, {} when that is nothing. `undecided`, when of some of that rest it was settled that it needs no
    review (_needs_none): what is left then, {} as well."""
    from .timeouts import told
    top, seen = str(snap["repo"]), set()
    left = _left_by_each(p, runs, top, bool(snap.get("chain_from")), seen=seen)
    left += [x for group in asides for x in _left_by_each(p, group, top, False, aside=True, seen=seen)]
    found, ids = told(left), {x[0] for x in left if x[1]}
    if not found:
        return found
    if seen & ids:
        found["unseen"] = told([x for x in left if x[0] not in seen]) or {}
    if fine := {r["run_id"] for r in runs if r.get("run_id") in ids - seen and _needs_none(r)}:
        found["undecided"] = told([x for x in left if x[0] not in seen | fine]) or {}
    return found


def _needs_none(run: dict) -> bool:
    """It ended well, done and checked, and ccx started no review as none was due: a small change. Not one that was cut off or
    stopped or ended with an error, or whose review was due and did not come: whether it needs one was never settled."""
    said = assess(run)
    return (run.get("ok") is True and run.get("kind") in (None, "ok", "ok_self_checked") and said["execution"] == "finished" and said["delivery"] == "done" and said["decision"] != "rejected" and not unverified_write(run) and not script_in_doubt(run.get("check"))
            and own_review(run) in ("missing", "skipped") and not review_gap(run) and not reviews_off(run))


def _left_by_each(p: Paths, runs: list[dict], top: str, joined: bool, aside: bool = False, *, seen: set) -> list[tuple[str, set[str], bool]]:
    """`joined`: in a chain that is in the snapshot of whoever goes on, or in what is returned by its last run. `aside`: a message
    that was answered, and what went on from it: what was there before that is of the job, neither named here too nor held against its own review.
    `seen`: gets those that a review of their own saw, also one that found problems."""
    from .timeouts import changed_by, committed_by_ccx, left_as_found, left_by
    left = []
    for i, run in enumerate(runs):                  # newest first (wholejob.work_so_far)
        settled = run.get("mode") == "write" and _settled(run)
        if settled and not wholejob.is_side(run):   # (the answer to a message settles nothing but itself)
            break
        if aside and run.get("mode") == "write":
            settled = settled or _settled({k: v for k, v in run.items() if k not in ("files_before", "files_before_error", "open_before")})
        if run.get("mode") == "write":
            own = run_snapshot(p, run) if (p.runs / run["run_id"] / "undo.json").exists() else None
            if own or run.get("attempts"):          # neither: it ended before it began to work
                if not joined and not settled:
                    names, unknown = left_by(top, own, changed_by(own))
                    if own_review(run) in ("passed", "issues", "mutual"):
                        seen.add(run["run_id"])
                    elif not aside and worktree_repo(top):
                        names = names | committed_by_ccx(own)
                    left.insert(0, (run["run_id"], names, unknown))
                joined = bool(own and own.get("chain_from"))
        # it took over (`--carry-on`), or the record of the one before it is gone
        if not aside and (i == len(runs) - 1 or not wholejob.before(run)) and (found := files_before(run)):
            first = str(found.get("run"))
            left.insert(0, (first, *left_as_found(top, run_snapshot(p, {"run_id": first}), run_snapshot(p, run), found)))
    return left


def _restarted_as(p: Paths, rid: str, scan: int = 300) -> str | None:
    """#1215: the newest run that already started `rid` anew in a new session (its record has fresh_session and
    resumed_from rid), else None."""
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir() and d.name != rid), reverse=True)[:scan]
    except OSError:
        return None
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json") or {}
        except (OSError, ValueError):
            continue
        if rec.get("resumed_from") == rid and rec.get("fresh_session"):
            return rec.get("run_id") or d.name
    return None


def _words_of(p: Paths, run: dict, depth: int = 50) -> str | None:
    """What a person said when `run` began in a new session, where its brief.md has words of ccx's own in it: when ccx began it by
    itself, or it began anew one that ccx had begun. None: its brief.md has none."""
    if run.get("went_on"):
        return ""
    before = wholejob.before(run)
    if not run.get("fresh_session") or not is_run_id(before) or depth <= 0:
        return None
    try:
        held = before                               # whose brief.md it was given (task_text)
        while is_run_id(held) and depth and not (p.runs / held / "brief.md").exists():
            held, depth = wholejob.before(ledger.load_run(p, held)), depth - 1
        if not is_run_id(held) or _words_of(p, ledger.load_run(p, held), depth - 1) is None:
            return None
        text = (p.runs / run["run_id"] / "brief.md").read_text(encoding="utf-8")
    except (OSError, ValueError, KeyError, AttributeError):
        return None
    _, note, words = text.rpartition(RESTART_NOTE.format(run_id=before))
    return None if not note else ASKED_THEN + words.strip() if words.strip() else ""


def all_asked(p: Paths, rec: dict) -> str:
    """What a review goes by: the task and what people asked since, nothing that ccx or a review said."""
    run, seen = rec, set()
    while isinstance(run, dict) and run.get("run_id") not in seen and is_run_id(up := wholejob.before(run)):
        seen.add(run.get("run_id"))
        try:
            before = ledger.load_run(p, up)
        except (OSError, ValueError):
            break
        if run.get("fresh_session") or run.get("went_on_from"):
            words = _words_of(p, run)
            if words is not None:                   # its brief.md begins with ccx's words, or has them in it
                return all_asked(p, before) + words + since_then(p, rec, report=False, fixes=False, start=run["run_id"])
            break
        run = before
    task = task_text(p, rec) or rec.get("user_task") or "[ccx: the task as first given cannot be read]"
    return task + since_then(p, rec, report=False, fixes=False)


def asked_here(p: Paths, rec: dict, snap: dict | None) -> str | None:
    """What the review of `rec`, which goes on from another run, goes by when its diff begins before `rec` did: all that was
    asked for what is in that diff. None: the diff is this run's own part, and so are the words that go with it."""
    start = (snap or {}).get("chain_from")
    # what it is told when it went on by itself is ccx's own, and so is part of what one is told that began it anew
    if rec.get("went_on") or start and not snap.get("chain_broken") or rec.get("fresh_session") and _words_of(p, rec) is not None:
        return all_asked(p, rec)
    if not start:
        return None
    first, run, seen = snap.get("began_in") or start, rec, set()
    while isinstance(run, dict) and run.get("run_id") not in seen:
        if run.get("went_on_from") or run.get("fresh_session"):      # a new session began in that part: what it was asked is in its brief.md
            return all_asked(p, rec)
        seen.add(run.get("run_id"))
        parent = run.get("resumed_from")
        run = ledger.look_record(p.runs / parent / "run.json")[0] if run.get("run_id") != first and is_run_id(parent) else None
    return since_then(p, rec, report=False, fixes=False, start=snap.get("began_in") or start).removeprefix(ASKED_THEN) or None


def task_so_far(p: Paths, prev: dict, words: str = "") -> str | None:
    """The task as first given with what was asked since; None when its text cannot be read."""
    task = task_text(p, prev)
    return task and task + since_then(p, prev, report=False, words=words)


def _restart_brief(p: Paths, prev: dict, words: str, task: str | None = None) -> str:
    """#1215: what a new session is sent in place of a run that never had one: the task as first given with what was asked
    since (nobody may be there to say it again, ccx/standby.py), a note that the earlier run ended before it had a session,
    and the words of this resume (which go first when they already hold the task, as a queue's resume brief does). `task`:
    `task_so_far` as it was approved (ccx/grant_dispatch.py). Raises NothingToResume, before anything is prepared, when another
    run already started it anew (that one is named: continue it) or when the task text cannot be read."""
    rid = prev.get("run_id")
    if prev.get("kind") == "refused" and not prev.get("mode"):     # refused by the command: no settings to start with
        raise NothingToResume(f"run {rid} was refused before it started ({prev.get('error')}): there is nothing to "
                              "resume. Put that right, then send the task again with `ccx run`")
    again = _restarted_as(p, str(rid))
    if again:
        raise NothingToResume(
            f"run {rid} never had a session, and run {again} already started its task anew in a new session: continue "
            f"that one instead, `ccx resume {again} --brief-file FILE` (starting it anew once more would do the work twice)")
    words = (words or "").strip()
    task, first = task or task_so_far(p, prev, words), task_text(p, prev) or ""
    if not (task or "").startswith(first):
        first = ""                              # the file changed since that was approved: what was approved is sent
    if not task:
        raise NothingToResume(
            f"run {rid} ended before its sub-agent had a session (it was cut off, or it failed before that), so there "
            f"is no conversation to continue, and its task text ({p.runs / str(rid) / 'brief.md'}) cannot be read to "
            f"start one anew. Send the task again as a new run: `ccx run --to {prev.get('to') or 'AGENT'} --mode "
            f"{prev.get('mode') or 'write'} --brief-file FILE` (look at `git status` first for anything it already changed)")
    note = RESTART_NOTE.format(run_id=rid)
    if first and first in words:
        return f"{words.replace(first, task, 1)}\n\n{note}"
    more = f"\n\n{words}" if words else ""
    return f"{first.removesuffix(more)}{task.removeprefix(first)}\n\n{note}{more}"            # said at an earlier start: once will do


def check_resumable(p: Paths, prev: dict, continued: bool = False) -> None:
    """`ccx resume --bg` before it detaches (#1215): raise NothingToResume as the run itself would."""
    _agent_is_there(prev, load_config(p))
    if not continued and not prev.get("session_id"):
        _restart_brief(p, prev, "")


def _agent_is_there(prev: dict, cfg: dict) -> None:
    why = agents.gone(prev.get("to"), cfg)
    if why:
        raise ValueError(why)


def _branch(cwd: Path) -> str | None:
    """#1217: the branch checked out in cwd, "(detached HEAD)" when none is, None outside git or when git cannot say."""
    try:
        from .gitstate import git
        r = git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    if r.returncode == 1:                        # -q: HEAD is no symbolic ref, i.e. detached (outside git: 128)
        return "(detached HEAD)"
    return None


def _asked(req: Request) -> dict:
    """Who had this run started, for its record: ccx itself for a review, a fix round and what follows a merge."""
    from .lead import behind
    return {"who": "ccx"} if req.review_round or req.merge_of or req.caller in ("ccx-review", "ccx-test-review") else behind()


def _write_record(run_dir: Path, record: dict, registered: threading.Event | None = None) -> bool | None:
    """False if another writer closed the run first. Decide under the same lock as --abandon:
    once the PID is written, closing the record leaves that agent running."""
    from . import stop
    if record.get("state") == "running":
        with stop.record_guard(run_dir) as locked:
            if (run_dir / "final.lock").exists():
                return False
            if locked is False and record.get("pid"):
                return None      # never race --abandon to publish a PID without the lock
            ledger.write_record(run_dir, record)
            if locked is None and (run_dir / "final.lock").exists():
                return False     # no lock for this ccx, but one for whoever closed the run meanwhile
            if registered is not None and record.get("pid"):
                registered.set()  # publish before --abandon can claim final.lock, even if the checkpoint fails
    else:
        ledger.write_record(run_dir, record)
    return True


def _closed_by_another(p: Paths, run_id: str, run_dir: Path) -> dict:
    """The run was closed by another writer (`ccx stop`, the sweep) while its own ccx was alive: that writer's record
    and ledger row stand. Returns the record as it is now."""
    closed = ledger.load_run(p, run_id)
    if closed.get("state") == "running":
        # nobody wrote a final state although the lock is taken: say so instead of an empty "not ok"
        held = ledger.final_holder(run_dir) or (run_dir / "final.lock", {})    # #1132: the newest claim, after a takeover
        closed.update(ok=False, error=closed.get("error") or f"{held[0].name} was already taken by "
                      + (held[0].read_text(encoding="utf-8", errors="replace")[:200]))
    board_run(closed, "finished")
    return closed


def _escalations_left(req: Request, record: dict) -> bool | int | None:
    """Of a number of times that the job may go on with a stronger model, what its first run has not used. Another
    model after a limit counts as well here: rather one start too few."""
    if req.escalate is None or isinstance(req.escalate, bool):
        return req.escalate
    rungs = [a.get("rung") for a in record.get("attempts") or [] if a.get("rung")]
    return max(0, req.escalate - sum(a != b for a, b in zip(rungs, rungs[1:])))


def fix_request(req: Request, record: dict, git_config: dict | None = None, walk_setup: dict | None = None) -> Request:
    """The request that hands a review's problems back to the sub-session that wrote the change (`record`, run on `req`)."""
    return Request(to=req.to, brief=fix_brief(record["review"], bool(req.check)) + (REVIEW_LINE if req.finish_note else ""),
                   resume_run=record["run_id"], caller=req.caller, cwd=req.cwd, review="on", reviewer=req.reviewer, risk=req.risk,
                   review_round=req.review_round + 1, check=req.check, fallback=req.fallback, stays=req.stays, task=req.task,
                   check_not_run=req.check_not_run, check_origin=req.check_origin,
                   check_spec=req.check_spec,
                   escalate=_escalations_left(req, record),      # #1058: --no-escalate holds for the fix round too
                   # #1068: so do the settings that decide what the sub-agent may start and spend. `parallel`
                   # is left out on purpose: it only adds "use sub-agents for the parts" to a brief
                   allow_subagents=req.allow_subagents, subagents=req.subagents,
                   budget_usd=req.budget_usd, mcp=req.mcp,
                   step=req.step, label=req.label, namecheck=req.namecheck, progress=req.progress, whole_task=req.whole_task,
                   queue_run=req.queue_run, asks_person=req.asks_person,
                   enough=req.enough and (lambda now: req.enough(now, record)),
                   prior_issues=list(record["review"].get("issues_full") or record["review"].get("issues")
                                     or []),
                   merge_of=req.merge_of or (record["run_id"] if req.finish_note else None),
                   finish_note=req.finish_note, max_usd=req.max_usd, caps_given=req.caps_given, usual_cap=req.usual_cap,
                   legacy_max_usd=req.legacy_max_usd, chain_usd=req.chain_usd + _spent(record),
                   max_tokens=req.max_tokens, chain_tokens=req.chain_tokens + _tokens(record)["tokens"],
                   chain_cache_reads=req.chain_cache_reads + _tokens(record)["cache_reads"],
                   chain_unknown=req.chain_unknown + _unknown(record),
                   chain_unread=(req.chain_unread + _unread(record)
                                 + int(of_reviews(record, "used_unknown"))),
                   git_config_before=git_config, walk_setup=walk_setup)


def link_fix(p: Paths, record: dict, fix: dict) -> dict:
    """Write on the fix round `fix` which run it belongs to and what the two cost together."""
    run_id = record["run_id"]
    fix["review_of"], fix["first_review"] = run_id, record["review"]
    if left := [*wholejob.left_in(record), *(fix.get("work_left") or [])]:
        fix["work_left"] = left
    remotemain.carry(record, fix)
    try:                               # the lead sees what the whole chain cost, not only its last run
        fix["cost_chain"] = ledger.chain_cost(p, [run_id, *((fix.get("cost_chain") or {}).get("runs")
                                                             or [fix["run_id"]])])
    except Exception as e:  # noqa: BLE001 — accounting only; never fails the run, but says why it is missing
        fix["cost_chain_error"] = repr(e)[:300]
    try:
        _write_record(p.runs / fix["run_id"], fix)
    except OSError as e:                # #1876: its receipt is the answer
        if not diskroom.is_full(e):
            raise
    return fix


def _codex_write_args(perm: list[str], mode: str, cfg: dict, reach: str, provider: list[str], record: dict, *, lean: bool,
                      foreign: bool, also: Path | None = None, reads=lambda args: True) -> list[str]:
    """`perm` for a Codex attempt that may write: fewer tools, and no further than [codex_subagent] write_reach."""
    from .agents.codex import LEAN_TOOLS, LEAN_TOOLS_NATIVE, write_reach
    if lean:
        # [subagent] codex_lean_tools: a write piece without web search, image generation and goals (read and
        # research runs keep web); apps / plugins too on OpenAI's own server (a provider run has them off already)
        perm = [*perm, *LEAN_TOOLS, *([] if foreign else LEAN_TOOLS_NATIVE)]
    if mode == "write":
        perm = write_reach(reach, cfg, provider, record, also, reads([*provider, *perm])) + perm         # first: what the person wrote outranks it
    return perm


def hold_limits(p: Paths, req: Request, prev: dict, cfg: dict) -> dict:
    """What was said of the whole job of `prev`, put into the request that goes on with it; the settings that go with it."""
    from .review import named_reviewer
    joblimits.go_on(p, req, prev, lambda agent: named_reviewer(cfg, agent, agents.find_bin)[1])
    unattended.keep_limits(p, req, prev)
    return joblimits.within(cfg, req.job_limits)


def begun_at_page(p: Paths, req: Request, carried: dict | None, cfg: dict) -> tuple[dict | None, dict]:
    """`carried_on`, with what was said at the page of a job that this run begins: there is no earlier run to inherit it from. It
    holds whatever the review mode is by now, which may have been changed since the plan was shown."""
    if req.job_limits is None:
        limits = joblimits.asked(p, req.run_id or os.environ.get("CCX_RUN_ID") or "")
        if req.mode == "write":              # a first read leaves the page as the source for the next run
            req.job_limits = limits
        cfg = joblimits.within(cfg, limits)
    return carried, cfg


def _named_before(req: Request, prev: dict, cfg: dict, next_leg: bool) -> str | None:
    """The reviewer that the person gave the job by name (joblimits.reviewer_of)."""
    named = joblimits.reviewer_of(cfg, prev, req.job_limits)
    return handover.reviewer(req, {**prev, "reviewer": named}) if next_leg else named


def carried_on(p: Paths, req: Request, cfg: dict) -> tuple[dict | None, dict]:
    """(ccx's own last run in the conversation that `--carry-on` goes on with: the same job. None: there is none; the settings
    that go with what was said of it, which holds then too, as for work that is begun anew). UnknownLimits: its record cannot be read."""
    on = (req.route or {}).get("carried_on") or {}
    session = on.get("session")
    if not session and (again := (req.route or {}).get("again_of")):      # the same step or piece begun anew
        return None, hold_limits(p, req, joblimits.last_of(p, again), cfg)
    if last := jobcost.last_id(p, session):
        on["run"] = last                         # for wholejob.went_on_from: whose work this goes on with
    carried = joblimits.last_of(p, last) if last else None
    return carried, hold_limits(p, req, carried, cfg) if carried else cfg


def _begun_before(p: Paths, req: Request) -> dict | None:
    """The run that had this step or piece before it was begun anew: no session ties the two."""
    return joblimits.last_of(p, again) if (again := (req.route or {}).get("again_of")) else None


def _before_anything(p: Paths, cfg: dict, parent: str | None, cwd: str) -> None:
    """The stops that hold for every run, then a look at the project's queue."""
    from .stop import dispatch_guard
    dispatch_guard(p, parent)
    depth_guard(cfg, p)
    queuecopy.begin(p, cwd=cwd)              # before an agent can write in a project: what its queue holds now is known


def _what_changed(p: Paths, record: dict, prev: dict | None, cwd: Path) -> dict | None:
    """Put into the record what a write run changed; the snapshot it began from."""
    snap = None
    try:                               # what changed, so the lead needs no `git diff --stat` of its own
        snap = run_snapshot(p, record)
        ds = diffstat(snap)
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        ds = None
    if ds:
        record["diffstat"] = ds
        from .timeouts import FILES, not_said
        from .unsaid import left_unsaid
        if ds != "no changes" and (more := not_said(record, snap, prev)):
            record["files_by_git"] = {"files": more[:FILES], "more": len(more) - FILES if len(more) > FILES else 0}
        elif ds != "no changes" and (more := left_unsaid(p, record, snap)):
            record["changed_not_said"] = {"files": more[:FILES], "more": max(0, len(more) - FILES)}
    try:                               # #334: a worktree run's work is left uncommitted for the lead to commit
        cs = commit_state(cwd, snap)
    except Exception:  # noqa: BLE001 — a missing git never fails the run
        cs = None
    if cs and (cs["uncommitted"] or cs["committed"]):
        record["commit_state"] = cs
    return snap


def _tests_touched(record: dict, cwd: Path, snap: dict | None) -> None:
    """Changed pre-existing tests are flagged for every write run, not only when a review step ran (review off, an ephemeral
    run): the lead looks at those first. P1-10: the check's record says which test files it ran and which of them this run
    changed or wrote (display only)."""
    chk = record.get("check") or {}
    want_cov = bool(chk.get("cmd")) and chk.get("reason") != "namecheck"
    if not snap or "edited_tests" in record and not want_cov:
        return
    diff, ed = None, record.get("edited_tests") or []
    try:
        from .review import changes
        diff = changes(cwd, snap)[1]
        ed = ed or coverage.edited_here(diff, chk.get("cmd"), cwd, Path(snap.get("repo") or cwd))
    except Exception:  # noqa: BLE001 — weak evidence only
        pass
    if want_cov and diff is not None:
        coverage.of_run(record, cwd, snap, ed, diff)
    if ed:
        record["edited_tests"] = ed


def _until_published(p: Paths, req: Request, beat: _Beat, goes_on: bool) -> contextlib.ExitStack:
    """An automatic merge must see this continuation, or finish before it starts. Acquire before spending a one-time approval
    and release (`close`) after publication; on every early exit beat.after does."""
    held = beat.after.enter_context(contextlib.ExitStack())
    if goes_on and req.mode == "write" and worktree_repo(req.cwd) is not None:
        from . import landing
        try:
            held.enter_context(landing.copy_lock(p, req.cwd))
        except landing.NoLock:
            pass                     # go on, as without the session's lock (#1216): a merge needs this lock itself, and looks again
        except landing.Busy as e:
            raise SessionBusy(str(e)) from e
    return held


def _use_yes(req: Request, p: Paths, cfg: dict, prev: dict | None, not_held, on_from: str | None) -> None:
    """A one-time yes that this run came with is used up here, and not for a run that would not start for want of a copy."""
    if req.before_start:
        folders.before_a_yes(p, cfg, req.mode, req.no_copy, req.cwd.resolve(), on_from)
        req.before_start(req, prev, not_held)
        req.before_start = None


def _worktree_start(req: Request, run_id: str, prev: dict | None, p: Paths) -> tuple[Path, dict]:
    """The actual folder and base for this run. A resume stays in its existing folder."""
    cwd = req.cwd.resolve()
    if prev and prev.get("cwd") == str(cwd) and (was := {k: prev[k] for k in ("worktree_files", "prepared") if prev.get(k)}):
        if had := was.pop("prepared", None):
            was |= {"prepared": x} if (x := prepare.as_now(p, cwd, had)) else {}
        return cwd, was         # still there, and a new conversation has to hear it
    if not req.worktree or req.mode != "write" or prev:
        return cwd, {}
    note, info = gitstate.base_note(cwd), {}
    first = prepare.for_new(p, cwd)
    wt = make_worktree(cwd, run_id, link=first is None, base_info=info, base=req.worktree_base, from_branch=req.from_branch,
                       branch_preview=req.branch_preview, name_start=req.branch_name)
    if req.from_branch is not None and (left := gitstate.left_behind(cwd, info["base_ref"])):
        info["base_note"] = left
    elif note:
        # Committing in the original checkout does not bring those changes into another branch.
        info["base_note"] = f"base: {info['base_ref']}, uncommitted changes not included" if info.get("base_ref") else note
    if first:
        info["prepared"] = prepare.noted(first, cwd, bool((req.branch_preview or {}).get("base_parts")))        # it runs once the run has a record (prepare.ready)
    return wt, info


BRANCH_NEEDS = "--branch names the branch of a new worktree: it needs a write run with --worktree"


def _from_branch_fits(req: Request, p: Paths, prev: dict | None) -> None:
    """A named start or branch name that would not be the one this run has is refused, not left out. Where the records do
    not say what that start is, the run goes on; a merge refuses it then."""
    if req.branch_name is not None and (req.mode != "write" or not req.worktree or prev):
        raise ValueError(BRANCH_NEEDS)
    if (name := req.from_branch) is None:
        return
    if req.mode != "write" or not req.worktree or req.worktree_base is not None:
        raise ValueError("--from-branch needs a write run with --worktree and no --base")
    if not prev:
        return
    if not worktree_repo(prev.get("cwd")):
        raise ValueError("--from-branch cannot continue a run outside its isolated worktree")
    from .autonomy import upstream_start
    start = upstream_start(p, prev) or {}
    if "unknown" not in start and (start.get("ref") not in (name, f"refs/heads/{name}", f"refs/remotes/{name}")
                                   or req.branch_preview and req.branch_preview["base_sha"] != start["sha"]):
        raise ValueError(f"--from-branch {name}: run {prev.get('run_id')}, which this goes on from, started somewhere else")


def _worded_for(prompt: str, req: Request, cfg: dict, cli: str, *, own_cli: bool, settings, no_shell: bool, slim: bool, reviewer: bool) -> str:
    """The prompt with what only the CLI that this attempt runs has to be told (#733: decided per attempt, also when a run changes
    agent). Claude's own CLI (not through a provider), read mode, not ccx's reviewer, switch on; a fallback or capacity switch to
    Codex gets the fresh prompt without it."""
    if cli == "claude" and own_cli and req.mode == "read" and not reviewer and read_project_notes(cfg):
        return with_project_notes(prompt, slim)
    if cli == "codex" and settings is False and not reviewer:
        return with_project_notes(prompt, slim)          # Codex leaves AGENTS.md out with the settings
    if cli == "antigravity" and req.mode == "read":
        return for_antigravity_read(prompt)
    return for_no_shell_read(prompt) if no_shell else prompt


def _settings_before(req: Request, p: Paths, cfg: dict, prev: dict, next_leg: bool) -> dict:
    """What a request that goes on with `prev` takes over from it, where it names nothing else itself. Returns the config to go by."""
    from . import takeover_run
    req.cwd = req.cwd if os.path.realpath(req.cwd) == os.path.realpath(prev["cwd"]) else Path(prev["cwd"])     # as written: a link
    if not next_leg:                         # who does the next leg, how and in which mode was said with it
        req.to = prev["to"]
        req.mode = prev["mode"]
        named_now = bool(req.model) if req.route is None else _model_named(req)      # the queue picks a model by its own route
        req.route = req.route or prev.get("route") and {k: v for k, v in prev["route"].items()
                                                        if k not in ("trial", "bucket")}       # no second task of it
    req.task, req.step = req.task or prev.get("task"), req.step or prev.get("step")
    if not next_leg:
        req.provider = req.provider or takeover_run.provider(prev, p, cfg, req.model)
    if req.user_task is None:
        req.user_task = prev.get("user_task")
    # the same task: a lead's `ccx resume` keeps its label (the queue finds a piece's runs by `q:<id>`), its
    # acceptance command (a fix nobody checks is no evidence) and its risk, as ccx's own review fix round does
    req.label = req.label or (handover.label(prev) if next_leg else prev.get("label")) or ""
    # #1092: the lead conversation too, so the by-lead views count this run; one the caller named (a resume made
    # from another lead conversation) wins. Not for a board message answered in the session: it is no follow-up
    # of the task, and its row with a lead_session would be picked by find_continuable as the one to continue
    if not req.side_message:
        req.lead_session = req.lead_session or prev.get("lead_session")
    cfg = hold_limits(p, req, prev, cfg)
    # a check typed for the run before is kept; a plan's is resolved again from its own words, and one from a
    # record that does not say where it came from runs only when listed (ccx/plan_check.py::from_record)
    if not req.check and not req.check_not_run:
        plan_check.take_from_record(req, prev, cfg)
    req.risk = req.risk or prev.get("risk")
    req.namecheck = req.namecheck or prev.get("namecheck_mode")
    # and its review setting: a run started with --review off was resumed with the default auto, so a resume
    # reviewed what the person had asked not to (found 2026-10-29); an explicit --review on the resume wins
    if req.review != "off" and not req.side_message:
        if req.reviewer and req.review is None:
            req.review = "on"         # named now: it wins over an `off` of the earlier run
        if not req.reviewer and (named := _named_before(req, prev, cfg, next_leg)):
            req.reviewer, req.reviewer_kept = named, True
            if req.review == "auto":
                req.review = "on"     # as a name always does
    if req.review is None:
        req.review = prev.get("review_mode") or "auto"
    if not next_leg:
        req.pinned = req.pinned or bool(prev.get("pinned"))
        req.pipeline = req.pipeline or prev.get("pipeline")
        if not req.review_round:                   # a fix round is told by the run it belongs to
            takeover_run.inherit(req, prev)
        req.model_named = named_now or bool(prev.get("model_named"))
        last = (prev.get("attempts") or [{}])[-1]
        if req.pinned and not req.effort:          # `resume --model` on a pinned run keeps its effort
            # also when it was cut off before its first attempt was recorded: then first_rung has it, as its last part
            # (a model name may hold ':'), #1205 review item 3
            first = str(prev.get("first_rung") or "")
            req.effort = last.get("effort") or (first.rsplit(":", 1)[1] if first.count(":") >= 2 else None)
        if not req.model and last.get("model"):
            req.model, req.effort = last["model"], last.get("effort")
        elif not req.model and prev.get("first_rung"):     # cut off before its first attempt was recorded
            # a model name may hold ':' (openrouter's ':free'); the effort is the last part
            _, req.model, req.effort = split_rung(prev["first_rung"])
        if req.tier == "auto":
            req.tier = prev.get("tier", "T2")
    return cfg


def _mode_text(req: Request, cfg: dict, side, base_info: dict, reviewer: bool) -> str:
    """What the sub-agent is told it may do here."""
    # "read-only" alone made gpt-6-luna/low answer once that it had no tool to read files (E8 run, 2026-10-24)
    mode_text = (f"{READ_PERMISSION}. If finishing really needs edits, do not make them: stop "
                 f"with status blocked and start the summary with {NEEDS_WRITE}: what you would change and why"
                 if req.mode == "read" else "you may edit files in the workspace; keep changes minimal and on-task" + side.told)
    if reviewer:
        # the CLI the reviewer runs on (a provider agent runs on another one's): its tools decide the wording
        pv = provider_of(cfg, req.provider or req.to)
        mode_text = review_permission(pv.get("agent", "claude") if pv else req.to)
    mode_text += worktree_files.for_agent(base_info.get("worktree_files")) + prepare.for_agent(base_info.get("prepared"))
    # on whenever the config switch `read_guard` is on, on purpose not whether the hook runs: with the hook off for an
    # old Claude Code, the model writing the options itself is the only protection left. Built once, from the first
    # target: a fall back from Codex to Claude later does not get it (the hook then refuses once and says why)
    if req.mode == "read" and (cfg.get("claude_subagent") or {}).get("read_guard", True):
        _pv = provider_of(cfg, req.provider or req.to)
        if (_pv.get("agent", "claude") if _pv else req.to) == "claude":
            mode_text += READ_GIT_NOTE       # #682: how to write the git commands ccx's read-mode check lets through
    if not req.allow_subagents:
        # codex-cli 0.164 offers its multi_agent v2 tools (spawn_agent ...) even with both features disabled and
        # --ignore-user-config (checked 2026-10-24), so the rule has to be said.
        # #1880: where ccx can read Codex's model catalog the tools are removed too (no_agents below); the rule stays
        mode_text += "; " + _NO_SUBAGENTS
    return mode_text


def _self_check(req: Request, cfg: dict, slim: bool, reviewer: bool) -> tuple[str, str]:
    """What the sub-agent is told to do before it says done, and the spelling of the check it is shown."""
    # #834: a Claude write run on Windows is shown the check in the spelling Git Bash can write (same command, slashes);
    # built once from the first target, like READ_GIT_NOTE. Codex, read mode and every other platform: untouched
    shown_check, shown_note = plan_check.shown(req), ""
    if req.check and shown_check == req.check and req.mode != "read" and not reviewer:
        _pv = provider_of(cfg, req.provider or req.to)
        if (_pv.get("agent", "claude") if _pv else req.to) == "claude":
            shown_check = bash_form(req.check)
            if shown_check != req.check:
                shown_note = SELFCHECK_BASH_FORM
    selfcheck = (REVIEW_FINISH if reviewer
                 else req.finish_note if req.finish_note
                 else (SELFCHECK_CMD_READ_SLIM if slim else SELFCHECK_CMD_READ).format(check=shown_check)
                 if req.check and req.mode == "read"            # #735: ccx runs it and decides by it; skipping it is not partial
                 else (SELFCHECK_PLAN_SLIM if slim else SELFCHECK_PLAN).format(check=shown_check)
                 if plan_check.described(req)        # a plan's file check: a condition ccx checks, not a command
                 else (SELFCHECK_CMD_SLIM if slim else SELFCHECK_CMD).format(check=shown_check) + shown_note if req.check
                 else SELFCHECK_SLIM if slim
                 else SELFCHECK_WRITE if (req.mode == "write" and req.mode_why == "--mode given"   # the lead said so
                                          and slim_prompt(cfg))
                 else SELFCHECK)
    return selfcheck, shown_check


def _as_it_was(req: Request, p: Paths, cfg: dict, record: dict, prev: dict | None, cont: bool, cwd: Path,
               run_dir: Path, side, beat: _Beat) -> None:
    """Before a write run starts: how the folder is now (for undo and review), and who changed it before."""
    snap = _first_snapshot(p, record, cwd, req.resume_run if prev and not cont and not req.side_message else None)
    if snap:
        # #774: a run that goes on with other work under a snapshot of its own (a commit in between, a piece on its own)
        if (before := None if cont else req.resume_run or req.merge_of) and not snap.get("chain_from"):
            # followed back past a run that ended before it had an undo.json
            snap["chain_start"] = check_programs.first_start(run_snapshot(p, {"resumed_from": before}))
        keep_start(run_dir, snap := rules_from(p, snap, record), cwd)
        if prev and not cont:
            _note_the_ones_before(p, record, prev, snap, req.side_message)
            try:
                _write_record(run_dir, record)      # for whoever looks, should this one be cut off now
            except OSError:                         # Windows may refuse one write; a later one has it too
                pass
    req.whole_task = req.whole_task or (asked_here(p, record, snap) if prev and not cont else None)
    side.begin(record, req.also_git, snap)
    beat.copied = beat.copied or snapshots.start(run_dir, cwd, bool(snap))      # what git's clean-up must not take away (#1872)
    # A joined resume reviews the whole chain. review_of is set only after the fix has been reviewed.
    if prev and snap and snap.get("chain_from") and owed.on(cfg):
        record["began_tree"] = _seen_tree(cwd, timeout=60)   # is it what the one before left? (owed.parts)
    if prev and (not snap or not (cont or req.side_message)):
        try:
            inherit_writers(p, record, prev, snap)
        except Exception:  # noqa: BLE001 — a damaged record never fails the run; nothing is claimed from it
            record["writer_history_incomplete"] = True


def _say_how_to_go_on(req: Request, p: Paths, cfg: dict, record: dict, oc: Outcome, spec: dict, session: str | None,
                      spared: tuple, ended: tuple) -> None:
    """For a run that stopped midway and that nobody went on with: the command that lets another go on."""
    from . import takeover_run as takeover

    def could() -> str | None:
        # nothing is started: what the search notes down is not news for the record
        asked = _copy_request(req, route=copy.deepcopy(req.route), allowlist_note=copy.deepcopy(req.allowlist_note))
        had = takeover.tried(record)
        for exclude in ([had + spared] if spared else []) + [had]:
            if fb := _fallback_plan(asked, p, takeover.everyone(cfg), spec, exclude=exclude, takeover="crash"):
                return fb["agent"]
        return None
    try:
        record["stopped_midway"] = takeover.by_hand(req, record, oc, session, could, ended)
    except Exception as e:  # noqa: BLE001 — a hint only: the run has ended and its result still has to be written
        print(f"ccx: no command to go on with was worked out ({type(e).__name__}: {e})", file=sys.stderr)


def _note_step(req: Request, p: Paths, cwd: Path, run_id: str, oc: Outcome, status: str | None, write_on_the_way) -> None:
    """How it ended, in the task-checkpoint step this run is for."""
    if oc.kind in ("quota", "capacity", "timeout", "user_stopped"):
        args = ["fail", req.task, str(req.step), "--reason", "quota" if oc.kind == "quota" else "error",
                "--note", f"ccx run {run_id}: {oc.kind}; resume with `ccx resume {run_id}`"]
        if oc.retry_after:
            args += ["--retry-after", str(oc.retry_after)]
        write_on_the_way(lambda: learn.checkpoint(p, cwd, *args))
    elif not oc.ok or status in ("blocked", "failed"):
        write_on_the_way(lambda: learn.checkpoint(p, cwd, "fail", req.task, str(req.step), "--reason", "blocked" if
                                                  status == "blocked" else "error", "--note", f"ccx run {run_id}"))
    else:
        write_on_the_way(lambda: learn.checkpoint(
            p, cwd, "note", req.task, f"ccx run {run_id} returned {status}; verify, then `ccx verify {run_id} --ok 1|0`",
            "--step", str(req.step)))


def _learn(p: Paths, record: dict, oc: Outcome, status: str | None, check_passed: bool | None) -> None:
    """Provisional learning: a definite failure, or a success the sub-agent itself checked."""
    # `ccx verify` (the lead's verdict) adds or corrects this later.
    # Review writes the final kind to the record. The earlier worker outcome can still say ok.
    # Keep learning from a definite check failure, never reward an unresolved review.
    checked = check_passed is True and not (not_seen_to_run(record["check"]) or unproven(record["check"])) or (not record.get("check") and
                                        positive_self_report((oc.result or {}).get("verification")))
    verified = check_passed is False or (checked and not record.get("stop_requested")
                                         and not record.get("max_usd")
                                         and review_status(record) in ("passed", "missing", "skipped", "not-independent", "part"))
    if oc.kind not in ("quota", "capacity", "auth", "timeout", "model", "needs_write", "split", "over_budget", "user_stopped",
                       "max_usd", "review_issues", "review_failed", "env", "stale_receipt", "main_moved", "changed_outside") and record.get("kind") not in ("check_broken", BASELINE_FAILED, "no_changes", "no_answer") and (status in ("blocked", "failed") or not oc.ok
                                                        or (status == "done" and verified)):
        try:
            learn.record_outcomes(p, record, final_ok=oc.ok and status == "done" and check_passed is not False)
            record["learned"] = "auto" if (record.get("route") or {}).get("b") is not None else None
        except learn.Busy:
            # #1526: nothing learned; `learned` stays unset, so the lead's `ccx verify` learns it. The sweep only judges
            # runs that ended ok and done: a failed run is learned only when someone gives it a verdict.
            print(f"ccx: run {record.get('run_id')} written, its outcome not learned (routing state busy); "
                  f"`ccx verify {record.get('run_id')} --ok 0|1` learns it", file=sys.stderr)
        except learn.SkillError as e:      # #1565: a bug in the installed skill: the run stands, said
            print(f"ccx: run {record.get('run_id')} written, its outcome not learned: {e}; "
                  f"`ccx verify {record.get('run_id')} --ok 0|1` learns it", file=sys.stderr)
        except Exception:  # noqa: BLE001 — learning is best effort
            pass


def _note_changes(req: Request, p: Paths, cfg: dict, record: dict, prev: dict | None, cwd: Path, run_dir: Path, side,
                  beat: _Beat, checks: Checks, look_at_repo_settings) -> None:
    """What a write run changed, and the folder as it left it."""
    snap = _what_changed(p, record, prev, cwd)
    look_at_repo_settings()              # once more: the check and what it started may have written there
    mark_run_end(run_dir, cwd)           # the tree as this run left it: a resume inherits only if still so
    side.end(record, snap, bool((cfg.get("snapshots") or {}).get("end")))
    record["copies"] = folders.finish(p, run_dir, cwd, bool((cfg.get("snapshots") or {}).get("end")), beat.copied)
    if checks.snapshot is not None:
        # #1054, for `ccx autonomy merge`: the tree the check saw, only if it is still that now, after the review
        record["checked_tree"] = checks.tree if checks.tree and _seen_tree(cwd) == checks.tree else None
    _tests_touched(record, cwd, snap)
    if owed.is_owed(record) or owed.on(cfg):
        owed.keep(p, record, cwd, prev, req)


KEPT_KINDS = (None, "ok", "ok_self_checked")


def _keep_end(req: Request, p: Paths, record: dict, oc: Outcome, status: str | None, cwd: Path, run_dir: Path, watch, review: bool, *,
              checked: bool = False, tree: str | None = None, look=lambda: None, **more) -> None:
    """For a piece of the queue: should ccx be gone from here on, only what follows is left to do (finish_cut_off). `look`: for what
    the check changed of the settings that start programs."""
    if not (str(req.label or "").startswith("q:") and req.mode == "write" and oc.ok and status in ("done", "partial")) or look() or any(
            record.get(k) for k in ("git_held", "repo_settings_not_compared", "disk_full", "also")) or (
            not checked and _left_unchanged(p, record) is True):        # told before the check runs, as in a run that came to its end
        endkept.drop(run_dir)
        return
    was, unseen = dict(record), {}
    _keep_result(was, oc)
    if watch:
        watch.unseen(unseen)
    endkept.write(run_dir, was, req, cwd, tree=tree, review=review, checked=checked, kind=(was.get("kind") if checked else None) or oc.kind,
                  unseen=unseen, how={k: getattr(req, k) for k in ("review", "reviewer", "risk", "check")}, **more)


def finish_cut_off(p: Paths, cfg: dict, rec: dict, kept: dict) -> dict | None:
    """The run `rec` was cut off once its AI had ended (`kept`: endkept.of): write down that it ended, as it would have itself. Its
    check has passed. The review it was due is owed: latereview.pay makes it. None: it is not as it was, so it stays cut off."""
    from .review import due
    from .review_tests import mode as review_mode
    run_id, cwd, was = rec["run_id"], Path(rec["cwd"]), kept["record"]
    run_dir, chk = p.runs / run_id, (was if kept.get("checked") else rec).get("check") or {}
    if was.get("check_cmd") and not chk.get("passed") or review_mode(cfg.get("review") or {}) == "tests":      # no later review writes tests
        return None
    with ledger.verdict_lock(p, run_id):
        now = ledger.load_run(p, run_id)
        if not endkept.of(run_dir, now, look=bool(kept.get("checked"))):       # a check that ran since may have left files
            return None
        rec = {**{k: v for k, v in was.items() if k != "day_part"},      # what closing it settled stays settled
               **{k: now[k] for k in now if k not in was or k in ("day_part", "agent", "model", "effort")},
               **({"check": chk} if chk else {}), "ok": True, "error": None, "kind": kept.get("kind"), "state": "finished",
               "cut_off_after": "check" if kept.get("checked") else "work"}
        rec.pop("current", None)
        prev = ledger.look_record(p.runs / rec["resumed_from"] / "run.json")[0] if rec.get("resumed_from") else None
        both, first = bool((cfg.get("snapshots") or {}).get("end")), snapshots.copies(run_dir)
        snap = _what_changed(p, rec, prev, cwd)
        mark_run_end(run_dir, cwd)
        rec["copies"] = folders.finish(p, run_dir, cwd, both and not first[1], first[0])
        rec["checked_tree"] = (tree := kept.get("checked_tree")) and (tree if _seen_tree(cwd) == tree else None)
        rec.update(kept.get("unseen") or {})   # what was there when it began was only in memory: nobody can say whether it changed
        _tests_touched(rec, cwd, snap)
        req = Request(to=rec["to"], brief="", cwd=Path(kept["asked"]), **kept["how"], **kept["again"])
        begun = review_runs(p, rec)
        if kept.get("review") and (why := "it had begun when ccx was gone" if begun else due(req, p, cfg, rec, cwd)):
            rec["review"] = owed.mark(why, "ccx was gone before its review was over", [], **cost_of(begun, req))
        settle_plain_reply(rec)
        if owed.is_owed(rec) or owed.on(cfg):
            owed.keep(p, rec, cwd, prev, req)
        _write_record(run_dir, rec)
    endkept.drop(run_dir)
    return rec


def review_runs(p: Paths, record: dict) -> list[dict]:
    """The runs of the reviewers that were asked about what the last attempt of this run left. What those of an earlier one cost is in
    `review_dropped`."""
    from datetime import datetime
    run_id, out = record["run_id"], []
    since = datetime.fromisoformat(record["attempts"][-1]["started_at"]).timestamp()
    for name in sorted(os.listdir(p.runs)):
        if name[:15] >= run_id[:15]:
            rec, _ = ledger.look_record(p.runs / name / "run.json")
            out += [rec] if rec and rec.get("label") == f"review:{run_id}" and (rec.get("ts") or 0) >= since else []
    return out


def count_reviews(p: Paths, run_id: str) -> None:
    """ccx was gone again while the review of a run that was cut off (finish_cut_off) was made up for: that one counts, too."""
    note = owed.read(p, run_id)
    with ledger.verdict_lock(p, run_id):
        rec = ledger.load_run(p, run_id)
        if owed.is_owed(rec) and not note.get("parts_done"):        # those are counted from there
            caps = note.get("again") or {}
            rec["review"].update(cost_of(review_runs(p, rec), Request(to=rec["to"], brief="", max_usd=caps.get("max_usd"), max_tokens=caps.get("max_tokens"))))
            ledger.write_record(p.runs / run_id, rec)


def _fix_round(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path, run_dir: Path, side, walking: _Walking,
               git_config: dict | None, look_at_git_config) -> dict:
    """Hand the problems a review found back to the same sub-session once; its fix is reviewed again, against the same task."""
    from .stop import DispatchStopped, HubUnknown
    # the reviewer's own text, up to review.ISSUE_FULL_CHARS an item: its fix and test notes reach the fixer
    # (r5: about 2 in 3 [must] items were cut at 300 characters here); compact / needs_lead keep the short form
    from .review import fix_rereview
    if fix_rereview(cfg.get("review") or {}) == "focus":
        write_end_tree(run_dir, cwd)       # the tree before the fix, so its review can show the fix alone
    try:
        fix = run(side.again(fix_request(req, record, git_config, walking.setup)), p)
    except DispatchStopped as e:
        record |= {"fix_round_not_started": str(e)} if isinstance(e, HubUnknown) else {"stop_requested": True}
        _write_record(run_dir, record)
        return record
    except holds.Held:                 # #1656: nothing started: the review's issues stay the final result
        look_at_git_config()
        _write_record(run_dir, record)
        return record
    except ModelNotAllowed as e:       # #1059: the fix round's first rung is outside security.allowed_models
        # nothing started: like a capped fix round, the review's issues stay the final result (kind review_issues)
        _stopped_by_list(record, {"step": FIX_ROUND_STEP, "agent": req.to,
                                  "wanted": getattr(e, "wanted", None), "why": str(e), "action": "stop"})
        _write_record(run_dir, record)
        return record
    except (NoRungLeft, NotInstalled, diskroom.NotStarted, SessionBusy, alongside.Refused, jobcost.JobSpent, LimitWrong) as e:
        # #1687, today's budget, no space (#1876), or its agent itself is still at work: nothing started, the issues go to the lead
        record["fix_round_not_started"] = str(e)
        _write_record(run_dir, record)
        return record
    return link_fix(p, record, fix)


def _own_agents(perm: list, req: Request, p: Paths, cfg: dict, record: dict, spec: dict, cli: str, to: str, extra: dict | None,
                chome: Path | None, *, foreign: bool, forking: bool) -> None:
    """What the command line says about sub-agents of its own: none, or how many at once and which model. Adds to `perm`."""
    def no_agents(model: str, told: bool) -> list[str]:
        """#1880: what really leaves a Codex run without agents of its own; run.json subagent_tools says whether
        it could (`removed`), or the brief's rule and the spend watchdog are all there is (`told only`, when the
        brief has that rule: `told`), or only the --disable flags were passed (`flags only`: a provider run,
        whose model is mostly not in Codex's catalog). Only when the child reads the same CODEX_HOME as ccx."""
        from .agents.codex import no_subagent_catalog
        child = (extra or {}).get("CODEX_HOME") or os.environ.get("CODEX_HOME")
        same = (Path(child).expanduser() == codex_home() if child
                else chome is not None or not os.environ.get("CCX_AGENT_HOME", "").strip())
        why: list[str] = [] if same else ["the sub-agent reads another CODEX_HOME"]
        args = no_subagent_catalog(model, p.state / "codex-catalogs", why) if same else []
        record["subagent_tools"] = "removed" if args else "told only" if told else "flags only"
        if why:
            record["subagent_tools_why"] = why[0]      # run.json only: what kept the catalog from being used
        return args

    if cli == "codex" and foreign:
        # apps/plugins send every connector's full tool list to the provider's server: ~210k extra input tokens per
        # request with DeepSeek (codex-cli 0.164, measured 2026-10-24: 219k with them, 10k without)
        perm += ["--disable", "apps", "--disable", "plugins"]
        if req.allow_subagents:         # its own sub-agents would ask for OpenAI's models on that server
            perm += ["--disable", "multi_agent", "--disable", "multi_agent_v2"]
            perm += no_agents(spec["model"], told=False)
    if not req.allow_subagents:
        # --no-subagents: no agents of their own. The slim Claude start has no Agent tool anyway.
        if cli == "codex":
            perm += ["--disable", "multi_agent", "--disable", "multi_agent_v2"]   # v2 tools stay in 0.164: see mode_text
            perm += no_agents(spec["model"], told=True)
        elif forking:
            # one flag with one value: how the CLI treats a repeated flag is unverified (#650), and a
            # lost read-mode deny (git --output) would be silent
            add_disallowed(perm, ("Agent",))
    elif cli == "codex" and not foreign:
        # F10/F13: how many at once and which model stay Codex's own choice; ccx narrows them only when the
        # lead gave a number or quota is tight (config keys from the Codex config reference, read 2026-10-24), and
        # names the model whenever security.allowed_models limits Codex.
        # Their tokens are added to this attempt and watched against the cap either way.
        from .tiermodels import ladder
        sp = subagents.plan("codex", spec["model"], req.subagents, learn.known_quota(None, p), ladder(cfg),
                            allowlist.predicate(cfg) if to in allowlist.limits(cfg) else None)
        if req.pinned:
            # its own sub-agents are given the pinned model too, said out loud: without the key Codex picks their
            # model itself, and ccx would not know which (#917, #1205 review item 1)
            sp = {**sp, "model": spec["model"]}
        record.setdefault("subagent_plan", sp)
        if sp["threads"]:
            perm += ["-c", f"agents.max_concurrent_threads_per_session={sp['threads']}"]
        if sp["model"]:
            perm += ["-c", f'agents.default_subagent_model="{sp["model"]}"']


def _claude_read_guards(perm: list, kw: dict, req: Request, cfg: dict, record: dict, run_dir: Path, cwd: Path) -> tuple[bool, bool]:
    """What keeps a read-only Claude run from writing, added to `perm` and `kw`; (the git environment is guarded, no shell)."""
    shell_off = False
    if (cfg.get("claude_subagent") or {}).get("read_deny_write_tools", True):
        deny_write_tools(perm, record)
        if shell_off := "--bare" in perm:
            no_shell(perm, run_dir, cwd)
    else:
        record["read_deny_write_tools"] = "off: [claude_subagent] read_deny_write_tools = false"
    readmcp.deny(perm, cfg)            # #778 (experimental): the user's own MCP deny rules; none, no change
    kw.update(ask_read_guard(cfg, perm, record, run_dir, req.check, shell_off))         # #706
    # #682 / #747: the repo's own git config can name programs that status/diff/log/blame would run; the same
    # switch as the hook turns off the environment entries that outrank it (ccx/readguard.py git_guard_env)
    git_env_on = bool((cfg.get("claude_subagent") or {}).get("read_guard", True))
    record["read_git_env"] = "on" if git_env_on else "off: [claude_subagent] read_guard = false"
    repo_state = repo_settings_state(cfg, perm)
    record["read_repo_settings"] = repo_state
    if repo_state == "ignored":
        kw["repo_settings"] = False    # #719: the repo's .claude/settings*.json (hooks, env, allow rules) stay out
        ok, note = setting_sources_check()
        record["read_repo_settings_verified"] = ok          # #750: new fields; read_repo_settings keeps its values
        record["read_repo_settings_verified_note"] = note
        if not ok and record.get("read_repo_settings_warned") != note:
            record["read_repo_settings_warned"] = note
            print(f"ccx: warning: read mode: repo settings ignored (unverified: {note}); the task repo's "
                  ".claude/settings.json hooks and env and the servers in its .mcp.json may still load in this "
                  "read-only run; update Claude Code or use a repo you trust (see docs/threat-model.md)",
                  file=sys.stderr, flush=True)
    elif (repo_state.startswith("loaded") or "loads the repo's" in repo_state) \
            and record.get("read_repo_settings_warned") != repo_state:
        record["read_repo_settings_warned"] = repo_state
        print(f"ccx: warning: read mode {repo_state}; the task repo's .claude/settings.json hooks and env "
              "run, and the MCP servers in its .mcp.json start when MCP is on, in this read-only run "
              "(see docs/threat-model.md)", file=sys.stderr, flush=True)
    return git_env_on, shell_off


def _handed_over(req: Request, p: Paths, cfg: dict, record: dict, vendor: str | None, cwd: Path, side) -> tuple:
    """(another vendor wrote here before this one, the tree it takes over, what the record says of that border)."""
    # At hand-off, a tree back at the review base carries no earlier contributions. Otherwise compare
    # the next attempt with what it actually inherited, including new files. Unknown counts as written.
    before_handoff, border = None, {}
    vendor_change = req.mode == "write" and any(
        w.vendor != vendor for w in implementation_writers(req, record, cfg))
    if vendor_change and handoff_visible(cwd, HANDOFF_TIMEOUT):
        if _left_unchanged(p, record, timeout=HANDOFF_TIMEOUT, require_content=True) is True:
            record.pop("prior_writers", None)
            record.pop("prior_writer_vendors", None)
            record.pop("writer_history_incomplete", None)
            record["writer_base_reset"] = True  # a later fix still uses the original diff and undo base
            record["writer_base_reset_check"] = BASE_CONTENT_CHECK
            for attempt in record["attempts"]:
                if attempt.get("contributed") is not False:  # keep any earlier full-tree check
                    attempt.update(contributed=False, contribution_check=BASE_CONTENT_CHECK)
        else:
            before_handoff = None if side.at else _handoff_state(cwd)       # it says nothing of the second folder: they all count then
            border = {"handover_tree": before_handoff[1]} if before_handoff else {}
    elif vendor_change and owed.on(cfg):
        border = handover_border(cwd, HANDOFF_TIMEOUT)
    return vendor_change, before_handoff, border


class _Started(NamedTuple):
    """One attempt as it was started: what its usage is read back by."""
    cli: str
    to: str
    foreign: bool              # a provider's model on another vendor's CLI
    model: str
    cwd: Path
    cli_cwd: Path              # where the CLI itself runs
    t0: float
    home: Path | None          # where its sessions are kept
    resume_id: str | None
    prior_total: dict | None   # what a resumed Claude session had counted before it
    seen: dict                 # Codex: each session's running total so far
    kids: dict


class _ReadBack(NamedTuple):
    """What was found of an attempt that ended before its last usage line."""
    recovered: tuple | None    # (usage, Codex's running total), when something was read back
    same_total: dict | None
    partial: bool              # what is known is a lower bound
    first: tuple | None        # the usage and price of the result it went on from
    ended_early: bool


def _read_back(at: _Started, oc: Outcome, so: str, se: str, session: str | None) -> _ReadBack:
    """An attempt that was stopped or broke off: what it spent, from its session file. Changes `oc` too."""
    same_total = None                       # Codex: its session's total, when this attempt added nothing to it
    recovered, short, partial = None, [], oc.usage_unsaid and oc.kind in learn.REFUSED_ON_THE_SPOT
    oc.usage, partial = metering.as_said(oc, partial)
    # #1214: a sub-agent that ended mid-run from outside (killed by the system or another program) failed with no
    # final usage line and no price of its own: read back like a stopped one
    used = any((oc.usage or {}).values())
    # #1616, #1734: one that prints a result and goes on for another turn, or for its own sub-agents (Claude), can end
    # in it: that result's usage is the first turn's.
    # One that ran out of quota (or lost its login or model, #1755) on the way may have done a lot before it (Codex names no usage
    # then); refused at once, nothing is found and it stays at nothing
    refused = oc.kind in ("quota", "capacity", "auth", "model")
    ended_early = oc.kind in ("timeout", "over_budget", "max_usd", "user_stopped") or refused
    later_turn = (used and agents.get(at.cli).turns_after_result and (ended_early or oc.kind == "error")
                  and not livecap.over(at.cli, so))
    first = (dict(oc.usage), oc.cost_usd) if later_turn else None
    lost = oc.kind == "error" and bool(oc.started_at) and (oc.cost_usd is None or later_turn)
    if (ended_early or lost) and (not used or later_turn):
        # killed before its final usage line: read back what it spent (Claude's transcript, Codex's session file)
        sid = oc.session_id or session
        recovered = recover.partial_usage(at.cli, sid, so, at.cwd, since=at.t0, before=at.seen.get(sid), home=at.home, short=short)
        oc.usage, partial = recovered[0] or oc.usage, partial or bool(short)
        if refused and not any(recovered[0].values()):
            same_total, recovered = recovered[1], None
            partial = partial or recover.unread(at.cli, sid, at.t0, at.home)       # it did use something: unknown, not nothing
        # #1214, #818: it reached its session and nothing could be read back: what it spent is unknown, not 0. Not
        # for a failure the CLI itself explained (an API 400 at once): that one spent nothing, as before. What its
        # stream surely shows (Claude's input and cache counts, not the placeholder output) is a known lower bound
        # the caps count; `usage_partial` keeps the attempt's cost unknown (learn.cost_unknown) all the same
        if sid and not refused and not any((oc.usage or {}).values()) and not (lost and _cli_said_why(oc, se)):
            oc.usage = recover.stream_floor(at.cli, so)
            partial = bool(oc.usage)
        if later_turn:
            oc.cost_usd = None                  # the first turn's
            if not (recovered and recovered[0]):        # no transcript to read: what its stream shows is a lower bound
                oc.usage = livecap.at_least(oc.usage, recover.stream_floor(at.cli, so))
                recovered, partial = None, True
    return _ReadBack(recovered, same_total, partial, first, ended_early)


def _used_and_price(at: _Started, back: _ReadBack, oc: Outcome, so: str, session: str | None, blind: list, req: Request,
                    p: Paths) -> tuple:
    """(ccx's own price, Codex's running total, sub-agents that could not be read, a lower bound?) of this attempt alone;
    `oc.usage` and `oc.cost_usd` become its own part, with its sub-agents' in it."""
    cli = at.cli
    recovered, same_total, partial, first, _ = back
    codex_total = None
    if recovered and recovered[0]:
        blind = []                          # the last look, below, says it: with_children
    if recovered and cli == "codex":
        codex_total = recovered[1]          # already this attempt's own usage; remember the running total
        if codex_total and oc.session_id:
            at.seen[oc.session_id] = codex_total
    elif cli == "codex" and (oc.usage or same_total):
        codex_total = same_total or _codex_total(oc.usage)
        if at.resume_id and at.resume_id in at.seen and not same_total:
            oc.usage = _codex_growth(codex_total, at.seen[at.resume_id])
        if oc.session_id:
            at.seen[oc.session_id] = codex_total
            blind = []
            oc.usage = _add_children(oc.usage, oc.session_id, at.t0, at.kids, blind)
    partial = partial or bool(blind and oc.usage)       # what is known counts for the caps, the cost is unknown
    if (at.prior_total and cli == "claude" and oc.usage and oc.cumulative_from and not recovered
            and oc.session_id == at.resume_id):
        from .agents.claude import claude_growth
        grown = claude_growth(oc.usage, oc.cost_usd, at.prior_total, oc.cumulative_from)
        if grown:                  # #817: this attempt's own part of the session's running totals
            oc.usage, oc.cost_usd = grown
    if at.resume_id and oc.own_usage and oc.session_id == at.resume_id and not recovered:
        # #1691: Antigravity's result counts the conversation from its start. A total with no step that says what
        # this process used: unknown, not the total
        partial = partial or any(oc.usage.values()) and not any(oc.own_usage.values())
        oc.usage = oc.own_usage if any(oc.own_usage.values()) else {}
    req_usages = None
    if cli == "claude" and not at.foreign and oc.usage:
        try:                       # a request over the model's long-prompt threshold is priced higher (#759)
            from . import reqstats
            if req.ephemeral and not req.keep_session:       # no transcript is kept: the stream is all there is
                req_usages = reqstats.claude_request_usages(so.splitlines())
            else:                  # #811: the transcript's outputs are final, the stream's are placeholders;
                req_usages = reqstats.priced_requests(so, oc.session_id, at.cli_cwd, at.t0, oc.usage, at.home)     # now: sessions.archive moves the file
        except Exception:  # noqa: BLE001 — only refines the estimate
            req_usages = None
    ae = learn.price_usd(p, at.to, at.model, oc.usage, ts=at.t0, requests=req_usages) if oc.usage else None
    if ae is not None and oc.cumulative_from and not recovered:      # that usage has its own sub-agents' in it
        ae = livecap.with_own_prices(cli, oc.usage, session, at.cli_cwd, at.t0, at.home,
                                     livecap.pricer(p, at.to, at.model, at.t0), req_usages, ae)
    if recovered and recovered[0]:      # its own sub-agents' too, as a normal end has them (#1734)
        missed: list = []
        oc.usage, extra_usd = livecap.with_children(
            cli, oc.usage, session, at.cwd, at.t0, at.home, at.kids,
            livecap.pricer(p, at.to, at.model, at.t0), missed)
        blind, partial = missed, partial or bool(missed)
        ae = None if ae is None else ae + extra_usd
        if missed and first and at.resume_id:      # that result has the whole session: this attempt's part (#817)
            from .agents.claude import claude_growth
            first = claude_growth(*first, at.prior_total, oc.cumulative_from)
        if missed and first:            # a lower bound: not below what its first result said, sub-agents in it
            usd = None if at.foreign else first[1]                   # through a provider: another vendor's prices
            usd = learn.price_usd(p, at.to, at.model, first[0], ts=at.t0) if usd is None else usd
            oc.usage, ae = livecap.at_least(oc.usage, first[0]), None if ae is None else max(ae, usd or 0.0)
    return ae, codex_total, blind, partial


@quota.reading_scope()
@_with_beat
def run(req: Request, p: Paths, beat: threading.Event) -> dict:
    from .stop import DispatchStopped, HubUnknown, dispatch_guard
    cfg = load_config(p)
    parent = req.queue_run or os.environ.get("CCX_PARENT_RUN")
    _before_anything(p, cfg, parent, req.cwd)
    if req.subagents == "off":
        req.allow_subagents = False
    timeout = int(cfg["defaults"].get("timeout_sec", 1800))
    stall_sec = stall_seconds(cfg)

    prev = ledger.load_run(p, req.resume_run) if req.resume_run else None
    _from_branch_fits(req, p, prev)
    not_held = None
    if prev:
        if not req.handover:                 # another agent takes the job over: the one before need not be there
            _agent_is_there(prev, cfg)
        # #1216: held from here, before anything is prepared, until this call returns (_with_beat lets go)
        hold = take_session(p, {**prev, "mode": req.mode} if req.handover else prev, claims=req.explicit_session, not_agent=req.not_agent)
        beat.after.callback(hold)
        not_held = getattr(hold, "not_held", None)   # #1216: this file system takes no lock: the run goes on as before
    req.mcp = readmcp.kept(req, prev)        # a session that had its MCP tools keeps them when it goes on
    cont = bool(prev and req.continued)      # new task, old session: keep the new task's own settings
    from . import takeover_run as takeover
    if prev and req.review_round and not cont:
        req.reviewed_by, req.fix_writer = takeover.reviewers(prev), prev.get("agent")
    # #1215: the run to go on with was cut off before its sub-agent began a session: there is nothing to continue, so a
    # new session gets the task as first given (its brief.md) with these words; without that text, refuse
    next_leg = bool(prev and req.handover and not cont)       # the same job in a conversation of its own (ccx/handover.py)
    restart = bool(prev and not cont and not next_leg and not prev.get("session_id"))
    restart_brief = _restart_brief(p, prev, req.brief, req.restart_task) if restart else None
    follow_up, first_task = _asked_before(req, p, prev) if prev and not (next_leg or restart) else (False, None)   # its agent knows the task
    # what came before is in the request, or no part of it, or the queue's own budget holds for it
    told = bool(req.pipeline or req.review_round or req.side_message or req.queue_run)
    if cont:
        req.to = prev["to"]
        req.cwd = Path(prev["cwd"])
        prev_for_settings = None
    else:
        prev_for_settings = prev
    if prev_for_settings:
        cfg = _settings_before(req, p, cfg, prev, next_leg)

    carried, cfg = (None, cfg) if prev else begun_at_page(p, req, *carried_on(p, req, cfg))
    req.pictures = pictures.gathered(p, req, None if cont else prev or carried or _begun_before(p, req))
    if req.review is None:                 # nothing to inherit from (a fresh run, or a new task in an old session)
        req.review = "auto"
    if req.reviewer and not (req.reviewer_kept or req.review_round):    # refused before a run folder is made; work
        # already under way goes on, and its review says when the one named at the start cannot be asked any more
        from .review import check_reviewer
        check_reviewer(cfg, req)
    if req.pinned:                                  # here, after a resume inherited it
        req.fallback = False
    max_esc = max_escalations(req, cfg)

    check_listed(req, p, cfg)    # #1059: before a run folder or a worktree is made
    check_shell.refuse_unless_every_line_runs(req.check)
    reach = codex_write_reach(cfg) if req.mode == "write" else ""       # a wrong value stops it here too
    jobcost.usual(req, cfg)
    if not told:
        jobcost.take_over(p, req, None if cont else prev or carried)
    check_left(req, p, cfg)      # nor for one that has no budget or quota left
    firstchange.free(req.cwd, req.mode, req.own_folder)    # held until a person has looked (#1656), or agreed that AIs change this project
    require_space(cfg, p, req.cwd)
    on_from = req.resume_run if prev and not cont and not req.side_message else None
    side = alongside.of(p, cfg, req, prev_for_settings, on_from)       # its second folder, and all that is looked at there
    publishing = _until_published(p, req, beat, bool(on_from or carried))
    _use_yes(req, p, cfg, prev, not_held, on_from)

    # ledger.new_run_id makes the folder: two runs started in the same second never share one
    run_id = req.run_id or os.environ.pop("CCX_RUN_ID", None) or ledger.new_run_id(p)
    # A resume gets a new run folder, but the same task. A warm session takes a new task.
    queue_id = req.label[2:] if req.label and req.label.startswith("q:") else None
    previous_task = (prev_for_settings or {}).get("task_id") or (prev_for_settings or {}).get("run_id")
    task_id = queue_id or req.task or previous_task or run_id
    run_dir = p.runs / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    beat.room = room = diskroom.Room(run_dir, *work_dirs(req.cwd))
    if not room.take():             # #1876: before a worktree is made or anything is sent
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(run_dir))
    kept_pictures = pictures.keep(run_dir, req.pictures)

    cwd, base_info = _worktree_start(req, run_id, prev, p)
    beat.side = side
    beat.copied = folders.begin(p, cfg, req, run_dir, cwd, on_from)
    from . import git_pending
    # #766: in a read run ccx's own conflict check gets the read-mode git guard too (same switch as the sub-agent's)
    git_scratch = run_dir if req.mode == "read" and (cfg.get("claude_subagent") or {}).get("read_guard", True) else None
    git_before = git_pending.inspect(cwd, scratch=git_scratch)
    branch = _branch(cwd)                 # #1217: a resume says when the project is on another branch than before
    ctx = _project_context(cwd)
    asked_by = _asked_by()
    private = (bool(asked_by) or req.private or os.environ.get("CCX_NO_NOTES") == "1"
               or (prev or {}).get("shared_notes") == "left out")                 # going on from such a job keeps it
    reviewer = req.caller == REVIEW_CALLER and req.mode == "read"   # ccx's reviewer: reads, runs no tests
    read_watch = readwatch.Watch(cwd, run_dir) if req.mode == "read" and not reviewer else None        # #1228
    mode_text = _mode_text(req, cfg, side, base_info, reviewer)
    # [brief] slim (#428, experimental, default off): see prompts.PROMPT_SLIM. ccx's own reviewer has no builder advice to
    # move out, so for it nothing changes. If guidance.md cannot be written, the run gets the full text as before.
    slim_cfg = slim_brief(cfg)
    fresh = not prev or cont or restart or next_leg      # a new conversation is started (#1215: a restart too)
    slim, guidance_path, guidance_err = slim_cfg and not reviewer and fresh, None, None
    if slim:
        try:
            guidance_path = run_dir / GUIDANCE_FILE
            guidance_path.write_text(guidance_text(), encoding="utf-8")
        except OSError as x:
            slim, guidance_path, guidance_err = False, None, str(x)
    selfcheck, shown_check = _self_check(req, cfg, slim, reviewer)
    switches = subagent_switches(cfg)
    # a fork run keeps the lead's own start on every Claude attempt (the forked session is resumed with the same
    # flags and prompt; its cache is the point): clean's Claude side and its prompt line stay out of it
    clean_claude = switches["clean"] and not req.fork_lead
    if clean_claude and not reviewer:
        selfcheck += CLEAN_LANG
    chome = clean_home(p, run_id) if switches["clean"] else None    # one empty HOME for the whole run's attempts
    asked = req.brief
    if next_leg:                  # from here on its task is the whole job's: its review and whoever comes after read that
        restart_brief, req.brief = handover.texts(p, prev, cwd, asked, since_then(p, prev, report=False), req.restart_task)
    brief = (restart_brief or req.brief).strip()
    fork_turns = None                  # [subagents] fork_turns this --parallel native Codex run went with (B3 M3)
    if req.allow_subagents and req.parallel:
        # F14: the explicit request Codex's own instructions wait for, only on --parallel. No longer added just
        # because the brief lists 3+ items (r5: 40/100 first runs got it, +$0.007-0.024 a run, no wall gain).
        brief += "\n\n" + subagents.PARALLEL
        # [subagents] fork_turns = "none" (B3 item 7, off by default): a Codex sub-agent's own children start without
        # its history. Decided on the agent asked for (a fallback to another vendor keeps the brief as it was)
        # native Codex only: through a provider its own sub-agents are switched off (see the provider flags below)
        if req.to == "codex" and not req.provider and not provider_of(cfg, req.to):
            fork_turns = subagents.fork_turns(cfg)        # recorded for "all" too: M3 compares the two groups
            if fork_turns == "none":
                brief += subagents.FORK_NONE
    shared, shared_meta = "", None
    if fresh and not req.fork_lead and not private and context_share.wanted(req.share_context, cfg, req.mode):
        try:
            shared, shared_meta = context_share.for_run(p, cfg, req.caller, req.lead_session, req.cwd.resolve())
        except Exception as x:  # noqa: BLE001 — background for the sub-agent, never a reason to fail the run
            shared, shared_meta = "", {"source": None, "why": f"error: {x}"}
        if shared:
            (run_dir / "shared-context.md").write_text(shared, encoding="utf-8")
            brief += "\n\n" + shared
    below = _levels(cfg, req)
    # "you are the implementer" only where it is true and the block it refers to is there: a write run with the
    # lead's shared context attached; never ccx's read-only reviewer or a read task
    lead_note = (LEAD_NOTE + (HAND_ON_LEAD if below else "")) if shared and req.mode == "write" and not reviewer else ""
    guidance_line = GUIDANCE_LINE.format(path=guidance_path) if slim else ""
    def make_fresh_prompt(brief=brief):
        return hand_on(PROMPT_SLIM if slim else PROMPT, below).format(
            guidance_line=guidance_line,
            run_id=run_id, caller=req.caller, cwd=cwd, brief=brief,
            mode_text=mode_text, selfcheck=selfcheck, lead_note=lead_note,
            context_line=f"Project context (read first): {ctx}\n" if ctx else "",
            memory_line="" if private else (
                f"User background index (open only if the task needs it): {p.memory_index}\n"
                if p.memory_index.exists() else "") + _brief_notes(p, cfg, req.to, brief, req.cwd.resolve()),
        )
    fresh_prompt = None
    if cont:
        first_prompt = hand_on(CONTINUE_SLIM if slim else CONTINUE, below).format(
            run_id=run_id, caller=req.caller, cwd=cwd, brief=brief, mode_text=mode_text, selfcheck=selfcheck,
            lead_note=lead_note, guidance_line=guidance_line)
    elif prev and not restart and not next_leg:
        first_prompt = _followup_prompt(req, p, prev, run_id, below) + side.warned
    else:
        first_prompt = fresh_prompt = make_fresh_prompt()
    from . import user_words
    words, words_meta = ("", {"source": None, "chars": 0}) if private and not req.user_words_file else \
        user_words.capture(req, cfg, p, run_dir, None if next_leg and req.user_words_file else prev_for_settings)
    walking = _Walking(req, p, cwd, run_id, beat)
    first_prompt = walking.asked(user_words.attach(first_prompt, words))
    if fresh_prompt is not None:
        fresh_prompt = walking.asked(user_words.attach(fresh_prompt, words))
    (run_dir / "prompt.md").write_text(first_prompt, encoding="utf-8")
    _keep_brief(req, run_dir, not prev or restart or cont or next_leg, req.brief if next_leg else restart_brief or req.brief)

    plan, requested, cheap_dispatch, pv_env, before_budget = first_plan(req, p, cfg, max_esc)
    moved = req.session_of not in (None, plan[0]["agent"])      # the one whose session it is may not start now: another begins its own
    late_cap = livecap.late(req.max_usd, plan, {k: v[0] for k, v in pv_env.items()}, timeout / 60, req.max_tokens, daymoney.held(cfg, plan))
    no_price = livecap.unpriced(p, req.max_usd, plan, timeout / 60, req.max_tokens)
    for said in (late_cap, no_price):             # #1616: before anything is spent, too
        if said:
            print(f"ccx: {said['note']}", file=sys.stderr, flush=True)
    if req.route and req.route.get("role_effort_auto"):
        from .roles import effort_receipt
        req.route["role_effort_reason"] = effort_receipt(req.route)
    why_rung = rung_why(req, plan, requested, cheap_dispatch, before_budget)   # after role_effort_reason
    record = {
        "run_id": run_id, "label": req.label, "to": plan[0]["agent"], "caller": req.caller,
        **({"asked_by": asked_by} if asked_by else {}), **({"shared_notes": "left out"} if private else {}),
        **({"parent_run": parent} if parent else {}),
        "task_id": task_id, "dispatch_id": run_id,
        "requested_agent": requested["agent"], "requested_model": requested["model"], **unattended.came(), **unattended.limits(req),
        "agent": None, "model": None, "effort": None,  # populated only after an attempt actually ran
        **_left_out(req, p, cfg, before_budget, plan),
        "caller_vendor": _vendor(req.caller, cfg),
        "tier": plan[0].get("tier", "rung"), "start_tier": req.tier if not req.model else "rung",
        "mode": req.mode, "cwd": str(cwd), **side.first_words(), "session_id": prev.get("session_id") if prev and not next_leg and not moved else None,
        **_given_out_in(p, req, cwd, prev),
        "resumed_from": req.resume_run, "attempts": [], "result": None, "ok": False,
        **({"branch": branch} if branch else {}),
        **({"branch_note": BRANCH_NOTE.format(was=prev["branch"], now=branch)}
           if prev and isinstance(prev.get("branch"), str) and branch and prev["branch"] != branch else {}),
        **({"went_on_from": {"run": req.resume_run, "agent": prev.get("agent") or prev.get("to")}} if next_leg else {}),
        **({"fresh_session": FRESH_NOTE.format(run_id=req.resume_run)} if restart else {}),
        **({"session_not_held": SESSION_NOT_HELD.format(why=not_held)} if prev and not_held else {}),
        "review_round": req.review_round,      # >= 1: a review fix round (`ccx show` follows it; a later resume, 0, not)
        "state": "running", "error": None, "auth_problem": False, "kind": None,
        "route": req.route, "task": req.task, "step": req.step, "learned": None, "ts": time.time(),
        "provider": req.provider, "lead_session": req.lead_session, "continued": cont,
        # [brief] slim (#428): only when switched on, so a run record without the switch is as before. brief_guidance
        # is where the pointer line sent the sub-agent: a run that did not read it can be told from one that had none
        **({"brief_slim": slim, "brief_guidance": str(guidance_path) if guidance_path else None,
            **({"brief_guidance_error": guidance_err} if guidance_err else {})} if slim_cfg else {}),
        "first_rung": plan[0]["rung"],
        # #379: routing's first rung, the first rung that really took the task (set after each attempt), and why
        "planned_first_rung": why_rung["planned_first_rung"], "actual_first_rung": None, "rung_why": why_rung,
        "quota_at_start": quota.at_start(p),
        # prev is None for a fresh run; the finished earlier run for a continued one (+1: a new task in the same
        # session); the run being followed up for a fix round or `ccx resume` (same task: its depth, #1092, now that
        # these rounds carry the lead conversation and find_continuable can pick them); a board message answered in
        # its session (side_message) keeps the depth too (#1105), or find_seat would pick that row and zero the cap
        "continue_depth": (int(prev.get("continue_depth") or 0) + 1) if cont
        else (int(prev.get("continue_depth") or 0) if prev and not next_leg else 0),
        # follow-ups of the same task in a row (ccx resume, review fix rounds, resuming an interrupted run); a
        # continued session (ccx run auto-continue, --seat) or a board message answered in its session is not: 0
        "resume_chain": (int(prev.get("resume_chain", 0)) + 1) if prev and not cont and not req.side_message else 0,
        "forked_from_lead": bool(req.fork_lead), "ephemeral": req.ephemeral,
        **({"session_kept": True} if req.ephemeral and req.keep_session else {}),
        **({"pinned": True, "actual_model": None} if req.pinned else {}),
        "no_fallback": not req.fallback,       # always written: a resume may go to another vendor only when it is false
        **({"stays": req.stays} if req.stays else {}),
        **({"model_named": True} if _model_named(req) else {}),
        **({"pipeline": req.pipeline} if req.pipeline else {}),
        **jobcost.fields(req),
        **({"max_usd_late": late_cap} if late_cap else {}),
        **({"max_usd_no_price": no_price["unpriced"]} if no_price else {}),
        "mode_source": req.mode_source, "mode_why": req.mode_why, "check_cmd": req.check, "risk": req.risk,
        **({"check_not_run": req.check_not_run} if req.check_not_run else {}),
        **({"check_origin": req.check_origin} if req.check or req.check_not_run else {}),
        **({"check_spec": req.check_spec} if req.check_origin == plan_check.PLAN and req.check_spec is not None
           else {}),
        "namecheck_mode": req.namecheck,
        **({"brief_warnings": req.brief_warnings} if req.brief_warnings else {}), **kept_pictures,
        **({"user_task": req.user_task} if req.user_task is not None and
           ((cfg.get("review") or {}).get("mode") == "tests" or
            (cfg.get("review") or {}).get("contract_diag") is True) else {}),
        **({"merge_of": req.merge_of} if req.merge_of else {}),
        # the review the person asked for, which a later resume inherits; a review fix round (forced "on")
        # keeps the setting of the run it fixes
        **({"reviewer": req.reviewer} if req.reviewer else {}),
        **joblimits.saved(req, prev_for_settings),
        "review_mode": ((prev or {}).get("review_mode") or "auto") if req.review_round else req.review,
        "shared_context": shared_meta,
        "user_words": words_meta,
        "mcp_asked": req.mcp or False,         # --mcp, or who asked: a resume of this run keeps its MCP tools
        "subagent_switches": switches,         # [subagent]: what this run's sub-agent loaded (ledger / eval group by it)
        **({"parallel_fork_turns": fork_turns} if fork_turns else {}),
        **base_info,
        # whose run this is, from the first write on, for ccx.nested alone: `ccx_pid` / `pid` come with the sub-agent, and
        # that one write can be refused (Windows). The sweep, `ccx stop` and the others go by those two, as before
        "started_by": {"pid": os.getpid(), "start": proc_start(os.getpid()), "host": socket.gethostname(),
                       "clock": max(CLOCK_BASE_AT_START, clock_base()), **_asked(req)},
    }
    if prev:
        takeover.take_along(record, prev, req.review_round)
    from .archive import start_resumed
    if queue_id:
        # The queue owns the initial run and its review's fix rounds, not a subsequent resume.
        record["queue_dispatch_id"] = (prev.get("queue_dispatch_id", prev["run_id"])
                                       if req.review_round and prev else run_id)

    def publish():
        start_resumed(p, record, lambda: _write_record(run_dir, record))

    of_piece = str(prev.get("label") or "") if prev and not cont else ""
    if of_piece.startswith("q:") and (not queue_id or req.label == of_piece):      # under another label too (#2322); not one of another piece
        from .queue import note_resume
        note_resume(p, req.resume_run, run_id, publish=publish)
    else:
        publish()
    publishing.close()
    beat.record = record
    unknown_hub = None
    # A stop may have scanned the hub during preparation, before this record became visible.
    try:
        dispatch_guard(p, parent)
    except DispatchStopped as e:
        if not (run_dir / "stop.request").exists():
            unknown_hub = str(e) if isinstance(e, HubUnknown) else None
            atomic_json(run_dir / "stop.request", {"ts": time.time(), "who": "ccx", "why": unknown_hub or "what started it was stopped"})

    _start_beat(run_dir, beat)
    prepare.ready(p, record, run_dir)
    board_run({**record, "label": req.label or asked}, "started")      # as the UI shows it: what was asked
    # #1656; there are values in it: never into the record. A read run too: its CLI's settings alone keep it from writing
    git_config = gitconfig.state(cwd) if req.git_config_before is None else req.git_config_before
    if git_config is None:
        record["git_config_not_compared"] = True
    repo_before = repofiles.before(cwd) if req.mode == "write" else None
    main_watch = None                      # from the first start on: a run that starts nothing asks no remote

    def look_at_repo_settings() -> None:
        record.pop("repo_settings_not_compared", None)
        try:
            repofiles.hold_changed(repo_before, cwd, record)
            side.settings(record)
        except (OSError, ValueError, RuntimeError) as e:
            # e.g. the hub cannot be written: never the end of a finished run, but no next attempt starts
            record["repo_settings_not_compared"] = f"{type(e).__name__}: {e}"[:300]
    if req.mode == "write":
        _as_it_was(req, p, cfg, record, prev, cont, cwd, run_dir, side, beat)
    if req.task and req.step:
        learn.checkpoint(p, cwd, "start", req.task, str(req.step), "--agent", plan[0]["agent"])

    def look_at_git_config() -> bool:
        """After anything that could have written it, and before ccx's own next git command there."""
        return side.git(record, gitconfig.settle(git_config, cwd, run_id, record))

    def check_and_look(*args, **kwargs) -> dict:
        try:
            return run_check(*args, **kwargs, watch_git=False)
        finally:
            look_at_git_config()

    def write_on_the_way(write=lambda: _write_record(run_dir, record)):
        """Something the run can do without: a full disk (#1876) does not end it. The next write has the record's news."""
        try:
            return write()
        except OSError as e:
            if not diskroom.is_full(e):
                raise

    def on_session(sid: str) -> None:
        record["session_id"] = sid           # once written, `ccx resume <run_id>` still works after a crash
        showing.arrived(sid)
        write_on_the_way(lambda: _write_record(run_dir, record, registered))       # the first PID write may have been busy or failed
        if req.task and req.step:
            write_on_the_way(lambda: learn.checkpoint(p, cwd, "session", req.task, str(req.step), sid))

    showing = pictures.Showing(record, run_dir, cfg)
    session = record["session_id"]
    seen = _codex_seen(None if next_leg else prev)          # Codex session -> running usage total already counted
    kids = {} if next_leg else dict((prev or {}).get("codex_children") or {})   # child sessions it spawned -> totals counted
    record["codex_children"] = kids
    dispatch_phase = "first"
    oc, early_check, bg_review = None, None, None
    if cheap_dispatch:
        record["dispatch"] = {"cheap_first": True, "first_rung": plan[0]["rung"], "requested_rung": requested["rung"]}
    stop_file = run_dir / "stop.request"         # written by `ccx stop <run_id>`
    checks = Checks(dispatch.check_config(cfg, cheap_dispatch), cwd, run_dir, record, check_and_look,
                    enabled=bool(req.check or str(req.label or "").startswith(("merge:", "eval-merge:"))),
                    stop_file=stop_file, beside=side.before_check,
                    snapshot=_seen_tree if req.mode == "write" and worktree_repo(cwd) is not None else None,
                    reach=(lambda: check_reach.before(checks, cwd, run_snapshot(p, record), second=side.at)) if req.mode == "write" else None,
                    script=(lambda cmd: check_script.before(checks, cmd, cwd, (now := _scripts_before(p, record, prev, cmd, cwd))[0],
                                                            task_text(p, record) or req.brief, second=side.at, earlier=now[1]))
                    if req.mode == "write" and req.check else None)
    want_review = req.mode == "write" and req.review != "off" and not req.ephemeral
    from .review_tests import trigger
    if want_review and req.review == "auto" and trigger(cfg.get("review") or {}) == "off":
        record["review_off"] = True                  # by the settings: nothing waits for a look that nobody wants (assessment.reviews_off)
    fix_round = bool(prev and req.review_round and not cont)
    stays = takeover.stays(req, prev, cfg)
    # who goes on only when nobody else can: the reviewer named, and who reviewed the run resumed or fixed
    spared = req.reviewed_by if fix_round else tuple(dict.fromkeys(
        [*([req.reviewer.split(":", 1)[0]] if req.reviewer else []), *(takeover.reviewers(prev) if follow_up or next_leg else ())]))
    handed = None                        # the entry of the record about a hand-over whose first text is still to be sent
    itself = None                        # that because the agent before it is not over (takeover_run.itself_at_work)
    kept_back = None                     # why the next attempt was not started, when `oc` still is the one before it
    ended, ran = (None, None, record), ""       # the last agent's process: (pid, its start, its run); and which program that was
    quota_move = None                    # how many attempts there were when a quota stop moved the job to another agent
    moving: dict | None = None           # a takeover decided on; written to the record once the new agent starts
    words_before: list[str] = []         # the last words of those that had this job, for the one that goes on

    def next_agent(wide: str) -> tuple[dict | None, dict | None, dict]:
        """(who goes on with this job, what security.allowed_models turned down when that is why nobody does, the agents
        with no model fit for it and why). Nobody who had the job gets it again. wide: "crash" = the agents
        defaults.crash_fallback names, "quota" = those and the ones a quota stop may always switch between, "" = only the latter."""
        fb, unfit, had, stopped_one = None, {}, takeover.tried(record), takeover.held_to(record, spec, first=i == 0)
        for exclude in ([had + spared] if spared else []) + [had]:
            unfit = {}
            fb = fb or _fallback_plan(req, p, cfg, stopped_one, exclude=exclude, takeover=wide, why=unfit)
        if fb and req.mode == "write":
            takeover.note_left(record, ended)
        record["route"] = req.route                     # skill_failed starts one when the run had none
        stopped = (req.allowlist_note or {}).pop("stopped", None)     # #1059: the one to go on is not in the list
        return fb, None if fb else stopped, unfit

    first_task = first_task if follow_up else (restart_brief or req.brief).strip()

    def takeover_prompt(oc: Outcome | None) -> str | None:
        """What an agent that does not know this job is sent: the task as first given plus the relay packet (what changed so far, the last
        check and words; with no outcome, of the run before). None: a follow-up whose first task text is gone; nobody else can go on with it."""
        from . import relaypack
        if not first_task:
            return None
        body = brief if not follow_up else first_task + since_then(p, prev, report=bool(oc) or req.mode != "write")
        if req.mode == "write":
            chk = {**early_check[1], "stale": early_check[0] < len(record["attempts"])} if early_check else None
            pack = relaypack.build(p, record, cwd, task=first_task, check=chk, said=takeover.last_words(oc, words_before),
                                   spent_usd=req.chain_usd + _spent(record)) if oc else relaypack.build(p, prev, cwd, task=first_task)
            if relaypack.worth_telling(pack):
                body += "\n\n" + relaypack.render(pack, with_task=False)
            body += "\n\n" * bool(side.at) + side.so_far()
        body += _asked_now(req.brief, first_task, fix_round) if follow_up else ""
        return walking.asked(user_words.attach(make_fresh_prompt(body), words))

    def anew(oc: Outcome | None) -> str:
        """What a rung without a session to go on in is sent: a follow-up's own text says nothing of the task, a new task's in an open session speaks of that session."""
        return (takeover_prompt(oc) if follow_up else fresh_prompt or walking.asked(user_words.attach(make_fresh_prompt(), words))) or first_prompt
    if moved:
        first_prompt = anew(None)
        (run_dir / "prompt.md").write_text(first_prompt, encoding="utf-8")
    prompt, i, swaps, policy_retried = first_prompt, 0, 0, False
    # #427 [review] skip_when_clean (default off): whether the run is clean needs the check's real result and
    # sensitivity, so the review then waits for the check instead of running beside it. A run that cannot be clean
    # whatever the check says (--review on, a fix round, risk visible / critical, [review] mode = "on") keeps it
    # beside the check
    from .review import skip_when_clean
    rcfg = cfg.get("review") or {}
    could_skip = (skip_when_clean(rcfg) and checks.sensitivity != "off" and req.review == "auto"
                  and not req.review_round and req.risk not in ("visible", "critical") and trigger(rcfg) == "auto")
    defer_review = checks.defer_review or could_skip or bool(walking)       # the reviewer reads how the steps went

    def on_start(pid: int) -> bool | None:
        # what `ccx stop` needs: the child's process tree, and whether this ccx process is still there to close it
        record.update(pid=pid, ccx_pid=os.getpid(), host=socket.gethostname(), child=Path(inv.argv[0]).name)
        # #1045: who those two numbers are now, so a later reader can tell a number another process took over
        for key, who in (("ccx_start", os.getpid()), ("pid_start", pid)):
            start = proc_start(who)
            if start:
                record[key] = start
            else:
                record.pop(key, None)
        return write_on_the_way()       # True: registered, False: already closed, None: busy or full (#1876)

    if req.progress and _progress_wanted():
        threading.Thread(target=_progress, args=(record, beat), daemon=True).start()
    repo_lines: list[str] = []                    # which programs the repository's own settings name, once per line
    mcp_warned = False                            # #778: the MCP warning once per run, not per attempt
    while i < len(plan):
        # #1050, #1340: closed while preparing or between attempts. Start no further sub-agent.
        if (run_dir / "final.lock").exists():
            return _closed_by_another(p, run_id, run_dir)
        if stop_file.exists():                    # stopped between attempts: start nothing more
            oc = Outcome(ok=False, kind="user_stopped", error=unknown_hub or "stopped by `ccx stop`") if not (oc and oc.ok) else oc
            break
        if look_at_git_config():      # #1656: since the last look, a review may have been ended or a quota read
            oc = _git_stop(oc or Outcome(ok=False, kind="error"), record)
            kept_back = gitconfig.said_held(record["git_held"])
            _write_record(run_dir, record)
            break
        if record["attempts"] and _capped(req, record, "attempt"):   # --max-usd: no further attempt, the lead decides
            if not (oc and oc.ok):
                last = (oc.error if oc else None) or ""
                oc = Outcome(ok=False, kind="max_usd", error=("budget cap reached before the next attempt"
                                                              + (f"; the last one: {last}" if last else ""))[:400])
            break
        plan[i:] = careful(req, p, cfg, plan[i:])                # a model swapped in or a fallback on the way, too
        spec = plan[i]
        if why := _not_to_start(req, p, cfg, spec, record):
            # not kind "model" (that asks for a replacement): the last attempt's kind stays, and with none it is "refused"
            oc, kept_back = oc or Outcome(ok=False, kind="refused", error=why), why
            _write_record(run_dir, record)
            break
        told = moving or quota_move == len(record["attempts"]) or oc and oc.kind == "capacity"         # those say it below
        if why := takeover.next_held_back(record, ended, ran, spec["agent"], write=req.mode == "write", told=bool(told)):
            kept_back = itself = why
            _write_record(run_dir, record)
            break
        to = spec["agent"]
        if why := _module_refused(req, to, cwd, cfg, record):      # again: this may be a worktree, or another agent than the one asked for
            oc, kept_back = oc or Outcome(ok=False, kind="refused", error=why), why       # the last attempt's kind stays, as above
            _write_record(run_dir, record)
            break
        cli, extra = pv_env.get(to, (to, {}))       # a provider agent runs on another agent's CLI
        foreign = provider_of(cfg, to) is not None  # ... whether or not it has an env table (#954)
        record.pop("subagent_tools", None)
        record.pop("subagent_tools_why", None)

        cfg_perm = list(cfg["permissions"][cli][req.mode])
        prov_args = [str(x) for x in (provider_of(cfg, to) or {}).get("args") or []]   # e.g. Codex's model provider
        perm = cfg_perm + prov_args
        # #1081: a model argument written by hand in those two settings is a model the check above did not see; when
        # the list limits this agent it is read here too (no list, or this agent not limited: nothing is read)
        hand = allowlist.handwritten(cfg, to, [(f"[permissions].{cli}.{req.mode}", cfg_perm),
                                               (f"[providers].{to}.args", prov_args)], agents.get(cli).model_args)
        if not hand["allowed"]:
            step = f"attempt {len(record['attempts']) + 1} ({spec['rung']})"
            _stopped_by_list(record, {"step": step, "agent": hand["agent"], "wanted": hand["wanted"],
                                      "why": hand["why"], "action": "stop"})
            if oc is None:
                oc = Outcome(ok=False, kind="refused", error=f"{step} {hand['why']}")
            kept_back = f"{step} {hand['why']}"
            _write_record(run_dir, record)
            break
        # what the repository's own settings would start, asked where this attempt runs; the first attempt of a run and
        # one ccx added itself alike, and after an attempt that changed them too
        if record["attempts"]:
            look_at_repo_settings()            # what the check of the attempt before may have written
        held_at, held = side.stopped(cli, cwd, req.mode, _loads_repo_settings(cfg, cli, req.mode, perm))
        held = held or (
            repofiles.Stop("not started: ccx could not record whether this run changed settings that AI tools load from this "
                           f"repository ({record['repo_settings_not_compared']})") if record.get("repo_settings_not_compared") else None)
        if held:
            record["repo_settings_stop"] = {"agent": to, "kind": cli, "why": held.why}
            if words := repofiles.for_the_person(
                    cli, held_at, held, lang.of_task(cfg, prev and not cont and task_text(p, prev) or req.user_task or req.brief),
                    first=not record["attempts"] and not req.review_round):
                record["repo_settings_stop"]["for_the_person"] = words
            if oc is None:
                oc = Outcome(ok=False, kind="refused", error=held.why)
            kept_back = held.why
            _write_record(run_dir, record)
            break
        day, unpaid = _past_plan(p, cfg, spec, record, plan[i + 1:]) or daymoney.start(p, cfg, to, req, record, lambda: _write_record(run_dir, record), plan[i + 1:], _spent(record))
        if (run_dir / "final.lock").exists():       # given up while it waited for that
            return _closed_by_another(p, run_id, run_dir)
        if unpaid and unpaid["skip"] is not None:   # the ladder goes on with an agent this money is not for
            prompt, session, dispatch_phase, i = anew(oc) + still_asked(oc.result), None, "escalation", i + 1 + unpaid["skip"]
            print(f"ccx: {unpaid['why']}; going on with {plan[i]['rung']}", file=sys.stderr, flush=True)
            continue
        # what it spends while it works is read from its session file (ccx/recover.py), which a cap needs
        if req.ephemeral and not req.keep_session and (day or livecap.needs_session(req, cli)):
            req.keep_session = record["session_kept"] = True
        if unpaid:
            kept_back, oc = unpaid["why"], _unpaid_stop(oc, unpaid)
            _write_record(run_dir, record)
            break
        if read_watch:
            read_watch.start()
        if req.mode == "write" and (line := repofiles.notice(cli, cwd)) and line not in repo_lines:
            repo_lines.append(line)
            record["repo_settings_note"] = repo_lines
            print(f"ccx: note: {line}", file=sys.stderr, flush=True)
        run_env = agents.get(cli).run_env
        if cli == "claude" and req.check and "--allowed-tools" in perm:
            # the acceptance command itself must be runnable, whatever its spelling (a full python.exe path is not
            # covered by Bash(python:*); found in the F1 live trial, 2026-10-24)
            k = perm.index("--allowed-tools") + 1
            perm[k] = f"{perm[k]} Bash({req.check})"
            slashed = bash_form(req.check)       # #834: the spelling Git Bash can write; the same command, one more rule
            if slashed != req.check and req.mode != "read":       # read mode is unchanged
                perm[k] += f" Bash({slashed})"
        resume_id = session
        forking = to == "claude" and req.fork_lead and not session and i == 0
        if forking:
            # start from a copy of the lead's own conversation: full context, original lead untouched.
            # No slim flags: the less the prompt differs from the lead's, the more of its cache is reused.
            resume_id = req.fork_lead
            perm += ["--fork-session"]
        elif cli == "claude":
            # clean: the Agent tool's definition only when --parallel asked for sub-agents (B3 item 4)
            perm += claude_slim_flags(cfg, req.mode, readmcp.own(req.mcp), agent_tool=req.allow_subagents and not foreign
                                      and (req.parallel or not clean_claude),
                                      no_skills=bool(spec["lean"] or clean_claude or foreign or not req.allow_subagents))
        if req.ephemeral and not req.keep_session:
            perm += {"claude": ["--no-session-persistence"], "codex": ["--ephemeral"]}.get(cli, [])
        _own_agents(perm, req, p, cfg, record, spec, cli, to, extra, chome, foreign=foreign, forking=forking)
        if cli == "codex" and req.mode != "read":
            perm = _codex_write_args(perm, req.mode, cfg, reach, prov_args, record,
                                     lean=switches["codex_lean_tools"], foreign=foreign, also=side.at,
                                     reads=lambda args: reads_own_config(extra, switches, spec["lean"], args))
        if foreign and cli == "claude":
            # --bare: auth is strictly ANTHROPIC_API_KEY, OAuth and keychain are never read (claude 2.1.309 --help),
            # so the caller's Claude login can't reach the provider's server
            perm += ["--bare"]
        # opt-in ([review] cache_ttl, default off): ccx's one-shot reviewer is never resumed, so a 1-hour cache
        # write (the subscription default for -p runs) is paid for and never read; lead and builder runs untouched
        ttl = str((cfg.get("review") or {}).get("cache_ttl") or "").strip()
        kw = {"cache_ttl": ttl} if (cli == "claude" and not foreign and reviewer and ttl in ("5m", "1h")) else {}
        if cli == "codex":
            kw.update(launch_kw(req.mcp, cfg, extra, switches, record))   # memories, the person's MCP servers off
        if cli == "claude" and clean_claude:
            kw["clean"] = True                 # not in a fork run (see clean_claude)
        if cli == "codex" and req.mode == "read":
            from .agents.codex import has_repo_settings
            if not has_repo_settings(cwd):
                record["read_repo_settings"] = "none"        # started as before
            elif codex_repo_settings_off(cfg):
                kw["repo_settings"] = False    # the repo's .codex/ (MCP servers, hooks, command rules) stays out
                record["read_repo_settings"] = "ignored"
            else:
                record["read_repo_settings"] = "loaded: [codex_subagent] read_ignore_repo_settings = false"
        git_env_on = shell_off = False
        if cli == "claude" and req.mode == "read":
            git_env_on, shell_off = _claude_read_guards(perm, kw, req, cfg, record, run_dir, cwd)
        kw.update(stayin.begin(record, cfg, to, cli, perm, cwd, [p.memory_index, run_dir / GUIDANCE_FILE, *([ctx] if ctx else [])],
                               lambda own: _loads_repo_settings(cfg, cli, req.mode, own) or not setting_sources_check()[0]))
        side.let_in(cli, perm, kw, record)
        if cli == "claude" and req.mode == "write":
            kw.update(ask_main_guard(perm, record, outside.guard(cfg, [cwd, side.at])))
        from .timeouts import deadline_prompt
        sent = _worded_for(prompt, req, cfg, cli, own_cli=not foreign, settings=kw.get("repo_settings"), no_shell=shell_off, slim=slim, reviewer=reviewer)
        sent += showing.attempt(to, None if forking else resume_id, resume_id)
        if sent != prompt and prompt is first_prompt and not record["attempts"]:
            (run_dir / "prompt.md").write_text(user_words.attach(sent, words), encoding="utf-8")
        text = deadline_prompt(user_words.attach(sent, words), cfg, timeout)
        if handed is not None:            # kept to be read later: prompt.md is what the first agent was sent
            handed["prompt"], handed = takeover.keep_prompt(run_dir, text), None
        inv = BUILDERS[cli](model=spec["model"], effort=spec["effort"], perm=perm, cwd=cwd,
                           prompt=text,
                           run_dir=run_dir, resume_id=resume_id, lean=spec["lean"], **kw)
        inv.argv[:] = repofiles.watched(inv.argv, cli, cwd)
        inv.pictures = showing.files
        mcp_warned = readmcp.launched(record, inv, cli, req.mode, cfg, mcp_warned)   # mcp_off, #778 read_mcp_tools
        env = {**extra, **(run_env(req.mode) if run_env else {})}
        if git_env_on:
            from .readguard import git_guard_env, parse_config_parameters
            base = {**os.environ, **env}
            env.update(git_guard_env(base, run_dir))
            # #805: Claude Code's own start-up `git status` (the prompt's git snapshot) is not a Bash call, so neither the
            # hook nor the entries above reach it. Forced to "1" even when the caller set another value: only tightens
            env["CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"] = "1"
            # the caller's `git -c` settings became entries ahead of ours; what could not be read is dropped, said here
            lost = parse_config_parameters(next((v for k, v in base.items() if k.upper() == "GIT_CONFIG_PARAMETERS"),
                                                ""))[1]
            if lost:
                record["read_git_env"] = f"on; dropped {lost} unreadable `git -c` setting(s) of the caller"
        env_report: dict = {}             # #907 / #909: env_withheld (names only) or env_scrub, for this attempt
        child_env = _child_env(cli, run_id, env, provider=foreign, clean_home=chome, cfg=cfg, agent=to,
                               report=env_report, argv=inv.argv)
        login = childenv.codex_login_note(to, child_env, inv.argv) if foreign and cli == "codex" else None
        if login and record.get("provider_login") != login:
            record["provider_login"] = login
            print(f"ccx: note: {login}", file=sys.stderr, flush=True)
        if git_env_on:
            # `git -c` writes GIT_CONFIG_PARAMETERS, which outranks the GIT_CONFIG_COUNT entries above; git_guard_env
            # has turned the caller's settings into entries ahead of ours, so the variable itself must not stay
            for k in [k for k in child_env if k.upper() == "GIT_CONFIG_PARAMETERS"]:
                child_env.pop(k)
        if req.mode == "write":
            main_watch = main_watch or side.watch(cwd, cfg)
            main_watch.env(child_env)
        from .credential_guard import protect
        try:
            guard = protect(cli, inv, cfg, req.cwd, child_env, p.state)
        except ValueError as e:
            record.update(state="finished", ok=False, kind="error", error=f"credential guard configuration: {e}")
            _write_record(run_dir, record)
            raise ValueError(record["error"]) from e
        prior_total = None
        if cli == "claude" and resume_id and not forking:
            # #817: a resumed Claude session reports its whole-session totals; what it had counted before this
            # attempt is read now (never raises, None = keep the reported numbers)
            from . import reqstats
            ch = child_env.get("CLAUDE_CONFIG_DIR")
            prior_total = reqstats.session_total(resume_id, inv.cwd or cwd, Path(ch).expanduser() if ch else None)
        # A run ID is already reserved uniquely. Further launches in that folder need their own suffix.
        if record["attempts"]:
            record["dispatch_id"] = f"{run_id}.{len(record['attempts']) + 1}"
            record.pop("receipt", None)  # the previous attempt's missing echo stays on that attempt
        inv.receipt = {"task_id": task_id, "dispatch_id": record["dispatch_id"]}
        vendor = agents.vendor(to, cfg)
        vendor_change, before_handoff, border = _handed_over(req, p, cfg, record, vendor, cwd, side)
        t0 = time.time()
        # #1635: together, once it is really going to start: a new agent never has the one before's session on its record
        beat.before = record["to"], record.get("session_id"), moving, record.get("takeover")
        record.update(to=to, session_id=session)
        agents.note_proof(record, to)
        # the attempt in flight: if this process dies, `ccx stop` / the sweep turn it into an attempt (ccx/recover.py)
        _starts(record, spec, i == 0, guard, {
            "n": len(record["attempts"]), "agent": to, "vendor": vendor, "cli": cli, "tier": spec.get("tier"),
            "rung": spec["rung"], "model": spec["model"], "effort": spec["effort"], "t0": t0,
            "before": seen.get(resume_id) if cli == "codex" else None, **env_report, **showing.note(True)})
        if vendor_change:
            _write_record(run_dir, record)      # persist the incoming vendor even if ccx dies as it starts
            if (run_dir / "final.lock").exists():       # --abandon during the checks above: that write was left out
                return _closed_by_another(p, run_id, run_dir)
        if moving:
            record["takeover"], moving = moving, None
            _write_record(run_dir, record)
        hb = _Heartbeat(p, cwd, req.task if req.step else None, cli)
        events = _EventLog(run_dir / f"events.{len(record['attempts'])}.log")
        own_home = recover.home_of(cli, child_env, inv.cwd or cwd)
        cap = livecap.for_attempt(
            p, req.max_usd, req.chain_usd + _spent(record), to, cli, spec["model"],
            lambda text, _s=resume_id, _f=forking, _b=seen.get(resume_id): recover.so_far(
                cli, livecap.session_now(record, _s, _f), text, cwd, t0, _b,
                own_home, kids if req.allow_subagents else None), since=t0,
            tokens=(req.max_tokens, req.chain_tokens + _tokens(record)["tokens"]),
            unread=lambda text, _s=resume_id, _f=forking: not livecap.over(cli, text) and recover.unread(
                cli, livecap.session_now(record, _s, _f), t0, own_home), day=day)
        livecap.say_on_the_way(p, req, record, spec, cli, timeout / 60, daymoney.held(cfg, [spec]))
        kids_watch = _spend_watch(p, cfg, cli, spec, record, t0, req.budget_usd, cwd) if req.allow_subagents else None
        watch, watch_every = livecap.together(
            cap, kids_watch,
            float((cfg.get("subagents") or {}).get("watch_every_sec", 20)))

        def on_line(line, _log=events, _cap=cap):
            _log.add(line)
            if _cap:
                _cap.add(line)
        registered = threading.Event()  # each attempt starts with a new child
        try:
            oc, so, se = execute(cli, inv, timeout, child_env, registered=registered,
                                 on_session=on_session, watch=watch, watch_every=watch_every,
                                 on_start=on_start, stop_file=stop_file, stall_sec=stall_sec, on_line=on_line)
        except BaseException as cut:
            # Ctrl+C or a crash in ccx itself (execute has killed the tree): count what was spent, keep it resumable
            hb.close()
            room.give()
            if diskroom.is_full(cut):       # #1876: not an interruption: _full_disk_end closes the run
                if record.get("pid"):       # it was running: what it said is lost. Else the attempt before it stands
                    beat.outcome, beat.unlisted = None, True
                raise
            try:
                look_at_git_config()        # a resume starts from the config as it is then: said now or never
                look_at_repo_settings()
                _write_record(run_dir, record)
                recover.close_dead(p, run_id, "killed", "interrupted",
                                   f"ccx itself was interrupted; continue with `ccx resume {run_id}`", "run")
                snapshots.late(p, run_id)
                board_run(ledger.load_run(p, run_id), "finished")
            except Exception:  # noqa: BLE001 — never hide the original exception
                pass
            raise
        finally:
            hb.close()
            events.close()
        beat.outcome, beat.unlisted = oc, True
        room.give()                       # #1876: what came of it is written now
        git_held = look_at_git_config()
        look_at_repo_settings()           # before anything else starts here
        if (run_dir / "final.lock").exists():     # --abandon: leave the result alone and start no check or review
            return _closed_by_another(p, run_id, run_dir)
        ended, ran = (record.get("pid"), record.get("pid_start"), record), cli       # for what it may have left running (takeover_run)
        record["pid"] = None          # #828: the child is gone; a late `ccx stop` must not kill a pid the OS has reused
        _write_record(run_dir, record)
        dt = round(time.time() - t0, 1)
        settle_read_guard(record, kw, so)
        from .credential_guard import note_denials, observed_denials
        # counts go on `guard` (appended below) and the run totals; an exception before that append leaves totals
        # one attempt ahead of a recovered attempt's copy (rare; recover.close_dead keeps the launch evidence)
        note_denials(record, guard, observed_denials(cli, so, oc.permission_denials) if guard is not None else {})
        from . import capacity
        if oc.receipt is not None:
            # This process owns the worker's stdout. Missing echoes are diagnostic;
            # an explicit contradiction is evidence of a replay.
            if any(oc.receipt.get(k) in (None, "") for k in inv.receipt):
                record["receipt"] = "missing"
            if not receipt_matches(p, record, oc.receipt, run_id):
                record.pop("receipt", None)
                oc.result, oc.ok, oc.kind = None, False, "stale_receipt"
                oc.error = "ignored a receipt with a mismatched task_id or dispatch_id"
        capacity_signal = None
        if oc.kind != "stale_receipt" and not env_failure((oc.result or {}).get("status"), oc.ok, oc.kind, se, oc.error):
            capacity_signal = capacity.signal(cfg, oc, so, se)
        if capacity_signal:
            oc.kind = "capacity"
        at = _Started(cli, to, foreign, spec["model"], cwd, inv.cwd or cwd, t0, own_home, resume_id, prior_total, seen, kids)
        back = _read_back(at, oc, so, se, session)
        n = len(record["attempts"])
        events.finish(so)
        timeout_detail = None
        if oc.kind == "timeout":
            from .timeouts import timeout_context
            timeout_detail = timeout_context(cli, so, run_snapshot(p, record))
        if cli == "claude" and not foreign and "rate_limit_event" in so:
            try:                       # Claude's quota windows only show up here: keep them for pacing
                quota.save_claude(p, quota.rate_limit_events(so))
            except Exception:  # noqa: BLE001
                pass
        if se:
            diskroom.write_end(run_dir / f"stderr.{n}.log", se)
        session = oc.session_id or session
        blind = getattr(kids_watch, "blind", [])     # its own sub-agents' sessions whose usage cannot be read (#1564)
        ae, codex_total, blind, partial = _used_and_price(at, back, oc, so, session, blind, req, p)
        record["attempts"].append({
            "dispatch_id": record["dispatch_id"],
            **({"receipt": record["receipt"]} if "receipt" in record else {}),
            **({"credential_guard": guard} if guard is not None else {}), **env_report, **showing.note(bool(oc.started_at)),
            **({"dispatch_phase": dispatch_phase} if cheap_dispatch else {}),
            "agent": to, "vendor": vendor, "tier": spec.get("tier"), "rung": spec["rung"], "model": spec["model"],
            "effort": spec["effort"], "ok": oc.ok, "kind": oc.kind, "seconds": dt, "usage": oc.usage,
            **({"timeout_context": timeout_detail} if timeout_detail is not None else {}),
            **oc.how_it_went(),
            # through a provider the CLI still prices with its own vendor's table: only ccx's price is right
            "cost_usd": None if foreign else oc.cost_usd, "ae_usd": round(ae, 6) if ae is not None else None,
            "error": oc.error, "auth_problem": oc.auth_problem, "retry_after": oc.retry_after, **({"login_refused": time.time()} if takeover.refused_login(oc) else {}),
            "session_id": oc.session_id, "substituted_for": spec.get("substituted_for"),
            **({"recovered": True} if back.recovered and oc.usage else {}),
            **({"usage_partial": True} if partial else {}),
            **({"subagents_unread": {"n": len(blind), "note": livecap.blind_note(len(blind))}} if blind else {}),
            **({"permission_denials": oc.permission_denials} if oc.permission_denials is not None else {}),
            **({"codex_total": codex_total} if codex_total else {})})
        beat.unlisted = False
        daymoney.give(record)
        if req.mode == "write":
            if not oc.started_at:
                record["attempts"][-1]["contributed"] = False
            elif (before_handoff and handoff_visible(cwd, HANDOFF_TIMEOUT)
                  and _handoff_state(cwd) == before_handoff):
                record["attempts"][-1].update(contributed=False, contribution_check=HANDOFF_CONTENT_CHECK)
        elif read_watch and oc.started_at and (meanwhile := read_watch.stop()):
            record["changed_meanwhile"] = meanwhile
        if capacity_signal:
            record["attempts"][-1]["capacity_stop"] = capacity_signal
        if req.pinned:
            from . import actual_model
            record["actual_model"] = record["attempts"][-1]["actual_model"] = actual_model.read(
                cli, so, session, t0, bool(resume_id), child_env)
        try:                           # how many requests, how big each one's input (ccx/reqstats.py): display only
            from . import reqstats
            record["attempts"][-1].update(reqstats.measure(cli, so, oc.session_id or session, t0, not resume_id,
                                                           inv.cwd or cwd, own_home))
        except Exception:  # noqa: BLE001 — a ruler, never a reason to fail the run
            pass
        if oc.started_at and owed.on(cfg):          # who wrote which part, for a review of the parts (ccx/owed.py)
            record["attempts"][-1].update(border)
        record["session_id"] = session
        record["tier"] = spec.get("tier", "rung")
        record.update(agent=to, model=spec["model"], effort=spec["effort"])
        record["actual_first_rung"] = actual_first_rung(record["attempts"])
        if oc.kind == "max_usd":                 # #1616: stopped while it worked; what follows is the lead's to decide
            record["max_usd"] = jobcost.stopped_at(cap.hit, req, record)
        _write_record(run_dir, record)
        if git_held:
            oc = _git_stop(oc, record)
            _write_record(run_dir, record)
            break
        if not room.take():
            if (oc.ok and (oc.result or {}).get("status") == "done"
                    and not (req.check or want_review or cheap_dispatch or req.mode == "write")):
                record["disk_full"] = diskroom.FULL        # nothing was to follow: the answer stands
            else:                         # no check, review or next attempt
                oc = _disk_stop(oc, record, diskroom.FULL)
            _write_record(run_dir, record)
            break
        if oc.kind in ("stale_receipt", "max_usd"):
            break
        if oc.kind == "quota":
            try:                       # H2: what made this a quota stop, kept to check the call later
                evidence = quota.stop_evidence(cli, so, se, oc.error)
                record["attempts"][-1]["quota_stop"] = evidence
                record["quota_stop"] = {"agent": to, "resets_at": oc.retry_after, **evidence}
                quota.log_stop(p, run_id, record["attempts"][-1], evidence)
            except Exception:  # noqa: BLE001 — evidence is best effort
                pass
        status = (oc.result or {}).get("status")

        if status == "blocked" and ((oc.result or {}).get("summary") or "").lstrip().upper().startswith("SPLIT"):
            # a proposal to split (ccx queue): the lead's queue takes the parts; no escalation, nothing to learn
            oc.kind = "split"
            record["attempts"][-1]["kind"] = "split"
            break
        if req.mode == "read" and status == "blocked" and                 ((oc.result or {}).get("summary") or "").lstrip().upper().startswith(NEEDS_WRITE):
            # not a lack of ability: a stronger read-only model can't do it either. Back to the lead.
            oc.kind = "needs_write"
            record["attempts"][-1]["kind"] = "needs_write"
            break
        env_why = env_failure(status, oc.ok, oc.kind, se, oc.error)   # the CLI's own lines, never the task summary
        if env_why:
            # the machine, not the model: a stronger model meets the same wall (2026-10-29 walkthrough: T1 -> T2,
            # 29x the price, 265 s, nothing read). No climb, no retry, no fallback: back to the person with a fix
            oc.kind = "env"
            record["attempts"][-1]["kind"] = "env"
            record["env_error"] = env_why
            break
        if _offline_stop(oc, record, cfg, None if foreign else cli, child_env, se, so):
            break
        rejected = _policy_rejections(se) if status == "blocked" else []
        if rejected:
            # the sandbox, not the model, stopped it: says nothing about ability, and a stronger model won't help
            record["attempts"][-1]["kind"] = "policy"
            _write_record(run_dir, record)
            if not policy_retried and session and not _enough(req, record):
                policy_retried = True
                prompt = POLICY_RETRY.format(run_id=run_id, rejected="\n".join(rejected))
                continue                          # same rung, same session
        wanted = readmcp.go_on(record, oc.result, status, back.ended_early or stop_file.exists(), spec["rung"], _enough(req, record))
        if wanted:                            # a server it went without: once a run, the same rung with them on
            _write_record(run_dir, record)
            prompt = MCP_RETRY.format(run_id=run_id, servers=", ".join(wanted)) if session else anew(oc)
            continue                          # same rung, in its session when it has one
        if oc.kind == "capacity":
            remaining, envs, unfit, wide = [], None, {}, "quota" if takeover.enabled(cfg) else ""
            next_prompt, away = None, to != record["attempts"][0]["agent"]         # away: from the session a resume goes on in
            if not prev or cont or next_leg or away and not stays:
                remaining, envs = capacity.next_plan(req, p, cfg, plan, i, record["attempts"], lambda: next_agent(wide), unfit)
                remaining = careful(req, p, cfg, remaining)
            else:
                unfit[""] = away and stays or "a resumed run stays with its agent when a model is at capacity"
            stopped = (req.allowlist_note or {}).pop("stopped", None)     # #1059: the target is not in the list
            if stopped and not remaining:
                _stopped_by_list(record, {**stopped, "step": f"the capacity switch from {spec['rung']}"})
                unfit[stopped["agent"]] = f"{stopped['wanted']} is not in security.allowed_models"
            if remaining and (follow_up or remaining[0]["agent"] != to) and not look_at_git_config():      # held: the loop says so
                next_prompt = takeover_prompt(oc)
                remaining = remaining if next_prompt else []
            target = remaining[0]["rung"] if remaining else None
            record["route"] = req.route             # as after a model swap below
            record.setdefault("capacity_recovery", []).append({
                "from": spec["rung"], "to": target, "reason": "model_at_capacity",
                "action": "switch" if target else "stop",
                **({} if target else takeover.crowded(p, record, unfit.pop("", None) or stays or takeover.why_not(
                    p, cfg, to, tried=takeover.tried(record), unfit=unfit, takeover=wide))),
                **capacity.transition(spec, remaining[0] if remaining else None, cfg)})
            _write_record(run_dir, record)
            if not remaining:
                break
            if envs:
                pv_env.update(envs)
            plan = plan[:i + 1] + remaining
            if next_prompt:
                first_prompt = next_prompt
            fresh_prompt = next_prompt or fresh_prompt or walking.asked(user_words.attach(make_fresh_prompt(), words))
            prompt, session, dispatch_phase = fresh_prompt, None, "recovery"
            i += 1
            continue
        if oc.kind == "quota":
            wide = "quota" if takeover.enabled(cfg) else ""
            fb, listed, unfit = (None, None, {}) if stays else next_agent(wide)
            if look_at_git_config():        # asking for the others' quota took a while
                why = gitconfig.said_held(record["git_held"])
                record["quota_no_switch"] = {"from": to, "why": why, "message": f"{to} 限额已停，没有改派（{why}）"}
                _write_record(run_dir, record)
                break
            next_prompt = takeover_prompt(oc) if fb else None
            if listed:
                _stopped_by_list(record, {**listed, "step": f"the quota fallback from {spec['rung']}"})
            if not next_prompt:         # said, not only "stopped on its quota" (#1199)
                # its own key: quota_fallback means it did switch (daily stats count it so)
                record["quota_no_switch"] = takeover.nobody_left(p, record, stays or takeover.why_not(
                    p, cfg, to, listed=listed, no_task=bool(fb), tried=takeover.tried(record), unfit=unfit, takeover=wide))
                _write_record(run_dir, record)
            else:
                reset, before = takeover.resets_at(p, to, oc.retry_after), record.get("quota_fallback")
                record["quota_fallback"] = {"from": to, "to": fb["agent"], "resets_at": reset, **({"before": before} if before else {}),
                    "message": (f"因 {to} 限额改派 {fb['agent']}，重置时间 {quota.reset_text(reset)}"
                                f"（{to} -> {fb['agent']}）")}
                handed, quota_move = record["quota_fallback"], len(record["attempts"])
                plan = plan[:i + 1] + [fb]
                dispatch_phase = "recovery"
                # fresh session on the other agent, told how far it got; also what a later fresh start is sent
                prompt = first_prompt = fresh_prompt = next_prompt
                session = None
                i += 1
                continue
        if oc.kind == "quota" and cli == "codex" and to == "codex" and not foreign                 and not req.ephemeral and req.caller != "ccx-review":
            try:                       # #525: no fallback took it, so keep a relay packet for `ccx relay continue`
                from . import relay
                notice = relay.capture_from_run(cwd, "codex", oc.session_id or session or "", so,
                                                req.user_task or req.brief, cfg)
                if notice:
                    record["relay"] = notice
                    _write_record(run_dir, record)
            except Exception:  # noqa: BLE001
                pass
        if oc.kind == "model" and swaps < 2:
            # this account can't use the model: remember it, move to the cheapest usable model at least as able.
            # Fresh session (the failed one holds nothing), and drop later rungs on the same model.
            over = None
            try:
                try:
                    learn.mark_unavailable(p, to, spec["model"])
                except learn.SkillError as e:       # #1565: the swap below needs no mark; the next run asks again
                    skill_failed(req, e)
                except learn.Busy as e:     # #1526: the swap below needs no mark; only the next run asks again
                    print(f"ccx: {to}:{spec['model']} not remembered as unavailable ({e})", file=sys.stderr)
                listed = allowlist.predicate(cfg)
                new = swap_no_weaker(p, cfg, spec, listed, lambda e: skill_failed(req, e)) if spec.get("floor") else None
                sub = None if req.pinned or spec.get("floor") else learn.substitute(
                    p, to, spec["model"], spec["effort"], failed=lambda e: skill_failed(req, e),
                    allow=None if listed is None else (lambda m, _to=to: listed(_to, m)))
                if sub is None and listed is not None and not req.pinned and not spec.get("floor"):
                    # #1059: say so when the list is what left nothing to swap in (the swap without it would exist)
                    unlimited = learn.substitute(p, to, spec["model"], spec["effort"], failed=lambda e: skill_failed(req, e))
                    v = allowlist.verdict(cfg, to, unlimited[0]) if unlimited else {"allowed": True}
                    if not v["allowed"]:
                        _stopped_by_list(record, {
                            "step": f"the replacement for {spec['rung']} (not available on this account)",
                            "agent": to, "wanted": unlimited[0], "action": "stop",
                            "why": f"would be swapped in as {to}:{unlimited[0]}, which is not in "
                                   f"security.allowed_models ({to} allows: {', '.join(v['allowed_models'])}); not started"})
                if sub or new:         # an agent paid per token: today's cap, and a price to count it with
                    try:
                        _within_budget(p, cfg, [{"agent": to, "model": sub[0] if sub else new["model"]}])
                    except ValueError as e:
                        over = (f"{to}:{spec['model']} is not available on this account, and ccx did not swap in "
                                f"{sub[0] if sub else new['model']}: {e}. CLI said: {(oc.error or '')[:400]}")
                        sub = new = None
            except Exception:  # noqa: BLE001
                sub = new = None
            record["route"] = req.route             # skill_failed starts one when the run had none
            if sub:
                new = {**_rung_spec(f"{to}:{sub[0]}:{sub[1]}"), "substituted_for": spec["rung"],
                       **{k: spec[k] for k in ("tier", "instead_of") if spec.get(k)}}
            if new:
                swaps += 1
                plan = plan[:i + 1] + [new] + [x for x in plan[i + 1:] if x["model"] != spec["model"]]
                dispatch_phase = "recovery"
                prompt, session = anew(oc), session if follow_up and not first_task else None
                i += 1
                continue
            if over:
                why = over
            elif spec.get("floor"):    # it took over from a stronger model than any that is left: stop, and say so
                why = (f"{to} went on for {spec.get('instead_of')}, but this account cannot use {spec['model']}, and no other "
                       f"model of {to} that may be used is known to be as able ({(oc.error or '')[:200]})")
            else:
                why = learn.unrated_refusal(p, to, spec["model"], oc.error, pinned=req.pinned, ask=req.label == "ask")
            if why:                    # #841: no swap for a model ccx knows nothing about; say so, the CLI's words kept
                oc = Outcome(**{**oc.__dict__, "error": why})
                record["attempts"][-1]["error"] = record["model_refusal"] = oc.error
                _write_record(run_dir, record)
        if req.check and not (cheap_dispatch or walking or checks.reach or checks.sensitivity != "off" or req.namecheck == "fail"
                              or oc.ok and _its_script_too(req, p, record, prev, cwd)):
            _keep_end(req, p, record, oc, status, cwd, run_dir, main_watch, want_review)          # the check alone would be left to do
        if (req.check and (oc.ok and status in ("done", "partial") or
                          cheap_dispatch and status in ("blocked", "failed"))
                and i + 1 < len(plan) and not oc.auth_problem and not _for_the_person(req, oc)):
            # "done" but ccx's own run of the check fails: that is a failure too, so climb while a rung is left.
            # Before, only blocked/failed escalated, and a cheap model that wrongly said done stopped there
            # (needed once tradeoff = save picks cheap models first, 2026-10-25)
            if want_review and not defer_review and not stop_file.exists():
                bg_review = beat.review = _start_review(req, p, cfg, record, cwd, run_dir, oc.result, None if cont else prev)
            # did this attempt change anything: told before the check runs, so files the check writes don't count
            left = _left_unchanged(p, record) if req.mode == "write" else None
            focused = focused_retry(cfg)
            chk_started = wall_now()
            chk = (_namecheck(req, p, cfg, record, cwd)         # mode fail + a hit: the command is not run
                   or checks(req.check, **({"tail_chars": CHECK_TAIL_CHARS} if focused else {})))
            _time_check(record["attempts"][-1], chk, chk_started)
            early_check = (len(record["attempts"]), chk, left)
            # #828: `ccx stop` ended the check: no verdict, so no retry, no next rung. Nor when the check changed git's
            # settings (#1656)
            if chk.get("stopped") or record.get("git_held"):
                break
            if not chk["passed"] and not room.again():      # #1876: it may have failed for that: no verdict on the work
                record["check"], oc = chk, _disk_stop(oc, record, diskroom.FULL)
                _write_record(run_dir, record)
                break
            insensitive_retry = (dispatch.sensitivity_retry(cfg, chk, cheap_dispatch, dispatch_phase)
                                 and spec["rung"] != requested["rung"])
            if (dispatch.unverified(cfg, chk, cheap_dispatch, dispatch_phase) and spec["rung"] != requested["rung"]
                    and not _enough(req, record) and not _self_checked_now(p, record, cwd, chk)):
                if bg_review is not None:
                    _finish_review(bg_review, record, p, keep=False)
                    bg_review = None
                record["attempts"][-1]["check_sensitivity"] = "insensitive"
                record["attempts"][-1]["kind"] = "check_unverified"  # check passed, but did not verify the change
                _write_record(run_dir, record)
                summary = dispatch.sensitivity_prompt(chk)
                if plan[i + 1]["agent"] == to and session:
                    prompt = ESCALATE.format(run_id=run_id, status="unverified_check",
                                             summary=summary)
                else:
                    prompt, session = first_prompt + "\n" + summary, None
                dispatch_phase = "escalation"
                i += 1
                continue
            if (not chk["passed"] and not chk.get("broken") and not _enough(req, record) and (not only_baseline(chk) or insensitive_retry)
                    and (not cheap_dispatch or dispatch.may_escalate(
                        chk, _self_checked_now(p, record, cwd, chk), insensitive=insensitive_retry))):
                if bg_review is not None:
                    _finish_review(bg_review, record, p, keep=False)
                    bg_review = None
                record["attempts"][-1]["kind"] = "check_failed"
                record["attempts"][-1]["check_seconds"] = chk.get("seconds")   # record["check"] keeps only the last
                if chk.get("reason"):           # "namecheck": mode fail stood in for the command, which did not run
                    record["attempts"][-1]["check_reason"] = chk["reason"]
                _write_record(run_dir, record)
                what, output = checkerrors.said(chk, CHECK_TAIL_CHARS if focused else 400)
                # #856: the retry shows the check in the spelling the first prompt used (shown_check is req.check unless a
                # Claude write run on Windows was shown the slash form); Codex and a check that is not req.check keep theirs
                shown = (shown_check if chk["cmd"] == req.check and (cli == "claude" or shown_check != req.check)
                         else chk["cmd"])
                summary = f"you said done, but `{shown}` failed (exit {chk['exit']}). {what}:\n{output}"
                nxt = plan[i + 1]
                if insensitive_retry and only_baseline(chk):
                    summary = dispatch.sensitivity_prompt(chk)
                    if nxt["agent"] == to and session:
                        prompt = ESCALATE.format(run_id=run_id, status="check_failed", summary=summary)
                    else:
                        prompt, session = first_prompt + "\n" + summary, None
                elif nxt["agent"] == to and session and focused and agents.get(cli).can_resume:
                    # [defaults] focused_retry: the same session, told what failed (~2000 characters of the check's
                    # output) and to fix only that; the ladder itself is unchanged (still the next rung)
                    same = (nxt["model"], nxt["effort"]) == (spec["model"], spec["effort"])
                    prompt = CHECK_RETRY.format(run_id=run_id, cmd=shown, exit=chk["exit"], what=what,
                                                tail=output,
                                                model_line=CHECK_RETRY_SAME if same else CHECK_RETRY_STRONGER)
                    record["attempts"][-1]["retry"] = "focused"
                    _write_record(run_dir, record)
                elif nxt["agent"] == to and session:
                    prompt = ESCALATE.format(run_id=run_id, status="check_failed", summary=summary)
                else:
                    prompt, session = anew(oc) + ("\n" + chk["retry_tail"] if chk.get("new_failures") else ""), None
                prompt += still_asked(oc.result)
                dispatch_phase = "escalation"
                i += 1
                continue
            if (chk["passed"] and req.mode == "write" and left is not True and not _enough(req, record)
                    and (cheap_dispatch or on_self_checked(cfg) == "rung")
                    and not any(a.get("kind") == SELF_CHECKED for a in record["attempts"][:-1])
                    and _self_checked_now(p, record, cwd, chk, independent=cheap_dispatch)):
                # P0-8, [escalate] on_self_checked = "rung": it passed only on tests this attempt wrote or changed,
                # which is no evidence: one rung up, told to hold the code against the task text, not its own tests.
                # Once per run: its tests stay in the chain's diff, so every later rung would match too
                if bg_review is not None:
                    _finish_review(bg_review, record, p, keep=False)
                    bg_review = None
                record["attempts"][-1]["kind"] = SELF_CHECKED
                _write_record(run_dir, record)
                if plan[i + 1]["agent"] == to and session:
                    prompt = ESCALATE.format(run_id=run_id, status=SELF_CHECKED, summary=SELF_CHECKED_RETRY)
                else:
                    prompt, session = anew(oc), None
                dispatch_phase = "escalation"
                i += 1
                continue
        beside = takeover.not_over(oc, ended, cfg) if takeover.fell_silent(oc) and not stop_file.exists() else None
        stuck = not beside and _stuck(req, oc, status, cheap_dispatch) and not _enough(req, record)
        if stuck and i + 1 < len(plan) and plan[i + 1]["agent"] == to and (session or cheap_dispatch) and not oc.auth_problem:
            prompt = (ESCALATE.format(run_id=run_id, status=status or "error",
                                     summary=((oc.result or {}).get("summary") or oc.error or "")[:400])
                      if session else anew(oc)) + still_asked(oc.result)
            dispatch_phase = "escalation"
            i += 1
            continue
        if stuck and i + 1 < len(plan) and plan[i + 1]["agent"] != to and not oc.auth_problem:
            # the ladder goes on on another agent (e.g. DeepSeek -> Claude): its own fresh session, the same task
            prompt, session = anew(oc) + still_asked(oc.result), None
            dispatch_phase = "escalation"
            i += 1
            continue
        wide = None if stop_file.exists() or _enough(req, record) else takeover.way_on(cfg, to, oc, req.ephemeral)
        if wide is not None or beside and cheap_dispatch and i + 1 < len(plan) and not _enough(req, record):      # no result and no rung of its own left: another vendor's agent goes on from the files as they are
            note = {"from": to, "to": None, "why": (oc.error or "ended without a result")[:200], **takeover.stopped_as(oc)}
            stay = "; ".join(filter(None, (stays, beside)))
            left = None if stay or takeover.fell_silent(oc) else takeover.still_running(*ended)
            fb, listed, unfit = (None, None, {}) if left or stay else next_agent(wide)
            held = look_at_git_config()     # the wait above took a while, too
            next_prompt = takeover_prompt(oc) if fb and not held else None
            if next_prompt:
                moving = {**note, "to": fb["agent"], **({"chosen": fb["why"]} if fb.get("why") else {})}
                handed = moving
                plan = plan[:i + 1] + [fb]
                dispatch_phase = "recovery"
                prompt = first_prompt = fresh_prompt = next_prompt
                session = None
                i += 1
                continue
            if listed:
                _stopped_by_list(record, {**listed, "step": f"the takeover from {spec['rung']}"})
            if held:
                oc, stay = _git_stop(oc, record), gitconfig.said_held(record["git_held"])
                if left or beside:      # it may be what changed them, and may do so again after the person has looked
                    stay = f"{beside or takeover.why_not(p, cfg, to, left=left)}; {stay}"
            not_switched = "nobody took over: " + (stay or takeover.why_not(
                p, cfg, to, left=left, listed=listed, no_task=bool(fb), tried=takeover.tried(record), unfit=unfit, takeover=wide))
            takeover.nobody_went_on(record, {**note, "not_switched": not_switched})
            _write_record(run_dir, record)
        break

    if (takeover.stopped_midway(oc) and not moving and not req.ephemeral and not stop_file.exists() and not record.get("git_held")
            and not (run_dir / "final.lock").exists()):
        _say_how_to_go_on(req, p, cfg, record, oc, spec, session, spared, ended)
    agent_over = False  # an incomplete look can also leave agent_running empty
    if oc and record["attempts"] and not itself:     # for who goes on with the job in another run: they look again, so no wait here
        agent_over = takeover.itself_at_work(record, ended, ran, wait=0, closing=True) is None and ended[0] is not None
        if record.get("agent_running"):              # the checks and reviews below may take long, and be cut off
            _write_record(run_dir, record)
    kept_back = kept_back or (oc.error if oc else None) or "stopped before it started"
    takeover.crowd_not_left(record, kept_back)
    readmcp.not_gone_on(record)
    if moving:                           # decided, but a stop, the spending cap or the model list came first
        takeover.nobody_went_on(record, {**moving, "not_switched": f"nobody took over: {kept_back}"[:300]})
        _write_record(run_dir, record)
    if quota_move == len(record["attempts"]):      # the same after a quota stop: the other agent never started
        _nobody_went_on(record, kept_back)
        _write_record(run_dir, record)
    if fix_round and (void := takeover.review_void(record, req, cfg)):
        record["review_void"] = void
    if (run_dir / "final.lock").exists():     # --abandon can land during the last attempt's checks
        if bg_review is not None:
            _finish_review(bg_review, record, p, keep=False)
        return _closed_by_another(p, run_id, run_dir)
    status = (oc.result or {}).get("status")
    if record.get("parallel_fork_turns") and any(a.get("agent") != "codex" for a in record["attempts"]):
        record["parallel_fork_turns_moved"] = True    # it went on another agent: no spawn_agent there (M3 drops it)
    _keep_result(record, oc)
    record.update(ok=oc.ok, error=None if oc.ok else oc.error,
                  auth_problem=oc.auth_problem, kind=oc.kind,
                  state="stopped" if oc.kind == "user_stopped" else "finished")
    if oc.kind == "timeout" and record["attempts"]:
        record["timeout_context"] = record["attempts"][-1]["timeout_context"]
        if oc.stalled:
            record["stalled"] = True
    if stop_file.exists():
        record["stop_requested"] = True
    note_paid(p, cfg, record)
    check_passed = None
    # a write run that says done/partial but left the tree as it found it (no edit, no new file, no commit of its
    # own): measured before ccx's check runs on this attempt (the in-loop check's own measure when it ran there),
    # so files the check writes do not count as the builder's. Files an earlier attempt's failed check left that
    # are not .gitignore'd do count: then no label (the safe side)
    same = early_check and early_check[0] == len(record["attempts"])
    no_change = (req.mode == "write" and oc.ok and status in ("done", "partial")
                 and (early_check[2] if same else _left_unchanged(p, record)) is True)
    want_review = want_review and oc.ok and status in ("done", "partial")
    if bg_review is not None and not (want_review and early_check and early_check[0] == len(record["attempts"])):
        _finish_review(bg_review, record, p, keep=False)         # not this attempt's (cannot happen; be safe)
        bg_review = None
    nc_fail = _namecheck(req, p, cfg, record, cwd)      # always: an earlier rung's hits are stale now
    if nc_fail and oc.ok and status in ("done", "partial"):
        record["check"], record["kind"], check_passed = nc_fail, "check_failed", False
    elif req.check and oc.ok and status in ("done", "partial"):
        reuse = early_check and early_check[0] == len(record["attempts"])    # already run on this very attempt
        if not reuse and want_review and bg_review is None and not defer_review and not stop_file.exists():
            # the review runs while ccx runs the check (it needs only the command, not its result); it counts
            # only if the check passes, and is stopped otherwise
            bg_review = beat.review = _start_review(req, p, cfg, record, cwd, run_dir, oc.result, None if cont else prev)
        if reuse:
            record["check"] = early_check[1]
        else:
            chk_started = wall_now()
            record["check"] = checks(req.check)
            if record["attempts"]:
                _time_check(record["attempts"][-1], record["check"], chk_started)
        side.untested(record)
        check_passed = record["check"]["passed"]
        if not check_passed and not room.again():           # #1876: it may have failed for that: no verdict on the work
            oc, check_passed = _disk_stop(oc, record, diskroom.FULL), None
        elif record["check"].get("broken"):
            # the command tested nothing (pytest exit 4/5): no verdict on the work, the lead fixes the check
            record["kind"], check_passed = "check_broken", None
        elif not check_passed and not record["check"].get("stopped"):
            # the sub-agent said it was done; the check says otherwise: that's a failure, and it is learned as one
            record["kind"] = BASELINE_FAILED if only_baseline(record["check"]) else "check_failed"
    elif cheap_dispatch and same and not record.get("git_held") and not record.get("disk_full"):
        record["check"] = early_check[1]
        side.untested(record)
        check_passed = record["check"]["passed"]
        if not check_passed and not record["check"].get("stopped"):
            record["kind"] = ("check_broken" if record["check"].get("broken") else
                              BASELINE_FAILED if only_baseline(record["check"]) else "check_failed")
    if stop_file.exists() and oc.kind != "user_stopped" and record.get("check"):
        # #828: `ccx stop` came after the sub-agent ended. A check still running was ended (no verdict); one that had
        # finished keeps its result. Start nothing more: no review, no fix round; the run ends as stopped
        oc, check_passed = _mark_stopped(oc, record), None
    if walking.go(oc, status, record, cfg, run_dir, stop_file):
        look_at_git_config()                  # the page's code ran, as in a check
        check_passed = None if record.get("kind") == "check_broken" else check_passed
    if record.get("git_held") and oc.ok:          # the check did it
        oc, check_passed = _git_stop(oc, record), None
    if req.mode == "write" and owed.on(cfg):
        record["written_end"] = _seen_tree(cwd, timeout=60)      # before the review that follows: somebody may edit during it
    if want_review and record.get("kind") in KEPT_KINDS and not no_change and not stop_file.exists():
        _keep_end(req, p, record, oc, status, cwd, run_dir, main_watch, True, checked=True, tree=record.get("written_end"),
                  checked_tree=checks.tree, look=look_at_repo_settings)
    else:
        endkept.drop(run_dir)
    if (run_dir / "final.lock").exists():
        if bg_review is not None:
            _finish_review(bg_review, record, p, keep=False)
        return _closed_by_another(p, run_id, run_dir)
    if bg_review is not None:
        _finish_review(bg_review, record, p, keep=record.get("kind") not in NO_REVIEW)
    elif want_review and record.get("kind") not in NO_REVIEW:
        if stop_file.exists():
            # #828: no check ran and the review has not begun: the finished work stands (ok, as before) and no
            # review starts; stop_requested (set below) keeps auto-merge away
            record["review_skip"] = {"stopped": "not run: `ccx stop` was requested before it began"}  # no verdict: status stays
        else:
            look_at_repo_settings()          # the check ran since
            _timed_review(req, p, cfg, record, cwd, run_dir)
    if (stop_file.exists() and oc.kind != "user_stopped" and (record.get("check") or
                                                              (record.get("review") or {}).get("verdict") not in
                                                              (None, "not-run", "skipped"))):
        # #828: the stop came during the review (its own nested run: not interrupted, its verdict stays in the
        # record), or a check had run. The run is the person's to take back, not a success: no auto-merge, no fix
        # round. A review that did not run at all (no verdict) leaves the run as it was: ok plus stop_requested
        oc, check_passed = _mark_stopped(oc, record), None
    if main_watch and main_watch.settle(run_id, record) and oc.ok and record.get("kind") in (None, "ok", "ok_self_checked", "review_issues"):
        oc = _main_stop(oc, record)        # no fix round before the person looked either; what failed says so itself
    room.give()                    # nothing more is started: from here on ccx writes how it ended
    beat.outcome = oc
    if no_change:
        _nothing_changed(record)
    status = _answer_status(req, record, oc, status)
    if (run_dir / "final.lock").exists():     # a review can outlive abandonment too
        return _closed_by_another(p, run_id, run_dir)
    if req.task and req.step and oc.kind != "stale_receipt":
        _note_step(req, p, cwd, run_id, oc, status, write_on_the_way)
    _learn(p, record, oc, status, check_passed)
    if look_at_git_config() and oc.ok:             # during the review, or by something the sub-agent left running
        oc = _git_stop(oc, record)
    if req.mode == "write":
        _note_changes(req, p, cfg, record, prev, cwd, run_dir, side, beat, checks, look_at_repo_settings)
    record.pop("current", None)
    beat.decided = True
    if not ledger.claim_final(run_dir, "run"):
        # `ccx stop` found this process gone and closed the run already: its record and ledger row stand.
        # Do not inspect/mutate Git or overwrite git_pending after another finalizer owns this receipt.
        return _closed_by_another(p, run_id, run_dir)
    beat.closing = True
    record["git_pending"] = git_pending.finish(cwd, cfg, git_before, write=req.mode == "write", scratch=git_scratch)
    if stop_file.exists():
        # also when it came during the review (#828), and (#849) as late as possible: git_pending.finish above is the
        # longest step before the record and the ledger row are written, and a stop landing in it is kept in both
        record["stop_requested"] = True
    dispatch.receipt(record)
    _write_record(run_dir, record)
    count_apart(record)
    ledger.append(p, {**record, "agent_over": agent_over})  # only the ledger needs this if run.json is later damaged
    endkept.drop(run_dir)
    beat.done = True
    # #1132: the heartbeat lasts until the row is written, so a slow closing step (git_pending.finish) on another
    # machine is not taken for a dead closer (recover._holder_gone); a way out before here stops it too (_with_beat)
    beat.set()
    board_run(record, "finished")          # before a review fix round, which posts its own start and end
    try:                                   # sessions.archive = after_run: a final result's session leaves the apps' lists
        from . import archive
        record["archived"] = bool(archive.after_run(p, record))
    except Exception:  # noqa: BLE001 — housekeeping never fails the work
        pass
    if record.get("kind") == "review_issues" and stop_file.exists():
        record["stop_requested"] = True    # #828: a stop in the last moment before the fix round: the issues go to the lead
        _write_record(run_dir, record)
        return record
    if (record.get("kind") == "review_issues" and record.get("session_id")
            and _capped(req, record, "fix round")):
        _write_record(run_dir, record)     # --max-usd: the issues go to the lead instead of a fix round
        return record
    if record.get("repo_settings_not_compared"):
        return record                      # a fix round would take what this run changed as given
    if record.get("kind") == "review_issues" and record.get("session_id"):
        return _fix_round(req, p, cfg, record, cwd, run_dir, side, walking, git_config, look_at_git_config)
    return record


def focused_retry(cfg: dict) -> bool:
    """[defaults] focused_retry (default false): after ccx's check failed, the next attempt on the same agent gets the
    failing command and ~2000 characters of its output (checkerrors.said), and is told to fix only that (prompts.CHECK_RETRY)."""
    v = (cfg.get("defaults") or {}).get("focused_retry", False)
    return v is True or str(v).strip().lower() in ("true", "on", "yes", "1")


PROGRESS_SEC = 30.0


def _progress_wanted() -> bool:
    """Only a person at a terminal gets the progress line: a lead's Bash tool captures stderr into its context, which
    is the lead's main cost. CCX_PROGRESS_SEC set turns it on regardless (tests)."""
    if os.environ.get("CCX_PROGRESS_SEC"):
        return True
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def _progress(record: dict, done: threading.Event) -> None:
    """A foreground run says it is still working: one line on stderr every ~30 s (CCX_PROGRESS_SEC), so a person
    at a terminal does not stare at nothing for minutes (2026-10-29 walkthrough: 265 s without a line). stdout,
    which leads and scripts parse, is untouched."""
    every = float(os.environ.get("CCX_PROGRESS_SEC") or PROGRESS_SEC)
    t0 = time.time()
    while not done.wait(every):
        cur = record.get("current") or {}
        what = (f"{cur.get('agent')} {cur.get('model')}/{cur.get('effort')}, attempt {int(cur.get('n') or 0) + 1}"
                if cur else "between attempts")
        try:
            print(f"ccx: {record['run_id']} still working ({int(time.time() - t0)} s; {what}); "
                  f"stop it with `ccx stop {record['run_id']}`", file=sys.stderr, flush=True)
        except (OSError, ValueError):          # stderr closed: nothing to tell
            return


# a read run's summary that says nothing: empty, or only a placeholder word ("ok", "done", ...)
NO_ANSWER_WORDS = {"", "ok", "okay", "done", "finished", "complete", "completed", "n/a", "none", "完成", "好", "好的",
                   "已完成", "无"}


_ASKED_FOR = (r"(?:reply|replies|answer|respond|say|output|print|type|write|return)\b"
              r"(?:[\s:,]+(?:with|only|just|exactly|simply|the|a|one|single|word|text|string|reply|answer|and)\b)*"
              r"[\s:,]*[\"'`“‘「]?\s*")
_ASKED_FOR_ZH = r"(?:只|仅)?(?:回复|回答|回覆|答复|输出|说|写)\s*[:：]?\s*[\"'`“‘「]?\s*"


def _asked_for(word: str, task: str) -> bool:
    """The task explicitly asks for this word as the reply ("Reply with the single word ok", "只回复好"); a task
    that only mentions it ("Check whether the migration is done") does not."""
    t = " ".join(str(task).split()).lower()
    w = re.escape(word)
    if re.search(_ASKED_FOR + w + r"(?![\w])", t):
        return True
    return bool(re.search(_ASKED_FOR_ZH + w, t))


def _answer_status(req: Request, record: dict, oc: Outcome, status: str | None) -> str | None:
    if (req.mode == "read" and oc.ok and status in ("done", "partial") and record.get("kind") in (None, "ok")
            and not str(req.label or "").startswith("discuss") and no_answer(oc.result or {}, req.user_task)):
        # A read run's answer is its summary: none is not a success.
        record["kind"] = "no_answer"
    if record.get("plain_reply") and oc.ok:
        settle_plain_reply(record)
        status = record["result"]["status"]
    return status


def no_answer(res: dict, task: str | None = None) -> bool:
    """The read run answered nothing: its summary is empty or a placeholder, and nothing is in open_questions or
    next_step either (a short real answer such as "42" or "Yes." counts). A placeholder word that the task
    explicitly asked to be the reply ("Reply with the single word ok", #1323) is the answer; a task that only
    mentions the word does not make it one."""
    if res.get("open_questions") or str(res.get("next_step") or "").strip():
        return False
    s = " ".join(str(res.get("summary") or "").split()).strip(" .!。！").lower()
    if s and s in NO_ANSWER_WORDS and task and _asked_for(s, task):
        return False
    return s in NO_ANSWER_WORDS


def _left_unchanged(p: Paths, record: dict, *, timeout: float | None = None, require_content: bool = False) -> bool | None:
    """`_unchanged_here` of all the folders this run may change."""
    here = _unchanged_here(p, record, timeout=timeout, require_content=require_content)
    if here is not True or not beside.kept(p, record["run_id"]):
        return here
    return _unchanged_here(beside.Beside(p.hub), beside.record(record), timeout=timeout, require_content=require_content)


def _unchanged_here(p: Paths, record: dict, *, timeout: float | None = None,
                    require_content: bool = False) -> bool | None:
    """workspace.unchanged for this run's snapshot (its own, or its chain's), counted from the start of the run
    that took it; None when it can't be told (no git, no snapshot): then nothing is claimed."""
    from .workspace import unchanged
    try:
        snap = run_snapshot(p, record)
        if not snap:
            return None
        since = record.get("ts")
        if snap.get("chain_from") and not require_content:  # count mtimes for the no-changes hint only
            try:
                since = ledger.load_run(p, snap["chain_from"]).get("ts") or since
            except (OSError, ValueError):
                pass
        return unchanged(snap, since, timeout=timeout, require_content=require_content)
    except Exception:  # noqa: BLE001 — a label only; never fails the run
        return None


def _self_checked_now(p: Paths, record: dict, cwd: Path, chk: dict, independent: bool = False) -> bool:
    """Whether every test file the check just ran is one this run wrote or changed (coverage.summarize, P0-8);
    Unknown is conservative for cheap dispatch; the ordinary path retains its prior behavior."""
    try:
        from .review import changes
        snap = run_snapshot(p, record)
        if not snap or not chk.get("cmd") or chk.get("reason") == "namecheck":
            return independent
        diff = changes(cwd, snap)[1]
        repo = Path(snap.get("repo") or cwd)
        covers = coverage.summarize(chk["cmd"], cwd, repo,
                                                        coverage.edited_here(diff, chk["cmd"], cwd, repo), coverage.new_tests(diff),
                                                        coverage.added_to_tests(diff), coverage.rewritten_tests(diff),
                                                        check=chk)
        return (bool(dispatch.tainted(covers) or covers.get("unknown") or covers.get("partial") or not covers.get("files"))
                if independent else coverage.self_checked(covers))
    except Exception:  # noqa: BLE001 — an unknown check basis cannot accept the cheap attempt
        return independent

