"""Looking at what happened: show, stats, report, config, repair, archive, undo."""
from __future__ import annotations

import os
import time
from pathlib import Path

from .. import (checkerrors, daymoney, happened, hooktimeout, jobcost, leadview, ledger, ledger_repair, publish, recover, report, snapshots, undoboth, whochanged,
                wholejob)
from ..config import LimitWrong, daily_cap, load_config, paid_total, paths, usual_cap
from ..settings import SETTINGS, set_setting
from ..agents import leads
from ..fixrounds import (FIX_ROUND_GRACE, POLL_SEC, fix_may_start, fix_round, fix_round_due, fix_round_finishing,
                         follow_chain)
from ..pickable import provider_agents
from .common import _out, answer_out, lead_out, lead_session_id
from ..receipt import compact, recap
from ..usage import unread_fields, unread_said


def cmd_report(a) -> int:
    p = paths()
    if a.daily is not None:          # one Markdown page for a day of real use; the dashboard is not touched
        from .. import daily
        if a.publish:
            raise ValueError("--publish publishes the dashboard and cannot be combined with --daily")
        _out(daily.write(p, a.daily or None, Path(a.out) if a.out else None, daily.parse_tz(a.tz),
                         include_evals=a.include_evals, quota_events=a.quota_events,
                         quota_workspaces=a.quota_workspace or (), quota_split=a.quota_split, real_use=a.real_use))
        return 0
    if a.tz:
        raise ValueError("--tz only goes with --daily")
    if a.real_use:
        raise ValueError("--real-use only goes with --daily")
    if a.quota_events or a.quota_workspace or a.quota_split:
        raise ValueError("--quota-events, --quota-workspace and --quota-split only go with --daily")
    res = report.write(p, days=a.days, out=Path(a.out) if a.out else None, include_lead=not a.no_lead,
                       include_evals=a.include_evals)
    if a.publish:
        res["publish"] = publish.publish(p, Path(res["report"]), Path(res["summary"]))
    _out(res)
    return 0


def cmd_config(a) -> int:
    p = paths()
    if a.config_cmd == "set":
        out = set_setting(p, a.key, a.value)
        if out == {"security.credential_guard": False}:
            from ..deny_marks import take_back
            back = take_back(p.state)
            if back:
                out["codex_deny_entries"] = back
                out["next"] = ("a Codex job still running can bring entries back, `failed` was not changed and `not_there` "
                               "may be on a drive that is away: run the same command again then. A pattern with `*` "
                               "that stands for no file is listed there too, which is fine (docs/credential-guard.md)")
        elif out.get("run.go_on") in (False, "lists"):
            from .. import oslock, waitlist
            try:
                waitlist.clear(p, why="it was switched off", runs_only=bool(out["run.go_on"]))
                why = "Windows did not delete ccx's alarm" if waitlist.left(p) and not out["run.go_on"] else ""
            except (oslock.Busy, OSError) as e:         # it is off all the same: when the alarm rings, nothing starts
                why = str(e)
            if why:
                out["next"] = f"{why}: run the same command again (the alarm goes by itself in 8 days)"
        _out(out)
        return 0
    cfg = load_config(p)

    def get(key):
        sec, name = key.split(".", 1)
        if key == daymoney.TOTAL:
            paid_total(cfg)      # validate, then show the written number with its original type
        elif key in ("run.max_usd", "run.max_tokens"):
            usual_cap(cfg, name)
        return (cfg.get(sec) or {}).get(name)
    if a.config_cmd == "get":
        _out({a.key: get(a.key)})
    else:
        entries = {}
        for k, (_, h) in SETTINGS.items():
            try:
                entries[k] = {"value": get(k), "help": h}
            except LimitWrong as e:
                entries[k] = {"value": None, "help": h, "error": str(e)}
        _out(entries)
    return 0


def cmd_repair(a) -> int:
    out = ledger_repair.repair(paths(), apply=a.apply)
    _out(out)
    return 1 if out.get("locked") else 0       # the ledger was busy or its lock file would not open; nothing was rewritten: try again


def cmd_archive(a) -> int:
    from .. import archive as arc
    p = paths()
    if a.restore:
        result = arc.restore(p, a.restore)
    else:
        result = arc.archive(p, a.run_ids or None, apply=a.apply, older_than_h=a.older_than)
    _out(result)
    return 1 if result["failed"] else 0


