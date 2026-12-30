"""Verdicts on finished runs: the lead's (`ccx verify`), on built-in sub-agents, and the probable ones ccx
draws from the evidence (H13) (from delegate.py)."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from . import lead, learn, ledger, notin, oslock, waitlist, wholejob
from .assessment import assess, check_status, not_seen_to_run, open_issues, review_status, task_program
from .coverage import reviewed_ok, text
from .config import Paths
from .ledger import write_record as _write_record

# ---- verdicts without asking (H13) -------------------------------------------------------------------------------
SOFT_AFTER_H = 12.0          # a finished run nobody judged for this long, with good evidence, counts as probably right


REASONS = ("unfinished", "wrong", "overreach", "other")


def shows_nothing(check: dict) -> str:
    """Why a check that passed is no evidence for the work, "" when it is: a self-written, edited or otherwise weak one stays
    evidence for an ordinary run; one that may have run a program the run brought in (#774), or that ran no test as far as anybody
    can tell (#2314), is none."""
    return task_program(check) if check.get("program_from_task_dir") else not_seen_to_run(check)


def evidence(record: dict) -> str | None:
    """What says a piece's work is right: its check passed, its review passed, or your verdict. None = nothing.
    The one answer to that: `q run` and `q resume` settle a piece with it (unverified_write), `q accept` and
    `q done` of several pieces ask it too."""
    said = assess(record)
    if said["decision"] == "accepted":
        return "your verdict: ok"
    if record.get("max_usd"):           # P0-15: --max-usd stopped a step (its review, say): only your verdict counts
        return None
    if said["check"] in ("passed", "self_checked", "weak") and not shows_nothing(record["check"]):
        c = record["check"]
        cov, note = text(c.get("covers")), task_program(c)
        return f"check passed{f' ({cov})' if cov else ''}: {c.get('cmd')}{f' ({note})' if note else ''}"
    if said["review"] == "passed":      # an independent one: the writer's own vendor is no evidence (#1796)
        return "review passed"
    return None


def unverified_write(record: dict) -> bool:
    """A write that ended with no evidence: the queue keeps it, and what depends on it, for the lead's acceptance."""
    return record.get("mode") == "write" and evidence(record) is None


PARTIAL = "partial"   # an item's `why`: blocked because its sub-agent reported that it did only part of it (#1053)


def no_result(rec: dict) -> bool:
    """Its check does not count: ccx's own files changed meanwhile."""
    return rec.get("kind") in ("check_broken", "env") and bool((rec.get("check") or {}).get("own_files_changed"))


def to_be_seen(rec: dict) -> bool:
    """A person looks first: nothing does the work again meanwhile."""
    return rec.get("kind") in ("check_baseline_failed", "main_moved") or no_result(rec)


def how_it_ended(rec: dict) -> tuple[str, str | None]:
    """(the status a finished run gives its queue piece, why when the status alone does not say it)."""
    status = (rec.get("result") or {}).get("status")
    if rec.get("kind") == "needs_write":
        return "needs_write", None
    if to_be_seen(rec):
        return "blocked", None
    if rec.get("kind") in ("check_failed", "check_broken", "review_failed", "review_issues",
                           "no_changes", "no_answer") or not rec["ok"] or status == "failed":
        return "failed", None
    if status == "blocked":
        return "blocked", None
    if status == PARTIAL:
        return "blocked", PARTIAL       # not done: nothing that waits on it may start
    said = assess(rec)
    if said["check"] in ("failed", "broken") or said["review"] == "issues" and not open_issues(rec):
        return "failed", None
    if open_issues(rec):                # found in the work before it, no review since: a person looks, nothing does it again
        return "unverified", None
    if unverified_write(rec) or said["review"] in ("owed", "mutual"):
        return "unverified", None
    return "done", None


NOT_COUNTED = "its check passed but is not counted: "


def check_not_counted(record: dict | None) -> str:
    """Why a check that passed was no evidence for this work, "" when that is not what it lacks. For the lead: without
    it, the piece looks stuck although its check passed."""
    if not record or evidence(record) is not None or check_status(record) not in ("weak", "unconfirmed"):
        return ""
    why = shows_nothing(record["check"])
    return f"{NOT_COUNTED}{why}" if why else ""


def receipt_matches(p: Paths, expected: dict, receipt: dict, run_id: str) -> bool:
    """Only a worker result marked missing by its launcher may omit IDs. Queue ownership stays strict."""
    if "dispatch_id" not in expected:
        return True
    if not isinstance(receipt, dict):
        receipt = {}
    keys = ("task_id", "dispatch_id")
    missing = expected.get("receipt") == "missing"
    if all(expected.get(k) and (receipt.get(k) == expected[k] or (missing and receipt.get(k) in (None, "")))
           for k in keys):
        return True
    ledger.append_event(p, {"type": "stale_receipt", "ts": time.time(), "run_id": run_id,
                            "expected": {k: expected.get(k) for k in keys},
                            "received": {k: receipt.get(k) for k in keys}})
    return False


def _hard_verdict(record: dict) -> bool:
    v = record.get("verdict") or {}
    return bool(v) and not v.get("soft")


def _soft_verdict(p: Paths, record: dict, ok: bool, reason: str, note: str) -> bool:
    rid = record["run_id"]
    try:
        with ledger.verdict_lock(p, rid, required=True):
            # The sweep may have read its evidence before a person judged or dismissed the run.
            if (p.runs / rid / "run.json").exists() and ledger.load_run(p, rid) != record:
                return False
            _write_soft(p, record, ok, reason, note)
            return True
    except oslock.Unlockable:
        return False  # A later sweep can try again.


def _write_soft(p: Paths, record: dict, ok: bool, reason: str, note: str) -> None:
    """A verdict ccx draws from the evidence. Kept apart from the lead's (`soft`), and a later `ccx verify`
    overrides it. It feeds routing only where nothing was learned yet, or to correct the provisional record."""
    record["verdict"] = {"ok": ok, "soft": True, "reason": reason, "note": note, "ts": time.time(), "who": "ccx"}
    how = record.get("learned")
    auto_ok = bool(record.get("ok") and (record.get("result") or {}).get("status") == "done")
    if (record.get("route") or {}).get("b") is not None and (how is None or (how == "auto" and auto_ok != ok)) \
            and ledger.soft_trust(ledger.rows(p))["learn"]:      # J7: not when they were often overturned
        try:
            learn.record_outcomes(p, record, final_ok=ok)
            record["learned"] = "soft"
        except (learn.Busy, learn.SkillError):
            raise       # #1526, #1565: nothing learned nor written: the run stays unjudged and a later sweep does all of it
        except Exception:  # noqa: BLE001 — learning is best effort
            pass
    _write_record(p.runs / record["run_id"], record)
    ledger.append_event(p, {"type": "verify", "run_id": record["run_id"], "ok": ok, "soft": True,
                            "reason": reason, "ts": time.time()})


def soft_verdicts(p: Paths, min_age_h: float = SOFT_AFTER_H, now: float | None = None,
                  waiting: list | None = None) -> list[dict]:
    """Finished runs nobody judged within `min_age_h`: 'probably right' when ccx's own check passed,
    any required review finished successfully, it was neither undone nor sent back, and the
    check command has not let wrong work through before (J7). Undone runs and runs without such evidence stay
    unjudged: they wait for the person (the UI's 'please review' list). `waiting` gets the line that says how many could
    not be judged because the installed skill is broken (#1565)."""
    now = now or time.time()
    rows = ledger.rows(p)
    judged = {r.get("run_id") for r in rows if r.get("type") in ("verify", "dismiss")}
    out, trust, held, broken, earlier = [], None, 0, None, wholejob.Earlier(p)
    for r in rows:
        if r.get("type") or r.get("run_id") in judged or not r.get("ok") or r.get("status") != "done":
            continue
        if now - float(r.get("ts") or now) < min_age_h * 3600 or r.get("ephemeral") or r.get("dismissed"):
            continue
        if (r.get("label") or "").startswith(("review:", "handoff-from-transcript", *ledger.SELFTEST_LABELS)):
            continue
        try:
            record = ledger.load_run(p, r["run_id"])
        except (FileNotFoundError, KeyError, ValueError):
            continue
        if (not isinstance(record, dict) or record.get("run_id") != r["run_id"]
                or record.get("verdict") or record.get("dismissed")):
            continue
        if (p.runs / r["run_id"] / "undone.json").exists():       # undone: right or wrong is the person's call
            continue
        result = record.get("result")
        if (record.get("kind") not in (None, "ok", "ok_self_checked")
                or record.get("state") != "finished" or record.get("ok") is not True
                or not isinstance(result, dict) or result.get("status") != "done" or record.get("stop_requested")):
            continue                    # the ledger row may be older than the run record
        if (record.get("namecheck") or {}).get("hits"):  # a possible NameError (warn mode): the lead looks first
            continue
        if record.get("max_usd"):       # P0-15: the cap stopped a step (a review, say): the lead decides
            continue
        check = record.get("check")
        status = check_status(record)
        chk = check if isinstance(check, dict) else {}
        covers = chk.get("covers") if isinstance(chk.get("covers"), dict) else {}
        basis_only = (status == "weak" and not chk.get("weak") and not chk.get("unchanged_tree") and not task_program(chk)
                      and (chk.get("basis_changed") or covers.get("basis_changed")))
        own_tests = (record.get("kind") == "ok_self_checked" or chk.get("basis") or covers.get("self_authored"))
        if status not in ("passed", "self_checked") and not basis_only:
            continue                    # free-text verification is a report, not an executed check; J7, unchanged tree
        seen = earlier(record)
        rev = review_status(seen)
        if rev not in ("passed", "missing", "skipped", "not-independent", "part"):     # the last: no review evidence (#1315)
            continue
        if status == "passed":
            pass
        elif status == "self_checked" or (basis_only and own_tests):
            # P0-8, kept: a pass on tests the sub-agent wrote counts once a review held it against the task and passed
            if not reviewed_ok(seen):
                continue
        else:
            # a pass on existing tests the sub-agent edited counts only once a review really ran and passed
            # (stricter than before #1175, which needed no review; no reviewer installed is not enough)
            if rev != "passed":
                continue
        # J7: a command that passed wrong work before is no evidence: ask the person
        trust = trust if trust is not None else ledger.check_trust(rows, p)
        if (trust.get(ledger.check_key(check.get("cmd", ""), record.get("cwd"))[0]) or {}).get("weak"):
            continue
        why = "ccx check passed"
        if check.get("covers"):
            why += f" ({text(check['covers'])})"
        if rev == "passed":
            why += ", review passed"
        try:
            if _soft_verdict(p, record, True, "", f"auto after {min_age_h:g} h: {why}, not undone or reworked"):
                out.append({"run_id": r["run_id"], "ok": True, "why": why})
        except learn.SkillError as e:    # #1565: these wait until the installed skill works again; the others go on
            held, broken = held + 1, e
    if held:
        said = f"{held} run(s) without a verdict wait for the installed skill: {broken}"
        print(f"ccx: {said}", file=sys.stderr)
        if waiting is not None:
            waiting.append(said)
    return out


def learn_pending_sweep(p: Paths) -> list[str]:
    """#1526: learn the lead verdicts whose learning was left pending (the routing state was busy when they were
    written): the runs whose last `learn_pending` event is open. A run still busy stays pending for the next sweep.
    The run ids learned now."""
    open_ids: dict[str, bool] = {}
    for r in ledger.rows(p):
        if r.get("type") == "learn_pending" and r.get("run_id"):
            open_ids[r["run_id"]] = bool(r.get("open"))
    done = []
    for rid in (k for k, v in open_ids.items() if v):
        if not (p.runs / rid).is_dir():           # the run is gone: nothing left to learn, close its pending mark
            ledger.append_event(p, {"type": "learn_pending", "run_id": rid, "open": False, "gone": True,
                                    "ts": time.time()})
            continue
        try:
            with ledger.verdict_lock(p, rid, required=True):
                record = ledger.load_run(p, rid)
                pending = record.get("learn_pending")
                if isinstance(pending, dict):
                    learn.record_outcomes(p, record, final_ok=bool(pending.get("ok")))
                    if (record.get("route") or {}).get("b") is not None:
                        record["learned"] = "lead"
                    record.pop("learn_pending", None)
                    _write_record(p.runs / rid, record)
                ledger.append_event(p, {"type": "learn_pending", "run_id": rid, "open": False, "ts": time.time()})
                done.append(rid)
        except learn.Busy:
            break                       # the state is still busy: the rest wait for the next sweep (a hook's time)
        except oslock.Unlockable:
            continue                    # this run's verdict is being written: the next sweep tries again
        except (FileNotFoundError, KeyError, ValueError):
            ledger.append_event(p, {"type": "learn_pending", "run_id": rid, "open": False, "gone": True,
                                    "ts": time.time()})
        except Exception as e:  # noqa: BLE001 — a broken skill copy, say: this one stays pending, the others are learned
            print(f"ccx: {rid}: not learned yet ({type(e).__name__}): {e}", file=sys.stderr)
    return done


def verify_builtin(p: Paths, rung: str, b: float, ok: bool, agent_id: str | None = None, note: str = "") -> dict:
    """Verdict on work the lead gave its OWN built-in sub-agent (ccx did not run it, so there is no run record).
    With the sub-agent's id its real cost is read from its transcript; routing learns from both."""
    from . import context, sessions
    cost = None
    if agent_id:
        since = time.time() - 7 * 86400
        ids = {agent_id, f"agent-{agent_id}"}
        lead = rung.split(":", 1)[0].removesuffix("-builtin")           # "claude-builtin:haiku:low" -> claude
        events = sessions.events(lead, since, set())[0]                     # the lead's own reader (#1199 step 4)
        mine = [e for e in events if e.get("role") == "builtin" and e.get("session") in ids
                and any(e["usage"].values())]                     # a line without tokens (an API error) costs nothing
        if mine:
            agent = rung.split("-")[0]
            each = [context.request_usd(p, agent, e["model"], e["usage"]) for e in mine]
            cost = None if None in each else round(sum(each), 6)
    learned = learn.record_builtin(p, rung, b, ok, cost)
    ledger.append_event(p, {"type": "builtin_verdict", "rung": rung, "b": b, "ok": ok, "cost_usd": cost,
                            "agent_id": agent_id, "note": note, "ts": time.time()})
    return {"builtin": rung, "verdict": ok, "cost_usd": cost, "learned": learned,
            **({} if cost is not None or not agent_id else {"note": "no transcript found for that id, or no "
                                                                      "price for its model: cost not learned"})}


def verify(p: Paths, run_id: str, ok: bool, note: str = "", reason: str = "", *, strict: bool = False) -> dict:
    """The lead's verdict after checking the work. This is the authoritative learning signal; it overrides a
    verdict ccx drew by itself (soft). `reason` (when not ok): unfinished | wrong | overreach | other.
    `strict` (the `ccx verify` command, which has done nothing else yet): a busy routing state (learn.Busy) raises
    before anything is written, as before #1526."""
    with ledger.verdict_lock(p, run_id):
        return verify_locked(p, run_id, ok, note, reason, strict=strict)


# #1526: a verdict whose learning can wait (everything but `ccx verify` alone) waits this long for the learned state,
# not 10 s: `ccx accept` and `ccx q done` write it under the queue lock, which another writer takes over after 10 s
LEARN_WAIT_S = 1.0
LEARN_LATER = "`ccx verify --sweep` (also the next session start, or `ccx verify` of this run) learns it"


def verify_locked(p: Paths, run_id: str, ok: bool, note: str, reason: str, *, strict: bool = False) -> dict:
    if reason and reason not in REASONS:
        raise ValueError(f"--reason must be one of {', '.join(REASONS)}")
    record = ledger.load_run(p, run_id)
    prev = record.get("verdict")
    pending = record.pop("learn_pending", None)
    if isinstance(pending, dict) and "prev" in pending:
        # #1526: the verdict before this one was written but never learned: decide as if the verdict it replaced
        # were still the last one, so learning neither counts twice nor misses the correction
        prev = pending["prev"]
    # #1069: the run itself said "partial" and the lead accepted the work (ok): the work counts as done (verdict.ok,
    # queue, checkpoint stay), but routing/splitting learn "this run did not get it right", like `--ok 0 --reason unfinished`
    partial = (record.get("result") or {}).get("status") == "partial"
    learn_ok = ok and not partial
    record["verdict"] = {"ok": ok, "note": note, "reason": reason, "ts": time.time(), **lead.behind(),
                         **({"run_status": "partial"} if partial else {}),
                         **({"unreviewed": True} if ok and review_status(record) == "owed" else {})}
    record.pop("dismissed", None)                     # a real verdict counts again (ledger._mark_dismissed too)
    learned, learn_skipped = [], None
    how = record.get("learned")
    # #1123: what the run taught when it ended (delegate.py: `... and check_passed is not False`): a check that failed
    # (not broken, not stopped) already taught "not right". Records without `check` count as no failed check.
    # It only matters when the lead now says "not right" too (nothing to correct, so no second failure). For
    # `--ok 1` the earlier reading stays, so a failed-check run is not given a "done right" it never had (not in #1123).
    chk = record.get("check")
    check_failed = (isinstance(chk, dict) and chk.get("passed") is False
                    and not chk.get("broken") and not chk.get("stopped"))
    auto_ok = bool(record.get("ok") and (record.get("result") or {}).get("status") == "done"
                   and not (check_failed and not learn_ok))
    provisional_ok = prev.get("ok") if prev and prev.get("soft") else auto_ok
    # what the earlier lead verdict taught: an old partial record (no run_status) taught its ok; a new one taught false.
    # Known edge: judging an old partial record `--ok 1` again learns nothing but rewrites the verdict with run_status,
    # so a later `--ok 0` no longer adds the "not right" the old record never got.
    prev_learn_ok = bool(prev and prev.get("ok") and prev.get("run_status") != "partial")
    if (how is None                                   # nothing recorded yet
            or (how in ("auto", "soft") and provisional_ok != learn_ok)   # the provisional record was wrong: correct it
            or (how == "lead" and prev and prev.get("ok") != ok     # the lead changed its mind (and it changes
                and prev_learn_ok != learn_ok)):                    # what was learned: partial 0 <-> 1 does not)
        try:
            learned = learn.record_outcomes(p, record, final_ok=learn_ok, wait=10.0 if strict else LEARN_WAIT_S)
            if (record.get("route") or {}).get("b") is not None:
                record["learned"] = "lead"
        except (learn.Busy, learn.SkillError) as e:
            busy = isinstance(e, learn.Busy)
            if strict and busy:
                raise           # `ccx verify`: nothing written yet; the Busy text says so
            # #1565, #1777: a broken skill or price table does not pass by itself: the verdict is written even then
            what = "the routing state was busy" if busy else str(e)
            # #1526: the verdict is the person's or the lead's decision and is written all the same (callers such as
            # `ccx accept` or `ccx undo --wrong` have done their part already); learning it is left pending in the
            # run record (`learned` stays as it was) for the sweep (learn_pending_sweep) or the next verify.
            record["learn_pending"] = {"ok": learn_ok, "prev": prev, "ts": time.time()}
            learn_skipped = f"{what}: the verdict is written, learning it is pending; {LEARN_LATER}"
            print(f"ccx: verdict on {run_id} written, not learned yet ({'routing state busy' if busy else what}); "
                  f"{LEARN_LATER}", file=sys.stderr)
    if record.get("task") and record.get("step"):
        cwd = Path(record["cwd"])
        if ok:
            learn.checkpoint(p, cwd, "done", record["task"], str(record["step"]), "--note",
                             note or f"verified ccx run {run_id}")
        else:
            learn.checkpoint(p, cwd, "fail", record["task"], str(record["step"]), "--reason", "error",
                             "--note", note or f"ccx run {run_id} failed verification")
    _write_record(p.runs / run_id, record)
    waitlist.settled(p, run_id, judging=True)
    ledger.append_event(p, {"type": "verify", "run_id": run_id, "ok": ok, "reason": reason, "ts": time.time(),
                            **({"run_status": "partial"} if partial else {})})
    if pending or learn_skipped:
        ledger.append_event(p, {"type": "learn_pending", "run_id": run_id, "open": bool(learn_skipped),
                                "ts": time.time()})
    try:                                   # judged: final now (sessions.archive = after_run)
        from . import archive
        archive.after_run(p, record)
    except Exception:  # noqa: BLE001
        pass
    included = notin.included_in(p, run_id, record) if ok and record.get("left_out") else None
    return {"run_id": run_id, "verdict": ok, "learned": learned, **({"reason": reason} if reason else {}),
            **({"learn_skipped": learn_skipped} if learn_skipped else {}),
            **({"note": "work accepted; the sub-agent reported partial, so this run is not counted as done right"}
               if partial and ok else
               {"note": f"already merged with run {included}"} if included else
               {"note": f"it stays out of the project, as was said with --dismiss: `ccx q accept {run_id}` puts it in after all"}
               if ok and record.get("left_out") else {})}


def dismiss(p: Paths, run_id: str, note: str = "") -> dict:
    """A run that was a test, a probe or a leftover, not the person's work: kept, but neither right nor wrong.
    It leaves the 'waits for you' lists, `--sweep` skips it and routing and splitting never learn from it
    (`ledger.is_eval`). A run the person or the lead already judged keeps that verdict: dismissing it is refused.
    What a run taught routing when it ended (its provisional record) cannot be taken back; the answer says so."""
    with ledger.verdict_lock(p, run_id):
        return _dismiss_locked(p, run_id, note)


def _dismiss_locked(p: Paths, run_id: str, note: str) -> dict:
    record = ledger.load_run(p, run_id)
    # An automatic merge of a continuation can include a run nobody judged. Its lock, too, was held until this note.
    if included := notin.included_in(p, run_id, record):
        raise ValueError(f"run {run_id} was already merged with run {included}; --dismiss cannot take it back")
    if record.get("state") != "running" and notin.waits(p.runs / run_id, record):       # the yes stays, and what it taught
        record["left_out"] = {"note": note, "ts": time.time(), **lead.behind()}
        _write_record(p.runs / run_id, record)
        return {"run_id": run_id, "left_out": True, "note": "the verdict stays; its change is not put into the project and "
                f"no longer waits for you. It is still in {record['cwd']}: `ccx q accept {run_id}` puts it in after all"}
    if _hard_verdict(record):
        raise ValueError(f"run {run_id} already has a verdict ({'ok' if record['verdict'].get('ok') else 'not ok'}); "
                         "`ccx verify RUN --ok 0|1` changes it")
    record["dismissed"] = {"note": note, "ts": time.time(), **lead.behind()}
    _write_record(p.runs / run_id, record)
    waitlist.settled(p, run_id, judging=True)
    ledger.append_event(p, {"type": "dismiss", "run_id": run_id, "note": note, "ts": time.time()})
    return {"run_id": run_id, "dismissed": True, "learned": [],
            **({"note": f"its provisional record ({record['learned']}) already in routing stays"}
               if record.get("learned") else {})}


# ---- spot checks of probable verdicts (J7) ------------------------------------------------------------------------
def sample_soft(p: Paths, n: int = 5, days: float = 7, seed: int | None = None,
                include_evals: bool = False, *, project: str | None = None, state: str | None = None) -> list[dict]:
    """Up to n probable verdicts (soft) of the last `days` that nobody judged since, picked at random, each with
    what changed, so the person can say ok or wrong. Their answers are what `ledger.soft_trust` counts."""
    import random
    import math
    from .transcript import masked
    from .verify_list import matches
    if not math.isfinite(days) or days < 0:
        raise ValueError("--days must be a finite non-negative number (0 = all history)")
    rows = ledger.rows(p)
    runs = ledger.runs_by_id(rows)
    since = time.time() - days * 86400 if days else float("-inf")
    soft: dict[str, dict] = {}
    for r in rows:
        if r.get("type") != "verify" or not r.get("run_id"):
            continue
        if r.get("soft"):
            if (r.get("ts") or 0) >= since and (include_evals or not ledger.is_eval(r, runs)):
                soft.setdefault(r["run_id"], r)
        else:
            soft.pop(r["run_id"], None)                 # judged by a person or the lead since
    ids = sorted(soft)
    random.Random(seed).shuffle(ids)
    out = []
    for rid in (ids if project or state else ids[:max(n, 0)]):
        if len(out) >= max(n, 0):
            break
        try:
            rec = ledger.load_run(p, rid)
        except (FileNotFoundError, ValueError):
            continue
        if not matches(rec, project, state):
            continue
        res = rec.get("result") or {}
        check = rec.get("check") or {}
        out.append({"run_id": rid, "probable": "right" if soft[rid].get("ok") else "wrong",
                    "label": rec.get("label") or "", "who": (rec.get("attempts") or [{}])[-1].get("rung") or rec.get("to"),
                    "summary": masked(res.get("summary") or "")[:400], "files": list(res.get("files_changed") or [])[:12],
                    "check": f"{check.get('cmd')}: {'passed' if check.get('passed') else 'failed'}" if check else None,
                    "verification": masked(res.get("verification") or "")[:200],
                    "why": (rec.get("verdict") or {}).get("note", "")})
    return out


def review_sample(p: Paths, picks: list[dict], ask=input, show=print) -> list[dict]:
    """Ask about each pick: ok, wrong or skip. ok/wrong become the person's verdict (`verify`)."""
    done = []
    for i, x in enumerate(picks, 1):
        show(f"\n[{i}/{len(picks)}] {x['run_id']}  {x['label']}  ({x['who']}, probably {x['probable']})")
        show(f"  {x['summary']}")
        if x["files"]:
            show("  files: " + ", ".join(x["files"]))
        if x["check"]:
            show(f"  check: {x['check']}")
        elif x["verification"]:
            show(f"  self-check: {x['verification']}")
        while True:
            try:
                a = (ask("  ok / wrong / skip [o/w/s]: ") or "").strip().lower()
            except EOFError:                            # no one at the keyboard after all: stop, judge nothing more
                return done
            if a in ("o", "ok", "w", "wrong", "s", "skip", ""):
                break
        if a in ("o", "ok", "w", "wrong"):
            ok = a.startswith("o")
            verify(p, x["run_id"], ok, note="spot check (ccx verify --sample)", reason="" if ok else "wrong")
            done.append({"run_id": x["run_id"], "ok": ok, "overturned": ok != (x["probable"] == "right")})
    return done
