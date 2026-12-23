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
  * a quota/rate-limit stop falls back to the other agent once instead of failing the whole task;
  * every attempt is fed back to task-routing / task-split so their estimates calibrate themselves.
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace as _copy_request
from pathlib import Path

from . import agents, allowlist, childenv, context_share, dispatch, gitconfig, holds, lang, learn, ledger, livecap
from . import plan_check, quota, recover, repofiles, subagents
from .allowlist import ModelNotAllowed  # noqa: F401  (security.allowed_models, #1059)
from .check_baseline import BASELINE_FAILED, Checks, only_baseline
from .childenv import HOST_AUTH  # noqa: F401  (re-exported)
from .config import (DELEGATE_AGENTS, SUBAGENT_SWITCHES, Paths, load_config, provider_has_url, provider_of,  # noqa: F401
                     codex_repo_settings_off, subagent_switches)
from .runners import BUILDERS, CLOCK_BASE_AT_START, Outcome, clock_base, execute, proc_start, usage_dict, wall_now, without_launcher_vars
from .rungs import split_rung
# split out by job (J11); re-exported so `from ccx.delegate import ...` keeps working
from .agents.codex import _add_children, _codex_growth, _codex_seen, _codex_total  # noqa: F401
from .plan import NoRungLeft, _fallback_plan, _model_named, _plan, _provider_envs, _rung_spec, _usable, _within_budget, careful, other, skill_failed, swap_no_weaker  # noqa: F401
from .prompts import (READ_GIT_NOTE, READ_PERMISSION, CLEAN_LANG, CHECK_RETRY, CHECK_RETRY_SAME, CHECK_RETRY_STRONGER, CHECK_TAIL_CHARS, CONTINUE, ESCALATE, FOLLOWUP, LEAD_NOTE, NEEDS_WRITE, POLICY_MARKERS, POLICY_RETRY, PROMPT,  # noqa: F401
                      CONTINUE_SLIM, GUIDANCE_FILE, GUIDANCE_LINE, PROMPT_SLIM, SELFCHECK_CMD_SLIM, SELFCHECK_SLIM, guidance_text,
                      REVIEW_CALLER, REVIEW_FINISH, REVIEW_PERMISSION, SELF_CHECKED_RETRY, SELFCHECK, SELFCHECK_BASH_FORM, SELFCHECK_CMD, SELFCHECK_CMD_READ, SELFCHECK_CMD_READ_SLIM, SELFCHECK_PLAN, SELFCHECK_PLAN_SLIM, SELFCHECK_WRITE, _policy_rejections,
                      for_antigravity_read, with_project_notes,
                      is_policy_line, review_permission)
from .coverage import SELF_CHECKED, SELF_CHECKED_NOTE, on_self_checked, self_checked as coverage_self_checked
from .assessment import assess, positive_self_report, review_status
from .merge import REVIEW_LINE
from .review import (BASE_CONTENT_CHECK, HANDOFF_CONTENT_CHECK, implementation_writers, inherit_writers,
                     review_run as _review)
from .verdicts import (REASONS, SOFT_AFTER_H, _hard_verdict, _soft_verdict, receipt_matches, soft_verdicts, verify,  # noqa: F401
                       verify_builtin)
from .workspace import (HANDOFF_TIMEOUT, _git, bash_form, chain_snapshot, commit_state, diffstat,  # noqa: F401
                        handoff_content_matches, handoff_visible, make_worktree, mark_run_end,
                        full_tree, run_check, run_snapshot, undo, undo_snapshot, worktree_repo, write_end_tree)

AGENTS = DELEGATE_AGENTS


@dataclass
class Request:
    to: str                   # codex | claude
    brief: str
    tier: str = "T2"
    mode: str = "write"       # write (default: sub-agents may edit) | read
    cwd: Path = Path.cwd()
    caller: str = "unknown"
    resume_run: str | None = None   # earlier ccx run id to continue
    worktree: bool = False
    worktree_base: str | None = None   # head | upstream; None = [worktree] base (default head)
    escalate: bool | None = None
    label: str = ""
    model: str | None = None        # explicit model/effort (from task-routing or --model/--effort);
    effort: str | None = None       # when set, the escalation path comes from the routing ladder
    route: dict | None = None       # {b, rung, ladder, minutes, rubric, ...} — what learning needs
    fallback: bool = True           # on quota/rate limit, retry once on the other agent
    stays: str = ""                 # why fallback is off when an earlier run decided it (takeover_run.inherit)
    model_named: bool = False       # the model was named, now or for the run this one goes on from (plan._model_named)
    task: str | None = None         # task-checkpoint task id ...
    step: int | None = None         # ... and step this run belongs to
    provider: str | None = None     # e.g. deepseek: same agent CLI, another model API
    mcp: bool | None = None         # Claude sub-agent: load MCP tool definitions (default from config)
    continued: bool = False         # resume_run is a finished earlier task: reuse its session for a NEW task
    side_message: bool = False      # resume_run's session answers a board message: not a follow-up of its task
    fork_lead: str | None = None    # Claude lead session id: the sub-agent starts as a fork of it (same tool only)
    ephemeral: bool = False         # one-shot (ask/selftest): nothing saved to the tools' session history
    keep_session: bool = False      # ephemeral for ccx, but the tool keeps its session (a discuss turn resumed once)
    check: str | None = None        # acceptance command: the sub-agent runs it, then ccx runs it again
    check_not_run: str | None = None   # why a check from a plan or an agent was not run (ccx/plan_check.py)
    check_origin: str = "flag"      # where `check` came from: "flag" (typed) or "plan" (a plan, a split: plan_check)
    check_spec: object = None       # a plan's check in its own words (resolved again on resume; shown to the agent)
    mode_source: str = "explicit"   # explicit | inferred | default (ccx/modes.py)
    mode_why: str = ""
    allow_subagents: bool = True    # the sub-agent may use its own sub-agents (one level, counted, capped: F9)
    subagents: str = "auto"         # auto | off | N: how many of its own at once (F10; auto = the tool's default)
    budget_usd: float | None = None # this piece's spending cap for its own sub-agents (F11; else [subagents] max_usd)
    parallel: bool | None = None    # say "use sub-agents for the independent parts" (F14; only when True, i.e. --parallel)
    lead_session: str | None = None # the lead conversation this run belongs to (for auto-continue)
    review: str | None = "auto"     # independent review by another vendor's cheap model: auto | on | off (F1);
                                    # None (a resume not given one): the resumed run's own setting
    reviewer: str | None = None     # who reviews, agent[:model[:effort]] (--reviewer); None: ccx picks (review.reviewers)
    reviewer_kept: bool = False     # named for an earlier run of this work: when it cannot be asked, the review says so
    risk: str | None = None         # low | visible | critical (from the routing rubric): visible+ is reviewed
    review_round: int = 0           # 1 = this run fixes what a review found
    prior_issues: list[str] | None = None   # a fix round: the review issues it was handed ([review] fix_rereview)
    share_context: str | None = None  # auto | on | off: the lead's recent work, from its session file (context_share)
    namecheck: str | None = None    # warn | fail | off: static undefined-name check (None = [defaults] namecheck)
    run_id: str | None = None       # the id to use (`ccx q run` names it up front so `q ls` can show it)
    progress: bool = False          # a foreground `ccx run`/`resume`: one stderr line every ~30 s while it waits
    finish_note: str | None = None  # `ccx batch --merge`: the merged run's own Finish text (ccx/merge.py FINISH)
    merge_of: str | None = None     # a follow-up / spun-off run of a merged run (`ccx batch --merge`): that run's id
    max_usd: float | None = None    # P0-15 --max-usd: cap on this whole delegation (attempts, review, fix round)
    chain_usd: float = 0.0          # what the chain spent before this run (a fix round: its first run + review)
    max_tokens: int | None = None   # #1616 --max-tokens: the same cap counted in tokens (livecap.tokens)
    chain_tokens: int = 0           # as chain_usd, in tokens
    chain_cache_reads: int = 0      # how many of those were cache reads (for the receipt)
    chain_unknown: int = 0          # #1060: attempts of those earlier runs whose cost is unknown (learn.cost_unknown)
    git_config_before: gitconfig.State | None = field(default=None, repr=False)     # #1656: before the first run
    user_task: str | None = None    # original task, before role/project wrapping; explicit callers may supply it
    user_words_file: str | None = None  # explicit original wording; otherwise opt-in Claude transcript
    brief_warnings: list[dict[str, str]] | None = None  # additive, advisory dispatch diagnostics
    given: dict | None = None       # what the person named (to/model/effort/tier/provider): rung reasons only (#379)
    explicit_session: bool = False  # `ccx resume` / --seat: the person named this session, so a claim on it refuses (#855)
    not_agent: tuple[int, ...] = ()  # #1213 `ccx resume --not-agent PID` (repeatable): the person looked, not the sub-agent
    rungs_not_installed: list | None = None   # #1658: set by first_plan: rungs of its own it passed over
    allowlist_note: dict | None = None  # #1059: set by first_plan only when security.allowed_models limits an agent
    pinned: bool = False            # #917: ccx changes neither the agent, the model nor the effort, it stops instead
    pipeline: dict | None = None    # #917: {id, stage} of the `ccx way --preset` stage this run is; kept on a resume
    queue_run: str | None = None    # runner that owns this piece, independent of its task or session
    before_start: Callable | None = None  # after all admission checks, before reserving a run folder
    user_words_text: str | None = None  # the exact file contents checked for this dispatch
    restart_task: str | None = None  # original brief checked for a granted resume without a session
    reviewed_by: tuple[str, ...] = ()   # a fix round: who reviewed the run it fixes (takeover_run.reviewers)
    fix_writer: str | None = None       # #1687 ... and who wrote it last (it may have climbed away from `to`)
    reviewer_rungs: list[str] | None = None     # #1687: the rungs first_plan left out of a fix round for that
    private: bool = False           # add nothing of the person's own (see _asked_by): a review of such a run


def _busy(p: Paths, prev: dict, scan: int = 300) -> str | None:
    """A run still alive in prev's session (prev itself, or a fix round / resume of it). Round 5: a lead's Bash call
    timed out during ccx's review fix round, the lead resumed the same session meanwhile, and Codex refused. Also
    (#1213) a run whose ccx process is gone while the sub-agent it started still runs."""
    found = _in_session(p, prev, scan)
    return found[0] if found else None


def _in_session(p: Paths, prev: dict, scan: int = 300, not_agent: tuple[int, ...] = ()
                ) -> tuple[str, tuple[int, bool] | None] | None:
    """(run id, None) for a run still alive in prev's session; else (run id, (pid, sure)) for one whose ccx process is
    gone while its sub-agent may still run (#1213, recover.left_running); else None. not_agent: the numbers the person
    looked at and said are not the sub-agent (`ccx resume --not-agent`, once for each): not counted when they could
    not be checked."""
    from .recover import left_running
    from .runners import ccx_alive
    sid, rid = prev.get("session_id"), prev.get("run_id")
    try:
        dirs = sorted((d for d in p.runs.iterdir() if d.is_dir()), reverse=True)[:scan]
    except OSError:
        return None
    left = None
    for d in dirs:
        try:
            rec = ledger.read_record(d / "run.json") or {}
        except (OSError, ValueError):            # no record yet, or one being replaced
            continue
        if rec.get("ccx_pid") == os.getpid():
            continue
        same = d.name == rid or (sid and rec.get("session_id") == sid) or rec.get("resumed_from") == rid
        if not same:
            continue
        if rec.get("state") == "running" and ccx_alive(rec):
            return rec.get("run_id") or d.name, None
        if rec.get("pid") and (left is None or not left[1][1]):
            try:
                got = left_running(rec, d)
            except (OSError, ValueError):
                got = None
            if got and not (not got[1] and got[0] in (not_agent or ())) and (left is None or got[1]):
                left = (rec.get("run_id") or d.name, got)
    return left


class SessionBusy(RuntimeError):
    """Resuming a session in which another run is still working."""


def refuse_if_busy(p: Paths, prev: dict, claims: bool = False, not_agent: tuple[int, ...] = ()) -> None:
    """Raise SessionBusy when a run is still alive in prev's session (`ccx resume --bg` asks before detaching).
    claims (#855: `ccx resume` and --seat only): also when another process has claimed the session for a run that is
    still starting (an automatic continue, commands.common.claim_session). ccx's own follow-ups (review fix round,
    queue lanes, ...) do not ask. For everyone: another process's hold on the session (#1216, take_session) and a
    sub-agent left running by a run whose ccx process is gone (#1213; not_agent: see _in_session)."""
    from . import sessionguard
    from .commands.common import CLAIM_MAX_AGE_SEC, foreign_claim   # a function import, as claim_session's: no cycle
    sid = prev.get("session_id")
    # the hold and the claim are read before the records: a run that writes its record in between is then still seen
    held = sessionguard.held_elsewhere(p, session_key(prev))       # #1216: another ccx is preparing or running in it
    other = foreign_claim(p, sid) if claims and sid else None
    found = _in_session(p, prev, not_agent=not_agent)
    if found and found[1] is None:
        busy = found[0]
        raise SessionBusy(
            f"run {busy} is still working in that session (its check, review or fix round included): wait for it "
            f"with `ccx show {busy} --wait`, or stop it with `ccx stop {busy}`, then resume. Starting another run "
            "in the same session now would fail (Codex: 'thread already has an active writer').")
    mine = prev.get("run_id")          # the run the person is resuming; `busy` is the one that left the process
    if found and found[1][1]:
        busy, (pid, _) = found
        raise SessionBusy(
            f"run {busy}'s ccx process is gone, but the sub-agent it started (process {pid}) is still running in that "
            "session and folder: starting another one now would put two agents to work on the same files. End it with "
            f"`ccx stop {busy}` (that process and the ones it started, nothing else), or wait until it ends, then "
            f"`ccx resume {mine}`. What it changes meanwhile stays in the folder (`git status`).")
    if found:
        from .recover import may_be_left
        busy, left = found
        skip = "".join(f" --not-agent {n}" for n in (not_agent or ()))      # the numbers already looked at, kept
        raise SessionBusy(f"run {busy}'s ccx process is gone, and "
                          + may_be_left(left, mine, skip)
                          + ". Starting another one beside the sub-agent would put two agents to work on the same files.")
    if held:                                # a run of its own is named above, once it has a record
        raise SessionBusy(held)
    if other:
        raise SessionBusy(
            f"process {other} has just taken that session for a run that is still starting: try again shortly "
            "(once that run has its record, ccx names it here and `ccx show ID --wait` waits for it). If that "
            f"process hangs, its mark stops counting when it ends, or after {CLAIM_MAX_AGE_SEC // 60} minutes at most.")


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


def _capped(req: Request, record: dict, before: str) -> bool:
    """P0-15 --max-usd, #1616 --max-tokens: the chain has spent its cap, so `before` (the next attempt, the review, the fix round) does
    not start; record["max_usd"] says so. Called only where that step would really start (the review: in review_run,
    once it decided to review). This is the check between steps; a running attempt is stopped by ccx/livecap.py
    where its usage can be read. So the chain can end over the cap by one review with its reviewers, or by an attempt whose
    usage is known only at its end. API-equivalent $ (ae_usd), as the receipt's."""
    hit = livecap.reached(req, record, _spent(record), _tokens(record)["tokens"])
    if hit:
        record["max_usd"] = {**hit, "stopped_before": before}
    return bool(hit)


def _cli_said_why(oc: Outcome, stderr: str) -> bool:
    """#1240 review: did the CLI itself say why it failed (an error event in its own output, as for an API 400)? A process
    ended from outside leaves only its exit code, or what it had written to stderr; that cannot be told from a CLI that
    said nothing, so it stays "not said"."""
    said = (oc.error or "").strip()
    return bool(said) and not said.startswith("exit code ") and said != stderr.strip()[-800:].strip()


UNPRICED_NOTE = ("--max-usd counts only attempts with a known price: {n} attempt(s) cost unknown (they used tokens, "
                 "or ran but no usage was read back, and no price could be worked out for them), so the cap holds "
                 "for the ${known:.4f} known part only / "
                 "{n} 次尝试的费用未知（用了 token，或跑过但没读到用量，且没算出价格），上限只按已知的 ${known:.4f} 计算")


KEY_UNPRICED = "max_usd_unpriced"


def _unknown(record: dict) -> int:
    """#1060, #1124: this run's attempts (and its review's) whose cost is unknown by `learn.cost_unknown`: no price
    (`ae_usd` None) and tokens used, or the attempt ran and no usage was read back. One that never started, or that
    the service refused on the spot (quota, auth) with no usage, is not counted: nothing was there to price."""
    return (sum(1 for a in ledger.attempts_of(record) if learn.cost_unknown(a))
            + int((record.get("review") or {}).get("usd_unknown") or 0))


def unpriced_cap(record: dict) -> dict | None:
    """#1060: a cap was set (`record["max_usd_cap"]`) and some attempts have no price (counted as 0 by `_spent`): the
    run goes on as before, but the receipt says the cap holds for the known part only. `known_usd` is the number the
    cap compares (the chain before this run + this run's attempts and review); `unknown_attempts` counts the same
    scope. Else None."""
    cap = record.get("max_usd_cap")
    before_usd, before_n = record.get("max_usd_chain") or (0.0, 0)
    n = int(before_n) + _unknown(record)
    if cap is None or not n:
        return None
    known = round(float(before_usd) + _spent(record), 4)
    return {"cap": cap, "known_usd": known, "unknown_attempts": n, "note": UNPRICED_NOTE.format(n=n, known=known)}


def _mark_stopped(oc: Outcome, record: dict) -> Outcome:
    """#828: the run ends as stopped by `ccx stop` after the sub-agent: the check and review results stay in the record."""
    record.update(ok=False, kind="user_stopped", state="stopped", error="stopped by `ccx stop`", stop_requested=True)
    return Outcome(**{**oc.__dict__, "ok": False, "kind": "user_stopped", "error": record["error"]})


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


def _start_review(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path, run_dir: Path, result: dict | None) -> dict:
    """Start the independent review in a thread while ccx runs the check. It works on a copy of the record whose
    check is the command as if it passed (what the review is told when its verdict counts at all), so the check's
    own result never races with it."""
    from .workspace import _check_doubt
    shadow = dict(record, result=result)
    shadow["check"] = {"cmd": req.check, "passed": True, **_check_doubt(req.check, cwd)}
    cancel = threading.Event()

    def go() -> None:
        _timed_review(req, p, cfg, shadow, cwd, run_dir, cancel=cancel, background=True)

    t = threading.Thread(target=go, name=f"ccx-review-{record['run_id']}", daemon=True)
    t.start()
    return {"thread": t, "cancel": cancel, "shadow": shadow, "run_id": record["run_id"]}


def _timed_review(req: Request, p: Paths, cfg: dict, record: dict, cwd: Path, run_dir: Path, cancel=None,
                  background: bool = False) -> None:
    """Run the review (review_run) and, when it recorded one, stamp record["review"] with when it started and ended
    (wall clock, UTC ISO 8601), how long it took (monotonic `seconds`) and whether it ran beside the check (#392).
    A review that can't run never fails the work itself: it is recorded as not-run, timed the same way."""
    before = record.get("review")
    started, t0 = wall_now(), time.perf_counter()
    try:
        _review(req, p, cfg, record, cwd, run_dir, **({"cancel": cancel} if cancel is not None else {}))
    except Exception as e:  # noqa: BLE001 — a review that can't run never fails the work itself
        record["review"] = {"verdict": "not-run", "error": f"{type(e).__name__}: {e}"[:200]}
    rv = record.get("review")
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
        if rec.get("label") == f"review:{run_id}" and rec.get("state") == "running":
            try:
                (d / "stop.request").write_text("ccx: the check failed, this review is not needed",
                                                encoding="utf-8")
            except OSError:
                pass


