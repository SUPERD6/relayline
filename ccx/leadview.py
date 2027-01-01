"""What the lead is handed when nothing needs its eyes (P0-11 item 3): one line instead of the whole result.

A lead re-reads everything it was handed on every later request of its conversation, so the result of a run is paid
for again and again (129 passed write runs of a real hub, 2026-10: median 860 bytes whole, 509 as one line). When
the check passed and the review passed (or none ran) and nothing asks for the lead (no needs_lead, hint, kind,
edited tests, namecheck hits, policy blocks, open questions, next step, review notes, L2 merge or project answer,
a fix round;
no weak, unchanged-tree, unknown-coverage or changed-yardstick check, no program from the task directory), the lead gets one JSON line:
what was done (summary, files, diffstat, a --worktree run's commit state cut short), the check as it was (cmd, passed, exit, what it covers), and the recap (status, check, review, cost, `ccx show <id>` for the rest).
Everything else gives the whole result. So does `ccx show <id>`, always.

Whole is not everything: what is empty, and what only repeats another field or says how the model was picked, is left
out (`pruned`). Nothing that asks for a look is: `ccx show <id> --full` has the record with all of it.

Back to the whole result every time: `ccx config set output.lead full` (or CCX_LEAD_VIEW=full for one command).
"""
from __future__ import annotations

import json
import os

from .assessment import assess, check_status, files_before, missed, open_issues, review_gap, review_shown, task_program
from .printed import file_name
from .safely import as_dict
from .testrules import edited_before

SUMMARY_CHARS = 300
COMMIT_FILES = 5     # a --worktree run's uncommitted files kept in the one line (#350); the rest as a count
WHO_CHARS = 300      # the line on who did it instead of whom
NAMED = 5            # files that changed and are not in the agent's list, named in the recap
NOTE_CHARS = 200     # its note is cut to this; `next` is a command with the worktree path and stays whole
# any of these in a result means the lead has something to look at: the whole result goes out
ATTENTION = ("needs_lead", "hint", "kind", "edited_tests", "namecheck", "policy_blocked", "cost_chain_error",
             "files_before",             # left changed by the runs this one goes on from
             "files_before_error",       # ... or that could not be told
             "edited_tests_before",      # by the conversation this run carries on: not in what it changed itself
             "base", "retry_after", "open_questions", "next_step", "brief_warnings", "credential_guard_warnings",
             "copies",                   # something of this run that cannot be undone
             "changed_meanwhile",        # files written while a read-only run worked (#1228)
             "read_guard_unchecked",     # its shell commands, when nothing shows that ccx's check looked at them
             "needs_login",              # an agent that had this job looked logged out: only the person can log in
             "stay_in_folder",           # its file tools were to keep to the repository, and not all of that held
             "autonomy", "project",      # an L2 merge's outcome (merged, why not, undo), a project's approval rules
             "fixed_after_review_of")    # passed after a fix round: the first review's issues are worth a look


def _filled(value):
    """`value` without the empty lists, objects and texts in it. False, 0 and null say something: they stay."""
    if isinstance(value, dict):
        return {k: v for k, v in ((k, _filled(v)) for k, v in value.items()) if v not in ("", [], {})}
    return [_filled(v) for v in value] if isinstance(value, list) else value