def cmd_undo(a) -> int:
    if a.grant is not None:
        from ..grant_actions import run_action
        return run_action(paths(), a)
    out = undoboth.undo(paths(), a.run_id, a.apply, wrong=a.wrong, piece=getattr(a, "piece", None), only=getattr(a, "only", None))
    _out(out)
    if a.apply and a.wrong:                 # recorded also when no file was touched
        from ..ability import after_verdict
        after_verdict(paths())
    return undoboth.undo_exit(out) if a.apply else 0


class RunWaiter:
    """One run being waited on, a poll at a time: follows a review fix round it started (the chain's last record
    is the result). `wait_run` blocks on one; `ccx show ID... --any` polls several in turn."""

    def __init__(self, p, run_id: str):
        if not (p.runs / run_id).exists():
            raise FileNotFoundError(f"no ccx run {run_id!r} under {p.runs}")
        self.p, self.run_id, self.rid, self.ended_at = p, run_id, run_id, None

    def poll(self) -> dict | None:
        """The chain's last record once everything in it is finished, else None (still running)."""
        while True:
            f = self.p.runs / self.rid / "run.json"
            rec = None
            if f.exists():                           # a --bg run writes it a moment after it was started
                try:
                    rec = ledger.read_record(f)
                except (OSError, ValueError):
                    rec = None
            if not (rec and rec.get("state") != "running"):
                return None
            nxt = fix_round(self.p, rec)
            if nxt:
                self.rid, self.ended_at = nxt["run_id"], None
                continue
            fix_due = fix_may_start(rec)                                    # one is about to start
            tag_due = self.rid != self.run_id and not rec.get("review_of")   # its parent writes review_of right after
            if not (fix_due or tag_due):
                return rec
            self.ended_at = self.ended_at or time.monotonic()
            if time.monotonic() - self.ended_at > (FIX_ROUND_GRACE if fix_due else 5 * POLL_SEC):
                return rec                           # nothing more came (a fix round that failed to start)
            return None


def wait_any(p, run_ids: list[str], seconds: float) -> tuple[list[tuple[str, dict, str]], list[tuple[str, str]]]:
    """Block until at least one of run_ids (with any review fix round it started) is finished, or `seconds` pass.
    Returns ([(asked id, last record, last id)] for every finished one, [(asked id, id being waited on)] for the
    ones still running: a fix round's id, when its first run has handed over to one)."""
    waiters = [RunWaiter(p, r) for r in dict.fromkeys(run_ids)]        # unknown id -> FileNotFoundError up front
    from contextlib import ExitStack
    from ..wake import waiting
    with ExitStack() as marks:
        for w in waiters:                            # a run waited on sends the lead no notice (ccx/wake.py)
            marks.enter_context(waiting(p, w.run_id))
        return _wait_any(p, waiters, seconds)


def _wait_any(p, waiters: list, seconds: float) -> tuple[list[tuple[str, dict, str]], list[tuple[str, str]]]:
    deadline = time.monotonic() + max(0.0, seconds)
    swept = None
    while True:
        if swept is None or time.monotonic() - swept >= 20:  # also recover interrupted runs on the first poll
            snapshots.sweep(p)
            swept = time.monotonic()
        done, running = [], []
        for w in waiters:
            rec = w.poll()
            if rec is None:
                running.append((w.run_id, w.rid))
            else:
                done.append((w.run_id, rec, w.rid))
        if done or time.monotonic() >= deadline:
            return done, running
        time.sleep(min(POLL_SEC, max(0.0, deadline - time.monotonic())))


def wait_run(p, run_id: str, seconds: float) -> tuple[dict | None, str]:
    """Block until run_id, and any review fix round it started, is finished. Returns (last record of the chain or
    None on timeout, the id being waited on)."""
    done, running = wait_any(p, [run_id], seconds)
    if done:
        return done[0][1], done[0][2]
    return None, running[0][1]


def _result(rec: dict, asked: str, rid: str, full: bool, cfg: dict | None = None) -> dict:
    rec = wholejob.whole(paths(), rec)
    if full:
        return leadview.with_headline(rec)
    res = compact(rec, cfg)
    route = rec.get("route") or {}
    if route.get("role"):
        from .. import roles
        res.update(role=route["role"], role_receipt=roles.receipt(route))
        res["route"] = {key: route[key] for key in ("role", "source", "rung", "b", "tier", "why", "rubric",
                                                  "difficulty", "role_effort_auto", "role_effort_reason")
                        if key in route}
        auto = roles.effort_receipt(route)
        if auto:
            res["route"]["role_effort_reason"] = auto
    if rid != asked:
        res["chain"] = f"{asked} -> {rid}"          # the review fix round's result is the final one
    res["recap"] = recap(rec, res)
    return leadview.with_headline(res)


