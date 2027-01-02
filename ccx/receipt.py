"""What a run says when it is over: the JSON the lead reads (`compact`), the one line for a log or a wake-up (`recap`) and
the text a person reads at a terminal (`human_summary`). Made from the run record (#1589, out of ccx/delegate.py)."""
from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import beside, childenv, gitconfig, learn, ledger, livecap, owed, own_files, pictures, printed, remotemain, staging, wholejob, worktree_files
from .assessment import assess, files_before, missed_by_script, not_seen_to_run, not_verified, open_issues, receipt_ok, review_of, review_word, scripts_changed, scripts_of, unproven
from .check_baseline import BASELINE_FAILED
from .cliparts import left_of
from .config import load_config
from .coverage import SELF_CHECKED, SELF_CHECKED_NOTE
from .envfail import env_cause, env_hint
from .metering import cost_words, of_reviews, own_usd
from .outlived import outlived
from .runroot import capped_piece
from .testrules import edited_before
from .workspace import worktree_repo

if TYPE_CHECKING:
    from .request import Request


# attempts that did no work and were replaced by another rung: capacity, quota, a model this account lacks
_REPLACED = ("capacity", "quota", "model")


def _files(said, by_git) -> dict:
    """The files the agent named, as it gave them, and those only git told of (timeouts.not_said)."""
    if not isinstance(by_git, dict) or not isinstance(by_git.get("files"), list):
        return {"files_changed": said}
    return {"files_changed": [*(said if isinstance(said, list) else []), *by_git["files"]],
            **({"files_changed_more": by_git["more"]} if by_git.get("more") else {})}


def actual_first_rung(attempts: list[dict]) -> str | None:
    """The first rung that really took the task: attempts stopped by capacity, quota or a missing model, which ccx
    replaced with another rung, do not count (#379). None while no rung has (or none ever did)."""
    return next((a.get("rung") for a in attempts if a.get("kind") not in _REPLACED), None)


UNPRICED_NOTE = ("--max-usd counts only attempts with a known price: {n} attempt(s) cost unknown (they used tokens, "
                 "or ran but no usage was read back, and no price could be worked out for them), so the cap holds "
                 "for the ${known:.4f} known part only / "
                 "{n} 次尝试的费用未知（用了 token，或跑过但没读到用量，且没算出价格），上限只按已知的 ${known:.4f} 计算")
KEY_UNPRICED = "max_usd_unpriced"
UNREAD_NOTE = ("the usage of {n} attempt(s) could not be read (all of it, or a part): unknown, not 0 / "
               "{n} 次尝试的用量没读到（全部或一部分）：是未知，不是 0")


def _spent(record: dict) -> float:
    return own_usd(record)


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


def alone(record: dict) -> dict:
    """What ccx/standby.py did, or will do, with this run while nobody was there, in words."""
    out, came, on = {}, record.get("went_on"), record.get("go_on")
    if isinstance(came, dict):
        why = {"quota": "a usage limit was back", "again": "the last start brought nothing on, so it was tried again",
               "branch": "the branch its list waited for was checked out again",
               "news": "what its list waited for had come (an answer, or a review)"}.get(
            came.get("why"), "the computer had gone down under it")
        n = f", for the {came['n']}. time in this job" if (came.get("n") or 0) > 1 else ""
        out["went_on"] = f"started by itself at {clock(came.get('at'))}: {why}{n}"
    if isinstance(on, dict):
        out["go_on"] = (f"by itself at {clock(on['at'])}; not wanted: ccx stop {record['run_id']}" if on.get("at") else
                        f"not by itself: {on.get('why')}")
    return out


def clock(at) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if ledger.is_finite_num(at) else "a time not kept"


def more_tokens(hit: dict) -> int | None:
    """Allow as many again on top of the whole job's spend."""
    cap, spent = hit.get("cap"), hit.get("spent")
    return max(cap, spent) + cap if type(cap) is int and cap > 0 and type(spent) is int else None


def queue_token_resume(rid: str | None, more: int | None, env_ok: str = "") -> str:
    """A command to copy, separate from the steps the person takes in the queue."""
    run = rid if printed._is_run_id(rid) else "RUN"
    limit = more if type(more) is int and more > 0 else "N"
    return f"ccx resume {run}{env_ok} --max-tokens {limit} --brief-file FILE"


def queue_token_hint(rid: str | None, piece: str, more: int | None, env_ok: str = "") -> str:
    name = printed.shown(piece)
    return (f"`{queue_token_resume(rid, more, env_ok)}` (use your follow-up file and a higher token cap including "
            f"what the whole job has spent). This resumes only the run. Queue piece {name} stays stopped. "
            f"Check the work yourself in the original project. Only when complete, mark it with ccx q done {name} --ok 1. "
            f"Use ccx q accept {name} if its worktree branch still needs merging.")


def _tokens(record: dict) -> dict:
    """The same in tokens (livecap.tokens); the review's are kept only when a cap was set."""
    mine = livecap.tokens([a.get("usage") for a in ledger.attempts_of(record)])
    reviews = (record.get("review") or {}).get("used") or {}, record.get("review_dropped") or {}
    return {k: v + sum(int(x.get(k) or 0) for x in reviews) for k, v in mine.items()}


def _unknown(record: dict) -> int:
    """#1060, #1124: this run's attempts (and its review's) whose cost is unknown by `learn.cost_unknown`: no price
    (`ae_usd` None) and tokens used, or the attempt ran and no usage was read back. One that never started, or that
    the service refused on the spot (quota, auth) with no usage, is not counted: nothing was there to price."""
    return (sum(1 for a in ledger.attempts_of(record) if learn.cost_unknown(a))
            + int(of_reviews(record, "usd_unknown")))