def pruned(res: dict) -> dict:
    """The whole result as it is printed for a lead. A field that is not there is empty, or as asked for."""
    out = {k: x for k, v in res.items()           # no file changed is an answer: that list stays
           if (x := _filled(v)) not in ("", [], {}) or k == "files_changed"}
    why = out.pop("rung_why", None)               # why this model and effort: `--full`
    if isinstance(why, dict) and why.get("changes"):
        out["rung_why"] = {"changes": why["changes"]}       # the plan was not kept to, and why
    if out.get("tier") == "rung":
        del out["tier"]
    if out.get("requested_agent") == out.get("agent"):
        out.pop("requested_agent", None)
    if out.get("requested_model") == str(out.get("model")).rsplit("/", 1)[0]:
        out.pop("requested_model", None)
    if out.get("actual_first_rung") and out.get("actual_first_rung") == out.get("planned_first_rung"):
        del out["actual_first_rung"], out["planned_first_rung"]
    pending = out.get("git_pending")
    if isinstance(pending, dict):
        stage = pending.get("auto_stage")
        rest = {k: v for k, v in pending.items() if k != "auto_stage" or stage != {"enabled": False}}
        if rest == {"status": "known"}:           # looked at, and nothing is pending
            del out["git_pending"]
        else:
            out["git_pending"] = rest
    check = out.get("check")
    if isinstance(check, dict):
        quiet = [k for k in ("stdout", "stderr") if check.get(f"{k}_truncated") is False]
        out["check"] = {k: v for k, v in check.items() if k not in [f"{x}_truncated" for x in quiet] and not (
            check.get("passed") is True and k in [f"{x}_path" for x in quiet])}         # one that failed: where to read why
    return out


COUNTED = ("n", "unverified", "failed", "preference")        # what this machine knows of a model, or the person said of it
POLICY = ("tier", "band", "why", "uncertain", "hard")
INSIDE = ("rubric", "difficulty", "score")                    # typed a moment ago, or a step on the way to `b`
COMPARED = ("value_of_time_per_min", "failure_cost", "lead_ctx_tokens", "ctx_tokens", "ctx_source")


def _told(value):
    """_filled, and no null or zero either: for a row of counts."""
    return {k: x for k, v in value.items() if (x := _told(v)) not in (None, 0, "", [], {})} if isinstance(value, dict) else value


def route(out: dict) -> dict:
    """What `ccx route` prints: who, why and for about how much. What it leaves out is empty, as usual, or how the answer
    was worked out; `ccx route --full` has it. A field that stays has its name and its kind of value."""
    kept = {k: x for k, v in out.items() if k not in INSIDE and (x := _filled(v)) not in ("", [], {}, None)}
    if isinstance(policy := kept.get("policy"), dict):
        kept["policy"] = {k: policy[k] for k in POLICY if policy.get(k)}
    ranked = kept.get("quota_routing")
    if isinstance(ranked, dict) and not any(ranked.get(k) for k in ("tight", "unready", "all_tight", "all_unready")) \
            and ranked.get("eligible") == ranked.get("candidates"):
        kept["quota_routing"] = {"why": ranked["why"]} if ranked.get("why") else {}       # nobody was held back
    for k in ("self_vs_delegate", "choice"):
        if isinstance(kept.get(k), dict):
            kept[k] = {name: v for name, v in kept[k].items() if name not in COMPARED}
    if isinstance(able := kept.get("ability"), dict):
        rows = [{**_told(r), "n": r.get("n")} for r in able.get("rows") or [] if any(r.get(k) for k in COUNTED)]
        kept["ability"] = {**{k: able[k] for k in ("task", "min_n") if rows and k in able}, **({"rows": rows} if rows else {}),
                           **({"error": able["error"]} if able.get("error") else {})}
    return {**{k: v for k, v in kept.items() if v != {}}, "more": "`ccx route --full`: every field, and the models with no record here"}


def mode(cfg: dict) -> str:
    env = (os.environ.get("CCX_LEAD_VIEW") or "").strip().lower()
    if env in ("full", "line"):
        return env
    return "full" if str((cfg.get("output") or {}).get("lead", "line")).strip().lower() == "full" else "line"