def _more(res: dict, rec: dict) -> dict:
    """What a receipt leaves out and sends its reader here for: what the review found in full, the end of a failed check."""
    rec = wholejob.whole(paths(), rec)
    if full := (rec.get("review") or {}).get("issues_full"):
        res["review"] = {**(res.get("review") or {}), "issues": full}
    from ..assessment import hides_a_failure
    check = rec.get("check") or {}
    if check.get("tail") and (check.get("passed") is not True or hides_a_failure(check)):
        from ..transcript import check_tail, masked
        tail = check_tail(check)
        errors = masked(checkerrors.front(check, tail))
        res["check"] = {**(res.get("check") or {}), **({"errors": errors} if errors else {}), "tail": tail}
    return res


def _doing(p, rec, rid) -> dict:
    """{"doing": what a running job's AI was last seen to do}, or {}. Read from its log each time, never kept."""
    if not isinstance(rec, dict) or rec.get("state") != "running":
        return {}
    from ..viewdata import doing
    from ..viewreader import Reader
    seen = doing(Reader(p, keep_last=False), p.runs / rid, rec)
    return {"doing": seen} if seen else {}


def _happened(p, rec: dict) -> list[str]:
    """What happened in the whole job of this run, from its first run on (ccx/happened.py)."""
    found = {rec["run_id"]: rec}
    for look in lambda: jobcost.runs(p, rec), lambda: (found, {rec["run_id"]: happened.after(p.runs / rec["run_id"])}):
        try:
            of_it, before = look()
            found = jobcost.past_damaged(p, of_it, [Path(x).name for x in before.values() if x])
            break
        except (AttributeError, TypeError, KeyError, ValueError, RecursionError):   # an odd old record somewhere
            continue
    out = ["what happened:"]
    for rid, one in sorted(found.items()):            # by id: a damaged record has no time
        rows = [f"{when}  {what}" for when, what in happened.lines(p.runs / rid, one)]
        out += [f"  {rid}", *(["    its record is gone or cannot be read"] if one is None else []),
                *(f"    {x}" for x in rows or ["nothing was written down (a run of an older ccx)"])]
    return out


def cmd_show(a) -> int:
    p = paths()
    ids = a.run_id
    if a.any:
        # several runs in flight: hand back every one that has finished (blocking with --wait until one has)
        from ..transcript import masked
        t0 = time.monotonic()
        done, running = wait_any(p, ids, a.wait if a.wait is not None else 0.0)
        # running: the ids as asked, so the next call still reports the chain (asked -> fix round) and the lead
        # can match them up
        running = [asked for asked, _ in running]
        cfg = load_config(p)
        out = {"finished": [_result(rec, asked, rid, True) if a.full else leadview.with_headline(
                            leadview.render(masked(_result(rec, asked, rid, False, cfg)), cfg)[0]) for asked, rec, rid in done],
               "running": running,
               "waited_s": round(time.monotonic() - t0, 1)}
        if running:
            out["next"] = f"ccx show {' '.join(running)} --any --wait"
        (_out if a.full else answer_out)(out)
        return 0
    if len(ids) > 1:
        raise ValueError("several run ids need --any (it returns every finished one)")
    run_id = ids[0]
    if a.wait is None and whochanged.is_file(p, run_id):
        snapshots.sweep(p)
        out = whochanged.history(p, run_id)
        _out(out)
        return 0 if out["jobs"] or os.path.lexists(os.path.expanduser(run_id)) else 1        # a name that is nothing here, and what may explain it
    if a.wait is not None:
        t0 = time.monotonic()
        rec, rid = wait_run(p, run_id, a.wait)
        if rec is None:
            _out({"run_id": rid, "status": "running", **_doing(p, ledger.look_record(p.runs / rid / "run.json")[0], rid),
                  "waited_s": round(time.monotonic() - t0, 1),
                  "next": f"ccx show {rid} --wait"})
            return 0
        if a.full:
            _out(_result(rec, run_id, rid, True))
        else:
            lead_out(_result(rec, run_id, rid, False))     # one line when nothing needs a look (ccx/leadview.py)
        return 0
    snapshots.sweep(p)                    # a run whose ccx process is gone shows as interrupted, not running
    try:
        rec = ledger.load_run(p, run_id)
        if not isinstance(rec, dict):
            raise ValueError(ledger.cannot_read(run_id))
    except (OSError, ValueError, RecursionError) as e:
        if not isinstance(e, FileNotFoundError):
            e.what_happened = [f"{when}  {what}" for when, what in happened.lines(p.runs / run_id, None)]
        raise
    rec, rid = follow_chain(p, rec)
    if a.full:
        _out(_result(rec, run_id, rid, True))
        if rid != run_id:
            print(f"\nchain: {run_id} -> {rid}")
            print(f"\nlogs of {run_id}: {p.runs / run_id}")
        if seen := _doing(p, rec, rid):
            print(f"\n{seen['doing']}")
        print(f"\nlogs: {p.runs / rid}")
        print("\n" + "\n".join(_happened(p, rec)))
        return 0
    res = _more(_result(rec, run_id, rid, False), rec)       # as --wait reports the chain, including role evidence
    if fix_round_due(p, rec):
        # the review found problems and its fix round is about to start: this record is not the result yet
        res.update(ok=False, fix_round="starting", next=f"ccx show {run_id} --wait")
    elif rid != run_id and fix_round_finishing(p, rec):
        # the fix round has ended; its parent adds review_of, first_review and cost_chain a moment later (the gap
        # RunWaiter's tag_due waits out)
        res.update(ok=False, fix_round="finishing", next=f"ccx show {run_id} --wait")
    if rec.get("state") == "running" and recover.closing_stuck(p, rid):
        # #1132: its ccx is gone and closing it failed every time: it will not finish by itself
        res["closing_failed"] = recover.STUCK_NOTE.format(n=ledger.TAKEOVER_MAX, dir=p.runs / rid)
    elif rec.get("state") != "running" and recover.row_missing(p, rid):
        # #1132: it ended, but its ledger row could not be written: stats and the caps do not count it
        res["ledger_row_missing"] = recover.ROW_NOTE.format(dir=p.runs / rid, days=recover.SWEEP_DAYS)
    res.update(_doing(p, rec, rid))
    res["recap"] = recap(wholejob.whole(p, rec), res)                # pending fix-round flags must agree with the printed recap
    try:
        cfg = load_config(p)
    except (OSError, ValueError):                  # a damaged settings file does not keep a record from being shown
        cfg = {}
    answer_out(leadview.with_headline(leadview.whole(res, cfg)))
    return 0