def _unread(record: dict) -> int:
    """#1564: this run's attempts whose tokens are not all known (metering.usage_unread)."""
    return sum(1 for a in ledger.attempts_of(record) if ledger.usage_unread(a))


def cost_text(record: dict, res: dict) -> str:
    """What the run (after a fix round: the whole chain) cost, as the recap says it: "~$0.0026", "~$0.0026 + unknown"
    when only a part is known, "unknown" when none is (#1564: never "$0.0000" for that)."""
    usd, cc = _usd(record, res), record.get("cost_chain") or {}
    unknown = cc.get("cost_unknown_runs") if cc.get("ae_usd") is not None else _unknown(record)
    return cost_words(usd, unknown, "~")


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


def stop_note(record: dict) -> str:
    """#867: for a run that ended finished but had a `ccx stop` requested near its end (stop_requested, not
    user_stopped): one sentence for the receipt's hint and Next line, so the person sees it was stopped and what was
    skipped. Display only: ok / kind / state are not touched. Empty for any other run."""
    if (not record.get("stop_requested") or record.get("state") != "finished"
            or record.get("kind") == "user_stopped"
            or not (record.get("ok") or record.get("kind") == "review_issues")):
        return ""
    rid = record["run_id"]
    verdict = review_word(review_of(record))
    if verdict in ("none", "not-run", "skipped"):
        skipped = "no independent review, no fix round"
    elif record.get("kind") == "review_issues":
        skipped = f"the review had already said {verdict}; its issues were not sent to a fix round"
    else:
        skipped = f"the review had already said {verdict}; no fix round was started"
    return (f"a ccx stop was requested near the end: the work had finished, but nothing more was started after it "
            f"({skipped}): look at the result first (`ccx show {rid}`)")


# review_failed: the same rule in the hint, `ccx ui`'s card (ui.py) and the agent-delegate skill (SKILL.md, README.zh.md)
REVIEW_FAILED_HINT = ("an independent review still finds problems after one fix round (review.issues): decide "
                      "yourself: check each [must] item against the diff, fix the real ones yourself and drop the wrong "
                      "ones, then give your verdict (`ccx verify {run_id} --ok 1|0`). Another round "
                      "(`ccx resume {run_id} --brief-file FILE`) costs a run: "
                      "only when the person asks for it")
NO_CHANGES_NOTE = "ran on unchanged tree"


def evidence(record: dict) -> dict:
    """Evidence for executed checks only; reading a diff never upgrades self-checks."""
    check = record.get("check") or {}
    covers = check.get("covers") or {}
    review = record.get("review") or {}
    level, scope = "unverified", []
    if check.get("passed") is True and not check.get("unchanged_tree") and not not_seen_to_run(check):
        if covers.get("self_authored"):
            level, scope = "self_checked", covers.get("files") or []
        elif (covers.get("files") and not any(covers.get(k) for k in
              ("unknown", "partial", "filtered", "may_leave_out", "basis_changed", "added_to", "written", "edited"))):
            level, scope = "independent_verified", covers["files"]
    if (review.get("review_mode") == "tests" and review.get("independent") is True
            and review.get("verdict") in ("pass", "issues") and review.get("tests_run", 0) > 0
            and not review.get("unknown_reasons") and review.get("status", "done") == "done"):
        level = "independent_verified"
        scope = [Path(e["file"]).name for e in review.get("evidence", []) if e.get("file")]
    return {"evidence_level": level, "evidence_scope": scope, "covered_ids": [],
            "coverage_note": "Executed test files only; behavior coverage and whole-task correctness are Unknown."}


def left_behind(record: dict, *related: dict, others: list[dict] | None = None) -> list[str]:
    """What still ran after an agent of this run had ended (cliparts.left_of), or of the work it was asked about (wholejob.carried)."""
    # A stop can report remaining processes before the final attempt is written.
    left = left_of([{"left_running": others}, *(a for r in (record, *related) for a in wholejob.left_in(r))])
    return [f"{n} ({name or '?'})" for n, name, _ in left[:3]] + (["..."] if left[3:] else [])


def left_note(record: dict) -> str:
    """For the lead: what still ran after the AI of this work had ended (`left_behind`), and that AI itself. Empty: nothing."""
    left = left_behind(record)
    return "; ".join(filter(None, (outlived(record), left and (
        f"programs {'that run' if record.get('work_run') else 'it'} started were still running after its AI had ended, ccx does "
        f"not end them: {', '.join(left)}. Look at them first: they may still change files"))))


def note_plain_reply(out: dict) -> None:
    """Short views such as ccx ask keep the hint but omit the self-report."""
    out["plain_reply"] = True
    warning = "Plain reply instead of JSON. The reply itself is unverified."
    _also(out, "hint", warning)