def clean(res: dict) -> bool:
    """A result that asks nothing of the lead: done, ok, its check passed on this run's own work, review passed,
    none ran, or it was skipped as clean (#427)."""
    complete = res.get("status") == "done" or (res.get("status") == "partial"
               and res.get("reported_status") == "done" and quota_reassigned(res))
    pending = res.get("git_pending") or {}
    unsafe_conflicts = set(pending.get("unsafe_paths") or []) & set(
        (pending.get("unmerged") or []) + (pending.get("known_conflicts") or []))
    if (pending.get("steps") or pending.get("conflict_markers") or unsafe_conflicts
            or (pending.get("auto_stage") or {}).get("failed")):
        return False
    if not res.get("ok") or not complete or res.get("max_usd") or any(res.get(k) for k in ATTENTION):
        return False
    if "credential_guard" in res and (res["credential_guard"] or {}).get("status") != "Pass":
        return False
    c = res.get("check") or {}
    if c.get("passed") is not True or c.get("weak") or c.get("status") or c.get("note") \
            or c.get("basis_changed") or c.get("covers_unknown") or task_program(c):
        return False
    rv = res.get("review") or {}
    # "skipped": [review] skip_when_clean (#427) found the run clean, which only a passed, sensitive check allows
    if rv and (rv.get("verdict") not in ("pass", "skipped") or rv.get("error") or rv.get("downgraded")
               or rv.get("notes") or rv.get("edited_tests") or rv.get("independent") is False):
        return False                  # a pass with [should] / [note] items: the lead reads them
    return True                       # ordinary route details stay out; role auto evidence is retained


def quota_reassigned(res: dict) -> bool:
    fallback = res.get("quota_fallback") or {}
    # or somebody after that one did it, whatever stopped it
    return bool(fallback.get("from") and (fallback.get("to") == res.get("agent") or fallback.get("to") and res.get("went_through")))


def review_not_run(res: dict) -> bool:
    review = res.get("review") or {}
    return bool(review.get("error") or review.get("verdict") == "not-run")


def who_changed(rec: dict, agent: str | None, model: str | None) -> str | None:
    """One line when the job went to another agent or model than the one it was given to first: which, and why. `rec`: the
    whole run record; agent, model: the last one it went to."""
    from .ledger import attempts_of
    first, wanted, tried = rec.get("requested_agent"), rec.get("requested_model"), attempts_of(rec)
    if not first or not tried or not agent or agent == "unknown" or (agent == first and (not model or model == (wanted or model))):
        return None

    why, ran = [], [(a.get("agent"), a.get("model")) for a in tried]
    if ran[0] != (first, wanted):
        changes = as_dict(rec.get("rung_why")).get("changes")
        why += [c for c in (changes if isinstance(changes, list) else []) if isinstance(c, str) and (
            c.startswith(("cheap-first dispatch: starts on", "daily budget:", "paid use past the plan:")) or f"{first}:{wanted}:" in c and "left out" in c)]
    swaps = [f"{a['substituted_for']} is not available on this account" for a in tried if a.get("substituted_for")]
    full = rec.get("capacity_recovery")
    moves = [str(m.get("from")) for m in map(as_dict, full if isinstance(full, list) else []) if m.get("to")]
    from .takeover_run import LEFT, hands, how_left
    had, left = hands(rec), []
    for n, x in enumerate(had):                            # in the order they had it; one can change its own model first
        full_ones = [m for m in moves if m.split(":")[0] == x["agent"]]
        left += [f"{m} was at capacity" for m in full_ones]
        if n + 1 < len(had) and x["end"] in LEFT and not (full_ones and x["end"] == "capacity"):
            left.append(how_left(x))
    left += [f"{m} was at capacity" for m in moves if m.split(":")[0] not in [x["agent"] for x in had]]
    here = sum(x["end"] in ("quota", "error", "login", "stalled") for x in hands({**rec, "hands_before": None})[:-1])       # in this round
    for name, end in (("quota_fallback", "quota"), ("takeover", "error")):                          # a record of before that list
        if (move := as_dict(rec.get(name))).get("to") and not any(x.startswith(f"{move.get('from')} ") for x in left):
            left.append(how_left({"agent": move.get("from"), "end": end}))
            here += 1
    why += swaps + left
    told = len(moves) + here + sum(bool(a.get("substituted_for")) and ran[i] != ran[i + 1] for i, a in enumerate(tried[1:]))
    if sum(a != b for a, b in zip(ran, ran[1:])) > told:
        why.append("an earlier try did not pass")
    if not why:
        why = ["it changed in an earlier round" if rec.get("resumed_from") else "the reason is not on record"]
    text = f"given to {first}{f' {wanted}' if wanted else ''}, went to {agent}{f' {model}' if model else ''}: {'; '.join(dict.fromkeys(why))}"
    return text if len(text) <= WHO_CHARS else text[:WHO_CHARS - 3] + "..."