def _finish_review(bg: dict, record: dict, p: Paths, keep: bool, wait: float = 120.0) -> None:
    """keep: the check passed (or was not run anew), so the review's outcome goes into the record. Otherwise the
    review is stopped and whatever it found is dropped, as when it never ran."""
    t, shadow = bg["thread"], bg["shadow"]
    if keep:
        t.join()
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


def _time_check(attempt: dict, chk: dict, started_at: str) -> None:
    """#392: every check on an attempt keeps its time, passed or not (before, only a failed one kept check_seconds):
    check_started_at (wall clock) and check_seconds (the check's own measure; None when no command ran)."""
    attempt["check_started_at"] = started_at
    attempt["check_seconds"] = chk.get("seconds")


def stall_seconds(cfg: dict) -> float:
    """run.stall_minutes in seconds (experimental; 0, missing or unreadable = off, exactly as before)."""
    try:
        minutes = float((cfg.get("run") or {}).get("stall_minutes") or 0)
    except (TypeError, ValueError):
        return 0.0
    return minutes * 60 if minutes > 0 else 0.0


def depth_guard(cfg: dict) -> None:
    depth = int(os.environ.get("CCX_DEPTH", "0") or 0)
    if depth >= int(cfg["defaults"].get("max_depth", 1)):
        raise PermissionError(
            "ccx: refusing to delegate from inside a sub-agent (CCX_DEPTH="
            f"{depth}). Do the work yourself or report it in open_questions.")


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
    memory.mark_used(p, [e["seq"] for e in notes], by=to, project=cwd.name, via="brief")   # via brief: a sub-agent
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


def claude_slim_flags(cfg: dict, mode: str, mcp: bool | None = None, agent_tool: bool = False) -> list[str]:
    """Shrink a headless Claude start: fewer tool definitions, no MCP tool schemas unless wanted, and a
    system prompt that doesn't change per folder (so the prompt cache is reused across runs and projects).
    `agent_tool`: a write run may use Claude's own sub-agents (F12; their spend is read while it runs)."""
    c = cfg.get("claude_subagent") or {}
    out = []
    tools = c.get("tools_read" if mode == "read" else "tools_write")
    if tools and agent_tool and mode != "read" and "Agent" not in tools.split(","):
        tools += ",Agent"
    if tools:
        out += ["--tools", tools]
    if c.get("exclude_dynamic", True):
        out.append("--exclude-dynamic-system-prompt-sections")
    if not (c.get("mcp", False) if mcp is None else mcp):
        out.append("--strict-mcp-config")
    if not c.get("skills", True):
        out.append("--disable-slash-commands")
    return out


_CLAUDE_VERSIONS: dict[tuple[str, ...], str] = {}