def compact(record: dict, cfg: dict | None = None) -> dict:
    """What the orchestrator actually reads. Keep it small. Its words are as they were said: who prints it masks them."""
    r = record.get("result") or {}
    atts = ledger.attempts_of(record)        # #1140: an `attempts` of another shape is no attempts
    tok, unread = ledger.sum_usage(atts), _unread(record)
    if unread and not any(tok.values()):
        tok = dict.fromkeys(tok)                 # #1564: nothing is known of it: null, not 0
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
        "ok": receipt_ok(record),
        "status": r.get("status") or ("running" if record.get("state") == "running" else "error"),
        "summary": r.get("summary") or record.get("error"),
        **_files(r.get("files_changed", []), record.get("files_by_git")),
        "verification": r.get("verification", "not-run"),
        "open_questions": r.get("open_questions", []),
        "next_step": r.get("next_step", ""),
        "tokens": tok,
        **({"usage_unread": {"attempts": unread, "note": UNREAD_NOTE.format(n=unread)}} if unread else {}),
    }
    _how_it_went(out, record, atts, last, agent, model)
    if record.get("kind") and record["kind"] != "ok":
        out["kind"] = record["kind"]
        _stopped(out, record, last)
        _check_kinds(out, record)
        _answer_kinds(out, record, r)
    _review(out, record)
    _whole_job(out, record)
    _check(out, record)
    _code(out, record)
    _place_and_tools(out, record)
    _caps(out, record, unread)
    _not_looked_at(out, record)
    _settings_and_copies(out, record)
    _why_it_did_not_finish(out, record, atts, cfg)
    note = stop_note(record)
    if note:
        _also(out, "hint", note)
    if record.get("plain_reply"):
        note_plain_reply(out)
    from .leadview import receipt_status
    status = receipt_status(out)
    if status != out["status"]:
        out["reported_status"], out["status"] = out["status"], status
    out["assessment"] = assess(record)          # #1134: read from the record now, never stored back
    return out


def _also(out: dict, key: str, words: str) -> None:
    """Add `words` to what `key` ("needs_lead", "hint") says already."""
    out[key] = ((out[key] + "; ") if out.get(key) else "") + words


def _env_ok(record: dict) -> str:
    return " --env-fixed" if gitconfig.not_kept(record) else ""          # #1656: without it that resume is refused


def _how_it_went(out: dict, record: dict, atts: list, last: dict, agent: str, model) -> None:
    """Who did it and in how many steps, and what was unusual on the way."""
    from .leadview import who_changed
    for key in ("requested_agent", "requested_model"):
        if key in record:
            out[key] = record[key]
    if moved := who_changed(record, agent, model):
        out["who_changed"] = moved
    if "planned_first_rung" in record:          # #379 (older records have none)
        out["planned_first_rung"] = record["planned_first_rung"]
        out["actual_first_rung"] = record.get("actual_first_rung") or actual_first_rung(atts)
        if record.get("rung_why"):
            out["rung_why"] = record["rung_why"]
    if record.get("brief_warnings"):
        out["brief_warnings"] = record["brief_warnings"]
    if record.get("fix_round_not_started"):
        out["fix_round_not_started"] = record["fix_round_not_started"]
    if record.get("disk_full") and record.get("kind") != "env":     # #1876 (kind env says it in its hint)
        out["disk_full"] = f"{record['disk_full']}: free some space before you go on"
    if record.get("offline") and record.get("kind") != "env":       # stopped by a limit meanwhile: its own hint stands
        out["offline"] = f"{record['offline']}: go on once the network is back"
    for k in ("paid_overflow", "passed_over"):
        if record.get(k):
            out[k] = record[k]
    if record.get("not_saved"):
        out["not_saved"] = record["not_saved"]
    for key in ("credential_guard", "credential_guard_warnings"):
        if key in record:
            out[key] = record[key]
    if "contract_diagnostic" in record:
        out["contract_diagnostic"] = record["contract_diagnostic"]
        out.update(evidence(record))
    if "dispatch" in record:
        out["dispatch"] = record["dispatch"]
    if "git_pending" in record:
        out["git_pending"] = record["git_pending"]
    if record.get("changed_meanwhile"):                 # #1228: a read-only run
        out["changed_meanwhile"] = record["changed_meanwhile"]
    if record.get("read_guard_unchecked"):              # ... whose shell commands ccx's check was not seen to look at
        out["read_guard_unchecked"] = record["read_guard_unchecked"]
    if record.get("stay_in_folder", "on") != "on":      # asked for, and not held in full
        out["stay_in_folder"] = record["stay_in_folder"]
    if last.get("substituted_for"):
        out["substituted_for"] = last["substituted_for"]
    if record.get("diffstat"):
        out["diffstat"] = record["diffstat"]          # `git diff --shortstat` since the run's undo snapshot
    if isinstance(unsaid := record.get("changed_not_said"), dict):     # in the diffstat, and not in the agent's own list
        out["changed_not_said"] = unsaid.get("files")
        if unsaid.get("more"):
            out["changed_not_said_more"] = unsaid["more"]
    if both := beside.told(record):               # a job in two folders: what git saw change in each
        out["folders"] = both
    if record.get("kind") == "timeout" and "timeout_context" in record:
        out["timeout_context"] = record["timeout_context"]
    if record.get("kind") == "timeout" and record.get("stalled"):
        out["stalled"] = True
    if "base_behind" in record:
        out["base_behind"] = record["base_behind"]
    if record.get("worktree_base") == "branch":
        out.update({k: record[k] for k in ("worktree_base", "base_ref", "base_sha", "base_parts") if k in record})
    if record.get("quota_fallback"):
        out["quota_fallback"] = record["quota_fallback"]
    if record.get("takeover"):              # the agent stopped without a result: who went on, or why nobody did
        out["takeover"] = record["takeover"]
    from .takeover_run import went_through
    if through := went_through(record):     # more than one move: everyone that had the job, in order
        out["went_through"] = through
    if record.get("review_void"):
        out["review_void"] = record["review_void"]
    if record.get("quota_stop"):
        out["quota_stop"] = record["quota_stop"]
    out |= alone(record)
    if record.get("quota_no_switch"):
        out["quota_no_switch"] = record["quota_no_switch"]
    if record.get("relay"):
        out["relay"] = record["relay"]
    if record.get("capacity_recovery"):
        out["capacity_recovery"] = record["capacity_recovery"]
    # #1059: which step wanted what, and why not; who got none of it because this work is read-only
    for key in ("model_allowlist", "model_allowlist_earlier", "not_read_only"):
        if record.get(key):
            out[key] = record[key]
    chain = [a.get("tier") or a.get("rung") or "?" for k, a in enumerate(atts)   # a policy or MCP retry stays on its rung
             if not (k and atts[k - 1].get("kind") in ("policy", "mcp") and atts[k - 1]["rung"] == a["rung"])]
    if len(chain) > 1:
        out["escalated"] = " -> ".join(chain)
    blocked = sum(a.get("kind") == "policy" for a in atts)
    if blocked:
        out["policy_blocked"] = blocked