def move_note(res: dict) -> str | None:
    """The short form of the same for the recap."""
    if res.get("went_through"):
        return "reassigned " + "→".join(res["went_through"])
    fallback = res.get("quota_fallback") or {}
    if quota_reassigned(res):
        return f"reassigned {fallback['from']}→{fallback['to']} (quota)"
    if (res.get("takeover") or {}).get("to"):
        from .takeover_run import how_noted
        return f"{how_noted(res['takeover'])}, {res['takeover']['to']} went on"
    if crowded := next((m for m in reversed(res.get("capacity_recovery") or []) if m.get("to") and not m.get("same_vendor")
                        and m["to"].split(":")[0] == res.get("agent")), None):        # it did start
        return f"reassigned {crowded['from'].split(':')[0]}→{crowded['to'].split(':')[0]} (its model at capacity)"
    if before := res.get("substituted_for"):
        after = f"{res.get('agent')}:{str(res.get('model') or '').replace('/', ':')}"
        return f"reassigned {before}→{after} (model)" if before != after else None
    return None


def receipt_notes(res: dict) -> list[str]:
    """Facts that must survive a compact receipt; no claim that an unstarted fallback ran."""
    notes = []
    if res.get("fresh_session"):                    # #1215: a resume that could only start the task anew
        notes.append("new session: the run it continued never had one, so it was sent the task as first given and what was asked since")
    if res.get("branch_note"):                      # #1217
        notes.append("branch: " + res["branch_note"])
    if res.get("session_not_held"):                 # #1216: no lock on this file system
        notes.append("session not held (no file lock here)")
    if res.get("changed_meanwhile"):                # #1228: a read-only mode is not a guarantee with every CLI
        from .readwatch import said
        notes.append(said(res["changed_meanwhile"]))
    if res.get("read_guard_unchecked"):
        from .agents.claude_start import not_checked
        notes.append(not_checked(res["read_guard_unchecked"]))
    if res.get("stay_in_folder"):
        notes.append("stay_in_folder is " + res["stay_in_folder"])
    if res.get("remote_main"):                      # who did it is in the receipt, as far as that is known
        notes.append("the remote's main branch moved meanwhile")
    if res.get("remote_main_not_checked"):
        notes.append(res["remote_main_not_checked"])
    pending = res.get("git_pending") or {}
    if pending.get("steps"):
        notes.append("Git pending: " + "; ".join(pending["steps"]))
    if unsaid := res.get("changed_not_said"):
        more = len(unsaid) - NAMED + (res.get("changed_not_said_more") or 0)
        notes.append("also changed, not in the agent's list: " + ", ".join(file_name(f) for f in unsaid[:NAMED])
                     + (f" and {more} more" if more > 0 else ""))
    if (pending.get("auto_stage") or {}).get("staged"):
        notes.append("Git: staged resolved conflicts; no commit")
    if moved := move_note(res):
        notes.append(moved)
    took = res.get("takeover") or {}
    for x in (took, took.get("then") or {}):
        if x.get("not_switched"):
            from .takeover_run import how_noted
            notes.append(f"{how_noted(x)}; {x['not_switched']}")
    if (res.get("quota_no_switch") or {}).get("why"):
        notes.append(f"{res['quota_no_switch']['from']} out of quota, nobody went on: {res['quota_no_switch']['why']}")
    if res.get("went_on"):
        notes.append(res["went_on"])
    notes += res.get("needs_login") or []
    if res.get("review_void"):
        notes.append(res["review_void"])
    if res.get("paid_overflow"):
        notes.append(res["paid_overflow"])
    notes += res.get("passed_over") or []
    review = res.get("review") or {}
    cap = res.get("max_usd") or {}
    if cap:
        step = cap.get("stopped_before") or "next step"
        stopped = f"{step} not run" if review.get("verdict") in ("pass", "issues") else "review not run"
        if step != "review" and stopped == "review not run":
            stopped += f"; {step} not run"
        from .livecap import amount, said
        notes.append(f"stopped: {said(cap) if cap.get('day') else f'budget {amount(cap)} reached'}, {stopped}")
    for unseen in (res.get("agent_not_proven"), review.get("reviewer_not_proven")):
        if unseen:
            notes.append(unseen)
    if review_not_run(res) and not (cap and cap.get("stopped_before") == "review"):
        why = " ".join(str(review.get("error") or review.get("reason") or "all reviewers failed").split())
        from .transcript import cut
        why = why if len(why) <= 80 else cut(why, 77) + "..."
        notes.append(why if review.get("owed") else f"review not run ({why})")
    missed = res.get("namecheck_not_checked")       # #1188: the recap is all a `tail` or a wake-up shows
    if missed:
        n = missed.get("count")
        notes.append(f"namecheck: {n} file{'s' if n != 1 else ''} not checked" if n else
                     "namecheck: the changed files were not checked")
    if res.get("walk"):                             # #1903: how far the changed page was clicked through, or why not
        notes.append("page: " + res["walk"])
    if res.get("subagent_tools") == "told only":    # #1880
        notes.append("own sub-agents: only told not to start any (their tools could not be removed on this run)")
    if res.get("pictures"):
        notes.append("pictures: " + res["pictures"])
    if res.get("mcp_off"):                          # not left to the sub-agent to say
        notes.append("started without MCP servers: " + ", ".join(res["mcp_off"]) + " (--mcp keeps them)")
    if (res.get("mcp_retry") or {}).get("servers"):     # it asked for one of them: ccx went on once with them on
        r = res["mcp_retry"]
        notes.append("started without MCP servers: " + ", ".join(r.get("off") or r["servers"])
                     + ("; the sub-agent asked for: " if r.get("started") is False else
                        "; went on with them on after the sub-agent asked for: ") + ", ".join(r["servers"])
                     + (", but did not go on with them" if r.get("started") is False else ""))
    planted = task_program(res.get("check") or {})  # #774: passed/failed is unchanged
    if planted:
        notes.append(planted)
    return notes