def cmd_stats(a) -> int:
    snapshots.sweep(paths())              # count runs whose ccx process died, with what they spent
    if a.summary:
        p = paths()
        s = report.stats_summary(p, a.days)
        t = s["totals"]
        spend = {"sub_agents_usd": t["sub_ae"], "runs": t["runs"], "cost_per_success_usd": t["cps"]}
        if t.get("sub_runs_cost_unknown"):       # #1214: not in sub_agents_usd, which is what is known
            spend["runs_cost_unknown"] = t["sub_runs_cost_unknown"]
        if "billing" in s:
            spend = {"sub_agents_quota_units": t["sub_quota_units"],
                     "cost_per_success_quota_units": t["quota_units_per_success"], **spend}
        # what was spent comes first; a saving is a measurement only from `ccx trial`, else a labelled model estimate
        result = {"spend": spend,
                  "saving": {"usd": t["saving"], "kind": t["saving_kind"], "ci95": t["saving_ci95"],
                             "note": t.get("saving_note")},
                  "totals": t, "streams": [{k: v for k, v in x.items() if k not in ("agent", "role")}
                                           for x in s["streams"] if x["events"]], "ab": s["ab"],
                  "quota": s["quota"]}
        if "billing" in s:
            result["billing"] = s["billing"]
        result |= unread_said(s)
        if n := s.get("ledger_rows_left_out", 0) + s.get("ledger_lines_damaged", 0):
            result |= {"ledger_lines_left_out": n, "ledger_note": ledger.left_out_note(p, n)}
        _out(result)
        return 0
    p = paths()
    rows, left = ledger.stats(p), ledger.left_out(p)
    if not rows:
        print("no runs yet" if not left else ledger.left_out_note(p, left))
        return 0
    cols = ["agent", "tier", "runs", "done_rate", "escalated", "avg_input", "avg_cached",
            "avg_output", "avg_seconds", "cost_usd"]
    if ledger.billing_config(load_config(p))["mode"] == "subscription":
        cols[-1:] = ["quota_units", "ae_usd", "cost_usd"]
    if any(r["cost_unknown_runs"] for r in rows):       # #1214: runs that spent an amount nobody could read back
        cols.append("cost_unknown_runs")
    if any(r["usage_unread_runs"] for r in rows):       # #1564: their tokens are in none of the averages
        cols.append("usage_unread_runs")
        rows = [{k: "unknown" if v is None and k.startswith("avg_") else v for k, v in r.items()} for r in rows]
    labels = {"ae_usd": "api_equivalent_usd"}
    w = {c: max(len(labels.get(c, c)), *(len(str(r[c])) for r in rows)) for c in cols}
    print("  ".join(labels.get(c, c).ljust(w[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r[c]).ljust(w[c]) for c in cols))
    if left:
        print(ledger.left_out_note(p, left))
    return 0


def cmd_lead(a) -> int:
    """How much the lead's own conversations re-read every turn (H10); --hint: one line for the next turn, from a
    hook, or nothing."""
    import json
    import sys
    from .. import context
    p = paths()
    if a.breakdown or a.cache or a.suggest:
        from .. import leadcost, ledger
        from ..transcript import find_session
        agent = a.as_ or ("codex" if lead_session_id("codex") and not lead_session_id("claude") else "claude")
        exclude = ledger.run_sessions(ledger.rows(p))
        from .. import sessions
        if sessions.of(agent) is None:      # not read at all: said so, not "not found" (#1199)
            _out({"error": f"{sessions.not_read(agent)} (give --as with another tool)"})
            return 3
        f = find_session(agent, Path.cwd(), exclude, a.session)
        if not f:
            _out({"error": f"no {agent} lead session found for {Path.cwd()} (give --session ID or --as)"})
            return 3
        if not sessions.breaks_down(agent):
            _out({"error": sessions.cannot_break_down(agent)})
            return 3
        _out(leadcost.breakdown(p, agent, f) if a.breakdown else leadcost.cache_breaks(p, agent, f) if a.cache
             else leadcost.suggest(p, agent, f))
        return 0
    if a.hint:
        from ..lead_slim import minimal_context_on
        if minimal_context_on(p):
            return 0
        from ..hookbudget import plan
        plan("long-conversation hint")
        try:
            # the hook's JSON as UTF-8 bytes (a BOM dropped), as `ccx turn` reads it: on Windows sys.stdin decodes
            # with the console code page (GBK etc.), which garbles or rejects a non-ASCII path or prompt. Read here,
            # not in a helper: the hook-timeout log names this frame.
            data = {}
            if not sys.stdin.isatty():
                raw = getattr(sys.stdin, "buffer", None)
                data = json.loads((raw.read().decode("utf-8-sig", "replace") if raw is not None else sys.stdin.read())
                                  or "{}")
        except ValueError as e:
            data = {}
            hooktimeout.note(e, "hook input")
        try:
            text = context.hint(p, a.as_ or "claude", data, a.threshold)
        except Exception as e:  # noqa: BLE001 — a hook must never break the lead's turn
            text = ""
            hooktimeout.note(e, "long-conversation hint")
        if text:
            print(text)
        return 0
    unread: list = []
    rows = context.sessions(p, a.hours, unread, compressed=True)
    for r in rows:
        r["advice"] = context.advice(r, a.threshold) or None
    _out({"sessions": rows[: a.limit], "threshold_tokens": a.threshold,
          **unread_said(unread_fields(unread)),
          "note": "each turn re-reads the whole conversation; a shorter lead conversation is the biggest saving"})
    return 0


def cmd_trial(a) -> int:
    """A week-long formal comparison (H11): half the delegable tasks done by the lead itself, half delegated."""
    from .. import trial
    p = paths()
    if a.trial_cmd == "start":
        t = trial.start(p, a.days, a.rate, a.note or "")
        _out({**t, "how": "nothing else to do: `ccx run`/`ccx route` now tell you which tasks to do yourself "
                          "(close each with `ccx ab done ID --ok 1|0`), and judge delegated work with `ccx verify` "
                          "as usual; `ccx trial report` any time"})
    elif a.trial_cmd == "stop":
        _out(trial.stop(p, a.void))
    elif a.trial_cmd == "tag":
        from ..usage import _ts
        def when(s):
            if s is None:
                return None
            t = _ts(s)
            if t is None:
                raise ValueError(f"not an ISO time: {s!r} (e.g. 2026-10-26T14:30)")
            return t
        _out(trial.tag(p, a.session, a.arm, a.kind, a.b, None if a.ok is None else bool(a.ok),
                       when(a.since), when(a.until), a.note or ""))
    elif a.markdown:
        print(trial.markdown(trial.summarize(p, compressed=True)) or "no trial yet")
    else:
        _out(trial.summarize(p, compressed=True))
    return 0


def cmd_sum(a) -> int:
    """Run a command and print only what matters of its output (J3); the full output stays in .ccx/sum/."""
    import subprocess
    from .. import summarize
    from ..config import ccx_argv
    argv = [x for x in a.argv if x != "--"]
    if not argv:
        raise ValueError("usage: ccx sum [options] -- <command> [args...]")
    res = summarize.run(argv, Path.cwd(), a.kind, a.max_chars, a.shell)
    print(summarize.header(res, argv))
    print(res["text"])
    if a.ask:
        brief = (f"Read the file {res['log']} (output of `{' '.join(argv)}`, exit {res['exit']}). Answer: {a.ask}\n"
                 "Quote only the few lines that matter. Do not run the command again and do not edit anything.")
        r = subprocess.run([*ccx_argv(), "run", "--mode", "read", "--kind", "read", "--b", "2", "--no-ab", brief],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        try:
            import json
            got = json.loads(r.stdout)
            print(f"\n[ccx sum --ask → {got.get('agent')} {got.get('model')}, run {got.get('run_id')}]\n"
                  f"{got.get('summary') or got.get('advice') or r.stdout[-1500:]}")
        except ValueError:
            print("\n[ccx sum --ask failed]\n" + (r.stdout + r.stderr)[-1500:])
    return res["exit"]


def cmd_agents(a) -> int:
    """What each agent CLI can do, which vendor it is, and whether ccx tests it on a real machine (I2, I8).
    --now: which of them can take work now (ccx/available.py)."""
    from .. import agents
    from ..agents import find_bin
    cfg = load_config(paths())
    if a.now or a.refresh:
        from .. import available
        from ..lang import current
        got = available.survey(paths(), cfg, ask=True, refresh=a.refresh)
        choice = available.pick(paths(), cfg, rows_=got["agents"])
        if a.json:
            _out({"agents": got["agents"], "pick": choice, **({"refreshed": got["refreshed"], "requests": got["requests"]} if a.refresh or got["refreshed"] else {})})
        else:
            print(available.text(got, choice, current(paths())))
        return 0
    def day(name):
        try:
            daymoney.limits(cfg, name)
        except ValueError as e:                  # nothing starts with it until that is right
            return {"daily_usd": None, "daily_usd_wrong": str(e)}
        others = [x for x in daymoney.account(cfg, name) if x != name]
        total = paid_total(cfg)
        return {"daily_usd": daily_cap(cfg, name), **({"daily_usd_shared_with": others} if others else {}),
                **({"paid_daily_usd": total} if total else {})}

    rows = [{"agent": ad.name, "vendor": ad.vendor, "support": ad.support, "tested_version": ad.tested_version,
             "installed": bool(find_bin(ad.name)), **ad.capabilities(), "context_file": ad.context_file,
             "start_hook": ad.start_hook, "session_files": ad.session_files,
             # what it cannot do in ccx (#1199); only when something is missing, so Claude Code's and Codex's rows
             # read as before
             **({"unavailable": agents.unavailable(ad.name)} if agents.unavailable(ad.name) else {}),
             **(day(ad.name) if ad.pay_per_token else {})} for ad in agents.all_adapters()]
    ready = set(provider_agents(cfg))
    for name, pv in (cfg.get("providers") or {}).items():
        if not isinstance(pv, dict):
            rows.append({"agent": name, "pay_per_token": True, "ready": False, **day(name)})
            continue
        rows.append({"agent": name, "vendor": agents.vendor(name, cfg), "support": "community",
                     "provider_of": pv.get("agent", "claude"), "can_work": True, "can_lead": False,
                     "pay_per_token": True, "ready": name in ready, "models": pv.get("models") or [],
                     "needs_env": sorted(str(v)[1:] for v in (pv.get("env") or {}).values() if str(v).startswith("$")),
                     **day(name)})
    _out({"agents": rows})
    return 0


def register(sub) -> None:
    sm = sub.add_parser("sum", help="run a command and show only what matters of its output (tests: failures; "
                        "diffs: per file; logs: errors); the full output is kept in .ccx/sum/")
    sm.add_argument("--kind", choices=["auto", "test", "diff", "log"], default="auto")
    sm.add_argument("--max-chars", type=int, default=2000)
    sm.add_argument("--shell", action="store_true", help="run through the shell (pipes, globs)")
    sm.add_argument("--ask", help="too long still: a cheap routed model answers this from the saved output")
    sm.add_argument("argv", nargs="+", help="-- then the command")
    sm.set_defaults(fn=cmd_sum)
    ag = sub.add_parser("agents", help="each agent CLI: vendor, what it can do, tested version, official or community")
    ag.add_argument("--now", action="store_true", help="which of them can take work now: installed, version, login, "
                    "models, quota, each with its source and time, and who to give work to; asks no model")
    ag.add_argument("--refresh", action="store_true", help="--now, with the quota read now: from the tools that say it "
                    "themselves (no model), else one tiny model request where the reading is missing or old")
    ag.add_argument("--json", action="store_true", help="--now as JSON (without --now the output is JSON already)")
    ag.set_defaults(fn=cmd_agents)
    tr = sub.add_parser("trial", help="a formal comparison over a week: half the delegable tasks done by the lead "
                        "itself, half delegated, measured the same way")
    trs = tr.add_subparsers(dest="trial_cmd", required=True)
    ts = trs.add_parser("start")
    ts.add_argument("--days", type=float, default=7.0)
    ts.add_argument("--rate", type=float, default=0.5, help="share of tasks the lead does itself (default 0.5)")
    ts.add_argument("--note", help="what this trial is about")
    tsp = trs.add_parser("stop")
    tsp.add_argument("--void", metavar="REASON", help="record the trial as void with this reason (the last one when "
                     "it has already ended): its report then claims no result")
    tt = trs.add_parser("tag", help="count a Claude conversation that did a task with its own helpers or a "
                        "workflow (native) into the trial; its spend, helpers included, is read from its files")
    tt.add_argument("--arm", choices=["native", "self"], default="native")
    tt.add_argument("--session", required=True, help="the Claude conversation's session id")
    tt.add_argument("--kind", help="kind of work, as `ccx route` names it (code, test, docs, read, ...)")
    tt.add_argument("--b", type=float, help="difficulty, as `ccx route` estimates it")
    tt.add_argument("--ok", type=int, choices=[0, 1], help="did the work hold up (omit when not judged yet)")
    tt.add_argument("--since", help="only turns from this time (ISO), when the conversation did more than the task")
    tt.add_argument("--until", help="only turns up to this time (ISO)")
    tt.add_argument("--note")
    trp =trs.add_parser("report", help="the comparison so far (the last trial when none is running)")
    trp.add_argument("--markdown", action="store_true", help="the table for the README")
    tr.set_defaults(fn=cmd_trial)
    ld = sub.add_parser("lead", help="how many tokens each turn of your lead conversations re-reads, and when a "
                        "fresh conversation would be cheaper")
    ld.add_argument("--hours", type=float, default=24.0)
    ld.add_argument("--limit", type=int, default=10)
    ladv = ld.add_argument_group("advanced (for hooks and other leads)")
    ladv.add_argument("--threshold", type=int, default=150_000, help="tokens a turn reads before advising")
    ladv.add_argument("--hint", action="store_true", help="for a per-turn hook: read the hook's JSON on stdin and "
                      "print one line only when this conversation is long (again after 20 turns, then the gap doubles; "
                      "nothing on a background-task notice or a message ccx pushed)")
    ladv.add_argument("--as", dest="as_", choices=leads())
    ld.add_argument("--breakdown", action="store_true", help="what every turn re-reads, part by part (system "
                    "prompt, tools, each MCP server, instruction files, skill list, hook output), with advice")
    ld.add_argument("--cache", action="store_true", help="turns where the prompt cache broke, the likely cause "
                    "and what it cost")
    ld.add_argument("--suggest", action="store_true", help="a model for the lead itself from what the recent "
                    "turns did, with the saving per 100 turns and how soon a switch pays back")
    ld.add_argument("--session", help="with --breakdown/--cache/--suggest: a session id (default: the newest here)")
    ld.set_defaults(fn=cmd_lead)
    ar = sub.add_parser("archive", help="archive sub-agent sessions so they don't clutter the apps' history "
                        "(dry run unless --apply)")
    ar.add_argument("run_ids", nargs="*", help="default: every finished run")
    ar.add_argument("--older-than", type=float, default=0, help="only runs finished more than N hours ago")
    ar.add_argument("--apply", action="store_true")
    ar.add_argument("--restore", metavar="RUN_ID", help="bring a run's archived sessions back")
    ar.set_defaults(fn=cmd_archive)
    ud = sub.add_parser("undo", help="put back the files a write run changed, or take its accepted work out of the project (dry run unless --apply)")
    ud.add_argument("run_id")
    ud.add_argument("--grant", metavar="ID", help="one-use verified grant for undo RUN --apply")
    ud.add_argument("--apply", action="store_true",
                    help="really restore the files; without it, only shows what would change")
    ud.add_argument("--wrong", action="store_true", help="with --apply: also record the run as wrong (teaches "
                    "routing). Without it undoing records no verdict")
    ud.add_argument("--piece", metavar="ID", help="a `ccx batch --merge` run: put back only the paths this piece "
                    "declared (its `paths` in the plan); no verdict is recorded for a piece")
    ud.add_argument("--only", metavar="FOLDER", help="a job that changed two folders (`ccx run --also`): this one alone; "
                    "without it both are put back, or neither when one of them cannot be")
    ud.set_defaults(fn=cmd_undo)
    sh = sub.add_parser("show", help="show a run (compact by default); --wait blocks until it is finished; "
                                     "several ids with --any: every one that has finished; a file instead of an id: "
                                     "which jobs changed it")
    sh.add_argument("run_id", nargs="+", metavar="RUN_ID", help="one run id; several need --any. Or a file (`ccx show "
                    "src/app.py`): the jobs that changed it, newest first, 'maybe' where somebody else can have done it")
    sh.add_argument("--full", action="store_true")
    sh.add_argument("--wait", nargs="?", type=float, const=540.0, default=None, metavar="SECONDS",
                    help="block until the run (and a review fix round it started) is finished, then print the "
                         "same compact result as `ccx run`; default 540 s, under a 10-minute tool-call limit. "
                         "Still running then: status=running and the command to call again")
    sh.add_argument("--any", action="store_true", help="with one or more ids: print every run among them that has "
                    "finished ('finished', compact results) and the ids still running ('running', plus the command "
                    "to wait on them); with --wait, block until at least one has finished")
    sh.set_defaults(fn=cmd_show)
    st = sub.add_parser("stats", help="token/time per agent and tier; --summary for spend, then a labelled "
                        "saving estimate")
    st.add_argument("--summary", action="store_true")
    st.add_argument("--days", type=int, default=30)
    st.set_defaults(fn=cmd_stats)
    rp = sub.add_parser("report", help="static HTML dashboard of tokens, spend and quota; a saving only once "
                        "`ccx trial` has measured one")
    rp.add_argument("--days", type=int, default=30)
    rp.add_argument("--out", help="output file (default <hub>/ccx/report/index.html)")
    rp.add_argument("--no-lead", action="store_true", help="skip reading the lead's own session logs")
    rp.add_argument("--publish", action="store_true", help="commit to report.publish_dir (your private repo)")
    rp.add_argument("--include-evals", action="store_true", help="'where it was wrong' also counts evaluation runs")
    rp.add_argument("--daily", nargs="?", const="", metavar="DAY", help="instead of the dashboard, one Markdown page "
                    "for a day of real use (YYYY-MM-DD, today or yesterday; default today) at <hub>/ccx/daily/DAY.md, "
                    "or at --out; read-only; --days, --no-lead and --publish do not apply (--publish is refused); --include-evals also counts evaluation runs")
    rp.add_argument("--tz", help="with --daily: the time zone that decides the day (local, UTC or +08:00; default local)")
    rp.add_argument("--quota-events", action="store_true", help="with --daily: add the quota-event section (decision 3: "
                    "events since 2026-11-19, each judged success / failure / not_attempted / unknown, machine or human source)")
    rp.add_argument("--quota-workspace", action="append", metavar="DIR", help="with --quota-events: also read relay "
                    "packets in DIR/.ccx/relay (repeatable; workspaces of ledger runs are read already)")
    rp.add_argument("--quota-split", metavar="DAY", help="with --quota-events: split the events at DAY (first period "
                    "before it, second from it) to check the two-period rule for quoting numbers")
    rp.add_argument("--real-use", action="store_true", help="with --daily: add receipts of relay checks, re-judged runs and "
                    "the running count of comparable real delegations toward 20 (#541; off by default)")
    rp.set_defaults(fn=cmd_report)
    cf = sub.add_parser("config", help="settings, e.g. the save/fast knob: ccx config set defaults.tradeoff 0.3")
    cfs = cf.add_subparsers(dest="config_cmd", required=True)
    keys = "all keys: `ccx config list` and the advanced page (docs/advanced.md)"
    names = "Keys: " + ", ".join(SETTINGS)          # once, wrapped, below the options: `-h` still finds a key
    cs = cfs.add_parser("set", epilog=names)
    cs.add_argument("key", choices=list(SETTINGS), metavar="KEY", help=keys); cs.add_argument("value")
    cg = cfs.add_parser("get", epilog=names)
    cg.add_argument("key", choices=list(SETTINGS), metavar="KEY", help=keys)
    cfs.add_parser("list")
    cf.set_defaults(fn=cmd_config)
    rpr = sub.add_parser("repair", help="re-count ledger rows written before a counting fix (dry run unless --apply)")
    rpr.add_argument("--apply", action="store_true")
    rpr.set_defaults(fn=cmd_repair)