def _stopped(out: dict, record: dict, last: dict) -> None:
    """What to do about a run that was stopped or could not work here."""
    if record["kind"] == "over_budget":
        out["hint"] = ((record.get("error") or "stopped over the sub-agent spending cap") +
                       f"; what it did so far: `ccx show {record['run_id']}`; to go on under a new cap: "
                       f"`ccx resume {record['run_id']}{_env_ok(record)} --budget USD`")
    if record["kind"] == "env":
        out["hint"] = env_hint(record)
        # the lead's cue to stop (2026-10-31 eval pg1: the lead resumed "the shell failure may be transient"
        # twice, each meeting the same wall): the person fixes the machine first
        if not record.get("git_held"):           # that one is said below, by gitconfig.note
            out["needs_lead"] = ("env: " + (env_cause(record.get("env_error"), record.get("to")) or "the sub-agent "
                                 "could not start a process here") + "; tell the person, and only after they "
                                 "fixed it " + (f"`ccx resume {record['run_id']} --env-fixed`" if not
                                                record.get("ephemeral") else "ask again"))
    if record["kind"] in ("quota", "capacity", "timeout", "user_stopped", "interrupted"):
        why = ("ccx stop" if record["kind"] == "user_stopped" else
               "stall detection (no event for run.stall_minutes)" if record.get("stalled") else record["kind"])
        from .stop import stopped_hint          # here: pages and `ccx now` load this module for its sums alone (#1379)
        out["hint"] = (stopped_hint(record) if record["kind"] == "user_stopped" else
                       env_hint(record) if gitconfig.not_kept(record) else       # #1656: that resume is refused
                       f"stopped by {why}; continue later with `ccx resume {record['run_id']}`")
        ra = last.get("retry_after")
        if ra:
            out["retry_after"] = ra
    if record["kind"] == "error" and isinstance(record.get("stopped_midway"), dict):
        out.update(_midway(record["run_id"], record["stopped_midway"], record.get("diffstat") not in (None, "", "no changes")))


def _check_kinds(out: dict, record: dict) -> None:
    """What to do about a run whose check failed, or tested nothing."""
    from .transcript import masked
    if record["kind"] == "check_failed" and record["check"].get("reason") == "namecheck":
        out["hint"] = (f"the changed code uses names no scope defines (see namecheck; `{record['check']['cmd']}` "
                       f"re-runs it); fix them: ccx resume {record['run_id']} \"fix the undefined names\"")
    elif record["kind"] == "check_failed":
        login = record["check"].get("login_hint")
        out["hint"] = (f"the sub-agent reported done, but the check failed (exit {record['check']['exit']}); " +
                       (f"first: {login}. If it is the code after all: " if login else "") +
                       f"see `ccx show {record['run_id']}`, or continue: ccx resume {record['run_id']} "
                       f"\"the check fails: fix it\"")
    if record["kind"] == BASELINE_FAILED:
        out["needs_lead"] = "check_baseline_failed: all identified failures also occur on the baseline"
        out["hint"] = "baseline already fails; no check repair or escalation; fix the baseline before accepting"
    if record["kind"] == "check_broken":
        why = masked(record["check"].get("broken") or "the check tested nothing")
        out["needs_lead"] = "check_broken: " + why.split(";")[0]
        out["hint"] = own_files.then(record) if record["check"].get("own_files_changed") else (
                       f"{why}; give it a check that tests the change: `ccx resume {record['run_id']} "
                       "--brief-file FILE --check \"...\"` (FILE: what to test)")


def _answer_kinds(out: dict, record: dict, r: dict) -> None:
    """What to do about a run that ended by itself, but not with the work done and proven."""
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
                       f"`ccx resume {record['run_id']} --brief-file FILE --check \"...\"`")
    if record["kind"] == "model" and record.get("model_refusal"):
        out["hint"] = record["model_refusal"]
    if record["kind"] == "needs_write":
        piece = str(record.get("label") or "").removeprefix("q:") if str(record.get("label")).startswith("q:") else ""
        capped = [flag for flag, cap in (("--max-usd N", "max_usd_cap"), ("--max-tokens N", "max_tokens_cap")) if record.get(cap)]
        out["hint"] = ("read-only run: the sub-agent says it needs to edit files (see summary). If you agree: "
                       f"`ccx run --after {record['run_id']} --mode write --brief-file FILE`"
                       + (f" (its cap holds for the whole job: with {' or '.join(capped)} when that is used up)" if capped else "")
                       + (f"; once that run is right, `ccx verify RUN --ok 1` finishes {piece} of the list" if piece else ""))