def receipt_status(res: dict) -> str | None:
    if not (res.get("ok") or res.get("kind") in ("check_failed", "check_baseline_failed")) or res.get("status") != "done":
        return res.get("status")
    if res.get("max_usd"):
        return "stopped"
    if (quota_reassigned(res) or review_not_run(res)) and res.get("kind") != "ok_self_checked":
        return "partial"
    return res.get("status")


def receipt_outcome(res: dict) -> str:
    if res.get("kind") in ("check_failed", "check_broken", "check_baseline_failed", "main_moved"):
        return f"outcome={res['kind']}"
    if not res.get("ok"):
        return "ok=false"
    if res.get("status") not in ("done", None):         # #826: its own words are that it is not (all) done
        return "ok?"
    if res.get("kind") != "ok_self_checked" and (
            res.get("max_usd") or quota_reassigned(res) or review_not_run(res)):
        return "ok?"
    return "ok=true"


def waits_for_the_person(rec: dict) -> str | None:
    """The lines for the person when a run (its record or its receipt) ended before anything was started, because they
    have to look first. None when an attempt was made, or this was to correct what a review found: that is the news then."""
    if rec.get("kind") != "refused" or rec.get("review_round") or rec.get("fixed_after_review_of"):
        return None
    return (rec.get("repo_settings_stop") or rec).get("for_the_person")