def _claude_version() -> str:
    """`claude --version` for the binary this run would start, cached per binary (runners.cli_version caches per
    agent name, which goes stale when CCX_CLAUDE_BIN changes within one process)."""
    from .runners import bin_argv
    try:
        argv = tuple(bin_argv("claude"))
    except FileNotFoundError:
        return ""
    if argv not in _CLAUDE_VERSIONS:
        try:
            r = subprocess.run([*argv, "--version"], capture_output=True, text=True, timeout=20,
                               stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
            _CLAUDE_VERSIONS[argv] = (r.stdout.strip().splitlines() or [""])[0] if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            _CLAUDE_VERSIONS[argv] = ""
    return _CLAUDE_VERSIONS[argv]


READ_DENIED_TOOLS = ("Write", "Edit", "NotebookEdit", "PowerShell")   # tools that can write files (#734); PowerShell is a shell (#777)


_DISALLOWED_FLAGS = ("--disallowed-tools", "--disallowedTools")   # the CLI's two spellings (claude --help)


def _flag_at(perm: list[str], names: tuple[str, ...]) -> tuple[int, str, bool] | None:
    """Where perm sets one of the flags `names`: (index of the value or of the `--flag=value` item, flag, joined)."""
    for i, a in enumerate(perm):
        for n in names:
            if a == n and i + 1 < len(perm):
                return i + 1, n, False
            if a.startswith(n + "="):
                return i, n, True
    return None


def add_disallowed(perm: list[str], tools: tuple[str, ...]) -> None:
    """Add tools to the one `--disallowed-tools` value in perm (also written `--disallowedTools`, or `--flag=value`),
    or add the flag; tools already listed are not repeated. Never a second flag: how the CLI treats a repeated flag is
    unverified (#650)."""
    hit = _flag_at(perm, _DISALLOWED_FLAGS)
    if hit is None:
        perm += ["--disallowed-tools", " ".join(tools)]
        return
    i, flag, joined = hit
    value = perm[i][len(flag) + 1:] if joined else perm[i]
    have = set(re.split(r"[\s,]+", value))     # entries may hold spaces inside (...): only whole names are compared
    value = " ".join([value, *(t for t in tools if t not in have)]).strip()
    perm[i] = f"{flag}={value}" if joined else value


def named_write_tools(perm: list[str]) -> list[str]:
    """The file-writing tools (READ_DENIED_TOOLS) that perm itself names in `--tools` or `--allowed-tools`
    (`--allowedTools`, `--flag=value` too), which a read run is about to lose to the deny (#734)."""
    found: list[str] = []
    for flags in (("--tools",), ("--allowed-tools", "--allowedTools")):
        hit = _flag_at(perm, flags)
        if hit is None:
            continue
        i, flag, joined = hit
        value = perm[i][len(flag) + 1:] if joined else perm[i]
        for item in re.split(r"[\s,]+", value):
            name = item.split("(", 1)[0]
            if name in READ_DENIED_TOOLS and name not in found:
                found.append(name)
    return found


def read_guard_state(cfg: dict, perm: list[str]) -> str:
    """Whether a read-mode Claude run gets ccx's PreToolUse guard (ccx/readguard.py, #706), and if not, why. Recorded
    in run.json as `read_guard`. The `--disallowed-tools` deny list stays either way."""
    if not (cfg.get("claude_subagent") or {}).get("read_guard", True):
        return "off: [claude_subagent] read_guard = false"
    if "--settings" in perm:
        return "off: the permissions pass their own --settings"
    if "--bare" in perm:
        return "off: --bare skips hooks (provider run)"
    try:
        from .agents.claude import _extra_settings
        if _extra_settings().get("disableAllHooks"):
            return "off: CCX_CLAUDE_SETTINGS sets disableAllHooks"
    except (OSError, ValueError):
        pass                                   # claude_invocation reports a bad CCX_CLAUDE_SETTINGS itself
    # an older Claude Code may not know `onFailure` / exec-form `args`, and a -p run drops settings it cannot
    # validate without a word: below the version the docs name, or when it cannot be read, the guard counts as off
    from .readguard import MIN_CLAUDE_VERSION, parse_version
    got = parse_version(_claude_version())
    want = ".".join(map(str, MIN_CLAUDE_VERSION))
    if got is None:
        return f"off: Claude Code version unknown (needs {want}+)"
    if got < MIN_CLAUDE_VERSION:
        return f"off: Claude Code {'.'.join(map(str, got))} is older than {want}"
    return "on"


MIN_SETTING_SOURCES_VERSION = (2, 1, 316)   # the only version `--setting-sources user` was measured on (#719, #731)
# Claude Code changelog (anthropics/claude-code CHANGELOG.md, read 2026-12-01, newest then 2.1.333): 2.1.314 "Fixed a
# settings file excluded with `--setting-sources` still supplying some settings, such as auto mode rules and saved
# permission consents"; 2.1.211 fixed nested `.claude/rules/*.md` loading although project settings were excluded.
# So below 2.1.314 the changelog records known defects; 2.1.314 and 2.1.315 have those fixes but were not measured.
CHANGELOG_FIXED_VERSION = (2, 1, 314)


def setting_sources_check() -> tuple[bool, str]:
    """(verified, note) for the `--setting-sources user` start of a read run: True only on a release measured on
    (2.1.316 or newer). A pre-release number such as `2.1.316-beta` counts as below the release of that number.
    ccx passes the flag either way (nothing is refused); run.json records `read_repo_settings_verified` and the note."""
    from .readguard import parse_version
    text = _claude_version()
    got = parse_version(text)
    want = ".".join(map(str, MIN_SETTING_SOURCES_VERSION))
    if got is None:
        return False, f"Claude Code version unknown (measured on {want}+)"
    shown = ".".join(map(str, got))
    if re.search(r"\d+\.\d+\.\d+-[0-9A-Za-z]", text):
        return False, f"Claude Code {shown} is a pre-release, below the {want} release that was measured"
    if got < CHANGELOG_FIXED_VERSION:
        return False, (f"Claude Code {shown} is older than {'.'.join(map(str, CHANGELOG_FIXED_VERSION))}: its changelog "
                       f"records known defects in --setting-sources (measured on {want}+)")
    if got < MIN_SETTING_SOURCES_VERSION:
        return False, f"Claude Code {shown} was not measured (measured on {want}+)"
    return True, ""


def repo_settings_state(cfg: dict, perm: list[str]) -> str:
    """Whether a read-mode Claude run leaves out the task repo's own .claude/settings.json and settings.local.json
    (#719), and if not, why. Recorded in run.json as `read_repo_settings`."""
    if not (cfg.get("claude_subagent") or {}).get("read_ignore_repo_settings", True):
        return "loaded: [claude_subagent] read_ignore_repo_settings = false"
    from .agents.claude import REPO_SETTING_SOURCES, passed_setting_sources
    own = passed_setting_sources(perm)
    if own is not None:
        # the person chose the layers: ccx leaves them alone, and warns only when they include the repo's own
        layers = {s.strip() for s in own.split(",")}
        repo = "loads the repo's settings" if layers & set(REPO_SETTING_SOURCES) else "leaves the repo's settings out"
        return f"not managed: the permissions pass their own --setting-sources ({repo})"
    return "ignored"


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
    sub-agent works. Whatever goes wrong here, finish() leaves the whole output in the file."""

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
            self.path.write_text(text, encoding="utf-8")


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


def _blind_note(n: int) -> str:
    from .agents.codex_log import UNKNOWN_FORM
    return (f"{n} session(s) of its own sub-agents record {UNKNOWN_FORM}: no spending cap counts them (nor do "
            "--max-usd and --max-tokens), and the cost of this attempt is unknown")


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
                print(f"ccx: {record['run_id']}: {_blind_note(len(unread))} (cap: {where})", file=sys.stderr, flush=True)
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


def _provider_url(url: str | None, env: dict | None = None) -> bool:
    """Is this ANTHROPIC_BASE_URL one of the configured providers' endpoints? `env` expands "$NAME" addresses."""
    if not url:
        return False
    provs = (load_config().get("providers") or {}).values()
    return any(provider_has_url(pv, url, env) for pv in provs)


def off_provider_lead(env: dict, cfg: dict) -> dict | None:
    """The lead is Claude Code on a provider's model (DeepSeek): a Claude process it starts (a sub-agent, or the new
    lead of `ccx relay continue`) must reach Anthropic, not inherit the lead's endpoint and key. None when the
    caller's address is no provider's."""
    if not _provider_url(env.get("ANTHROPIC_BASE_URL"), env):
        return None
    from .quota import subscription_env
    out = subscription_env(env, scrub=childenv.scrub_on(cfg), cfg=cfg)
    out.update(childenv.passed_back(env, cfg))
    return out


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
    # #910: `provider` is "has an env table"; one without is a provider all the same and is scrubbed as one. Not with
    # the switch off: that run keeps what it got before
    if provider or (childenv.scrub_on(cfg) and agent and provider_of(cfg, agent) is not None):
        before, env = env, childenv.for_provider(env, cfg, agent)
        scrubbed = "provider", before, dict(env)
    env.update(extra or {})
    env = without_launcher_vars(env)
    for k in ("CCX_LEAD", "DSH_SESSION_ID"):    # who the lead is must not pass for the sub-agent's identity
        env.pop(k, None)
    # the lead's Claude Code inbox (ccx/wake.py): a sub-agent holding it could post into the lead's conversation
    for k in ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN"):
        env.pop(k, None)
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
    return int(cfg["defaults"].get("max_escalations", 1)) if escalate else 0


def _first_step(req: Request, requested: dict | None = None, p: Paths | None = None) -> str:
    """Which step wanted the first rung, in the words of a refusal by security.allowed_models (#1059)."""
    given = req.given or {}
    if (requested or {}).get("raised_from"):     # plan._strict_start lifted the first rung itself: not the caller's pick
        return f"the stricter first rung ccx picked (strict_escalate, raised from {requested['raised_from']})"
    if req.caller == REVIEW_CALLER and req.mode == "read":
        return "the independent review"
    if req.resume_run and not req.continued:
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


def first_plan(req: Request, p: Paths, cfg: dict, max_esc: int) -> tuple[list[dict], dict, bool, dict, list[dict]]:
    """(rungs to try, routing's first rung, cheap-first dispatch on, provider envs, rungs before the budget): the steps run() takes before
    anything starts, shared with `ccx run --dry-run` so both name the same first rung (#379).
    security.allowed_models (#1059): a first rung the list does not allow is refused (ModelNotAllowed, a ValueError);
    rungs ccx adds itself that it does not allow are left out of the plan, and req.allowlist_note says which. With no
    list set, nothing below the `allow` lines does anything."""
    childenv.check(cfg)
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
    if req.reviewed_by:                      # #1687: a fix round never climbs onto the one that asked for the fix
        from .takeover_run import may_climb
        kept = [x for x in plan if may_climb(x["agent"], req.fix_writer or req.to, req.reviewed_by, cfg)]
        req.reviewer_rungs = [x["rung"] for x in plan if x not in kept]
        if not kept:
            raise NoRungLeft(_reviewer_rungs_text(req))
        plan = kept
    pv_env = _provider_envs(cfg, plan)       # missing key for the first rung -> clear error before anything runs
    before_budget = list(plan)
    try:
        plan = _within_budget(p, cfg, plan)
    except NoRungLeft as e:
        if not req.reviewer_rungs:
            raise
        raise NoRungLeft(f"{e}; {_reviewer_rungs_text(req)}") from None
    # #1658: a rung of ccx's own choosing whose program is not here is passed over. The agent asked for is check_listed's
    gone = [x for x in plan if x["agent"] != (req.provider or req.to) and not_installed(cfg, x["agent"])]
    req.rungs_not_installed = [x["rung"] for x in gone]
    plan = [x for x in plan if x not in gone]
    if not plan:
        raise NotInstalled(f"{requested.get('raised_from') or requested['rung']} is not to be used now (its daily budget, "
                           f"or strict_escalate) and what would take its place, {gone[0]['rung']}, is not installed: "
                           f"{not_installed(cfg, gone[0]['agent'])}"
                           + (f"; {_reviewer_rungs_text(req)}" if req.reviewer_rungs else ""))
    return plan, requested, cheap_dispatch, pv_env, before_budget


FIX_ROUND_STEP = "the fix round after the review"      # the step name `ccx show` reads: no fix round will start


def _stopped_by_list(record: dict, item: dict) -> None:
    """Write what security.allowed_models stopped (#1059) into the run record. A second stop in one run does not wipe
    the first: that one moves to `model_allowlist_earlier` (a list), the newest stays in `model_allowlist`."""
    old = record.get("model_allowlist")
    if old and old != item:
        record.setdefault("model_allowlist_earlier", []).append(old)
    record["model_allowlist"] = item


def check_listed(req: Request, p: Paths, cfg: dict) -> None:
    """#1658: raise NotInstalled when the agent asked for has no program on this machine, list or no list.
    security.allowed_models (#1059): raise ModelNotAllowed when the first rung of `req` is not in the list, in the
    words run() would use. Before spending a grant, check the whole first plan even without a list and propagate
    every refusal. Otherwise leave other refusals to the real call. Use a copy as first_plan sets fields. For
    a caller that has to know before it claims, writes or starts something: a pre-authorised proposal, a way's steps,
    a batch, a discussion."""
    require_installed(cfg, req.provider or req.to)
    if not req.before_start and not req.reviewed_by and allowlist.predicate(cfg) is None:
        return
    try:
        # first_plan writes into the route, which a resume shares with the run's record
        route = {"route": dict(req.route)} if req.route is not None else {}
        first_plan(_copy_request(req, **route), p, cfg, max_escalations(req, cfg))
    except (ModelNotAllowed, NotInstalled):
        raise
    except ValueError as e:
        if req.before_start or req.reviewed_by and isinstance(e, NoRungLeft):
            raise


class NotInstalled(FileNotFoundError):
    """#1658: no agent this run may start on has its program on this machine: the one asked for, or, when that one is
    not to be used now, what would take its place. No sub-agent was started and no record says `running`."""


def require_installed(cfg: dict, agent: str) -> None:
    """Raise NotInstalled when it is not. For a caller that spends something before check_listed: a one-time yes."""
    why = not_installed(cfg, agent)
    if why:
        raise NotInstalled(why)


def not_installed(cfg: dict, agent: str) -> str | None:
    """runners.missing for the program this agent runs on (a provider runs on another agent's); a name no adapter has
    is left to the checks that know it."""
    from .runners import missing
    pv = provider_of(cfg, agent)
    cli = pv.get("agent", "claude") if pv else agent
    return missing(cli) if cli in agents.NAMES else None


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
    if req.resume_run and not req.continued:
        why["model"] += "; resumed: keeps the last attempt's model"
    changes = plan_changes(planned, plan, cheap, requested, before_budget) + _allowlist_changes(req.allowlist_note)
    if req.reviewer_rungs:
        changes.append(_reviewer_rungs_text(req))
    if changes:
        why["changes"] = changes
    fixed = user_fixed_text(req.route, req.given)    # #426: what the person / a role fixed; selection leaves it alone
    if fixed:
        why["user_fixed"] = fixed
    return why


# attempts that did no work and were replaced by another rung: capacity, quota, a model this account lacks
_REPLACED = ("capacity", "quota", "model")


def actual_first_rung(attempts: list[dict]) -> str | None:
    """The first rung that really took the task: attempts stopped by capacity, quota or a missing model, which ccx
    replaced with another rung, do not count (#379). None while no rung has (or none ever did)."""
    return next((a.get("rung") for a in attempts if a.get("kind") not in _REPLACED), None)


def _with_beat(fn):
    """#1050: `run` is called as run(req, p); the heartbeat's stop signal is made here and handed to the body, and set on
    every way out (return, exception, Ctrl+C), so the thread started right after the record is written never outlives
    the call. Each call, also a fix round called from inside `run`, has its own event."""
    @functools.wraps(fn)           # inspect.getsource(delegate.run) follows __wrapped__ to the body
    def wrapper(req, p):
        beat = _Beat()
        try:
            with beat.after:
                return fn(req, p, beat)
        finally:
            beat.set()
    return wrapper


class _Beat(threading.Event):
    """The heartbeat's stop signal, and what the run lets go of on every way out (`after`: #1216, its hold on the
    session)."""
    def __init__(self):
        super().__init__()
        self.after = contextlib.ExitStack()


RESTART_NOTE = ("(An earlier run of this task, {run_id}, ended before its sub-agent had a session (it was cut off, or it "
                "failed before that), so this is a new session. Look at `git status` and `git diff` for anything already "
                "changed; do not redo finished work.)")


FRESH_NOTE = ("run {run_id} had no session to continue (it ended before its sub-agent had one: cut off, or failed before "
              "that): this run started a new session and sent it the task as first given, with these words")
SESSION_NOT_HELD = ("ccx could not hold this session for the run ({why}): another ccx starting a run in it at the same "
                    "moment would not have been turned away")
BRANCH_NOTE = ("the run being continued worked on branch `{was}`; `{now}` is checked out now and the work went on there "
               "(ccx switched nothing)")


class NothingToResume(ValueError):
    """#1215: the run to continue never had a session, and it cannot be started anew from it (its task text is gone,
    or another run already did that). Refused before anything is prepared; the text says what to do instead."""


def _task_text(p: Paths, prev: dict) -> str | None:
    """#1215: the task as it was first given (brief.md) to the run being continued, or to the run it continued, followed
    back; None when none of them has it (a run older than brief.md, a folder cleaned by hand)."""
    rid, seen = prev.get("run_id"), set()
    while isinstance(rid, str) and rid == Path(rid).name and rid not in seen and len(seen) < 50:
        seen.add(rid)
        try:
            text = (p.runs / rid / "brief.md").read_text(encoding="utf-8")
        except OSError:
            text = ""
        if text.strip():
            return text.strip()
        try:
            rec = ledger.load_run(p, rid)
        except (OSError, ValueError):
            return None
        # a continued run (a new task in an old session) had a task of its own; what it continued was another one
        rid = None if rec.get("continued") else rec.get("resumed_from")
    return None


def _since_then(p: Paths, prev: dict) -> str:
    """What happened to a task between its first text and now, for an agent that never saw it: each follow-up as it was
    asked (follow-up.md) and what the last run reported. "" when there is nothing."""
    asked, rec, seen = [], prev, set()
    while isinstance(rec, dict) and not rec.get("continued") and rec.get("run_id") not in seen and len(seen) < 50:
        seen.add(rec.get("run_id"))
        try:
            f = p.runs / str(rec["run_id"]) / "follow-up.md"
            asked.append((f.read_text(encoding="utf-8").strip(), f))
        except (OSError, KeyError, UnicodeDecodeError):
            pass
        try:
            rec = ledger.load_run(p, rec["resumed_from"]) if rec.get("resumed_from") else None
        except (OSError, ValueError):
            break
    said = str((prev.get("result") or {}).get("summary") or "").strip()
    parts, room = [], 12000                 # the newest first; what does not fit is named, never dropped in silence
    for x, where in asked:
        take = min(room, 4000)
        room -= min(len(x), take)
        parts.append(f"\n\nAsked after that:\n{x[:take]}" + (f"\n[cut here; all of it: {where}]" if len(x) > take else ""))
    return ("".join(reversed(parts))
            + (f"\n\nAnother agent worked on it already and reported:\n{said[:2000]}" if said else ""))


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


def _restart_brief(p: Paths, prev: dict, words: str, task: str | None = None) -> str:
    """#1215: what a new session is sent in place of a run that never had one: the task as first given, a note that the
    earlier run ended before it had a session, and the words of this resume (left out when they already hold the task,
    as a queue's resume brief does). Raises NothingToResume, before anything is prepared, when another run already
    started it anew (that one is named: continue it) or when the task text cannot be read."""
    rid = prev.get("run_id")
    if prev.get("kind") == "refused" and not prev.get("mode"):     # refused by the command: no settings to start with
        raise NothingToResume(f"run {rid} was refused before it started ({prev.get('error')}): there is nothing to "
                              "resume. Put that right, then send the task again with `ccx run`")
    again = _restarted_as(p, str(rid))
    if again:
        raise NothingToResume(
            f"run {rid} never had a session, and run {again} already started its task anew in a new session: continue "
            f"that one instead, `ccx resume {again} \"...\"` (starting it anew once more would do the work twice)")
    if task is None:
        task = _task_text(p, prev)
    if task is None:
        raise NothingToResume(
            f"run {rid} ended before its sub-agent had a session (it was cut off, or it failed before that), so there "
            f"is no conversation to continue, and its task text ({p.runs / str(rid) / 'brief.md'}) cannot be read to "
            f"start one anew. Send the task again as a new run: `ccx run --to {prev.get('to') or 'AGENT'} --mode "
            f"{prev.get('mode') or 'write'} \"<the task>\"` (look at `git status` first for anything it already changed)")
    words = (words or "").strip()
    note = RESTART_NOTE.format(run_id=rid)
    if words and task in words:
        return f"{words}\n\n{note}"
    return f"{task}\n\n{note}" + (f"\n\n{words}" if words else "")


def check_resumable(p: Paths, prev: dict, continued: bool = False) -> None:
    """`ccx resume --bg` before it detaches (#1215): raise NothingToResume as the run itself would."""
    if not continued and not prev.get("session_id"):
        _restart_brief(p, prev, "")


def _branch(cwd: Path) -> str | None:
    """#1217: the branch checked out in cwd, "(detached HEAD)" when none is, None outside git or when git cannot say."""
    try:
        from .gitstate import _git
        r = _git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    if r.returncode == 1:                        # -q: HEAD is no symbolic ref, i.e. detached (outside git: 128)
        return "(detached HEAD)"
    return None


def _write_record(run_dir: Path, record: dict) -> None:
    """An abandoned agent can still report a session or exit. Keep its owner's
    intermediate writes from replacing the final record made by --abandon."""
    from . import stop
    if record.get("state") == "running":
        with stop.record_guard(run_dir):
            if not (run_dir / "final.lock").exists():
                ledger.write_record(run_dir, record)
    else:
        ledger.write_record(run_dir, record)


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


@quota.reading_scope()
@_with_beat
def run(req: Request, p: Paths, beat: threading.Event) -> dict:
    from .stop import DispatchStopped, dispatch_guard
    cfg = load_config(p)
    parent = req.queue_run or os.environ.get("CCX_PARENT_RUN")
    dispatch_guard(p, parent)
    depth_guard(cfg)
    if req.subagents == "off":
        req.allow_subagents = False
    timeout = int(cfg["defaults"].get("timeout_sec", 1800))
    stall_sec = stall_seconds(cfg)

    prev = ledger.load_run(p, req.resume_run) if req.resume_run else None
    not_held = None
    if prev:
        # #1216: held from here, before anything is prepared, until this call returns (_with_beat lets go)
        hold = take_session(p, prev, claims=req.explicit_session, not_agent=req.not_agent)
        beat.after.callback(hold)
        not_held = getattr(hold, "not_held", None)   # #1216: this file system takes no lock: the run goes on as before
    cont = bool(prev and req.continued)      # new task, old session: keep the new task's own settings
    from . import takeover_run as takeover
    if prev and req.review_round and not cont:
        req.reviewed_by, req.fix_writer = takeover.reviewers(prev), prev.get("agent")
    # #1215: the run to go on with was cut off before its sub-agent began a session: there is nothing to continue, so a
    # new session gets the task as first given (its brief.md) with these words; without that text, refuse
    restart = bool(prev and not cont and not prev.get("session_id"))
    restart_brief = _restart_brief(p, prev, req.brief, req.restart_task) if restart else None
    if cont:
        req.to = prev["to"]
        req.cwd = Path(prev["cwd"])
        prev_for_settings = None
    else:
        prev_for_settings = prev
    if prev_for_settings:
        req.to = prev["to"]
        req.cwd = Path(prev["cwd"])
        req.mode = prev["mode"]
        named_now = bool(req.model) if req.route is None else _model_named(req)      # the queue picks a model by its own route
        req.route = req.route or prev.get("route")
        req.task, req.step = req.task or prev.get("task"), req.step or prev.get("step")
        from . import takeover_run
        req.provider = req.provider or takeover_run.provider(prev, p, cfg, req.model)
        if req.user_task is None:
            req.user_task = prev.get("user_task")
        # the same task: a lead's `ccx resume` keeps its label (the queue finds a piece's runs by `q:<id>`), its
        # acceptance command (a fix nobody checks is no evidence) and its risk, as ccx's own review fix round does
        req.label = req.label or prev.get("label") or ""
        # #1092: the lead conversation too, so the by-lead views count this run; one the caller named (a resume made
        # from another lead conversation) wins. Not for a board message answered in the session: it is no follow-up
        # of the task, and its row with a lead_session would be picked by find_continuable as the one to continue
        if not req.side_message:
            req.lead_session = req.lead_session or prev.get("lead_session")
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
            if not req.reviewer and prev.get("reviewer"):
                req.reviewer, req.reviewer_kept = prev["reviewer"], True
                if req.review == "auto":
                    req.review = "on"     # as a name always does
        if req.review is None:
            req.review = prev.get("review_mode") or "auto"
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
    holds.free(req.cwd, "git")    # #1656: held until a person has looked: no sub-agent there either
    if req.before_start:
        req.before_start(req, prev, not_held)
        req.before_start = None

    # ledger.new_run_id makes the folder: two runs started in the same second never share one
    run_id = req.run_id or os.environ.pop("CCX_RUN_ID", None) or ledger.new_run_id(p)
    # A resume gets a new run folder, but the same task. A warm session takes a new task.
    queue_id = req.label[2:] if req.label and req.label.startswith("q:") else None
    previous_task = (prev_for_settings or {}).get("task_id") or (prev_for_settings or {}).get("run_id")
    task_id = queue_id or req.task or previous_task or run_id
    run_dir = p.runs / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    cwd = req.cwd.resolve()
    stale_base = None
    base_info = {}
    if req.worktree and req.mode == "write" and not prev:
        try:              # a worktree starts from a commit: say so when the project has work it will not see
            from . import gitstate
            if gitstate.in_git(cwd) and not gitstate.clean(cwd):
                stale_base = gitstate.BASE_NOTE
        except Exception:  # noqa: BLE001 — a note only; never stops the run
            stale_base = None
        cwd = make_worktree(cwd, run_id, base_info=base_info, base=req.worktree_base)
        if stale_base and base_info.get("worktree_base") == "upstream":
            # an upstream base lacks them too, and committing does not bring them in (local_ahead says so)
            stale_base = f"base: {base_info.get('base_ref', 'upstream')}, uncommitted changes not included"

    from . import git_pending
    # #766: in a read run ccx's own status checks get the read-mode git guard too (same switch as the sub-agent's)
    git_scratch = run_dir if req.mode == "read" and (cfg.get("claude_subagent") or {}).get("read_guard", True) else None
    git_before = git_pending.inspect(cwd, scratch=git_scratch)
    branch = _branch(cwd)                 # #1217: a resume says when the project is on another branch than before
    ctx = _project_context(cwd)
    asked_by = _asked_by()
    private = (bool(asked_by) or req.private or os.environ.get("CCX_NO_NOTES") == "1"
               or (prev or {}).get("shared_notes") == "left out")                 # going on from such a job keeps it
    # "read-only" alone made gpt-6-luna/low answer once that it had no tool to read files (E8 run, 2026-10-24)
    mode_text = (f"{READ_PERMISSION}. If finishing really needs edits, do not make them: stop "
                 f"with status blocked and start the summary with {NEEDS_WRITE}: what you would change and why"
                 if req.mode == "read" else "you may edit files in the workspace; keep changes minimal and on-task")
    reviewer = req.caller == REVIEW_CALLER and req.mode == "read"   # ccx's reviewer: reads, runs no tests
    if reviewer:
        # the CLI the reviewer runs on (a provider agent runs on another one's): its tools decide the wording
        pv = provider_of(cfg, req.provider or req.to)
        mode_text = review_permission(pv.get("agent", "claude") if pv else req.to)
    # on whenever the config switch `read_guard` is on, on purpose not whether the hook runs: with the hook off for an
    # old Claude Code, the model writing the options itself is the only protection left. Built once, from the first
    # target: a fall back from Codex to Claude later does not get it (the hook then refuses once and says why)
    if req.mode == "read" and (cfg.get("claude_subagent") or {}).get("read_guard", True):
        _pv = provider_of(cfg, req.provider or req.to)
        if (_pv.get("agent", "claude") if _pv else req.to) == "claude":
            mode_text += READ_GIT_NOTE       # #682: how to write the git commands ccx's read-mode check lets through
    if not req.allow_subagents:
        # codex-cli 0.164 offers its multi_agent v2 tools (spawn_agent ...) even with both features disabled and
        # --ignore-user-config (checked 2026-10-24), so the rule has to be said; the spend watchdog stays as backstop
        mode_text += "; do not start sub-agents of your own (no spawn_agent / Agent tool)"
    # [brief] slim (#428, experimental, default off): see prompts.PROMPT_SLIM. ccx's own reviewer has no builder advice to
    # move out, so for it nothing changes. If guidance.md cannot be written, the run gets the full text as before.
    slim_cfg = slim_brief(cfg)
    fresh = not prev or cont or restart          # a new conversation is started (#1215: a restart too)
    slim, guidance_path, guidance_err = slim_cfg and not reviewer and fresh, None, None
    if slim:
        try:
            guidance_path = run_dir / GUIDANCE_FILE
            guidance_path.write_text(guidance_text(), encoding="utf-8")
        except OSError as x:
            slim, guidance_path, guidance_err = False, None, str(x)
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
    switches = subagent_switches(cfg)
    # a fork run keeps the lead's own start on every Claude attempt (the forked session is resumed with the same
    # flags and prompt; its cache is the point): clean's Claude side and its prompt line stay out of it
    clean_claude = switches["clean"] and not req.fork_lead
    if clean_claude and not reviewer:
        selfcheck += CLEAN_LANG
    chome = clean_home(p, run_id) if switches["clean"] else None    # one empty HOME for the whole run's attempts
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
    # "you are the implementer" only where it is true and the block it refers to is there: a write run with the
    # lead's shared context attached; never ccx's read-only reviewer or a read task
    lead_note = LEAD_NOTE if shared and req.mode == "write" and not reviewer else ""
    guidance_line = GUIDANCE_LINE.format(path=guidance_path) if slim else ""
    def make_fresh_prompt(brief=brief):
        return (PROMPT_SLIM if slim else PROMPT).format(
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
        first_prompt = (CONTINUE_SLIM if slim else CONTINUE).format(
            run_id=run_id, caller=req.caller, cwd=cwd, brief=brief, mode_text=mode_text, selfcheck=selfcheck,
            lead_note=lead_note, guidance_line=guidance_line)
    elif prev and not restart:
        first_prompt = FOLLOWUP.format(run_id=run_id, brief=req.brief)
    else:
        first_prompt = fresh_prompt = make_fresh_prompt()
    from . import user_words
    words, words_meta = ("", {"source": None, "chars": 0}) if private and not req.user_words_file else \
        user_words.capture(req, cfg, p, run_dir, prev_for_settings)
    first_prompt = user_words.attach(first_prompt, words)
    if fresh_prompt is not None:
        fresh_prompt = user_words.attach(fresh_prompt, words)
    (run_dir / "prompt.md").write_text(first_prompt, encoding="utf-8")
    if not prev or restart or cont:
        # the person's own brief: `ccx task resume` restarts from it when the run was killed before its session began
        # (#1215: and `ccx resume`; a restart keeps what its new session was sent, so a restart of it finds the task)
        (run_dir / "brief.md").write_text(restart_brief or req.brief, encoding="utf-8")
    elif not req.side_message:             # for an agent of another vendor that has to go on with the task (_since_then)
        (run_dir / "follow-up.md").write_text(req.brief, encoding="utf-8")

    plan, requested, cheap_dispatch, pv_env, before_budget = first_plan(req, p, cfg, max_esc)
    late_cap = livecap.late(req.max_usd, plan, {k: v[0] for k, v in pv_env.items()}, timeout / 60, req.max_tokens)
    no_price = livecap.unpriced(p, req.max_usd, plan, timeout / 60, req.max_tokens)
    said_unpriced = set((no_price or {}).get("unpriced", ()))
    for said in (late_cap, no_price):             # #1616: before anything is spent, too
        if said:
            print(f"ccx: {said['note']}", file=sys.stderr, flush=True)
    from . import quota, quotaprobe
    quotaprobe.maybe_refresh(p, cfg, [req.to], (req.route or {}).get("quota"))
    if req.route and req.route.get("role_effort_auto"):
        from .roles import effort_receipt
        req.route["role_effort_reason"] = effort_receipt(req.route)
    why_rung = rung_why(req, plan, requested, cheap_dispatch, before_budget)   # after role_effort_reason
    record = {
        "run_id": run_id, "label": req.label, "to": plan[0]["agent"], "caller": req.caller,
        **({"asked_by": asked_by} if asked_by else {}), **({"shared_notes": "left out"} if private else {}),
        **({"parent_run": parent} if parent else {}),
        "task_id": task_id, "dispatch_id": run_id,
        "requested_agent": requested["agent"], "requested_model": requested["model"],
        "agent": None, "model": None, "effort": None,  # populated only after an attempt actually ran
        **({"rungs_not_installed": req.rungs_not_installed} if req.rungs_not_installed else {}),
        "caller_vendor": _vendor(req.caller, cfg),
        "tier": plan[0].get("tier", "rung"), "start_tier": req.tier if not req.model else "rung",
        "mode": req.mode, "cwd": str(cwd), "session_id": prev.get("session_id") if prev else None,
        **({"source_cwd": str(req.cwd.resolve())} if (req.route or {}).get("role") else {}),
        "resumed_from": req.resume_run, "attempts": [], "result": None, "ok": False,
        **({"branch": branch} if branch else {}),
        **({"branch_note": BRANCH_NOTE.format(was=prev["branch"], now=branch)}
           if prev and isinstance(prev.get("branch"), str) and branch and prev["branch"] != branch else {}),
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
        else (int(prev.get("continue_depth") or 0) if prev else 0),
        # follow-ups of the same task in a row (ccx resume, review fix rounds, resuming an interrupted run); a
        # continued session (ccx run auto-continue, --seat) or a board message answered in its session is not: 0
        "resume_chain": (int(prev.get("resume_chain", 0)) + 1) if prev and not cont and not req.side_message else 0,
        "forked_from_lead": bool(req.fork_lead), "ephemeral": req.ephemeral,
        **({"pinned": True, "actual_model": None} if req.pinned else {}),
        "no_fallback": not req.fallback,       # always written: a resume may go to another vendor only when it is false
        **({"stays": req.stays} if req.stays else {}),
        **({"model_named": True} if _model_named(req) else {}),
        **({"pipeline": req.pipeline} if req.pipeline else {}),
        # #1060: unpriced_cap reads these: the cap, and what the chain had before this run (as `_capped` compares)
        **({"max_usd_cap": req.max_usd, "max_usd_chain": [req.chain_usd, req.chain_unknown]}
           if req.max_usd is not None else {}),
        # #1616: with either cap, for the receipt's `cap_used`
        **({"cap_chain": {"usd": req.chain_usd, "tokens": req.chain_tokens, "cache_reads": req.chain_cache_reads}}
           if req.max_usd is not None or req.max_tokens is not None else {}),
        **({"max_usd_late": late_cap} if late_cap else {}),
        **({"max_usd_no_price": no_price["unpriced"]} if no_price else {}),
        "mode_source": req.mode_source, "mode_why": req.mode_why, "check_cmd": req.check, "risk": req.risk,
        **({"check_not_run": req.check_not_run} if req.check_not_run else {}),
        **({"check_origin": req.check_origin} if req.check or req.check_not_run else {}),
        **({"check_spec": req.check_spec} if req.check_origin == plan_check.PLAN and req.check_spec is not None
           else {}),
        "namecheck_mode": req.namecheck,
        **({"brief_warnings": req.brief_warnings} if req.brief_warnings else {}),
        **({"user_task": req.user_task} if req.user_task is not None and
           ((cfg.get("review") or {}).get("mode") == "tests" or
            (cfg.get("review") or {}).get("contract_diag") is True) else {}),
        **({"merge_of": req.merge_of} if req.merge_of else {}),
        # the review the person asked for, which a later resume inherits; a review fix round (forced "on")
        # keeps the setting of the run it fixes
        **({"reviewer": req.reviewer} if req.reviewer else {}),
        "review_mode": ((prev or {}).get("review_mode") or "auto") if req.review_round else req.review,
        "shared_context": shared_meta,
        "user_words": words_meta,
        "subagent_switches": switches,         # [subagent]: what this run's sub-agent loaded (ledger / eval group by it)
        **({"parallel_fork_turns": fork_turns} if fork_turns else {}),
        **({"base_note": stale_base} if stale_base else {}),
        **base_info,
        # whose run this is, from the first write on, for ccx.nested alone: `ccx_pid` / `pid` come with the sub-agent, and
        # that one write can be refused (Windows). The sweep, `ccx stop` and the others go by those two, as before
        "started_by": {"pid": os.getpid(), "start": proc_start(os.getpid()), "host": socket.gethostname(),
                       "clock": max(CLOCK_BASE_AT_START, clock_base())},
    }
    if req.review_round and prev:
        first = (prev.get("attempts") or [{}])[0]
        record["requested_agent"] = prev.get("requested_agent") or first.get("agent") or requested["agent"]
        record["requested_model"] = prev.get("requested_model") or first.get("model") or requested["model"]
        if prev.get("quota_fallback"):
            record["quota_fallback"] = {k: v for k, v in prev["quota_fallback"].items() if k != "prompt"}
        if (prev.get("takeover") or {}).get("to"):
            record["takeover"] = {k: v for k, v in prev["takeover"].items() if k != "prompt"}     # that file is the earlier run's
    from .sessionguard import start
    if queue_id:
        # The queue owns the initial run and its review's fix rounds, not a subsequent resume.
        record["queue_dispatch_id"] = (prev.get("queue_dispatch_id", prev["run_id"])
                                       if req.review_round and prev else run_id)

    def publish():
        start(p, record, lambda: _write_record(run_dir, record))

    if queue_id and prev and not cont and not req.side_message and req.label == prev.get("label"):
        from .queue import note_resume
        note_resume(p, req.resume_run, run_id, publish=publish)
    else:
        publish()
    # A stop may have scanned the hub during preparation, before this record became visible.
    try:
        dispatch_guard(p, parent)
    except DispatchStopped:
        (run_dir / "stop.request").touch()

    # heartbeat: where the pid can't be checked (another machine, or before the sub-agent has started and `ccx_pid` is
    # written), a stale one tells the run is gone. Started with the record (#1050): the steps below (undo snapshot, the
    # check baseline) can take longer than recover.STALE_SEC, and a record with no sign of life is closed by the sweep
    # and `ccx stop`; `beat` is set by _with_beat on every way out of this function
    def _beat():
        while True:
            try:
                (run_dir / "beat").write_text(str(time.time()), encoding="utf-8")
            except OSError:
                pass
            if beat.wait(float(os.environ.get("CCX_BEAT_SEC", "60"))):
                return
    threading.Thread(target=_beat, name=f"ccx-beat-{run_id}", daemon=True).start()
    board_run({**record, "label": req.label or req.brief}, "started")      # as the UI shows it: what was asked
    git_config = None
    repo_before = repofiles.before(cwd) if req.mode == "write" else None

    def look_at_repo_settings() -> None:
        record.pop("repo_settings_not_compared", None)
        try:
            repofiles.hold_changed(repo_before, cwd, record)
        except (OSError, ValueError, RuntimeError) as e:
            # e.g. the hub cannot be written: never the end of a finished run, but no next attempt starts
            record["repo_settings_not_compared"] = f"{type(e).__name__}: {e}"[:300]
    if req.mode == "write":
        # #1656; there are values in it: never into the record
        git_config = gitconfig.state(cwd) if req.git_config_before is None else req.git_config_before
        if git_config is None:
            record["git_config_not_compared"] = True
        # a fresh task takes its own snapshot; a resume or review fix round inherits the one of the run it goes on
        # from (followed back the chain), so its review sees the whole change and `ccx undo` of any link in the
        # chain puts back what the chain changed. Before, a fix run had none: resuming it gave a review no diff.
        # Only while nobody else touched the tree between the links (no commit, no edit): otherwise, and for a
        # board message answered in the session, the run takes a fresh snapshot of its own (chain_snapshot).
        try:
            snap = (chain_snapshot(p, record, cwd, req.resume_run) if prev and not cont and not req.side_message
                    else undo_snapshot(cwd))
        except Exception:  # noqa: BLE001 — a missing git or an odd old record never fails the run
            snap = None
        if snap:
            (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
        # A joined resume reviews the whole chain. review_of is set only after the fix has been reviewed.
        if prev and (not snap or not (cont or req.side_message)):
            try:
                inherit_writers(p, record, prev, snap)
            except Exception:  # noqa: BLE001 — a damaged record never fails the run; nothing is claimed from it
                record["writer_history_incomplete"] = True
    if req.task and req.step:
        learn.checkpoint(p, cwd, "start", req.task, str(req.step), "--agent", plan[0]["agent"])

    def look_at_git_config() -> bool:
        """After anything that could have written it, and before ccx's own next git command there."""
        return gitconfig.settle(git_config, cwd, run_id, record)

    def check_and_look(*args, **kwargs) -> dict:
        out = run_check(*args, **kwargs, watch_git=False)
        look_at_git_config()
        return out

    def on_session(sid: str) -> None:
        record["session_id"] = sid
        _write_record(run_dir, record)       # crash from here on -> `ccx resume <run_id>` still works
        if req.task and req.step:
            learn.checkpoint(p, cwd, "session", req.task, str(req.step), sid)

    session = record["session_id"]
    seen = _codex_seen(prev)          # Codex session -> running usage total already counted
    kids = dict((prev or {}).get("codex_children") or {})   # child sessions it spawned -> totals counted
    record["codex_children"] = kids
    prompt, i, fell_back, swaps, policy_retried = first_prompt, 0, False, 0, False
    dispatch_phase = "first"
    oc, early_check, bg_review = None, None, None
    if cheap_dispatch:
        record["dispatch"] = {"cheap_first": True, "first_rung": plan[0]["rung"], "requested_rung": requested["rung"]}
    stop_file = run_dir / "stop.request"         # written by `ccx stop <run_id>`
    checks = Checks(dispatch.check_config(cfg, cheap_dispatch), cwd, run_dir, record, check_and_look,
                    enabled=bool(req.check or str(req.label or "").startswith(("merge:", "eval-merge:"))),
                    stop_file=stop_file,
                    snapshot=_seen_tree if req.mode == "write" and worktree_repo(cwd) is not None else None)
    want_review = req.mode == "write" and req.review != "off" and not req.ephemeral
    fix_round = bool(prev and req.review_round and not cont)
    follow_up = bool(prev and not cont and not restart)       # the task itself was given to an earlier run
    stays = takeover.stays(req, prev, cfg)       # one switch a job, its fix round included
    reviewed_by = req.reviewed_by
    # who should stay free to review, if somebody else can go on: the reviewer named, and who reviewed the run resumed
    spared = () if fix_round else tuple(dict.fromkeys(
        [*([req.reviewer.split(":", 1)[0]] if req.reviewer else []), *(takeover.reviewers(prev) if follow_up else ())]))
    handed = None                        # the entry of the record about a hand-over whose first text is still to be sent
    kept_back = None                     # why the next attempt was not started, when `oc` still is the one before it
    quota_move = None                    # how many attempts there were when a quota stop moved the job to another agent
    moving: dict | None = None           # a takeover decided on; written to the record once the new agent starts

    def next_agent(wide: bool, tried: tuple[str, ...] = ()) -> tuple[dict | None, dict | None, dict]:
        """(who goes on with this job, what security.allowed_models turned down when that is why nobody does, the agents
        with no model fit for it and why). wide: any agent, not only those a quota stop may switch between."""
        fb, unfit = None, {}
        for exclude in ([tried + spared] if spared else []) + [tried + reviewed_by]:
            unfit = {}
            fb = fb or _fallback_plan(req, p, cfg, spec, exclude=exclude, takeover=wide, why=unfit)
        record["route"] = req.route                     # skill_failed starts one when the run had none
        stopped = (req.allowlist_note or {}).pop("stopped", None)     # #1059: the one to go on is not in the list
        return fb, None if fb else stopped, unfit

    def takeover_prompt(oc: Outcome) -> str | None:
        """What another vendor's agent is sent when it goes on with this job: the task as first given plus the relay
        packet (what changed so far, the last check, the last words). None: a follow-up whose first task text is gone,
        which nobody else can go on with."""
        from . import relaypack
        first_task = _task_text(p, prev) if follow_up else (restart_brief or req.brief).strip()
        if not first_task:
            return None
        body = brief if not follow_up else first_task + _since_then(p, prev)
        if req.mode == "write":
            raw, err = (oc.raw_text or "").strip(), (oc.error or "").strip()
            said = (oc.result or {}).get("summary") or ("" if raw and err.startswith(raw[:200]) else raw)     # not the refusal itself
            chk = {**early_check[1], "stale": early_check[0] < len(record["attempts"])} if early_check else None
            pack = relaypack.build(p, record, cwd, task=first_task, check=chk,
                                   said=said,
                                   spent_usd=req.chain_usd + _spent(record))
            # nothing to pass on: it was refused before it did anything (a quota stop at once)
            if pack["changed_from"] == "unreadable" or any(pack.get(k) for k in ("changed", "check", "said")):
                body += "\n\n" + relaypack.render(pack, with_task=False)
        if follow_up:
            body += ("\n\nWhat is left to do (an independent review asked for it):\n" if fix_round else
                     "\n\nWhat to do now (asked after the work above):\n") + req.brief.strip()
        return user_words.attach(make_fresh_prompt(body), words)
    # #427 [review] skip_when_clean (default off): whether the run is clean needs the check's real result and
    # sensitivity, so the review then waits for the check instead of running beside it. A run that cannot be clean
    # whatever the check says (--review on, a fix round, risk visible / critical, [review] mode = "on") keeps it
    # beside the check
    from .review import skip_when_clean
    from .review_tests import trigger
    rcfg = cfg.get("review") or {}
    could_skip = (skip_when_clean(rcfg) and checks.sensitivity != "off" and req.review == "auto"
                  and not req.review_round and req.risk not in ("visible", "critical") and trigger(rcfg) == "auto")
    defer_review = checks.defer_review or could_skip

    def on_start(pid: int) -> None:
        # what `ccx stop` needs: the child's process tree, and whether this ccx process is still there to close it
        record.update(pid=pid, ccx_pid=os.getpid(), host=socket.gethostname(), child=Path(inv.argv[0]).name)
        # #1045: who those two numbers are now, so a later reader can tell a number another process took over
        for key, who in (("ccx_start", os.getpid()), ("pid_start", pid)):
            start = proc_start(who)
            if start:
                record[key] = start
            else:
                record.pop(key, None)
        _write_record(run_dir, record)

    if req.progress and _progress_wanted():
        threading.Thread(target=_progress, args=(record, beat), daemon=True).start()
    repo_lines: list[str] = []                    # which programs the repository's own settings name, once per line
    mcp_warned = False                            # #778: the MCP warning once per run, not per attempt
    while i < len(plan):
        # #1050, #1340: closed while preparing or between attempts. Start no further sub-agent.
        if (run_dir / "final.lock").exists():
            return _closed_by_another(p, run_id, run_dir)
        if stop_file.exists():                    # stopped between attempts: start nothing more
            oc = Outcome(ok=False, kind="user_stopped", error="stopped by `ccx stop`") if not (oc and oc.ok) else oc
            break
        if look_at_git_config():      # #1656: since the last look, a review may have been ended or a quota read
            oc = _git_stop(oc or Outcome(ok=False, kind="error"), record)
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
        # #1059: the last look before a model starts, whichever step put this rung in the plan (first_plan has already
        # left out the ones ccx adds, so this does not fire in practice; it holds for a step added later). Not kind
        # "model" (that asks for a replacement): the last attempt's kind stays, and with none it is "refused"
        gate = allowlist.verdict(cfg, spec["agent"], spec["model"])
        if not gate["allowed"]:
            step = f"attempt {len(record['attempts']) + 1} ({spec['rung']})"
            _stopped_by_list(record, {"step": step, "agent": gate["agent"], "wanted": gate["wanted"],
                                      "why": gate["why"], "action": "stop"})
            if oc is None:
                oc = Outcome(ok=False, kind="refused", error=f"{step} {gate['why']}")
            kept_back = f"{step} {gate['why']}"
            _write_record(run_dir, record)
            break
        to = spec["agent"]
        record["to"] = to
        cli, extra = pv_env.get(to, (to, {}))       # a provider agent runs on another agent's CLI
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
        held = repofiles.why_not(cli, cwd, req.mode, _loads_repo_settings(cfg, cli, req.mode, perm)) or (
            repofiles.Stop("not started: ccx could not record whether this run changed settings that AI tools load from this "
                           f"repository ({record['repo_settings_not_compared']})") if record.get("repo_settings_not_compared") else None)
        if held:
            record["repo_settings_stop"] = {"agent": to, "kind": cli, "why": held.why}
            if words := repofiles.for_the_person(
                    cli, cwd, held, lang.of_task(cfg, prev and not cont and _task_text(p, prev) or req.user_task or req.brief),
                    first=not record["attempts"] and not req.review_round):
                record["repo_settings_stop"]["for_the_person"] = words
            if oc is None:
                oc = Outcome(ok=False, kind="refused", error=held.why)
            kept_back = held.why
            _write_record(run_dir, record)
            break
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
            perm += claude_slim_flags(cfg, req.mode, req.mcp, agent_tool=req.allow_subagents and not extra
                                      and (req.parallel or not clean_claude))
        if req.ephemeral and not req.keep_session:
            perm += {"claude": ["--no-session-persistence"], "codex": ["--ephemeral"]}.get(cli, [])
        if not req.allow_subagents:
            # --no-subagents: no agents of their own. The slim Claude start has no Agent tool anyway.
            if cli == "codex":
                perm += ["--disable", "multi_agent", "--disable", "multi_agent_v2"]   # v2 tools stay in 0.164: see mode_text
            elif forking:
                # one flag with one value: how the CLI treats a repeated flag is unverified (#650), and a
                # lost read-mode deny (git --output) would be silent
                add_disallowed(perm, ("Agent",))
        elif cli == "codex" and extra:
            # through a provider, Codex's own sub-agents would ask for OpenAI's models on the provider's server; and
            # apps/plugins send every connector's full tool list there: ~210k extra input tokens per request with
            # DeepSeek (codex-cli 0.164, measured 2026-10-24: 219k with them, 10k without)
            perm += ["--disable", "multi_agent", "--disable", "multi_agent_v2", "--disable", "apps",
                     "--disable", "plugins"]
        elif cli == "codex":
            # F10/F13: how many at once and which model stay Codex's own choice; ccx narrows them only when the
            # lead gave a number or quota is tight (config keys from the Codex config reference, read 2026-10-24).
            # Their tokens are added to this attempt and watched against the cap either way.
            from .tiermodels import ladder
            sp = subagents.plan("codex", spec["model"], req.subagents, learn.known_quota(None, p), ladder(cfg))
            if req.pinned:
                # its own sub-agents are given the pinned model too, said out loud: without the key Codex picks their
                # model itself, and ccx would not know which (#917, #1205 review item 1)
                sp = {**sp, "model": spec["model"]}
            record.setdefault("subagent_plan", sp)
            if sp["threads"]:
                perm += ["-c", f"agents.max_concurrent_threads_per_session={sp['threads']}"]
            if sp["model"]:
                perm += ["-c", f'agents.default_subagent_model="{sp["model"]}"']
        if cli == "codex" and switches["codex_lean_tools"] and req.mode != "read":
            # [subagent] codex_lean_tools: a write piece without web search, image generation and goals (read and
            # research runs keep web); apps / plugins too on OpenAI's own server (a provider run has them off above)
            from .agents.codex import LEAN_TOOLS, LEAN_TOOLS_NATIVE
            perm += [*LEAN_TOOLS, *([] if extra else LEAN_TOOLS_NATIVE)]
        if extra and cli == "claude":
            # --bare: auth is strictly ANTHROPIC_API_KEY, OAuth and keychain are never read (claude 2.1.309 --help),
            # so the caller's Claude login can't reach the provider's server
            perm += ["--bare"]
        # opt-in ([review] cache_ttl, default off): ccx's one-shot reviewer is never resumed, so a 1-hour cache
        # write (the subscription default for -p runs) is paid for and never read; lead and builder runs untouched
        ttl = str((cfg.get("review") or {}).get("cache_ttl") or "").strip()
        kw = {"cache_ttl": ttl} if (cli == "claude" and not extra and reviewer and ttl in ("5m", "1h")) else {}
        if cli == "codex" and not switches["codex_memories"]:
            kw["memories"] = False             # [subagent] codex_memories = false: every Codex rung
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
        git_env_on = False
        if cli == "claude" and req.mode == "read":
            if (cfg.get("claude_subagent") or {}).get("read_deny_write_tools", True):
                # #734: permissions.allow from every settings layer merges (your ~/.claude/settings.json too); deny
                # outranks allow at any level, so the file-writing tools stay refused however `tools_read` or an allow
                # rule is set. One flag with one value (a repeated flag is unverified, #650)
                named_tools = named_write_tools(perm)
                add_disallowed(perm, READ_DENIED_TOOLS)
                record["read_deny_write_tools"] = ("on" if not named_tools else
                                                   f"on: denied although you named {', '.join(named_tools)} (tools_read or the permissions)")
                if named_tools and record.get("read_deny_write_tools_warned") != named_tools:
                    record["read_deny_write_tools_warned"] = named_tools
                    print(f"ccx: warning: read mode refuses {', '.join(named_tools)}, which your tools_read or permissions name; "
                          "set [claude_subagent] read_deny_write_tools = false to let a read run use them "
                          "(see docs/threat-model.md)", file=sys.stderr, flush=True)
            else:
                record["read_deny_write_tools"] = "off: [claude_subagent] read_deny_write_tools = false"
            # #778 (experimental): the user's own list of MCP deny rules; no list, no change to the start
            from . import readmcp
            if readmcp.rules(cfg):
                add_disallowed(perm, tuple(readmcp.rules(cfg)))
            guard_state = read_guard_state(cfg, perm)
            record["read_guard"] = guard_state
            # #682 / #747: the repo's own git config can name programs that status/diff/log/blame would run; the same
            # switch as the hook turns off the environment entries that outrank it (ccx/readguard.py git_guard_env)
            git_env_on = bool((cfg.get("claude_subagent") or {}).get("read_guard", True))
            record["read_git_env"] = "on" if git_env_on else "off: [claude_subagent] read_guard = false"
            if guard_state == "on":
                kw["read_guard"] = True        # #706: the parsed-argument check, on top of the deny list
                if req.check:
                    kw["read_guard_allow"] = (req.check,)   # the acceptance command, allowed exactly as above
            elif record.get("read_guard_warned") != guard_state:
                record["read_guard_warned"] = guard_state
                print(f"ccx: warning: read-mode guard is {guard_state}; only the deny list stops git --output, "
                      "and a Bash(*)-style allow in your settings lets shell writes through (see docs/threat-model.md)", file=sys.stderr, flush=True)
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
        from .timeouts import deadline_prompt
        sent = prompt
        # #733: decided per attempt, on the CLI that really runs: Claude's own CLI (not through a provider), read mode,
        # not ccx's reviewer, switch on. A fallback or capacity switch to Codex gets the fresh prompt without it.
        if cli == "claude" and not extra and req.mode == "read" and not reviewer and read_project_notes(cfg):
            sent = with_project_notes(prompt, slim)
        elif cli == "codex" and kw.get("repo_settings") is False and not reviewer:
            sent = with_project_notes(prompt, slim)          # Codex leaves AGENTS.md out with the settings
        elif cli == "antigravity" and req.mode == "read":     # per attempt too: whichever way a run changes agent
            sent = for_antigravity_read(prompt)
        if sent != prompt and prompt is first_prompt and not record["attempts"]:
            (run_dir / "prompt.md").write_text(user_words.attach(sent, words), encoding="utf-8")
        text = deadline_prompt(user_words.attach(sent, words), cfg, timeout)
        if handed is not None:            # kept to be read later: prompt.md is what the first agent was sent
            handed["prompt"], handed = takeover.keep_prompt(run_dir, text), None
        inv = BUILDERS[cli](model=spec["model"], effort=spec["effort"], perm=perm, cwd=cwd,
                           prompt=text,
                           run_dir=run_dir, resume_id=resume_id, lean=spec["lean"], **kw)
        if cli == "claude" and req.mode == "read":
            from . import readmcp          # #778: judged on the final argv (lean runs add --strict-mcp-config late)
            record["read_mcp_tools"], mcp_warn = readmcp.state(inv.argv, cfg)
            if mcp_warn and not mcp_warned:
                mcp_warned = True
                print(f"ccx: warning: {mcp_warn}", file=sys.stderr, flush=True)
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
        child_env = _child_env(cli, run_id, env, provider=bool(extra), clean_home=chome, cfg=cfg, agent=to,
                               report=env_report, argv=inv.argv)
        if git_env_on:
            # `git -c` writes GIT_CONFIG_PARAMETERS, which outranks the GIT_CONFIG_COUNT entries above; git_guard_env
            # has turned the caller's settings into entries ahead of ours, so the variable itself must not stay
            for k in [k for k in child_env if k.upper() == "GIT_CONFIG_PARAMETERS"]:
                child_env.pop(k)
        from .credential_guard import protect, record_guard
        try:
            guard = protect(cli, inv, cfg, req.cwd, child_env)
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
        # At hand-off, a tree back at the review base carries no earlier contributions. Otherwise compare
        # the next attempt with what it actually inherited, including new files. Unknown counts as written.
        before_handoff = None
        vendor = agents.vendor(to, cfg)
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
                before_handoff = _handoff_state(cwd)
        t0 = time.time()
        # the attempt in flight: if this process dies, `ccx stop` / the sweep turn it into an attempt (ccx/recover.py)
        record["current"] = {"n": len(record["attempts"]), "agent": to, "vendor": vendor, "cli": cli,
                             "tier": spec.get("tier"),
                             "rung": spec["rung"], "model": spec["model"], "effort": spec["effort"], "t0": t0,
                             "before": seen.get(resume_id) if cli == "codex" else None, **env_report}
        record_guard(record, record["current"], guard)
        if vendor_change:
            _write_record(run_dir, record)      # persist the incoming vendor even if ccx dies as it starts
            if (run_dir / "final.lock").exists():       # --abandon during the checks above: that write was left out
                return _closed_by_another(p, run_id, run_dir)
        if moving:
            record["takeover"], moving = moving, None
            _write_record(run_dir, record)
        hb = _Heartbeat(p, cwd, req.task if req.step else None, cli)
        events = _EventLog(run_dir / f"events.{len(record['attempts'])}.log")
        own_home = child_env.get("CLAUDE_CONFIG_DIR")
        cap = livecap.for_attempt(
            p, req.max_usd, req.chain_usd + _spent(record), to, cli, spec["model"],
            lambda text, _s=resume_id, _f=forking, _b=seen.get(resume_id): livecap.so_far(
                cli, livecap.session_now(record, _s, _f), text, cwd, t0, _b,
                Path(own_home).expanduser() if own_home else None, kids if req.allow_subagents else None), since=t0,
            tokens=(req.max_tokens, req.chain_tokens + _tokens(record)["tokens"]),
            unread=lambda text, _s=resume_id, _f=forking: not livecap.over(cli, text) and recover.unread(
                cli, livecap.session_now(record, _s, _f), t0))
        late_now = livecap.late(req.max_usd, [spec], {to: cli}, timeout / 60, req.max_tokens)
        if late_now and to not in (record.get("max_usd_late") or {}).get("agents", ()):     # moved to it on the way
            print(f"ccx: {late_now['note']}", file=sys.stderr, flush=True)
            record["max_usd_late"] = late_now
        no_price = livecap.unpriced(p, req.max_usd, [spec], timeout / 60, req.max_tokens)
        if no_price and not said_unpriced.issuperset(no_price["unpriced"]):
            print(f"ccx: {no_price['note']}", file=sys.stderr, flush=True)
            said_unpriced.update(no_price["unpriced"])
            record["max_usd_no_price"] = sorted(said_unpriced)
        kids_watch = _spend_watch(p, cfg, cli, spec, record, t0, req.budget_usd, cwd) if req.allow_subagents else None
        watch, watch_every = livecap.together(
            cap, kids_watch,
            float((cfg.get("subagents") or {}).get("watch_every_sec", 20)))

        def on_line(line, _log=events, _cap=cap):
            _log.add(line)
            if _cap:
                _cap.add(line)
        try:
            oc, so, se = execute(cli, inv, timeout, child_env,
                                 on_session=on_session, watch=watch, watch_every=watch_every,
                                 on_start=on_start, stop_file=stop_file, stall_sec=stall_sec, on_line=on_line)
        except BaseException:
            # Ctrl+C or a crash in ccx itself (execute has killed the tree): count what was spent, keep it resumable
            hb.close()
            try:
                look_at_git_config()        # a resume starts from the config as it is then: said now or never
                look_at_repo_settings()
                _write_record(run_dir, record)
                recover.close_dead(p, run_id, "killed", "interrupted",
                                   f"ccx itself was interrupted; continue with `ccx resume {run_id}`", "run")
                board_run(ledger.load_run(p, run_id), "finished")
            except Exception:  # noqa: BLE001 — never hide the original exception
                pass
            raise
        finally:
            hb.close()
            events.close()
        git_held = look_at_git_config()
        look_at_repo_settings()           # before anything else starts here
        if (run_dir / "final.lock").exists():     # --abandon: leave the result alone and start no check or review
            return _closed_by_another(p, run_id, run_dir)
        ended = (record.get("pid"), record.get("pid_start"))        # for what it may have left running (takeover_run)
        record["pid"] = None          # #828: the child is gone; a late `ccx stop` must not kill a pid the OS has reused
        _write_record(run_dir, record)
        dt = round(time.time() - t0, 1)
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
        same_total = None                       # Codex: its session's total, when this attempt added nothing to it
        recovered, partial = None, oc.usage_unsaid and oc.kind in learn.REFUSED_ON_THE_SPOT
        # #1214: a sub-agent that ended mid-run from outside (killed by the system or another program) failed with no
        # final usage line and no price of its own: read back like a stopped one
        lost = oc.kind == "error" and bool(oc.started_at) and oc.cost_usd is None
        used = any((oc.usage or {}).values())
        # #1616: one that prints a result and goes on for another turn (Claude) can be stopped by the cap in it: that
        # result's usage is the first turn's, the cap counted both
        later_turn = used and agents.get(cli).turns_after_result and oc.kind == "max_usd"
        # one that ran out of quota on the way may have done a lot before it (Codex names no usage then); refused at once,
        # nothing is found and it stays at nothing
        refused = oc.kind in ("quota", "capacity")
        if (oc.kind in ("timeout", "over_budget", "max_usd", "user_stopped") or lost or refused) and (not used or later_turn):
            # killed before its final usage line: read back what it spent (Claude's transcript, Codex's session file)
            sid = oc.session_id or session
            ch = child_env.get("CLAUDE_CONFIG_DIR")
            recovered = recover.partial_usage(cli, sid, so, cwd, since=t0, before=seen.get(sid),
                                              home=Path(ch).expanduser() if ch else None)
            oc.usage = recovered[0] or oc.usage
            if refused and not any(recovered[0].values()):
                same_total, recovered = recovered[1], None
                partial = partial or recover.unread(cli, sid, t0)       # it did use something: unknown, not nothing
            # #1214, #818: it reached its session and nothing could be read back: what it spent is unknown, not 0. Not
            # for a failure the CLI itself explained (an API 400 at once): that one spent nothing, as before. What its
            # stream surely shows (Claude's input and cache counts, not the placeholder output) is a known lower bound
            # the caps count; `usage_partial` keeps the attempt's cost unknown (learn.cost_unknown) all the same
            if sid and not refused and not any((oc.usage or {}).values()) and not (lost and _cli_said_why(oc, se)):
                oc.usage = recover.stream_floor(cli, so)
                partial = bool(oc.usage)
            if later_turn:
                oc.cost_usd = None                  # the first turn's
                if not recovered[0]:                # no transcript to read: what its stream shows is a lower bound
                    oc.usage = livecap.at_least(oc.usage, recover.stream_floor(cli, so))
                    recovered, partial = None, True
        n = len(record["attempts"])
        events.finish(so)
        timeout_detail = None
        if oc.kind == "timeout":
            from .timeouts import timeout_context
            timeout_detail = timeout_context(cli, so, run_snapshot(p, record))
        if cli == "claude" and not extra and "rate_limit_event" in so:
            try:                       # Claude's quota windows only show up here: keep them for pacing
                from . import quota
                quota.save_claude(p, quota.rate_limit_events(so))
            except Exception:  # noqa: BLE001
                pass
        if se:
            (run_dir / f"stderr.{n}.log").write_text(se, encoding="utf-8")
        session = oc.session_id or session
        codex_total = None
        blind = getattr(kids_watch, "blind", [])     # its own sub-agents' sessions whose usage cannot be read (#1564)
        if recovered and cli == "codex":
            codex_total = recovered[1]          # already this attempt's own usage; remember the running total
            if codex_total and oc.session_id:
                seen[oc.session_id] = codex_total
            if refused and oc.session_id:           # its own sub-agents', as when it names its usage itself
                blind = []
                oc.usage = _add_children(oc.usage, oc.session_id, t0, kids, blind)
        elif cli == "codex" and (oc.usage or same_total):
            codex_total = same_total or _codex_total(oc.usage)
            if resume_id and resume_id in seen and not same_total:
                oc.usage = _codex_growth(codex_total, seen[resume_id])
            if oc.session_id:
                seen[oc.session_id] = codex_total
                blind = []
                oc.usage = _add_children(oc.usage, oc.session_id, t0, kids, blind)
        partial = partial or bool(blind and oc.usage)       # what is known counts for the caps, the cost is unknown
        if (prior_total and cli == "claude" and oc.usage and oc.cumulative_from and not recovered
                and oc.session_id == resume_id):
            from .agents.claude import claude_growth
            grown = claude_growth(oc.usage, oc.cost_usd, prior_total, oc.cumulative_from)
            if grown:                  # #817: this attempt's own part of the session's running totals
                oc.usage, oc.cost_usd = grown
        if resume_id and oc.own_usage and oc.session_id == resume_id and not recovered:
            # #1691: Antigravity's result counts the conversation from its start. A total with no step that says what
            # this process used: unknown, not the total
            partial = partial or any(oc.usage.values()) and not any(oc.own_usage.values())
            oc.usage = oc.own_usage
        req_usages = None
        if cli == "claude" and not extra and oc.usage:
            try:                       # a request over the model's long-prompt threshold is priced higher (#759)
                from . import reqstats
                if req.ephemeral and not req.keep_session:       # no transcript is kept: the stream is all there is
                    req_usages = reqstats.claude_request_usages(so.splitlines())
                else:                  # #811: the transcript's outputs are final, the stream's are placeholders;
                    ch2 = child_env.get("CLAUDE_CONFIG_DIR")      # read now, before sessions.archive moves the file
                    req_usages = reqstats.priced_requests(so, oc.session_id, inv.cwd or cwd, t0, oc.usage,
                                                          Path(ch2).expanduser() if ch2 else None)
            except Exception:  # noqa: BLE001 — only refines the estimate
                req_usages = None
        ae = learn.price_usd(p, to, spec["model"], oc.usage, ts=t0, requests=req_usages) if oc.usage else None
        if cap and oc.kind == "max_usd" and recovered and recovered[0]:      # the cap counted its own sub-agents too
            missed: list = []
            oc.usage, extra_usd = livecap.with_children(
                cli, oc.usage, session, cwd, t0, Path(own_home).expanduser() if own_home else None, kids, cap.price, missed)
            blind, partial = missed or blind, partial or bool(missed)
            ae = None if ae is None else ae + extra_usd         # no price: unknown, never $0 (#1060)
        record["attempts"].append({
            "dispatch_id": record["dispatch_id"],
            **({"receipt": record["receipt"]} if "receipt" in record else {}),
            **({"credential_guard": guard} if guard is not None else {}), **env_report,
            **({"dispatch_phase": dispatch_phase} if cheap_dispatch else {}),
            "agent": to, "vendor": vendor, "tier": spec.get("tier"), "rung": spec["rung"], "model": spec["model"],
            "effort": spec["effort"], "ok": oc.ok, "kind": oc.kind, "seconds": dt, "usage": oc.usage,
            **({"timeout_context": timeout_detail} if timeout_detail is not None else {}),
            **({"stalled": True} if oc.stalled else {}),
            # #392: CLI launch and first event (wall clock), the gap between them (monotonic); absent: never started
            **({"started_at": oc.started_at, "first_event_at": oc.first_event_at,
                "startup_seconds": oc.startup_seconds} if oc.started_at else {}),
            # through a provider the CLI still prices with its own vendor's table: only ccx's price is right
            "cost_usd": None if extra else oc.cost_usd, "ae_usd": round(ae, 6) if ae is not None else None,
            "error": oc.error, "auth_problem": oc.auth_problem, "retry_after": oc.retry_after,
            "session_id": oc.session_id, "substituted_for": spec.get("substituted_for"),
            **({"recovered": True} if recovered and oc.usage else {}),
            **({"usage_partial": True} if partial else {}),
            **({"subagents_unread": {"n": len(blind), "note": _blind_note(len(blind))}} if blind else {}),
            **({"permission_denials": oc.permission_denials} if oc.permission_denials is not None else {}),
            **({"codex_total": codex_total} if codex_total else {})})
        if req.mode == "write":
            if not oc.started_at:
                record["attempts"][-1]["contributed"] = False
            elif (before_handoff and handoff_visible(cwd, HANDOFF_TIMEOUT)
                  and _handoff_state(cwd) == before_handoff):
                record["attempts"][-1].update(contributed=False, contribution_check=HANDOFF_CONTENT_CHECK)
        if capacity_signal:
            record["attempts"][-1]["capacity_stop"] = capacity_signal
        if req.pinned:
            from . import actual_model
            record["actual_model"] = record["attempts"][-1]["actual_model"] = actual_model.read(
                cli, so, session, t0, bool(resume_id), child_env)
        try:                           # how many requests, how big each one's input (ccx/reqstats.py): display only
            from . import reqstats
            record["attempts"][-1].update(reqstats.fields(reqstats.attempt_inputs(cli, so, oc.session_id or session,
                                                                                   t0), fresh_session=not resume_id))
        except Exception:  # noqa: BLE001 — a ruler, never a reason to fail the run
            pass
        record["session_id"] = session
        record["tier"] = spec.get("tier", "rung")
        record.update(agent=to, model=spec["model"], effort=spec["effort"])
        record["actual_first_rung"] = actual_first_rung(record["attempts"])
        if oc.kind == "max_usd":                 # #1616: stopped while it worked; what follows is the lead's to decide
            spent = (req.chain_tokens + _tokens(record)["tokens"] if cap.hit.get("unit")
                     else round(req.chain_usd + _spent(record), 4))
            record["max_usd"] = {**cap.hit, "spent": max(spent, cap.hit["spent"]), "stopped_before": livecap.REST}
        _write_record(run_dir, record)
        if git_held:
            oc = _git_stop(oc, record)
            _write_record(run_dir, record)
            break
        if oc.kind in ("stale_receipt", "max_usd"):
            break
        if oc.kind == "quota":
            try:                       # H2: what made this a quota stop, kept to check the call later
                from . import quota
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
        rejected = _policy_rejections(se) if status == "blocked" else []
        if rejected:
            # the sandbox, not the model, stopped it: says nothing about ability, and a stronger model won't help
            record["attempts"][-1]["kind"] = "policy"
            _write_record(run_dir, record)
            if not policy_retried and session:
                policy_retried = True
                prompt = POLICY_RETRY.format(run_id=run_id, rejected="\n".join(rejected))
                continue                          # same rung, same session
        if oc.kind == "capacity":
            remaining, envs, unfit = [], None, {}
            if not prev or cont:
                remaining, envs, fell_back = capacity.next_plan(
                    req, p, cfg, plan, i, record["attempts"], fell_back, unfit)
                remaining = careful(req, p, cfg, remaining)
            else:
                unfit[""] = "a resumed run stays with its agent when a model is at capacity"
            stopped = (req.allowlist_note or {}).pop("stopped", None)     # #1059: the target is not in the list
            if stopped and not remaining:
                _stopped_by_list(record, {**stopped, "step": f"the capacity switch from {spec['rung']}"})
                unfit[stopped["agent"]] = f"{stopped['wanted']} is not in security.allowed_models"
            target = remaining[0]["rung"] if remaining else None
            record["route"] = req.route             # as after a model swap below
            record.setdefault("capacity_recovery", []).append({
                "from": spec["rung"], "to": target, "reason": "model_at_capacity",
                "action": "switch" if target else "stop",
                **({"why": "; ".join(f"{ag}: {w}" if ag else w for ag, w in unfit.items())} if unfit and not target else {}),
                **capacity.transition(spec, remaining[0] if remaining else None, cfg)})
            _write_record(run_dir, record)
            if not remaining:
                break
            if envs:
                pv_env.update(envs)
            plan = plan[:i + 1] + remaining
            if fresh_prompt is None:
                fresh_prompt = user_words.attach(make_fresh_prompt(), words)
            prompt, session, dispatch_phase = fresh_prompt, None, "recovery"
            i += 1
            continue
        if oc.kind == "quota":
            wide = takeover.enabled(cfg)
            fb, listed, unfit = (None, None, {}) if stays or fell_back else next_agent(wide)
            next_prompt = takeover_prompt(oc) if fb else None
            if listed:
                _stopped_by_list(record, {**listed, "step": f"the quota fallback from {spec['rung']}"})
            if not next_prompt:         # said, not only "stopped on its quota" (#1199)
                why = stays or (takeover.MOVED if fell_back else takeover.why_not(
                    p, cfg, to, listed=listed, no_task=bool(fb), reviewed=reviewed_by, unfit=unfit, takeover=wide))
                # its own key: quota_fallback means it did switch (daily stats count it so)
                record["quota_no_switch"] = {"from": to, "why": why, "message": f"{to} 限额已停，没有改派（{why}）"}
                _write_record(run_dir, record)
                fb = None
            if fb:
                fell_back = True
                reset = oc.retry_after
                if not reset:
                    windows = quota.pressure(p)["pace"].get(to) or {}
                    reset = max((w.get("resets_at") or 0 for w in windows.values()), default=0) or None
                record["quota_fallback"] = {"from": to, "to": fb["agent"], "resets_at": reset,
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
        if oc.kind == "quota" and cli == "codex" and to == "codex" and not extra                 and not req.ephemeral and req.caller != "ccx-review":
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
                       **({"tier": spec["tier"]} if spec.get("tier") else {})}
            if new:
                swaps += 1
                plan = plan[:i + 1] + [new] + [x for x in plan[i + 1:] if x["model"] != spec["model"]]
                dispatch_phase = "recovery"
                prompt, session = first_prompt, None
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
        if (req.check and (oc.ok and status in ("done", "partial") or
                          cheap_dispatch and status in ("blocked", "failed"))
                and i + 1 < len(plan) and not oc.auth_problem):
            # "done" but ccx's own run of the check fails: that is a failure too, so climb while a rung is left.
            # Before, only blocked/failed escalated, and a cheap model that wrongly said done stopped there
            # (needed once tradeoff = save picks cheap models first, 2026-10-25)
            if want_review and not defer_review and not stop_file.exists():
                bg_review = _start_review(req, p, cfg, record, cwd, run_dir, oc.result)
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
            insensitive_retry = (dispatch.sensitivity_retry(cfg, chk, cheap_dispatch, dispatch_phase)
                                 and spec["rung"] != requested["rung"])
            if (dispatch.unverified(cfg, chk, cheap_dispatch, dispatch_phase) and spec["rung"] != requested["rung"]
                    and not _self_checked_now(p, record, cwd, chk)):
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
            if (not chk["passed"] and not chk.get("broken") and (not only_baseline(chk) or insensitive_retry)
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
                retry_tail = chk.get("retry_tail", chk["tail"])
                # #856: the retry shows the check in the spelling the first prompt used (shown_check is req.check unless a
                # Claude write run on Windows was shown the slash form); Codex and a check that is not req.check keep theirs
                shown = (shown_check if chk["cmd"] == req.check and (cli == "claude" or shown_check != req.check)
                         else chk["cmd"])
                summary = f"you said done, but `{shown}` failed (exit {chk['exit']}):\n{retry_tail[-400:]}"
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
                    prompt = CHECK_RETRY.format(run_id=run_id, cmd=shown, exit=chk["exit"],
                                                tail=str(retry_tail or "")[-CHECK_TAIL_CHARS:],
                                                model_line=CHECK_RETRY_SAME if same else CHECK_RETRY_STRONGER)
                    record["attempts"][-1]["retry"] = "focused"
                    _write_record(run_dir, record)
                elif nxt["agent"] == to and session:
                    prompt = ESCALATE.format(run_id=run_id, status="check_failed", summary=summary)
                else:
                    prompt, session = first_prompt, None
                    if chk.get("new_failures"):
                        prompt += "\n" + retry_tail
                dispatch_phase = "escalation"
                i += 1
                continue
            if (chk["passed"] and req.mode == "write" and left is not True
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
                    prompt, session = first_prompt, None
                dispatch_phase = "escalation"
                i += 1
                continue
        stuck = (not cheap_dispatch and ((not oc.ok and oc.kind == "error") or status in ("blocked", "failed"))
                 or cheap_dispatch and dispatch.retry_cli(oc.ok, oc.kind))
        if stuck and i + 1 < len(plan) and plan[i + 1]["agent"] == to and (session or cheap_dispatch) and not oc.auth_problem:
            prompt = (ESCALATE.format(run_id=run_id, status=status or "error",
                                     summary=((oc.result or {}).get("summary") or oc.error or "")[:400])
                      if session else first_prompt)
            dispatch_phase = "escalation"
            i += 1
            continue
        if stuck and i + 1 < len(plan) and plan[i + 1]["agent"] != to and not oc.auth_problem:
            # the ladder goes on on another agent (e.g. DeepSeek -> Claude): its own fresh session, the same brief
            prompt, session = first_prompt, None
            dispatch_phase = "escalation"
            i += 1
            continue
        if not req.ephemeral and takeover.enabled(cfg) and takeover.stopped_midway(oc) and not stop_file.exists():
            # the agent's program ended without a result and no rung of its own is left: once, another vendor's agent
            # goes on from the files as they are
            note = {"from": to, "to": None, "why": (oc.error or "ended without a result")[:200]}
            tried = tuple(dict.fromkeys(a["agent"] for a in record["attempts"]))
            stay = stays or (takeover.MOVED if fell_back else None)
            left = None if stay else takeover.still_running(*ended)
            fb, listed, unfit = (None, None, {}) if left or stay else next_agent(True, tried)
            next_prompt = takeover_prompt(oc) if fb else None
            if next_prompt:
                fell_back, moving = True, {**note, "to": fb["agent"], **({"chosen": fb["why"]} if fb.get("why") else {})}
                handed = moving
                plan = plan[:i + 1] + [fb]
                dispatch_phase = "recovery"
                prompt = first_prompt = fresh_prompt = next_prompt
                session = None
                i += 1
                continue
            if listed:
                _stopped_by_list(record, {**listed, "step": f"the takeover from {spec['rung']}"})
            not_switched = "nobody took over: " + (stay or takeover.why_not(
                p, cfg, to, left=left, listed=listed, no_task=bool(fb), tried=tried, reviewed=reviewed_by, unfit=unfit))
            if (record.get("takeover") or {}).get("to"):       # the one that had taken over stopped midway as well
                record["takeover"]["then"] = {**note, "not_switched": not_switched}
            else:
                record["takeover"] = {**note, "not_switched": not_switched}
            _write_record(run_dir, record)
        break

    kept_back = kept_back or (oc.error if oc else None) or "stopped before it started"
    if moving:                           # decided, but a stop, the spending cap or the model list came first
        record["takeover"] = {**moving, "to": None,
                              "not_switched": f"nobody took over: {kept_back}"[:300]}
        _write_record(run_dir, record)
    if quota_move == len(record["attempts"]):      # the same after a quota stop: the other agent never started
        gone = record.pop("quota_fallback")["from"]
        why = kept_back[:300]
        record["quota_no_switch"] = {"from": gone, "why": why, "message": f"{gone} 限额已停，没有改派（{why}）"}
        _write_record(run_dir, record)
    if (run_dir / "final.lock").exists():     # --abandon can land during the last attempt's checks
        if bg_review is not None:
            _finish_review(bg_review, record, p, keep=False)
        return _closed_by_another(p, run_id, run_dir)
    status = (oc.result or {}).get("status")
    if record.get("parallel_fork_turns") and any(a.get("agent") != "codex" for a in record["attempts"]):
        record["parallel_fork_turns_moved"] = True    # it went on another agent: no spawn_agent there (M3 drops it)
    record.update(result=oc.result, ok=oc.ok, error=None if oc.ok else oc.error,
                  auth_problem=oc.auth_problem, kind=oc.kind,
                  state="stopped" if oc.kind == "user_stopped" else "finished")
    if oc.kind == "timeout" and record["attempts"]:
        record["timeout_context"] = record["attempts"][-1]["timeout_context"]
        if oc.stalled:
            record["stalled"] = True
    if stop_file.exists():
        record["stop_requested"] = True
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
            bg_review = _start_review(req, p, cfg, record, cwd, run_dir, oc.result)
        if reuse:
            record["check"] = early_check[1]
        else:
            chk_started = wall_now()
            record["check"] = checks(req.check)
            if record["attempts"]:
                _time_check(record["attempts"][-1], record["check"], chk_started)
        check_passed = record["check"]["passed"]
        if record["check"].get("broken"):
            # the command tested nothing (pytest exit 4/5): no verdict on the work, the lead fixes the check
            record["kind"], check_passed = "check_broken", None
        elif not check_passed and not record["check"].get("stopped"):
            # the sub-agent said it was done; the check says otherwise: that's a failure, and it is learned as one
            record["kind"] = BASELINE_FAILED if only_baseline(record["check"]) else "check_failed"
    elif cheap_dispatch and same and not record.get("git_held"):
        record["check"] = early_check[1]
        check_passed = record["check"]["passed"]
        if not check_passed and not record["check"].get("stopped"):
            record["kind"] = ("check_broken" if record["check"].get("broken") else
                              BASELINE_FAILED if only_baseline(record["check"]) else "check_failed")
    if stop_file.exists() and oc.kind != "user_stopped" and record.get("check"):
        # #828: `ccx stop` came after the sub-agent ended. A check still running was ended (no verdict); one that had
        # finished keeps its result. Start nothing more: no review, no fix round; the run ends as stopped
        oc, check_passed = _mark_stopped(oc, record), None
    if record.get("git_held") and oc.ok:          # the check did it
        oc, check_passed = _git_stop(oc, record), None
    no_review = ("check_failed", "check_broken", BASELINE_FAILED, "user_stopped", "env")
    if (run_dir / "final.lock").exists():
        if bg_review is not None:
            _finish_review(bg_review, record, p, keep=False)
        return _closed_by_another(p, run_id, run_dir)
    if bg_review is not None:
        _finish_review(bg_review, record, p, keep=record.get("kind") not in no_review)
    elif want_review and record.get("kind") not in no_review:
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
    res_now = oc.result or {}
    if (req.mode == "read" and oc.ok and status in ("done", "partial") and record.get("kind") in (None, "ok")
            and not str(req.label or "").startswith("discuss") and no_answer(res_now, req.user_task)):
        # 2026-10-31 install walkthrough: the README's first example (a read run on T1) came back 4/4 with an empty
        # answer and the receipt said ok. A read run's answer is its summary: none is not a success
        record["kind"] = "no_answer"
    if no_change:
        # r5: an apply_patch that failed was reported as ok, and a check passed on the untouched tree. Only a label
        # (no retry: the task may already have been met): not a success, the lead decides. A failed or broken
        # check, or review issues, keep their own kind; the check is marked as run on the unchanged tree.
        record["no_changes"] = True
        if record.get("check"):
            record["check"]["unchanged_tree"] = True
        if record.get("kind") in (None, "ok"):
            record["kind"] = "no_changes"
    if (run_dir / "final.lock").exists():     # a review can outlive abandonment too
        return _closed_by_another(p, run_id, run_dir)
    if req.task and req.step and oc.kind != "stale_receipt":
        if oc.kind in ("quota", "capacity", "timeout", "user_stopped"):
            args = ["fail", req.task, str(req.step), "--reason", "quota" if oc.kind == "quota" else "error",
                    "--note", f"ccx run {run_id}: {oc.kind}; resume with `ccx resume {run_id}`"]
            if oc.retry_after:
                args += ["--retry-after", str(oc.retry_after)]
            learn.checkpoint(p, cwd, *args)
        elif not oc.ok or status in ("blocked", "failed"):
            learn.checkpoint(p, cwd, "fail", req.task, str(req.step), "--reason",
                             "blocked" if status == "blocked" else "error", "--note", f"ccx run {run_id}")
        else:
            learn.checkpoint(p, cwd, "note", req.task, f"ccx run {run_id} returned {status}; verify, then"
                             f" `ccx verify {run_id} --ok 1|0`", "--step", str(req.step))
    # provisional learning: a definite failure, or a success the sub-agent itself checked.
    # `ccx verify` (the lead's verdict) adds or corrects this later.
    # Review writes the final kind to the record. The earlier worker outcome can still say ok.
    # Keep learning from a definite check failure, never reward an unresolved review.
    checked = check_passed is True or (not record.get("check") and
                                        positive_self_report((oc.result or {}).get("verification")))
    verified = check_passed is False or (checked and not record.get("stop_requested")
                                         and not record.get("max_usd")
                                         and review_status(record) in ("passed", "missing", "skipped", "not-independent"))
    if oc.kind not in ("quota", "capacity", "auth", "timeout", "model", "needs_write", "split", "over_budget", "user_stopped",
                       "max_usd", "review_issues", "review_failed", "env", "stale_receipt") and record.get("kind") not in ("check_broken", BASELINE_FAILED, "no_changes", "no_answer") and (status in ("blocked", "failed") or not oc.ok
                                                        or (status == "done" and verified)):
        try:
            learn.record_outcomes(p, record, final_ok=oc.ok and status == "done" and check_passed is not False)
            record["learned"] = "auto" if (record.get("route") or {}).get("b") is not None else None
        except Exception:  # noqa: BLE001 — learning is best effort
            pass
    if req.mode == "write":
        if look_at_git_config() and oc.ok:         # during the review, or by something the sub-agent left running
            oc = _git_stop(oc, record)
        snap = None
        try:                               # what changed, so the lead needs no `git diff --stat` of its own
            snap = run_snapshot(p, record)
            ds = diffstat(snap)
        except Exception:  # noqa: BLE001 — a missing git never fails the run
            ds = None
        if ds:
            record["diffstat"] = ds
        try:                               # #334: a worktree run's work is left uncommitted for the lead to commit
            cs = commit_state(cwd, snap)
        except Exception:  # noqa: BLE001 — a missing git never fails the run
            cs = None
        if cs and (cs["uncommitted"] or cs["committed"]):
            record["commit_state"] = cs
        look_at_repo_settings()              # once more: the check and what it started may have written there
        mark_run_end(run_dir, cwd)           # the tree as this run left it: a resume inherits only if still so
        if checks.snapshot is not None:
            # #1054, for `ccx autonomy merge`: the tree the check saw, only if it is still that now, after the review
            record["checked_tree"] = checks.tree if checks.tree and _seen_tree(cwd) == checks.tree else None
        chk = record.get("check") or {}
        want_cov = bool(chk.get("cmd")) and chk.get("reason") != "namecheck"
        if snap and ("edited_tests" not in record or want_cov):
            # changed pre-existing tests are flagged for every write run, not only when a review step ran
            # (review off, an ephemeral run): the lead looks at those first. P1-10: the check's record says which
            # test files it ran and which of them this run changed or wrote (display only)
            diff, ed = None, record.get("edited_tests") or []
            try:
                from .review import changes, edited_tests
                diff = changes(cwd, snap)[1]
                ed = ed or edited_tests(diff)
            except Exception:  # noqa: BLE001 — weak evidence only
                pass
            if want_cov and diff is not None:
                try:
                    from . import coverage
                    chk["covers"] = coverage.summarize(chk["cmd"], cwd, Path(snap.get("repo") or cwd), ed,
                                                       coverage.new_tests(diff), coverage.added_to_tests(diff),
                                                       coverage.rewritten_tests(diff))
                except Exception:  # noqa: BLE001 — display only; the run's result stands without it
                    pass
                if (coverage_self_checked(chk.get("covers")) and chk.get("passed") and not chk.get("unchanged_tree")
                        and record.get("kind") in (None, "ok")):
                    # P0-8: a pass on tests this run wrote or changed is not called plain ok (pg1: 18/18 hidden-test
                    # failures; audit: 7 of 8 false "ok"s). Still a pass (exit 0), labelled for the lead to check
                    record["kind"] = SELF_CHECKED
            if ed:
                record["edited_tests"] = ed
    record.pop("current", None)
    if not ledger.claim_final(run_dir, "run"):
        # `ccx stop` found this process gone and closed the run already: its record and ledger row stand.
        # Do not inspect/mutate Git or overwrite git_pending after another finalizer owns this receipt.
        return _closed_by_another(p, run_id, run_dir)
    record["git_pending"] = git_pending.finish(cwd, cfg, git_before, write=req.mode == "write", scratch=git_scratch)
    if stop_file.exists():
        # also when it came during the review (#828), and (#849) as late as possible: git_pending.finish above is the
        # longest step before the record and the ledger row are written, and a stop landing in it is kept in both
        record["stop_requested"] = True
    dispatch.receipt(record)
    _write_record(run_dir, record)
    ledger.append(p, record)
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
        # hand the problems back to the same sub-session once; its fix is reviewed again, against the same task
        # the reviewer's own text, up to review.ISSUE_FULL_CHARS an item: its fix and test notes reach the fixer
        # (r5: about 2 in 3 [must] items were cut at 300 characters here); compact / needs_lead keep the short form
        rv = record["review"]
        issues = ("\n".join(f"- {x}" for x in (rv.get("issues_full") or rv["issues"]))
                  or rv.get("summary_full") or rv["summary"])
        from .review import fix_rereview
        if fix_rereview(cfg.get("review") or {}) == "focus":
            write_end_tree(run_dir, cwd)       # the tree before the fix, so its review can show the fix alone
        try:
            fix = run(Request(to=req.to, brief=f"An independent review of your change found problems:\n{issues}\n"
                              "Fix the real ones (say which you think are wrong and why), then re-run only the tests touching "
                              "your fix (-k NAME / one test id)"
                              + ("; not the whole check, ccx runs that itself. " if req.check else ". ") +
                              "Change only what the task needs; do not add checks or hardening it did not ask for."
                              + (REVIEW_LINE if req.finish_note else ""),
                              resume_run=run_id, caller=req.caller, cwd=req.cwd, review="on", reviewer=req.reviewer, risk=req.risk,
                              review_round=req.review_round + 1, check=req.check, fallback=req.fallback, stays=req.stays, task=req.task,
                              check_not_run=req.check_not_run, check_origin=req.check_origin,
                              check_spec=req.check_spec,
                              escalate=req.escalate,       # #1058: --no-escalate holds for the fix round too
                              # #1068: so do the settings that decide what the sub-agent may start and spend. `parallel`
                              # is left out on purpose: it only adds "use sub-agents for the parts" to a brief
                              allow_subagents=req.allow_subagents, subagents=req.subagents,
                              budget_usd=req.budget_usd, mcp=req.mcp,
                              step=req.step, label=req.label, namecheck=req.namecheck, progress=req.progress,
                              queue_run=req.queue_run,
                              prior_issues=list(record["review"].get("issues_full") or record["review"].get("issues")
                                                or []),
                              merge_of=req.merge_of or (run_id if req.finish_note else None),
                              finish_note=req.finish_note, max_usd=req.max_usd,
                              chain_usd=req.chain_usd + _spent(record),
                              max_tokens=req.max_tokens, chain_tokens=req.chain_tokens + _tokens(record)["tokens"],
                              chain_cache_reads=req.chain_cache_reads + _tokens(record)["cache_reads"],
                              chain_unknown=req.chain_unknown + _unknown(record),
                              git_config_before=git_config), p)
        except DispatchStopped:
            record["stop_requested"] = True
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
        except (NoRungLeft, NotInstalled) as e:     # #1687, or today's budget: nothing started, the issues go to the lead
            record["fix_round_not_started"] = str(e)
            _write_record(run_dir, record)
            return record
        fix["review_of"], fix["first_review"] = run_id, record["review"]
        try:                               # the lead sees what the whole chain cost, not only its last run
            fix["cost_chain"] = ledger.chain_cost(p, [run_id, *((fix.get("cost_chain") or {}).get("runs")
                                                                 or [fix["run_id"]])])
        except Exception as e:  # noqa: BLE001 — accounting only; never fails the run, but says why it is missing
            fix["cost_chain_error"] = repr(e)[:300]
        _write_record(p.runs / fix["run_id"], fix)
        return fix
    return record


# Environment failures: the agent CLI could not start a process on this machine. Seen on Windows (2026-10-29
# new-user walkthrough, codex-cli 0.164): "orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup
# helper: 1223" (1223 = the operation was cancelled, e.g. a UAC prompt), and CreateProcessWithLogonW error 267 (the
# folder name is invalid). Matched only on an attempt that already failed (blocked / failed / an error), and only in
# the CLI's own stderr / error, never in the sub-agent's summary: a task *about* CreateProcess that a cheap model
# fails must still climb. Only the launcher's own markers count; a generic "CreateProcess ... failed" (one command
# the model picked that could not start, say a missing `rg`) is the model's problem and still climbs.
# A full disk is the one plain error among them: every other rung would meet it too.
DISK_FULL = ("no space left on device", "disk quota exceeded", "disc quota exceeded",      # ENOSPC, EDQUOT (macOS: Disc)
             "[winerror 112]", "not enough space on the disk")            # Windows, as Python and as Rust print it
ENV_MARKERS = ("shellexecuteexw", "createprocesswithlogonw", "orchestrator_helper_launch",
               "failed to launch setup helper",
               *DISK_FULL,
               "ccx launch failed",      # runners.execute: the agent's own process could not be started (#585: WinError 206)
               "ccx launch refused")     # runners.execute: a .cmd shim would hand cmd.exe text it re-interprets (#713, `!` #729) or a line past its length limit (#728)


def env_failure(status: str | None, ok: bool, kind: str | None, *texts: str | None) -> str | None:
    """The line of the CLI's own output (stderr, its error) that shows a failed attempt was the machine's doing (see
    ENV_MARKERS), else None. A successful attempt that merely mentions such words is never one."""
    if not ((not ok and kind == "error") or status in ("blocked", "failed")):
        return None
    for text in texts:
        for line in (text or "").splitlines():
            # "exec_command failed: CreateProcess { ... `cmd` rejected: blocked by policy }" (or "... `rg x` rejected:
            # policy forbids commands starting with `rg`") is the sandbox's policy saying no, not a process that could
            # not start. "Rejected(" alone is no such refusal (2026-10-31 eval pg1, codex-cli 0.164.0: the launcher's
            # own failure comes wrapped the same way, 'CreateProcess { message: "Rejected(\"Failed to create unified
            # exec process: orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup helper:
            # 1223\")" }'; skipping every "Rejected" let 13 units climb and be resumed)
            if is_policy_line(line) or _POLICY_SHAPE.search(line):
                continue
            # the refused command's own text is the model's words (`rg CreateProcessWithLogonW src`): never a marker
            hit = _ENV_RE.search(_QUOTED_CMD.sub("``", line))
            if hit:
                # a long router line (timestamp, CreateProcess wrapper) would lose its error code at 240 characters:
                # keep from just before the launcher's own words, so "... setup helper: 1223" survives. Located on
                # the line itself (case-insensitive regex), not on a lower-cased copy whose length may differ
                found = _ENV_RE.search(line.strip())
                line = line.strip()
                start = max(0, found.start() - 60) if found and len(line) > 240 else 0
                return line[start:start + 240]
    return None


_ENV_RE = re.compile("|".join(re.escape(m) for m in ENV_MARKERS), re.IGNORECASE)
_QUOTED_CMD = re.compile(r"`[^`\n]*`")
_POLICY_SHAPE = re.compile(r"`\s*rejected:\s", re.IGNORECASE)    # "`<command>` rejected: <the policy's reason>"
# 1223 = Windows' ERROR_CANCELLED; named only as the launcher's code ("... setup helper: 1223", "ShellExecuteExW
# failed: 1223": after a colon, on a line with a launcher marker), never a date, run id or timestamp holding it
_UAC_CODE = re.compile(r":\s*1223(?![\w.])")


def disk_full(err: str | None) -> bool:
    return any(m in (err or "").lower() for m in DISK_FULL)


def env_cause(err: str | None, agent: str | None = "codex") -> str:
    """The receipt's name for a known environment failure ("" when ccx knows no name for it): a full disk, or Codex's
    sandbox setup helper cancelled (orchestrator_helper_launch_canceled / "setup helper: 1223", Windows' "the operation
    was cancelled by the user"), i.e. its elevation (UAC) prompt was cancelled. Those are Codex's own launcher words,
    so other agents get no such name (the hint, needs_lead and `ccx ui` agree on this)."""
    err = err or ""
    if disk_full(err):
        return "the disk, or this user's disk quota, is full"
    if agent != "codex" or not ("launch_canceled" in err.lower() or (_UAC_CODE.search(err) and _ENV_RE.search(err))):
        return ""
    return "sub-agent environment problem: sandbox authorization was cancelled (Windows error 1223)"


def stop_check_state(record: dict) -> str:
    """#848: what the acceptance check had come to when `ccx stop` ended the run (from the record's own check)."""
    chk = dict(record.get("check") or {})
    if not chk:
        return "not run"
    if chk.get("broken"):
        return "tested nothing"
    if chk.get("stopped"):                    # ended by the stop itself, or never started because of it
        return "not run" if chk.get("started") is False else "interrupted, no result"
    passed = chk.get("passed")
    if passed is None:
        return "no result"                    # the check did not finish with a verdict
    if not passed:
        return f"failed (exit {chk.get('exit')})"
    # a pass is called plain "passed" only when the headline would too (leadview.record_headline's reading of the check)
    if chk.get("unchanged_tree"):
        return "passed, but on a tree the run left unchanged (no evidence of the work)"
    covers = chk.get("covers") if isinstance(chk.get("covers"), dict) else {}
    notes = [text for key, text in (("basis", "only tests the sub-agent wrote or changed"),
                                    ("basis_changed", "its basis changed"), ("covers_unknown", "what it covers is unknown"),
                                    ("weak", "weak"), ("status", "flagged"), ("note", "flagged")) if chk.get(key)]
    notes += [text for key, text in (("self_authored", "only tests the sub-agent wrote or changed"),
                                     ("basis_changed", "its basis changed"), ("unknown", "what it covers is unknown"))
              if covers.get(key) and text not in notes]
    return f"passed, but not independent evidence ({'; '.join(notes)})" if notes else "passed"


def stopped_hint(record: dict) -> str:
    """#848: the receipt's hint for a run `ccx stop` ended: the check's result as it stood, and what to do next. A
    passed check is not redone: the person looks at the work first (the stop only kept the review and fix round away)."""
    rid, state = record["run_id"], stop_check_state(record)
    verdict = (record.get("review") or {}).get("verdict")
    seen = f"; the review said {verdict}" if verdict else ""
    if state.startswith("passed"):
        said = "had passed" if state == "passed" else state
        return (f"stopped by ccx stop; the acceptance check {said} and nothing more was started after the stop"
                f"{seen}: look at the result first (`ccx show {rid} --full`), then decide")
    what = ("no acceptance check had run" if state == "not run" else
            "the acceptance check was interrupted (no result)" if state.startswith("interrupted") else
            f"the acceptance check {state}")
    return f"stopped by ccx stop; {what}{seen}; continue later with `ccx resume {rid}`"


def stop_note(record: dict) -> str:
    """#867: for a run that ended finished but had a `ccx stop` requested near its end (stop_requested, not
    user_stopped): one sentence for the receipt's hint and Next line, so the person sees it was stopped and what was
    skipped. Display only: ok / kind / state are not touched. Empty for any other run."""
    if (not record.get("stop_requested") or record.get("state") != "finished"
            or record.get("kind") == "user_stopped"
            or not (record.get("ok") or record.get("kind") == "review_issues")):
        return ""
    rid = record["run_id"]
    verdict = (record.get("review") or {}).get("verdict")
    if verdict in (None, "not-run", "skipped"):
        skipped = "no independent review, no fix round"
    elif record.get("kind") == "review_issues":
        skipped = f"the review had already said {verdict}; its issues were not sent to a fix round"
    else:
        skipped = f"the review had already said {verdict}; no fix round was started"
    return (f"a ccx stop was requested near the end: the work had finished, but nothing more was started after it "
            f"({skipped}): look at the result first (`ccx show {rid} --full`)")


def env_hint(record: dict) -> str:
    agent, rid = record.get("to") or "the agent", record["run_id"]
    if record.get("git_held"):
        return ("the sub-agent's own answer is in the summary, its work is where it left it and nothing checked it; "
                f"first a person {gitconfig.way_out(record)}; after that "
                f"`ccx resume {rid}{' --env-fixed' if gitconfig.not_kept(record) else ''}` goes on and checks it, or "
                f"`ccx verify {rid} --ok 1|0` says what came of it")
    why = record.get("env_error") or "a process could not be started"
    cause = env_cause(record.get("env_error"), agent)
    if disk_full(why):
        fix = "free space (or raise the quota) where this folder, the hub and the temp folder are"
    elif cause:
        fix = ("the current (elevated) Windows sandbox mode needs one UAC approval: run `codex` once yourself in this "
               "folder and allow the prompt, or switch Codex to `[windows] sandbox = \"unelevated\"`; keep CODEX_HOME "
               "outside a temp folder")
    elif "ccx launch refused" in why and "command line is too long" in why:
        var = f"CCX_{agent.upper()}_BIN"
        fix = (f"ccx did not start `{agent}` because it is only reachable through a `.cmd` shim and the command line "
               f"is over what cmd.exe allows (about 8100 characters), nothing ran: set `{var}` to the native "
               "executable (.exe), or shorten the arguments")
    elif "ccx launch refused" in why:
        var = f"CCX_{agent.upper()}_BIN"
        fix = (f"ccx did not start `{agent}` because it is only reachable through a `.cmd` shim and an argument holds a "
               f"character cmd.exe would re-interpret, nothing ran: set `{var}` to the native executable (.exe)")
    elif "ccx launch failed" in why:
        fix = (f"ccx could not start the `{agent}` process at all (see the error, e.g. Windows `[WinError 206]` = a "
               "command line over 32767 characters): fix that, nothing ran")
    elif agent == "codex":
        fix = ("run `codex` once yourself in this folder and let it finish setting up its Windows sandbox (error 1223 "
               "means its permission prompt was cancelled; 267, a working folder it cannot use), and keep CODEX_HOME "
               "outside a temp folder")
    else:
        fix = f"check that `{agent}` can run shell commands in this folder on its own"
    return ((cause[0].upper() + cause[1:] + ". " if cause else "") +
            f"{agent} {'could not write' if disk_full(why) else 'could not start a process'} on this machine ({why}): an environment problem, not the task, so "
            f"ccx did not move up to a pricier model, retry or resume. Tell the person; once they fixed it: "
            f"{fix}; then `ccx resume {rid} --env-fixed`")


def env_refusal(prev: dict) -> dict | None:
    """`ccx resume` of a run that stopped on an environment failure (kind env), without --env-fixed: what it prints
    instead of paying for another attempt that meets the same wall (2026-10-31 eval pg1: the lead resumed twice on
    "the shell failure may be transient. Retry."). The same for one, of any kind, whose hold could be written nowhere
    (#1656; `holds.free` refuses the others that are held). None for any other run."""
    unkept = gitconfig.not_kept(prev)
    if not unkept and (prev.get("kind") != "env" or prev.get("git_held")):
        return None
    rid = prev["run_id"]
    cause = ("ccx could not write down that git is held there until a person has looked" if unkept else
             env_cause(prev.get("env_error"), prev.get("to")) or "the sub-agent could not start a process here")
    return {"run_id": rid, "ok": False, "kind": "env", "resumed": False, "env_error": prev.get("env_error"),
            "needs_lead": f"env: {cause}; not resumed (nothing was spent): tell the person, and once they fixed "
                          f"it, `ccx resume {rid} --env-fixed`",
            "hint": env_hint(prev),
            "recap": f"ccx resume {rid}: refused, its run stopped on "
                     f"{'a changed git config' if unkept else 'an environment problem'} (kind {prev.get('kind')}); "
                     f"next: tell the person, after their fix `ccx resume {rid} --env-fixed`"}


def focused_retry(cfg: dict) -> bool:
    """[defaults] focused_retry (default false): after ccx's check failed, the next attempt on the same agent gets the
    failing command and ~2000 characters of its output, and is told to fix only that (prompts.CHECK_RETRY)."""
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


# review_failed: the same rule in the hint, `ccx ui`'s card (ui.py) and the agent-delegate skill (SKILL.md, README.zh.md)
REVIEW_FAILED_HINT = ("an independent review still finds problems after one fix round (review.issues): decide "
                      "yourself: check each [must] item against the diff, fix the real ones yourself and drop the wrong "
                      "ones, then give your verdict (`ccx verify {run_id} --ok 1|0`). Another round (`ccx resume {run_id} \"...\"`) costs a run: "
                      "only when the person asks for it")


NO_CHANGES_NOTE = "ran on unchanged tree"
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


def _left_unchanged(p: Paths, record: dict, *, timeout: float | None = None,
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
        from . import coverage
        from .review import changes, edited_tests
        snap = run_snapshot(p, record)
        if not snap or not chk.get("cmd") or chk.get("reason") == "namecheck":
            return independent
        diff = changes(cwd, snap)[1]
        covers = coverage.summarize(chk["cmd"], cwd, Path(snap.get("repo") or cwd),
                                                        edited_tests(diff), coverage.new_tests(diff),
                                                        coverage.added_to_tests(diff), coverage.rewritten_tests(diff))
        return (bool(dispatch.tainted(covers) or covers.get("unknown") or covers.get("partial") or not covers.get("files"))
                if independent else coverage.self_checked(covers))
    except Exception:  # noqa: BLE001 — an unknown check basis cannot accept the cheap attempt
        return independent


def exit_ok(record: dict) -> bool:
    """What decides `ccx run` / `resume`'s exit code (0 or 2), as before `ok` also said no for status blocked/failed:
    exit codes of existing commands stay as they were."""
    # review_issues as a final kind = the review found problems and no fix round ran: not a success either
    return bool(record["ok"]) and record.get("kind") not in ("review_issues", "review_failed", "check_broken",
                                                              "no_changes", "no_answer")


def compact(record: dict, cfg: dict | None = None) -> dict:
    """What the orchestrator actually reads. Keep it small."""
    r = record.get("result") or {}
    atts = ledger.attempts_of(record)        # #1140: an `attempts` of another shape is no attempts
    tok = ledger.sum_usage(atts)
    last = (atts or [{}])[-1]
    identity = ledger.interrupted_identity(record, last)
    if identity is not None:
        # Older records may still name the previous executor at the run level.
        agent = ledger.agent_or_unknown(identity)
        model, effort = identity["model"], identity["effort"]
    else:
        agent = last.get("agent") or record.get("agent") or record["to"]
        model = last.get("model", record.get("model"))
        effort = last.get("effort", record.get("effort"))
    out = {
        "run_id": record["run_id"], "agent": agent,
        "tier": record["tier"],
        "model": f"{model}/{effort}",
        "effort": effort,
        # a sub-agent that answered blocked/failed did not do the task: never ok, whatever its CLI exited with
        # (2026-10-29 walkthrough: status=blocked with ok:true)
        "ok": exit_ok(record) and r.get("status") not in ("blocked", "failed") and record.get("kind") != "env",
        "status": r.get("status") or ("running" if record.get("state") == "running" else "error"),
        "summary": r.get("summary") or record.get("error"),
        "files_changed": r.get("files_changed", []),
        "verification": r.get("verification", "not-run"),
        "open_questions": r.get("open_questions", []),
        "next_step": r.get("next_step", ""),
        "tokens": tok,
    }
    for key in ("requested_agent", "requested_model"):
        if key in record:
            out[key] = record[key]
    if "planned_first_rung" in record:          # #379 (older records have none)
        out["planned_first_rung"] = record["planned_first_rung"]
        out["actual_first_rung"] = record.get("actual_first_rung") or actual_first_rung(atts)
        if record.get("rung_why"):
            out["rung_why"] = record["rung_why"]
    if record.get("brief_warnings"):
        out["brief_warnings"] = record["brief_warnings"]
    if record.get("fix_round_not_started"):
        out["fix_round_not_started"] = record["fix_round_not_started"]
    for key in ("credential_guard", "credential_guard_warnings"):
        if key in record:
            out[key] = record[key]
    if "contract_diagnostic" in record:
        from .review_pipeline import evidence
        out["contract_diagnostic"] = record["contract_diagnostic"]
        out.update(evidence(record))
    if "dispatch" in record:
        out["dispatch"] = record["dispatch"]
    if "git_pending" in record:
        out["git_pending"] = record["git_pending"]
    if last.get("substituted_for"):
        out["substituted_for"] = last["substituted_for"]
    if record.get("diffstat"):
        out["diffstat"] = record["diffstat"]          # `git diff --shortstat` since the run's undo snapshot
    if record.get("kind") == "timeout" and "timeout_context" in record:
        out["timeout_context"] = record["timeout_context"]
    if record.get("kind") == "timeout" and record.get("stalled"):
        out["stalled"] = True
    if "base_behind" in record:
        out["base_behind"] = record["base_behind"]
    if record.get("quota_fallback"):
        out["quota_fallback"] = record["quota_fallback"]
    if record.get("takeover"):              # the agent stopped without a result: who went on, or why nobody did
        out["takeover"] = record["takeover"]
    if record.get("quota_stop"):
        out["quota_stop"] = record["quota_stop"]
    if record.get("quota_no_switch"):
        out["quota_no_switch"] = record["quota_no_switch"]
    if record.get("relay"):
        out["relay"] = record["relay"]
    if record.get("capacity_recovery"):
        out["capacity_recovery"] = record["capacity_recovery"]
    for key in ("model_allowlist", "model_allowlist_earlier"):      # #1059: which step wanted what, and why not
        if record.get(key):
            out[key] = record[key]
    chain = [a.get("tier") or a.get("rung") or "?" for k, a in enumerate(atts)   # a policy retry stays on its rung
             if not (k and atts[k - 1].get("kind") == "policy" and atts[k - 1]["rung"] == a["rung"])]
    if len(chain) > 1:
        out["escalated"] = " -> ".join(chain)
    blocked = sum(a.get("kind") == "policy" for a in atts)
    if blocked:
        out["policy_blocked"] = blocked
    env_ok = " --env-fixed" if gitconfig.not_kept(record) else ""          # #1656: without it that resume is refused
    if record.get("kind") and record["kind"] != "ok":
        out["kind"] = record["kind"]
        if record["kind"] == "over_budget":
            out["hint"] = ((record.get("error") or "stopped over the sub-agent spending cap") +
                           f"; what it did so far: `ccx show {record['run_id']} --full`; to go on under a new cap: "
                           f"`ccx resume {record['run_id']}{env_ok} --budget USD`")
        if record["kind"] == "check_failed" and record["check"].get("reason") == "namecheck":
            out["hint"] = (f"the changed code uses names no scope defines (see namecheck; `{record['check']['cmd']}` "
                           f"re-runs it); fix them: ccx resume {record['run_id']} \"fix the undefined names\"")
        elif record["kind"] == "check_failed":
            out["hint"] = (f"the sub-agent reported done, but the check failed (exit {record['check']['exit']}); "
                           f"see `ccx show {record['run_id']} --full`, or continue: ccx resume {record['run_id']} "
                           f"\"the check fails: fix it\"")
        if record["kind"] == BASELINE_FAILED:
            out["needs_lead"] = "check_baseline_failed: all identified failures also occur on the baseline"
            out["hint"] = "baseline already fails; no check repair or escalation; fix the baseline before accepting"
        if record["kind"] == "check_broken":
            why = record["check"].get("broken") or "the check tested nothing"
            out["needs_lead"] = "check_broken: " + why.split(";")[0]
            out["hint"] = (f"{why}; give it a check that tests the change: `ccx resume {record['run_id']} "
                           f"\"what to test\" --check \"...\"`")
        if record["kind"] == "no_changes":
            st = r.get("status") or "done"
            out["hint"] = (f"the sub-agent said {st} but changed nothing (no edit, no new file, no commit) since the "
                           f"run started" + ("; its check " + NO_CHANGES_NOTE if record.get("check") else "") +
                           " (files .gitignore'd or outside the repo are not seen): if the task was already met, "
                           f"accept it; otherwise `ccx resume {record['run_id']} "
                           f"\"nothing was changed: make the change\"`")
            out["needs_lead"] = f"no_changes: status {st}, nothing changed"
        if record["kind"] == "no_answer":
            out["needs_lead"] = "no_answer: the read run returned no answer"
            out["hint"] = (f"the sub-agent said {r.get('status') or 'done'} but its answer is empty; " +
                           ("ask again (one-off session: nothing to resume), on another agent or model, or read it "
                            "yourself" if record.get("ephemeral") else
                            f"ask again on a stronger tier (`ccx resume {record['run_id']} \"answer the question\" "
                            f"--tier T2`) or read it yourself"))
        if record["kind"] == SELF_CHECKED:
            # P0-8: passed, but on the sub-agent's own yardstick (still ok, exit 0): the lead checks it against the task.
            # A review told to do just that, which passed, leaves a hint only (the label stays)
            from .coverage import reviewed_ok
            if not reviewed_ok(record):
                out["needs_lead"] = ("ok_self_checked: the check ran only tests the sub-agent wrote or changed in this "
                                     "run, not independently verified")
            out["hint"] = (("the review held it against the task text and passed; " if reviewed_ok(record) else "") +
                           "hold the change against the task text yourself (each name, signature, return value, error "
                           "and case it states), or give it a check on tests that existed before the run: "
                           f"`ccx resume {record['run_id']} \"...\" --check \"...\"`")
        if record["kind"] == "model" and record.get("model_refusal"):
            out["hint"] = record["model_refusal"]
        if record["kind"] == "needs_write":
            out["hint"] = ("read-only run: the sub-agent says it needs to edit files (see summary). If you agree, "
                           f"run it again with --mode write")
        if record["kind"] == "env":
            out["hint"] = env_hint(record)
            # the lead's cue to stop (2026-10-31 eval pg1: the lead resumed "the shell failure may be transient"
            # twice, each meeting the same wall): the person fixes the machine first
            if not record.get("git_held"):           # that one is said below, by gitconfig.note
                out["needs_lead"] = ("env: " + (env_cause(record.get("env_error"), record.get("to")) or "the sub-agent "
                                     "could not start a process here") + "; tell the person, and only after they "
                                     f"fixed it `ccx resume {record['run_id']} --env-fixed`")
        if record["kind"] in ("quota", "capacity", "timeout", "user_stopped", "interrupted"):
            why = ("ccx stop" if record["kind"] == "user_stopped" else
                   "stall detection (no event for run.stall_minutes)" if record.get("stalled") else record["kind"])
            out["hint"] = (stopped_hint(record) if record["kind"] == "user_stopped" else
                           env_hint(record) if gitconfig.not_kept(record) else       # #1656: that resume is refused
                           f"stopped by {why}; continue later with `ccx resume {record['run_id']}`")
            ra = last.get("retry_after")
            if ra:
                out["retry_after"] = ra
    if record.get("review"):
        rv = record["review"]
        out["review"] = {k: rv[k] for k in ("verdict", "reason", "by", "requested_by", "issues", "notes", "usd",
                                            "error", "edited_tests", "downgraded", "skipped", "passed_over") if rv.get(k)}
        if rv.get("independent") is False and rv.get("note"):     # #1315: not a cross-vendor review, and why
            out["review"].update(independent=False, note=rv.get("note"))
        if rv.get("verdict") == "not-run" and (rv.get("same_vendor") or rv.get("independent") is False
                                               or rv.get("error") == "no reviewer from another vendor installed"):
            note = "no independent review was completed. Check this change yourself."
            out["needs_lead"] = ((out["needs_lead"] + "; ") if out.get("needs_lead") else "") + note
        if rv.get("review_mode") == "tests":
            out["review_mode"] = "tests"
            out["review"].update({k: rv[k] for k in ("review_mode", "tests_written", "tests_run", "tests_failed",
                                                   "unknown_reasons", "independent", "evidence") if k in rv})
            if rv.get("verdict") == "unknown":
                out["needs_lead"] = (((out["needs_lead"] + "; ") if out.get("needs_lead") else "")
                                     + "test review Unknown: " + "; ".join(rv.get("unknown_reasons") or [])[:240])
        if rv.get("edited_tests"):                    # a builder that changed existing tests: the lead looks first
            out["edited_tests"] = rv["edited_tests"]
    if record.get("cost_chain_error"):
        out["cost_chain_error"] = record["cost_chain_error"]
    if record.get("cost_chain"):                  # tokens and $ of the whole fix round chain; tokens above: this run
        out["cost_chain"] = record["cost_chain"]
    if record.get("first_review"):
        out.setdefault("review", {})["first_round"] = {k: record["first_review"].get(k) for k in ("verdict", "issues")}
        out["fixed_after_review_of"] = record["review_of"]
    if record.get("kind") == "review_failed":
        out["hint"] = REVIEW_FAILED_HINT.format(run_id=record["run_id"])
        first = ((record.get("review") or {}).get("issues") or ["(see review)"])[0]
        out["needs_lead"] = f"review_failed: {first}"[:300]
    if record.get("check_not_run"):                # a check from a plan or an agent that ccx did not run
        out["check_not_run"] = record["check_not_run"]
    if "check_baseline" in record:
        out["check_baseline"] = record["check_baseline"]
    if "check_sensitivity_mode" in record and "check_baseline_seconds" in record:
        out["check_baseline_seconds"] = record["check_baseline_seconds"]
    for key in ("check_sensitivity", "check_sensitivity_mode"):
        if key in record:
            out[key] = record[key]
    if record.get("check"):
        c = record["check"]
        out["check"] = {"cmd": c["cmd"], "passed": c["passed"], "exit": c["exit"],
                        **({"weak": c["weak"], "note": c["note"]} if c.get("weak") else {}),
                        **({"status": "check_broken"} if c.get("broken") else {})}
        for key in ("stdout_path", "stderr_path", "stdout_truncated", "stderr_truncated",
                    "baseline_comparison", "new_failures", "sensitivity", "fixed_cases", "sensitivity_seconds",
                    "program_from_task_dir", "stopped", "started"):
            if key in c:
                out["check"][key] = c[key]
        if c.get("sensitivity") == "insensitive":
            hint = c["sensitivity_hint"]
            out["needs_lead"] = ((out["needs_lead"] + "; ") if out.get("needs_lead") else "") + hint
            out["hint"] = ((out["hint"] + "; ") if out.get("hint") else "") + hint
        if c.get("covers"):                         # P1-10: what it ran, and whether the run changed its yardstick
            from .coverage import text
            out["check"]["covers"] = text(c["covers"])
            if c["covers"].get("unknown"):
                out["check"]["covers_unknown"] = True
            if c["covers"].get("basis_changed"):
                out["check"]["basis_changed"] = c["covers"]["edited"]
            if c["covers"].get("self_authored"):
                out["check"]["basis"] = SELF_CHECKED_NOTE
        if c.get("unchanged_tree") and c.get("passed"):
            # it passed on the tree as it was before the run: no evidence about this run's work
            out["check"].update(passed=None, status=NO_CHANGES_NOTE)
        elif c.get("unchanged_tree"):
            out["check"]["note"] = NO_CHANGES_NOTE
    if (record.get("namecheck") or {}).get("hits"):     # weak evidence for the lead; mode fail: also the check
        from .namecheck import line
        out["namecheck"] = [line(h) for h in record["namecheck"]["hits"][:5]]
    if record.get("namecheck"):                      # #1188: a changed file the check could not cover is said so
        from .namecheck import unchecked
        missed = unchecked(record["namecheck"])
        if missed:
            out["namecheck_not_checked"] = missed
    if record.get("edited_tests") and "edited_tests" not in out:
        out["edited_tests"] = record["edited_tests"]
    if worktree_repo(record["cwd"]) is not None:
        out["worktree"] = record["cwd"]
        cs = record.get("commit_state")
        if cs:      # not "commit": batch lanes put the sha of ccx's own per-piece commit there (lanes.walk)
            out["commit_state"] = commit_note(cs.get("root") or record["cwd"], cs)
    if record.get("base_note"):                     # --worktree on a dirty project: its check ran on HEAD's code
        out["base"] = record["base_note"]
    for key in ("fresh_session", "branch_note", "session_not_held"):    # #1215, #1217, #1216: what this resume found
        if record.get(key):
            out[key] = record[key]
    if record.get("auth_problem"):
        out["hint"] = f"{record['to']} looks logged out: run `{record['to']} login` on this machine."
    if record.get("max_usd"):                     # P0-15: --max-usd stopped the chain before its next step
        m = record["max_usd"]
        out["max_usd"] = {**m, "note": "budget cap reached"}
        out["needs_lead"] = (f"max_usd: budget cap reached, the {m['stopped_before']} did not run"
                             + (f"; {out['needs_lead']}" if out.get("needs_lead") else ""))
        out["hint"] = (f"budget cap reached ({livecap.amount(m, 'spent', '.4f')} of {livecap.amount(m)}): the {m['stopped_before']} did not "
                       "run; check the work yourself, or go on with "
                       f"`ccx resume {record['run_id']}{env_ok} \"...\" {livecap.flag(m)} "
                       f"<{'tokens' if m.get('unit') else 'USD'} for the follow-up>`"
                       + (f"; {out['hint']}" if out.get("hint") else ""))
    if isinstance(before := record.get("cap_chain"), dict):       # #1616: in both units, whichever cap was set
        out["cap_used"] = {k: round((before.get(k) or 0) + v, 4) for k, v in
                           # a stage of `ccx way` is told the dollars of the stages before it, not their tokens
                           {"usd": _spent(record), **({} if record.get("pipeline") else _tokens(record))}.items()}
    unpriced = unpriced_cap(record)
    if unpriced:                                  # #1060: the cap cannot fully hold; nothing is stopped because of it
        out[KEY_UNPRICED] = unpriced
    if record.get("max_usd_late"):                # #1616: this CLI could not be stopped by the cap while it worked
        out["max_usd_late"] = record["max_usd_late"]
    if record.get("first_review") and (out.get("review") or {}).get("verdict") in ("not-run", "unclear"):
        # Keep earlier cues (including a budget stop) first; this receipt cue changes no ok or gate.
        verdict = out["review"]["verdict"]
        why = "did not run" if verdict == "not-run" else "verdict is unclear"
        previous = out.get("needs_lead")
        out["needs_lead"] = ((previous + "; " if previous else "") +
                             f"repair_review_incomplete: {_fix_progress(record)}, but independent re-review {why}; "
                             "not independently verified")[:300]
        previous_hint = out.get("hint")
        out["hint"] = ((previous_hint + "; " if previous_hint else "") +
                       "check the fix against the original task yourself before accepting it; "
                       f"see `ccx show {record['run_id']} --full` and give your verdict "
                       f"(`ccx verify {record['run_id']} --ok 1|0`)")
    gitconfig.note(out, record.get("git_config_changed"), record.get("git_held"))       # #1656
    if record.get("git_config_not_compared"):
        out["git_config_not_compared"] = ("git could not be run or took too long: what this run changed in the "
                                          "repository's git config is not known")
    for said in ("repo_settings: not started until a person has looked (`ccx held`)" if record.get("repo_settings_stop")
                 else None,
                 "repo_settings: this run changed " + ", ".join(record["repo_settings_changed"]) + ", which an AI tool "
                 "loads by itself and which can start programs; the next run of that tool here waits until a person has "
                 "looked (`ccx held`)" if record.get("repo_settings_changed") else None,
                 "repo_settings: ccx could not record whether this run changed settings that AI tools load from this "
                 f"repository: {record['repo_settings_not_compared']}; look at them before the next run"
                 if record.get("repo_settings_not_compared") else None):
        if said:
            out["needs_lead"] = ((out["needs_lead"] + "; ") if out.get("needs_lead") else "") + said
    if words := (record.get("repo_settings_stop") or {}).get("for_the_person"):
        out["for_the_person"] = words          # to pass on as it is
    if not out["ok"] and record.get("state") != "running":
        # #907 / #909: a variable this run no longer gets may be why it did not finish
        if cfg is None and any(a.get("env_withheld") for a in atts):
            try:
                cfg = load_config()
            except (OSError, ValueError):      # a broken tiers.toml must not take the receipt with it
                pass
        said = childenv.hint(record, cfg)
        if said:
            out["hint"] = ((out["hint"] + "; ") if out.get("hint") else "") + said
    note = stop_note(record)
    if note:
        out["hint"] = ((out["hint"] + "; ") if out.get("hint") else "") + note
    from .leadview import receipt_status
    status = receipt_status(out)
    if status != out["status"]:
        out["reported_status"], out["status"] = out["status"], status
    out["assessment"] = assess(record)          # #1134: read from the record now, never stored back
    return out


def commit_note(wt: str, cs: dict) -> dict:
    """The receipt's `commit_state` for a --worktree run (#334), as the run left the worktree: sub-agents are told
    not to commit and a single `ccx run` commits nothing, so the lead sees what is left and how to commit it.
    (`ccx q` and batch lanes then commit each piece themselves: lanes.commit_block.)"""
    files = cs.get("uncommitted") or []
    out = {"state": "uncommitted" if files else "committed", "as_of": "run end", "files": files[:20]}
    if len(files) > 20:
        out["more"] = len(files) - 20
    if files:
        out["next"] = f"not committed: review, then `git -C \"{wt}\" add <paths>` and `git -C \"{wt}\" commit`"
    if cs.get("committed"):
        out["note"] = ("a sub-agent of this run (or of the run it continued) committed in the worktree although told "
                       "not to: check `git log` there")
    return out


def _fix_progress(record: dict) -> str:
    status = (record.get("result") or {}).get("status") or "unknown"
    return "fix completed" if status == "done" else f"fix attempted (status={status})"


def _cli_cost_suffix(record: dict) -> str:
    """` (cli $0.5215)` when the CLI reported its own `total_cost_usd` (`cost_usd`) and it shows differently from ccx's
    estimate (`ae_usd`) over the attempts that have both (#759); "" when they show the same, or no CLI figure exists
    (Codex and DeepSeek print none; a run through a provider keeps it empty). After a fix round the chain total has
    no matching CLI sum, so nothing is added."""
    if (record.get("cost_chain") or {}).get("ae_usd") is not None:
        return ""
    est = cli = 0.0
    for a in ledger.attempts_of(record):
        if a.get("ae_usd") is not None and a.get("cost_usd") is not None:
            est += float(a["ae_usd"])
            cli += float(a["cost_usd"])
    return f" (cli ${cli:.4f})" if cli > 0 and f"{cli:.4f}" != f"{est:.4f}" else ""


def recap(record: dict, res: dict) -> str:
    """One line for the end of `ccx run`'s output (its last key), so a lead that pipes it through `tail` still has
    the run_id: status, check, review, API-equivalent cost and what to run next."""
    from .leadview import receipt_notes, receipt_outcome, receipt_status
    c = res.get("check")
    check = "none" if not c else (NO_CHANGES_NOTE.replace(" ", "-") if c.get("status") == NO_CHANGES_NOTE else
                                  "passed" if c.get("passed") else
                                  # #828: ended by `ccx stop`, or never started because of it: not a failure
                                  ("not-run (stopped)" if c.get("started") is False else "interrupted (no result)")
                                  if c.get("stopped") else
                                  f"{'broken' if record.get('kind') == 'check_broken' else 'failed'} (exit {c.get('exit')})")
    if c and c.get("passed") and c.get("covers") and not c.get("covers_unknown"):
        check += f" ({c['covers']})"                # P1-10: "check passed (covers: ...)"; unknown: the record has it
    review = (res.get("review") or {}).get("verdict") or "none"
    usd = sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(record)) + ((res.get("review") or {}).get("usd") or 0)
    cc = record.get("cost_chain") or {}
    if cc.get("ae_usd") is not None:              # after a fix round: what the whole chain cost
        usd = cc["ae_usd"]
    lead = f" needs_lead={res['needs_lead'].split(':')[0]}" if res.get("needs_lead") else ""
    notes = receipt_notes(res)
    if record.get("first_review") and review == "unclear":
        notes.append(f"{_fix_progress(record)}; independent re-review=unclear (not independently verified)")
    receipt = {"ok": record.get("ok"), "kind": record.get("kind"), **res}
    if receipt.get("kind") == SELF_CHECKED:
        notes.append("check not independently verified (self-checked)")
    if receipt.get("kind") == BASELINE_FAILED:
        notes.append("baseline already fails; no check repair or escalation")
    if res.get(KEY_UNPRICED):                     # #1060
        notes.append(f"--max-usd: {res[KEY_UNPRICED]['unknown_attempts']} attempt(s) cost unknown, cap counts the "
                     f"known ${res[KEY_UNPRICED]['known_usd']:.4f} only")
    return (f"ccx run {record['run_id']}: status={receipt_status(receipt)} {receipt_outcome(receipt)} "
            f"check={check} review={review}{lead} cost=~${usd:.4f}{_cli_cost_suffix(record)}"
            + (f" ({len(cc['runs'])} runs + {cc.get('reviews', 0)} reviews)" if cc.get("ae_usd") is not None else "")
            + ("; " + "; ".join(notes) if notes else "")
            + f"; next: {_next(record)}")


def _spent(record: dict) -> float:
    """This run's own $: its attempts and its review (no fix round). An `attempts` of another shape is no attempts
    (#1140, #1153)."""
    return sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(record)) + ((record.get("review") or {}).get("usd") or 0)


def _tokens(record: dict) -> dict:
    """The same in tokens (livecap.tokens); the review's are kept only when a cap was set."""
    mine = livecap.tokens([a.get("usage") for a in ledger.attempts_of(record)])
    return {k: v + int(((record.get("review") or {}).get("used") or {}).get(k) or 0) for k, v in mine.items()}


def _usd(record: dict, res: dict) -> float:
    cc = record.get("cost_chain") or {}
    if cc.get("ae_usd") is not None:
        return cc["ae_usd"]
    return sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(record)) + ((res.get("review") or {}).get("usd") or 0)


def _next(record: dict) -> str:
    """The recap's next command: the login after an auth failure (the hint says so; `ccx show` did not help), the fix
    and then a resume after an environment failure, else `ccx show`."""
    if record.get("auth_problem"):
        return f"run `{record.get('to')} login` (see hint)"
    if record.get("git_held"):
        return f"a person {gitconfig.way_out(record).replace('`', '')} (see hint)"
    if record.get("kind") == "env":
        return f"tell the person to fix the environment (see hint); after their fix ccx resume {record['run_id']} --env-fixed"
    return f"ccx show {record['run_id']}"


def human_summary(record: dict, res: dict) -> list[str]:
    """Three plain lines after `ccx run`'s JSON when its stdout is a terminal (a person reading, not a lead or a
    script): what came of it, what it cost, what to run next."""
    from .coverage import reviewed_ok
    from .leadview import receipt_notes, receipt_outcome, receipt_status, waits_for_the_person
    if words := waits_for_the_person(res):    # nothing failed: what to look at and the line to copy, and no more
        return words.splitlines()
    rid, status = record["run_id"], receipt_status(res)
    notes, outcome = receipt_notes(res), receipt_outcome(res)
    said = " ".join(str(res.get("summary") or "").split())
    said = said if len(said) <= 160 else said[:157] + "..."
    if res.get("kind") == "user_stopped":     # #848: a stop the person asked for, not a failure
        head = f"stopped by ccx stop (acceptance check: {stop_check_state(record)})"
    elif not res.get("ok"):
        head = f"not done (status {status}" + (f", {res['kind']}" if res.get("kind") else "") + ")"
    elif status in ("stopped", "partial") or res.get("kind") in ("check_failed", "check_broken", BASELINE_FAILED):
        head = f"{status} ({outcome})"
    else:
        head = "done"
    if res.get("ok") and res.get("kind") == SELF_CHECKED:
        head = ("done, but" if status == "done" else head + ";") + (
            " its check is not independent: every test it ran was written or changed by the sub-agent")
    if notes:
        head += "; " + "; ".join(notes)
    cost = f"Cost: ~${_usd(record, res):.4f} on {res.get('agent')} {res.get('model')}"
    if res.get("escalated"):
        cost += f" (escalated {res['escalated']})"
    if res.get(KEY_UNPRICED):                     # #1060: same cue as the preview's `Cap:` line
        cost += f"; --max-usd counts only the known ${res[KEY_UNPRICED]['known_usd']:.4f} ({res[KEY_UNPRICED]['unknown_attempts']} cost unknown)"
    if (res.get("ok") and status == "done" and outcome == "ok=true"
            and (res.get("kind") != SELF_CHECKED or reviewed_ok(record))):
        nxt = f"look at the result, then record your verdict: ccx verify {rid} --ok 1   (wrong: --ok 0)"
        if stop_note(record):
            nxt += "; " + stop_note(record)
    elif res.get("hint"):
        nxt = res["hint"]
    else:
        nxt = f"ccx show {rid} --full"
    return [f"Result: {head}" + (f": {said}" if said else ""), cost, f"Next: {nxt}",
            *res.get("for_the_person", "").splitlines()]