def _review(out: dict, record: dict) -> None:
    """What the review said, and what it leaves to the lead."""
    from .transcript import cut
    if record.get("agent_not_proven"):
        out["agent_not_proven"] = record["agent_not_proven"]
    if record.get("review"):
        rv = record["review"]
        out["review"] = {k: rv[k] for k in ("verdict", "reason", "by", "requested_by", "issues", "notes", "usd",
                                            "error", "edited_tests", "downgraded", "skipped", "passed_over",
                                            "reviewer_not_proven") if rv.get(k)}
        if rv.get("independent") is False:     # #1315: not a cross-vendor review, and why
            out["review"].update(independent=False, **({"note": rv["note"]} if rv.get("note") else {}))
        if rv.get("verdict") == "not-run" and (rv.get("same_vendor") or rv.get("independent") is False
                                               or rv.get("error") == "no reviewer from another vendor installed"):
            note = "no independent review was completed. Check this change yourself."
            _also(out, "needs_lead", note)
        if owed.is_owed(record):
            out["review"].update({k: rv[k] for k in ("owed", "since", "waiting_for", "until") if rv.get(k)})
            _also(out, "needs_lead",
                  f"not reviewed yet, so not finished: {left}. Say so" if (left := owed.left_to_you(record)) else
                  "not reviewed yet, so not finished: ccx reviews it by itself once another company's agent can "
                  "(`ccx owed`). Say so; do not review it yourself in its place")
        elif rv.get("mutual"):
            out["review"].update({k: rv[k] for k in ("mutual", "parts") if rv.get(k)})
        if rv.get("late"):
            out["review"]["late"] = True
        if rv.get("review_mode") == "tests":
            out["review_mode"] = "tests"
            out["review"].update({k: rv[k] for k in ("review_mode", "tests_written", "tests_run", "tests_failed",
                                                   "unknown_reasons", "independent", "evidence") if k in rv})
            if rv.get("verdict") == "unknown":
                _also(out, "needs_lead", "test review Unknown: " + cut("; ".join(rv.get("unknown_reasons") or []), 240))
        if rv.get("edited_tests"):                    # a builder that changed existing tests: the lead looks first
            out["edited_tests"] = rv["edited_tests"]


def _whole_job(out: dict, record: dict) -> None:
    """What this run has to do with the others of the same work."""
    from .transcript import cut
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
        out["needs_lead"] = cut(f"review_failed: {first}", 300)
    elif record.get("kind") == "review_issues" and (record.get("review") or {}).get("late") and record.get("fix_round_not_started"):
        out["needs_lead"] = cut(f"a later review found problems (review.issues) and nobody was sent to fix them: "
                                f"{record['fix_round_not_started']}. The person decides", 300)
    if left := left_note(record):
        _also(out, "needs_lead", left)
    if left := open_issues(record):                # found in an earlier run of the same work (ccx/wholejob.py)
        out["open_issues"] = {k: left.get(k) for k in ("run", "by", "issues")}
        note = (f"open_issues: the review of run {left.get('run')}, which this one goes on from, found problems and no "
                "review has seen that work since: check each against the diff, fix the real ones")
        _also(out, "needs_lead", note)
    if record.get("work_run"):                     # wholejob.carried
        out["work_run"] = {"run": record["work_run"], "note": "this run only read: ok, check and review are those of that "
                                                              "run, the last one to change files for this work"}


def _check(out: dict, record: dict) -> None:
    """What the check ran, how it ended, and how much that says."""
    if record.get("check_not_run"):                # a check from a plan or an agent that ccx did not run
        out["check_not_run"] = record["check_not_run"]
    if "check_baseline" in record:
        out["check_baseline"] = record["check_baseline"]
    if "check_sensitivity_mode" in record and "check_baseline_seconds" in record:
        out["check_baseline_seconds"] = record["check_baseline_seconds"]
    for key in ("check_sensitivity", "check_sensitivity_mode", "pieces_not_tested", "pieces_script_changed"):
        if key in record:
            out[key] = record[key]
    if record.get("check"):
        c = record["check"]
        out["check"] = {"cmd": c["cmd"], "passed": c["passed"], "exit": c["exit"],
                        **({"weak": c["weak"], "note": c["note"]} if c.get("weak") else {}),
                        **({"status": "check_broken"} if c.get("broken") else {})}
        for key in ("stdout_path", "stderr_path", "stdout_truncated", "stderr_truncated",
                    "baseline_comparison", "new_failures", "sensitivity", "fixed_cases", "sensitivity_seconds",
                    "program_from_task_dir", "programs_passed_over", "stopped", "started", "login_hint",
                    "own_files_changed", "own_files_longer", "reached", "reached_why", "reached_beside", "reached_beside_why", "tests_beside", "script_changed"):
            if key in c:
                out["check"][key] = c[key]
        if c.get("sensitivity") == "insensitive":
            hint = c["sensitivity_hint"]
            _also(out, "needs_lead", hint)
            _also(out, "hint", hint)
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
        elif c.get("passed") and not_seen_to_run(c):        # #2314: it ended well, and that is all that is known
            out["check"]["status"] = "unconfirmed"