def receipt_headline(res: dict) -> str:
    """Display cue only: execution ok is not acceptance. Keep JSON values and gates intact.
    #1134: where the receipt carries `assessment` (assessment.assess of its run record), a failed or broken check,
    a run still going or stopped and a self-written check are read from it as well as from the receipt's own
    fields, and DONE needs both to say the check (or the review) passed: the stricter of the two. A review kind
    without a review verdict stays FAILED (its ok is false), as #848 has it. A receipt without an assessment is
    read from its own fields, as before."""
    check = res.get("check") or {}
    review = res.get("review") or {}
    a = res.get("assessment") if isinstance(res.get("assessment"), dict) else None
    said = a or {}
    if (res.get("kind") == "check_broken" or check.get("status") == "check_broken"
            or said.get("check") == "broken"):
        return "CHECK_BROKEN"
    if res.get("kind") == "check_failed" or check.get("passed") is False or said.get("check") == "failed":
        return "CHECK_FAILED"
    if waits_for_the_person(res):
        return "WAITING_FOR_YOU"
    if res.get("kind") == "user_stopped":          # #848: the person stopped it; a failed check above still shows
        return "STOPPED"
    if (res.get("review") or {}).get("verdict") in ("issues", "fail") or res.get("open_issues"):
        return "REVIEW_ISSUES"
    if res.get("kind") == "main_moved":            # the work may be right: the person looks
        return "MAIN_MOVED"
    status = receipt_status(res)
    if status == "partial" and res.get("plain_reply"):
        return "UNVERIFIED" if res.get("ok") else "FAILED"
    if status not in ("partial", "blocked", "failed", "stopped", "running") and said.get("execution") == "running":
        status = "running"
    if status in ("partial", "blocked", "failed", "stopped", "running"):
        return status.upper()
    if not res.get("ok"):
        return "FAILED"            # #848: a stop other than `ccx stop`, a review kind: ok is false, so FAILED
    if said.get("execution") == "stopped":
        return "STOPPED"
    if missed(res):                                # #2380: only the word of somebody who looked makes up for that, no review
        return "DONE" if status == "done" and said.get("decision") == "accepted" else "UNVERIFIED"
    if res.get("kind") == "ok_self_checked" or check.get("basis") or said.get("check") == "self_checked":
        return "SELF_CHECKED"
    namecheck = res.get("namecheck") or {}
    hits = namecheck.get("hits") if isinstance(namecheck, dict) else namecheck
    if res.get("edited_tests") or res.get("edited_tests_before") or hits:
        return "UNVERIFIED"
    checked = (check.get("passed") is True and not any(check.get(k) for k in
               ("weak", "status", "note", "basis_changed", "covers_unknown")) and not task_program(check))
    reviewed = (review_shown(review) == "pass" and not review.get("edited_tests")       # #1315: not the same vendor's
                and not res.get("files_before") and not res.get("files_before_error"))     # not all was in what it got
    if a is not None:
        checked, reviewed = checked and a.get("check") == "passed", reviewed and a.get("review") == "passed"
    if status != "done" or not (checked or reviewed):
        return "UNVERIFIED"
    return "DONE"


def record_headline(record: dict) -> str:
    """Adapt a stored run to the same display rules as its compact receipt, without mutating it."""
    from .assessment import receipt_ok

    check = dict(record.get("check") or {})
    covers = check.get("covers") or {}
    if isinstance(covers, dict):
        for source, target in (("self_authored", "basis"), ("basis_changed", "basis_changed"),
                               ("unknown", "covers_unknown")):
            if covers.get(source):
                check[target] = True
    if check.get("broken"):
        check["status"] = "check_broken"
    if check.get("unchanged_tree") and check.get("passed"):
        check["passed"] = None
    return receipt_headline({**record, "check": check, "edited_tests_before": edited_before(record),
                             "files_before": files_before(record), "open_issues": open_issues(record),
                             "ok": receipt_ok({"ok": False, **record}),
                             "status": "running" if record.get("state") == "running" else
                             (record.get("result") or {}).get("status"),
                             "assessment": assess(record)})


def acceptance_hint(record: dict, *, headline: str | None = None) -> str:
    """Which action to highlight on the three decision pages. Never used to allow or deny an action."""
    check = check_status(record)
    answer = (check == "missing" and record.get("mode") == "read"          # words, no files: there is nothing to check
              and not (record.get("result") or {}).get("files_changed"))
    if check != "passed" and not answer or review_gap(record):
        return "verify"
    if record.get("edited_tests") or edited_before(record):
        return "edited_tests"
    if not isinstance(record.get("result"), dict):
        return "verify"
    headline = headline or record_headline(record)
    if headline == "DONE" or answer and headline == "UNVERIFIED":
        return "ready"
    # An independent review can support DONE even if coverage could not be determined.
    ran = record.get("check") or {}
    if ran.get("covers_unknown") or (ran.get("covers") or {}).get("unknown"):
        return "coverage"
    return "verify"


def with_assessment(res: dict, assessment: dict) -> dict:
    """`res` with `assessment` added (#1134): before `recap`, which stays last; every other value as it was."""
    out = {k: v for k, v in res.items() if k not in ("assessment", "recap")}
    out["assessment"] = assessment
    if "recap" in res:
        out["recap"] = res["recap"]
    return out


def with_headline(res: dict) -> dict:
    """Add a display field; retain every existing value and keep recap last. A whole run record (`ccx show --full`)
    also gets its `assessment` and the `ok` its receipt has, computed now and never written back; a receipt has both
    from `receipt.compact`."""
    if "attempts" in res:
        from .assessment import receipt_ok
        headline, res = record_headline(res), with_assessment(res, assess(res))
        if res.get("ok") is True:
            res["ok"] = receipt_ok(res)
        if moved := who_changed(res, res.get("agent"), res.get("model")):
            res["who_changed"] = moved
    else:
        headline = receipt_headline(res)
    return headed(res, headline)


def headed(res: dict, headline: str) -> dict:
    """The label first, then who did it when that is not the one it was given to."""
    first = {"headline": headline, **({"who_changed": res["who_changed"]} if res.get("who_changed") else {})}
    return {**first, **{k: v for k, v in res.items() if k not in first}}


def line(res: dict) -> dict:
    said = " ".join(str(res.get("summary") or "").split())
    if len(said) > SUMMARY_CHARS:
        said = said[: SUMMARY_CHARS - 3] + "..."
    out = {"run_id": res["run_id"], "agent": res.get("agent"), "model": res.get("model"), "ok": bool(res.get("ok")),
           "status": receipt_status(res), "summary": said, "files_changed": res.get("files_changed", [])}
    for k in ("who_changed", "files_changed_more", "changed_not_said", "changed_not_said_more", "effort", "requested_agent", "requested_model", "substituted_for", "reported_status", "diffstat", "folders", "worktree",
              "continued_from", "chain", "escalated", "quota_fallback", "quota_no_switch", "takeover", "capacity_recovery", "role", "role_receipt",
              "went_through", "needs_login", "review_void",
              "credential_guard", "credential_guard_warnings", "max_usd_unpriced", "max_usd_late", "cap_used", "namecheck_not_checked",
              "not_read_only", "paid_overflow", "passed_over", "open_issues", "work_run",
              "remote_main", "remote_main_not_checked", "not_brought"):
        if res.get(k):
            out[k] = res[k]
    if res.get("worktree_base") == "branch":
        out.update({k: res[k] for k in ("worktree_base", "base_ref", "base_sha", "base_parts") if k in res})
    if res.get("planned_first_rung") and res.get("actual_first_rung") and \
            res["planned_first_rung"] != res["actual_first_rung"]:
        # #379: only when the start moved (strict floor, cheap-first, capacity/quota/model swap); the reasons
        # (rung_why) stay in the whole result and `ccx show`, so a clean line grows by nothing otherwise. No rung
        # took the task (actual null): such a run is never a clean line; the whole result says null
        out["planned_first_rung"] = res["planned_first_rung"]
        out["actual_first_rung"] = res["actual_first_rung"]
    if "base_behind" in res:
        out["base_behind"] = res["base_behind"]
    if "git_pending" in res:
        out["git_pending"] = res["git_pending"]
    if "check_sensitivity_mode" in res:
        for key in ("check_sensitivity_mode", "check_sensitivity", "check_baseline_seconds"):
            if key in res:
                out[key] = res[key]
    out["check"] = res["check"]       # as it was (cmd, passed, exit, covers): leads, scripts and the receipt read it
    if res.get("review"):
        # "skipped" (#427): the review was skipped as clean, and why
        out["review"] = {k: res["review"][k] for k in ("verdict", "by", "skipped", "passed_over") if res["review"].get(k)}
        if res["review"].get("independent") is False:      # #1315: a same-vendor review is not a cross-vendor one
            out["review"].update({k: v for k, v in res["review"].items() if k in ("independent", "note")})
        if res["review"].get("status", "done") != "done":  # its reviewer did not have all of the change: no clear pass
            out["review"]["status"] = res["review"]["status"]
    if (res.get("route") or {}).get("role_effort_reason") or (res.get("route") or {}).get("self_first"):
        out["route"] = res["route"]
    notes = receipt_notes(res)
    cs = res.get("commit_state")
    if cs:                            # #350: a --worktree run leaves its work uncommitted; say so and how to commit
        out["commit_state"], uncommitted = compact_commit_state(cs)
        if uncommitted:
            notes.append(f"{uncommitted} file{'s' if uncommitted != 1 else ''} uncommitted, see commit_state.next")
    if isinstance(res.get("assessment"), dict):
        out["assessment"] = res["assessment"]     # #1134: what scripts read for "did it pass", beside `ok`
    out["view"] = "line"              # the rest: `ccx show <run_id>`
    out["recap"] = res.get("recap", "")
    for note in notes:
        if note not in out["recap"]:
            out["recap"] += ("; " if out["recap"] else "") + note
    return out