def _code(out: dict, record: dict) -> None:
    """What is known of the changed files, and where they are."""
    if (record.get("namecheck") or {}).get("hits"):     # weak evidence for the lead; mode fail: also the check
        from .namecheck import line
        out["namecheck"] = [line(h) for h in record["namecheck"]["hits"][:5]]
    if record.get("namecheck"):                      # #1188: a changed file the check could not cover is said so
        from .namecheck import unchecked
        missed = unchecked(record["namecheck"])
        if missed:
            out["namecheck_not_checked"] = missed
    if record.get("walk"):
        from .walk import line as walked
        if said := walked(record["walk"]):
            out["walk"] = f"{said} (`ccx walk show {record['run_id']}`)"
    if record.get("edited_tests") and "edited_tests" not in out:
        out["edited_tests"] = record["edited_tests"]
    if before := edited_before(record):
        out["edited_tests_before"] = before
    if record.get("files_before_error"):
        out["files_before_error"] = ("ccx could not tell what the runs before this one left changed here, nor so its "
                                     f"review: look at `git status` yourself ({record['files_before_error']})")
    if before := files_before(record):
        since = ("not committed when this run took over (ccx cannot tell which of it that run changed)"
                 if before.get("unknown_since") else "changed since that run, or the ones it went on from, began and before this one took over")
        out["files_before"] = {**{k: before[k] for k in ("run", "files", "more") if k in before},
                               "note": f"{since}. That part is not in this one's diffstat, review or undo: look at it yourself"}
    if worktree_repo(record["cwd"]) is not None:
        out["worktree"] = record["cwd"]
        cs = record.get("commit_state")
        if cs:      # not "commit": batch lanes put the sha of ccx's own per-piece commit there (lanes.walk)
            out["commit_state"] = commit_note(cs.get("root") or record["cwd"], cs)


def _place_and_tools(out: dict, record: dict) -> None:
    """What the run was given to work with, or went without; who has to log in."""
    if record.get("base_note"):                     # --worktree on a dirty project: its check ran on HEAD's code
        out["base"] = record["base_note"]
    if missing := worktree_files.left_out(record.get("worktree_files")):
        out["not_brought"] = missing
    if record.get("subagent_tools") == "told only":   # #1880: no hard block on this run, only the brief's rule
        out["subagent_tools"] = "told only"
    for key in ("went_on_from", "fresh_session", "branch_note", "session_not_held",    # #1215, #1217, #1216: what this resume found
                "mcp_off", "mcp_retry"):                                               # the person's MCP servers this run went without, and
        #                                                                                the one go on with them its sub-agent asked for
        if record.get(key):
            out[key] = record[key]
    if said := pictures.line(record):
        out["pictures"] = said
    from .takeover_run import hands, how_to_log_in, logins
    if needs := logins(record):              # also when another agent went on and did the job
        out["needs_login"] = needs
    if record.get("auth_problem"):
        sure = [x["end"] for x in hands(record)[-1:]] == ["login"]
        out["hint"] = "; ".join(needs + ([] if sure else [
            f"{record['to']} may be logged out (what it printed has a word about logins; ccx was not sure and asked nobody "
            f"else): if so, {how_to_log_in(record['to'])}"]))


def _caps(out: dict, record: dict, unread: int) -> None:
    """The spending cap: whether it stopped something, and how much of it is used."""
    if record.get("max_usd"):                     # P0-15: --max-usd stopped the chain before its next step
        m = record["max_usd"]
        out["max_usd"] = {**m, "note": "budget cap reached"}
        out["needs_lead"] = (f"max_usd: budget cap reached, the {m['stopped_before']} did not run"
                             + (f"; {out['needs_lead']}" if out.get("needs_lead") else ""))
        queue = capped_piece(record)
        on = queue or f"ccx resume {record['run_id']}{_env_ok(record)} --brief-file FILE"
        if m.get("day"):
            hint = f"{livecap.said(m)}: the {m['stopped_before']} did not run; `{on}` {livecap.go_on(m)}"
        else:
            if queue and m.get("unit") == "tokens":
                next_step = queue_token_hint(record["run_id"], record["label"][2:], more_tokens(m), _env_ok(record))
            else:
                next_step = (f"`{on} {livecap.flag(m)} <a higher cap in {'tokens' if m.get('unit') else 'USD'}: "
                             "it counts the whole job, what is spent included>`")
            hint = (f"budget cap reached ({livecap.amount(m, 'spent', '.4f')} of {livecap.amount(m)}): "
                    f"the {m['stopped_before']} did not run; check the work yourself, or go on with {next_step}")
        out["hint"] = hint + (f"; {out['hint']}" if out.get("hint") and not queue else "")
    if isinstance(before := record.get("cap_chain"), dict):       # #1616: in both units, whichever cap was set
        out["cap_used"] = {k: round((before.get(k) or 0) + v, 4) for k, v in
                           # a stage of `ccx way` is told the dollars of the stages before it, not their tokens
                           {"usd": _spent(record), **({} if record.get("pipeline") else _tokens(record))}.items()}
        n = (before.get("unknown_attempts") or 0) + unread + int(of_reviews(record, "used_unknown"))
        if n and not record.get("pipeline"):      # #1769: the tokens above are then a part, and the cap holds for that
            out["cap_used"]["unknown_attempts"] = n
    unpriced = unpriced_cap(record)
    if unpriced:                                  # #1060: the cap cannot fully hold; nothing is stopped because of it
        out[KEY_UNPRICED] = unpriced
    if record.get("max_usd_late"):                # #1616: this CLI could not be stopped by the cap while it worked
        out["max_usd_late"] = record["max_usd_late"]