def compact_commit_state(cs) -> tuple[dict, int]:
    """(the receipt's commit_state cut to state, next, note and the first files, number of uncommitted files).
    On every clean receipt's path: a malformed value is read as empty rather than raised."""
    if not isinstance(cs, dict):
        return {}, 0
    files = cs.get("files")
    files = files if isinstance(files, list) else []
    more = cs.get("more")
    more = more if isinstance(more, int) and not isinstance(more, bool) and more > 0 else 0
    total = len(files) + more
    out = {k: cs[k] for k in ("state", "next") if isinstance(cs.get(k), str) and cs[k]}
    if isinstance(cs.get("left_out"), dict):
        out["left_out"] = cs["left_out"]        # files that look like keys, which ccx does not commit: always named
    note = cs.get("note")
    if isinstance(note, str) and note:
        out["note"] = note if len(note) <= NOTE_CHARS else note[: NOTE_CHARS - 3] + "..."
    shown = [f for f in files if isinstance(f, str)][:COMMIT_FILES]
    if shown:
        out["files"] = shown
    if total > len(shown) and (shown or total):
        out["more"] = total - len(shown)
    return out, total


def render(res: dict, cfg: dict) -> tuple[dict, bool]:
    """(what to print, whether it is the one line). `output.lead full`: the whole result with every field."""
    if res.get("base_behind", 0) > 0:
        note = f"base: {res['base_behind']} behind upstream"
        recap = res.get("recap", "")
        if not recap.endswith(note):
            res = {**res, "recap": (recap + "; " if recap else "") + note}
    if mode(cfg) == "line" and clean(res):
        out, kept = line(res), pruned(res)
        said_twice = [k for k in ("requested_agent", "requested_model", "git_pending") if k not in kept]
        return {k: v for k, v in out.items() if k not in said_twice}, True
    return whole(res, cfg), False


def whole(res: dict, cfg: dict) -> dict:
    return pruned(res) if mode(cfg) == "line" else res


def dumps(obj: dict, one_line: bool) -> str:
    if one_line:
        obj = headed(obj, receipt_headline(obj))
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(obj, ensure_ascii=False, indent=2)