def _not_looked_at(out: dict, record: dict) -> None:
    """A fix nobody reviewed again, and work nothing tested."""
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
                       f"see `ccx show {record['run_id']}` and give your verdict "
                       f"(`ccx verify {record['run_id']} --ok 1|0`)")
    if note := not_verified(record):                      # after that one, which cuts what it adds to
        _also(out, "needs_lead", "not_tested: " + note)


def _settings_and_copies(out: dict, record: dict) -> None:
    """What the run changed besides the work: git config, main, ccx own files, settings that start programs."""
    gitconfig.note(out, record.get("git_config_changed"), record.get("git_held"))       # #1656
    remotemain.note(out, record)
    seen = own_files.of_run(record)
    if record.get("kind") == "check_broken":             # said above
        seen.pop("own_files_changed", None)
    own_files.note(out, seen)
    if record.get("git_config_not_compared"):
        out["git_config_not_compared"] = ("git could not be run or took too long: what this run changed in the "
                                          "repository's git config is not known")
    for said in (f"not_started: {record['not_started']['why']}" if record.get("attempts") and record.get("not_started") else None,
                 "repo_settings: not started until a person has looked (`ccx held`)" if record.get("repo_settings_stop")
                 else None,
                 "repo_settings: this run changed " + ", ".join(record["repo_settings_changed"]) + ", which an AI tool "
                 "loads by itself and which can start programs; the next run of that tool here waits until a person has "
                 "looked (`ccx held`)" if record.get("repo_settings_changed") else None,
                 "repo_settings: ccx could not record whether this run changed settings that AI tools load from this "
                 f"repository: {record['repo_settings_not_compared']}; look at them before the next run"
                 if record.get("repo_settings_not_compared") else None):
        if said:
            _also(out, "needs_lead", said)
    if record.get("copies"):
        out["copies"] = record["copies"]       # what `ccx undo` cannot put back, or not for long (ccx/snapshots.py)
    if words := (record.get("repo_settings_stop") or {}).get("for_the_person"):
        out["for_the_person"] = words          # to pass on as it is


def _why_it_did_not_finish(out: dict, record: dict, atts: list, cfg: dict | None) -> None:
    """#907 / #909: a variable this run no longer gets may be why it did not finish."""
    if not out["ok"] and record.get("state") != "running" and record.get("kind") not in ("check_failed", BASELINE_FAILED):
        if cfg is None and any(a.get("env_withheld") for a in atts):
            try:
                cfg = load_config()
            except (OSError, ValueError):      # a broken tiers.toml must not take the receipt with it
                pass
        said = childenv.hint({**record, "attempts": atts}, cfg)
        if said:
            _also(out, "hint", said)


def _midway(rid: str, m: dict, edited: bool) -> dict:
    """The hint for an agent whose program ended without a result, and in `next` the command that lets another go on."""
    who = m.get("agent")
    said = (f"{who}'s program ended without a result (exit {m.get('exit')}) and nobody went on"
            + ("; what it changed is still in the folder" if edited else ""))
    again = f"`ccx resume {rid} \"go on\"` lets {who} try once more"
    if not m.get("command"):
        return {"hint": f"{said}. No command for another agent: {m.get('why')}" + ("" if "ccx q run" in str(m.get("why")) else f"; {again}")}
    first = (f"once {', '.join(m['running'])} has ended (it still ran)" if m.get("running") else
             "when nothing it started is still at work (ccx saw nothing)")
    more = f"; not in the command, give again: {m['left_out']}" if m.get("left_out") else ""
    more += f"; it works in the same folder, without {m['without']}" if m.get("without") else ""
    return {"hint": f"{said}. `next` lets {m.get('to')} go on from there, {first}{more}; or {again}", "next": m["command"]}


def commit_note(wt: str, cs: dict) -> dict:
    """The receipt's `commit_state` for a --worktree run (#334), as the run left the worktree: sub-agents are told
    not to commit and a single `ccx run` commits nothing, so the lead sees what is left and how to commit it.
    (`ccx q` and batch lanes then commit each piece themselves: lanes.commit_block.)"""
    keys = cs.get("left_out") or []
    files = [f for f in cs.get("uncommitted") or [] if f not in keys]
    out = {"state": "uncommitted" if files else "committed", "as_of": "run end", "files": files[:20]}
    if len(files) > 20:
        out["more"] = len(files) - 20
    if files:
        out["next"] = f"not committed: review, then `git -C {printed.folder(wt)} add <paths>` and `git -C {printed.folder(wt)} commit`"
    if keys:
        out["left_out"] = staging.said(keys)
    if cs.get("committed"):
        out["note"] = ("a sub-agent of this run (or of the run it continued) committed in the worktree although told "
                       "not to: check `git log` there")
    return out


def _fix_progress(record: dict) -> str:
    status = (record.get("result") or {}).get("status") or "unknown"
    return "fix completed" if status == "done" else f"fix attempted (status={status})"


def _cli_cost_suffix(record: dict) -> str:
    """` (cli $0.5215)` when the CLI reported its own `total_cost_usd` (`cost_usd`) and it shows differently from ccx's
    estimate (`ae_usd`) over the attempts that have it (#759), also when ccx could not estimate one (#1564); "" when they show the same, or no CLI figure exists
    (Codex and DeepSeek print none; a run through a provider keeps it empty). After a fix round the chain total has
    no matching CLI sum, so nothing is added."""
    if (record.get("cost_chain") or {}).get("ae_usd") is not None:
        return ""
    est = cli = 0.0
    for a in ledger.attempts_of(record):
        if a.get("cost_usd") is not None:
            est += float(a.get("ae_usd") or 0)
            cli += float(a["cost_usd"])
    return f" (cli ${cli:.4f})" if cli > 0 and f"{cli:.4f}" != f"{est:.4f}" else ""


def recap(record: dict, res: dict) -> str:
    """One line for the end of `ccx run`'s output (its last key), so a lead that pipes it through `tail` still has
    the run_id: status, check, review, API-equivalent cost and what to run next."""
    from .leadview import receipt_notes, receipt_outcome, receipt_status
    c = res.get("check")
    check = "none" if not c else (NO_CHANGES_NOTE.replace(" ", "-") if c.get("status") == NO_CHANGES_NOTE else
                                  f"unconfirmed ({c.get('weak')})" if c.get("status") == "unconfirmed" else
                                  "passed" if c.get("passed") else
                                  # #828: ended by `ccx stop`, or never started because of it: not a failure
                                  ("not-run (stopped)" if c.get("started") is False else "interrupted (no result)")
                                  if c.get("stopped") else
                                  f"{'broken' if record.get('kind') == 'check_broken' else 'failed'} (exit {c.get('exit')})")
    if c and c.get("passed") and c.get("covers") and not c.get("covers_unknown"):
        check += f" ({c['covers']})"                # P1-10: "check passed (covers: ...)"; unknown: the record has it
    if c and c.get("passed") and c.get("reached"):
        check += f" (did it test the change: {c['reached']})"
    if (own := scripts_changed(c)) and unproven(c):
        check += f" (only since the run changed {', '.join(own[:3])})"
    review = review_word(review_of(record))
    cc = record.get("cost_chain") or {}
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
            f"check={check} review={review}{lead} cost={cost_text(record, res)}{_cli_cost_suffix(record)}"
            + (f" ({len(cc['runs'])} runs + {cc.get('reviews', 0)} reviews)" if cc.get("ae_usd") is not None else "")
            + ("; " + "; ".join(notes) if notes else "")
            + f"; next: {_next(record)}")


def _usd(record: dict, res: dict) -> float:
    cc = record.get("cost_chain") or {}
    if cc.get("ae_usd") is not None:
        return cc["ae_usd"]
    return _spent({**record, "review": res.get("review")})


def _next(record: dict) -> str:
    """The recap's next command: the login after an auth failure (the hint says so; `ccx show` did not help), the fix
    and then a resume after an environment failure, else `ccx show`."""
    if record.get("auth_problem"):
        from .takeover_run import hands, how_to_log_in
        sure = [x["end"] for x in hands(record)[-1:]] == ["login"]
        return f"{'' if sure else 'if it is logged out: '}{how_to_log_in(record['to'])} (see hint)"
    if record.get("git_held"):
        return f"a person {gitconfig.way_out(record).replace('`', '')} (see hint)"
    if record.get("kind") == "env":
        return f"tell the person to fix the environment, or what the hint names; after their fix ccx resume {record['run_id']} --env-fixed"
    return f"ccx show {record['run_id']}"


def human_summary(record: dict, res: dict) -> list[str]:
    """Three plain lines after `ccx run`'s JSON when its stdout is a terminal (a person reading, not a lead or a
    script): what came of it, what it cost, what to run next."""
    from .coverage import reviewed_ok
    from .leadview import move_note, receipt_notes, receipt_outcome, receipt_status, waits_for_the_person
    if words := waits_for_the_person(res):    # nothing failed: what to look at and the line to copy, and no more
        return words.splitlines()
    rid, status = record["run_id"], receipt_status(res)
    notes, outcome = receipt_notes(res), receipt_outcome(res)
    if res.get("who_changed"):                # who it was, in full and first: not the short form as well
        notes = [res["who_changed"], *(n for n in notes if n != move_note(res))]
    from .transcript import cut, masked
    said = " ".join(str(res.get("summary") or "").split())
    said = said if len(said) <= 160 else cut(said, 157) + "..."
    if res.get("kind") == "user_stopped":     # #848: a stop the person asked for, not a failure
        from .stop import stop_check_state
        head = f"stopped by ccx stop (acceptance check: {stop_check_state(record)})"
    elif not res.get("ok") and res.get("kind") not in ("check_failed", BASELINE_FAILED):
        head = f"not done (status {status}" + (f", {res['kind']}" if res.get("kind") else "") + ")"
    elif status in ("stopped", "partial") or res.get("kind") in ("check_failed", "check_broken", BASELINE_FAILED):
        head = f"{status} ({outcome})"
    else:
        head = "done"
    if res.get("ok") and res.get("kind") == SELF_CHECKED:
        head = ("done, but" if status == "done" else head + ";") + (
            " its check is not independent: every test it ran was written or changed by the sub-agent")
    if not_verified(record):
        head += (";" if head != "done" else ", but") + " not verified: " + (f"its check passes only since the run changed {', '.join(scripts_of(record)[:3]) or 'what it runs'}" if missed_by_script(record) else
                                                                     "its check passes without this change too")
    if notes:
        head += "; " + "; ".join(notes)
    cost = f"Cost: {cost_text(record, res)} on {res.get('agent')} {res.get('model')}"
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
    return [*masked([f"Result: {head}" + (f": {said}" if said else ""), cost, f"Next: {nxt}"]),
            *res.get("for_the_person", "").splitlines()]
