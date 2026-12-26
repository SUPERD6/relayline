"""Usage accounting and the static dashboard (`ccx stats --summary`, `ccx report`).

Numbers, and how each one is computed (kept simple so anyone can re-derive them):

  AE$ (API-equivalent USD)  tokens x list price from the task-routing price table, per bucket
                            (fresh, cache write [5m 1.25x / 1h 2x input], cache read, output).
                            Subscription plans don't bill per token, so AE$ is the common yardstick.
  Codex credits             AE$ x 25 (OpenAI credit conversion noted in docs/research, 2026-10-23).
  Cache-read share          cached / (fresh + cache write + cached) input tokens.
  Cost per success (CPS)    sub-agent AE$ / runs that ended done (verified when a verdict exists).
  Saving                    measured when a `ccx trial` has enough tasks in both halves (`saving_kind`
                            "measured"): the trial's saving per task (lead's own $ when it did the task minus
                            lead + sub-agent $ when it delegated) x delegated runs in the window.
                            Otherwise a MODEL (`saving_kind` "model"), kept in the data for scripts and never
                            shown on the page (P1-4: the page says "not measured yet"): per
                            delegated run, the task-sized part of the sub-agent's tokens (fresh input + output,
                            minus the sub-agent's cache reads and writes, ~93k tokens a run in round 2: the run's
                            whole input, mostly cache reads, its fixed prefix re-sent on each of ~5 requests;
                            and for Codex ~20k start-up tokens it reads fresh, STARTUP_FRESH) at the lead's
                            model price, minus what the sub-agent cost, minus the lead's brief+review overhead
                            (400 output + 1500+1000*b input tokens at the lead's price); 95% CI by bootstrap over
                            runs. `saving_old_model` keeps the old figure (all the sub-agent's tokens at the lead's
                            price, start-up included) for comparison; it bounds nothing that was measured. Measured totals so far (rounds 1-5,
                            docs/measured.md) were about even, so the model is never the headline. H11 (2026-10-24,
                            docs/research) measured something else: what the lead saves is the requests it
                            does not make x its own context per request — about one request per small task,
                            and only when the lead trusts ccx's check instead of re-running it.
"""
from __future__ import annotations

import html
import random
import re
import shutil
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from . import accuracy, learn, ledger, tiermodels, usage
from .agents.codex_log import UNKNOWN_FORM
from .config import Paths, load_config
from .jsonfile import atomic_json
from .readscope import once
from .runners import git_exe
from .rungs import model_of

STREAMS = [("claude", "lead"), ("claude", "sub"), ("codex", "lead"), ("codex", "sub"), ("gemini", "sub"),
           ("claude", "builtin"), ("codex", "builtin"), ("deepseek", "sub"), ("other", "sub")]
STREAM_LABEL = {("claude", "lead"): "Claude · lead", ("claude", "sub"): "Claude · sub-agent",
                ("codex", "lead"): "Codex · lead", ("codex", "sub"): "Codex · sub-agent",
                ("gemini", "sub"): "Gemini · sub-agent",
                ("claude", "builtin"): "Claude · built-in sub-agent", ("codex", "builtin"): "Codex · built-in sub-agent",
                ("deepseek", "sub"): "DeepSeek · sub-agent (pay per token)",
                ("other", "sub"): "Other API providers · sub-agent (pay per token)"}
BASE_STREAMS = 4      # always shown; later ones only when they have data. Color = fixed slot per stream.
BUCKETS = [("input_tokens", "fresh input"), ("cache_write_tokens", "cache write"),
           ("cached_input_tokens", "cache read"), ("output_tokens", "output")]
CREDITS_PER_USD = 25


def _ae(p: Paths, agent: str, model: str, u: dict, ts: float | None = None,
        requests: list[dict] | None = None) -> float:
    v = learn.price_usd(p, agent, model, u, ts=ts, requests=requests)
    return v or 0.0


def _cost_open(p: Paths, r: dict, model: str, u: dict) -> bool:
    """Whether a part of what this run cost is not in this report's dollars (#1564): it has no price of its own
    (ledger.row_cost_unknown) and `_ae` could not work one out from all of its tokens either."""
    if not ledger.row_cost_unknown(r):
        return False
    return (ledger.row_usage_unread(r) or r.get("ae_usd") is not None and not ledger._bad_num(r["ae_usd"])
            or learn.price_usd(p, r["to"], model, u, ts=r.get("ts")) is None)


def _dated(ts) -> bool:
    """Whether a ledger row's `ts` is a number `_day` can turn into a date. `inf` (it passed `>= since`), a huge integer
    or float, a string: the row cannot be placed in a day and is left out of the report (#1151), as a missing `ts`
    and a `NaN` always were."""
    if not ledger.is_finite_num(ts):       # not a number (a bool is not one), `inf` / `NaN`, or an integer no float can hold
        return False
    try:
        time.localtime(ts)
    except (OverflowError, OSError, ValueError):
        return False
    return True


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _difficulty(b):
    """A row's difficulty `b`; None ("not known") when it is not a finite number (a damaged ledger row) (#1172). A
    finite one is not known either when `b * 1e9` is not finite: the 1e9 is headroom for pricing it, as the token
    figure worked out from it (1000 * b) is then multiplied by a price, and that product can overflow."""
    return b if ledger.is_finite_num(b) and ledger.is_finite_num(b * 1e9) else None


def _soft_note(st: dict | None) -> str:
    """J7: how often a probable verdict was later judged the other way (all time, not only this window)."""
    if not st or not st.get("rechecked"):
        return ""
    note = f" · {st['overturned']}/{st['rechecked']} probable overturned later"
    return note + ("" if st["learn"] else " — too many: they no longer teach routing")


MEASURED_URL = "https://github.com/SUPERD6/relayline/blob/main/docs/measured.md"
MEASURED_NOTE = f"model estimate; measured totals so far about even (rounds 1-5): {MEASURED_URL}"


# Fresh (uncached) input a sub-agent reads at start-up before it touches the task. Claude reports its start-up as
# cache writes and reads, so none of it is in fresh input. Codex reports no cache-write bucket: a run that starts a
# session read 20.5-21.6k fresh tokens for a tiny piece (docs/research/2026-10-25-warm-lanes.md), so ~20k of its fresh
# input is start-up. Gemini is not measured; it is assumed to be like Codex (a lower estimate, not a higher one).
STARTUP_FRESH = {"claude": 0, "codex": 20000, "gemini": 20000}


def task_sized(u: dict, agent: str | None = None) -> dict:
    """The part of a sub-agent's usage the lead would also spend doing the task itself: fresh input and output,
    minus the agent's own start-up. Cache reads and cache writes are the sub-agent's start-up and its re-reading of it
    (~93k tokens a run in round 2: not a one-off start-up but the fixed prefix, Codex ~18-25k and Claude ~13-15k,
    re-sent on each of ~5 requests); Codex also reads ~20k start-up tokens fresh (STARTUP_FRESH). The lead, already
    running, would not pay for any of it again. Unknown agents are treated like Codex."""
    fresh = u.get("input_tokens", 0) or 0
    startup = STARTUP_FRESH.get(agent or "", STARTUP_FRESH["codex"]) if agent is not None else 0
    return {"input_tokens": max(0, fresh - startup), "output_tokens": u.get("output_tokens", 0) or 0}


@once
def collect(p: Paths, days: int = 30, include_lead: bool = True, compressed: bool = False) -> dict:
    since = time.time() - days * 86400
    cfg = load_config(p)
    billing = ledger.billing_config(cfg)
    every = ledger.rows(p)
    rows = [r for r in every if _dated(r.get("ts")) and r["ts"] >= since]
    runs = [r for r in rows if not r.get("type") and r.get("run_id")
            and ledger.countable(r, r.get("usage4") or r.get("usage"))]
    left_out = sum(not r.get("type") and (not _dated(r.get("ts")) or r["ts"] >= since) for r in every) - len(runs)
    judged = [r for r in rows if r.get("type") == "verify" and r.get("run_id")]
    verdicts = {r["run_id"]: r.get("ok") for r in judged}                             # the last one wins
    soft = {r["run_id"]: bool(r.get("soft")) for r in judged}
    reasons: dict[str, int] = {}
    for r in rows:
        if r.get("type") == "verify" and not r.get("ok") and r.get("reason"):
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    selfruns = [r for r in rows if r.get("type") == "selfrun"]
    sub_sessions = ledger.run_sessions(every)
    unread: list = []          # compressed Codex session files in the window whose usage is not counted in full
    failed: list = []          # (tool, why): a tool whose reader failed, left out of the lead usage (#1199)
    lead_ev, quota = (usage.lead_events(since, sub_sessions, cfg, unread, compressed=compressed, failed=failed)
                      if include_lead else ([], []))

    events, quota_events, cost_open = [], [], set()
    for r in runs:
        model = model_of((r.get("rungs") or ["::"])[-1]) if r.get("rungs") else "?"
        ok = ledger._ok_num      # a bad number in a damaged row (`inf`, `NaN`, too large for a float) is "not known" (#1158)
        u = r.get("usage4") or {"input_tokens": ok(r["usage"].get("input", 0)) - ok(r["usage"].get("cache_write", 0)),
                                "cache_write_tokens": r["usage"].get("cache_write", 0),
                                "cached_input_tokens": r["usage"].get("cached", 0),
                                "output_tokens": r["usage"].get("output", 0)}
        u = {k: ok(v) for k, v in u.items()}
        ae = r.get("ae_usd")
        if _cost_open(p, r, model, u):
            cost_open.add(r["run_id"])
        if ae is None or ledger._bad_num(ae):
            ae = _ae(p, r["to"], model, u, ts=r.get("ts"))
        by = r.get("ae_by_agent")                 # a list or a string there (a damaged row) is as if absent
        by = {ag: ok(v, 0.0) for ag, v in by.items()} if isinstance(by, dict) else {}
        qby = r.get("quota_by_agent")
        qby = {ag: ok(v) for ag, v in qby.items()} if isinstance(qby, dict) and qby else {r["to"]: ledger.row_quota(r)}
        quota_events.extend({"ts": r["ts"], "agent": ag, "role": "sub", "quota_units": units}
                            for ag, units in qby.items())
        if len(by) > 1:     # each agent's dollar share; preserve the existing run/token accounting
            for ag, v in by.items():
                events.append({"ts": r["ts"], "agent": ag, "role": "sub", "model": model, "ae": v, "run": r,
                               "quota_units": qby.get(ag, 0),
                               "usage": u if ag == r["to"] else {}})
            continue
        events.append({"ts": r["ts"], "agent": r["to"], "role": "sub", "model": model, "usage": u, "ae": ae,
                       "quota_units": ledger.row_quota(r), "run": r})
    for e in lead_ev:
        # each lead event is one request (usage.claude_events de-duplicates by message.id), so it can be priced by
        # its own prompt length (#794); Codex events have no long-prompt tier and come out unchanged
        e["ae"] = _ae(p, e["agent"], e["model"], e["usage"], ts=e.get("ts"), requests=[e["usage"]])
        events.append(e)
        quota_events.append(e)
    return {"since": since, "days": days, "events": events, "quota_events": quota_events,
            "runs": runs, "verdicts": verdicts, "soft": soft, "cost_open": cost_open,
            "soft_trust": ledger.soft_trust(ledger.rows(p)), "reasons": reasons,
            "relay_usage": [r for r in rows if r.get("type") == "relay_usage"],
            "selfruns": selfruns, "quota": quota, "lead_models": cfg.get("lead", {}),
            "lead_seen": include_lead, "billing": {"mode": billing["mode"]},
            **usage.unread_fields(unread), **({"ledger_rows_left_out": left_out} if left_out else {}),
            **({"ledger_lines_damaged": bad} if (bad := ledger.unreadable_lines(p)) else {}),
            "lead_not_read": [{"agent": a, "why": w} for a, w in failed]}


def _trial(p: Paths, compressed: bool = False) -> dict | None:
    from . import trial
    try:
        s = trial.summarize(p, compressed=compressed)
    except Exception:  # noqa: BLE001 — the dashboard must render without it
        return None
    return s if s.get("trial") else None


def _bootstrap(values: list[float], n: int = 1000, seed: int = 7) -> tuple[float, float] | None:
    if len(values) < 3:
        return None
    rnd = random.Random(seed)
    sums = sorted(sum(rnd.choice(values) for _ in values) for _ in range(n))
    return sums[int(0.025 * n)], sums[int(0.975 * n) - 1]


def _stream(e: dict, cfg: dict) -> tuple[str, str]:
    """A sub-agent run on DeepSeek by any route (Claude Code, Codex, dsh) counts as DeepSeek; other pay-per-token
    providers (Kimi, GLM, ...) share one stream."""
    s = (e["agent"], e["role"])
    if s in STREAM_LABEL or e["role"] != "sub":
        return s
    from .agents import NAMES, get, vendor
    if vendor(e["agent"], cfg) == "deepseek":
        return ("deepseek", "sub")
    if e["agent"] in NAMES and not get(e["agent"]).pay_per_token:
        return s                # a subscription tool of its own (#1199 step 4): its own stream, not pay per token
    return ("other", "sub")


def _label(s: tuple[str, str]) -> str:
    """The stream's name on the page: the fixed ones as before, another tool's from its adapter (#1199 step 4)."""
    if s in STREAM_LABEL:
        return STREAM_LABEL[s]
    from .agents import NAMES, get
    who = get(s[0]).short_name() if s[0] in NAMES else s[0]
    return f"{who} · " + {"lead": "lead", "builtin": "built-in sub-agent"}.get(s[1], "sub-agent")


@once
def summarize(p: Paths, data: dict, compressed: bool = False) -> dict:
    def blank() -> dict:
        return {"ae": 0.0, "quota_units": 0.0, "n": 0, "unread": 0, "open": 0, **{k: 0 for k, _ in BUCKETS}}
    by_stream = {s: blank() for s in STREAMS}
    by_day: dict[str, dict] = defaultdict(lambda: {s: 0.0 for s in STREAMS})
    quota_by_day: dict[str, dict] = defaultdict(lambda: {s: 0.0 for s in STREAMS})
    open_days: dict[str, dict] = defaultdict(dict)        # day -> stream -> runs whose cost is not all known (#1564)
    unread_days: dict[str, dict] = defaultdict(dict)      # ... whose tokens (so their quota units too) are not
    cfg = load_config(p)
    billing = ledger.billing_config(cfg)
    from .agents import NAMES

    def slot(s: tuple[str, str]) -> bool:
        """The fixed streams, then one per other tool that has events (#1199 step 4), after them."""
        if s not in by_stream and s[0] in NAMES:
            by_stream[s] = blank()
        return s in by_stream
    for e in data["events"]:
        s = _stream(e, cfg)
        if not slot(s):
            continue
        b = by_stream[s]
        b["ae"] += e["ae"]
        b["n"] += 1
        if e["role"] == "sub" and ledger.row_usage_unread(e["run"]):
            b["unread"] += 1
            unread_days[_day(e["ts"])][s] = unread_days[_day(e["ts"])].get(s, 0) + 1
        if e["role"] == "sub" and e["run"].get("run_id") in data["cost_open"]:
            b["open"] += 1
            open_days[_day(e["ts"])][s] = open_days[_day(e["ts"])].get(s, 0) + 1
        for k, _ in BUCKETS:
            b[k] += e["usage"].get(k, 0)
        day = by_day[_day(e["ts"])]
        day[s] = day.get(s, 0.0) + e["ae"]
    for e in data.get("quota_events", data["events"]):
        s = _stream(e, cfg)
        if not slot(s):
            continue
        units = e.get("quota_units")
        if units is None:
            units = ledger.quota_units(cfg, e["agent"], e.get("model") or "", e.get("usage") or {})
        by_stream[s]["quota_units"] += units
        day = quota_by_day[_day(e["ts"])]
        day[s] = day.get(s, 0.0) + units
    streams = list(by_stream)

    unsure = data["cost_open"]          # runs whose dollars here are at most a part (#1564)
    sub_runs = {}
    for e in (x for x in data["events"] if x["role"] == "sub"):
        rid = e["run"]["run_id"]
        if rid not in sub_runs:
            sub_runs[rid] = {**e, "ae": 0.0, "usage": {}, "quota_units": ledger.row_quota(e["run"])}
        run = sub_runs[rid]
        run["ae"] += e["ae"]
        for k, v in e["usage"].items():
            run["usage"][k] = run["usage"].get(k, 0) + v

    savings, uppers, run_rows = [], [], []
    done = verified_ok = known_done = read_done = 0
    known_ae = read_units = 0.0
    for e in sub_runs.values():
        r = e["run"]
        verdict = data["verdicts"].get(r["run_id"])
        ok = verdict if verdict is not None else (r.get("status") == "done")
        unread = ledger.row_usage_unread(r)
        done += bool(ok)
        if r["run_id"] not in unsure:       # a cost per success comes from the runs whose cost is known
            known_ae, known_done = known_ae + e["ae"], known_done + bool(ok)
        if not unread:
            read_units, read_done = read_units + e.get("quota_units", ledger.row_quota(r)), read_done + bool(ok)
        verified_ok += bool(verdict)
        caller = r.get("caller")
        b = _difficulty(r.get("b"))
        saving = None
        # a lead with its model in [lead] (claude, codex as shipped; #1199: no names here); a failed run saved nothing
        # one of unknown cost is left out: its tokens or its price would count as 0 (#1564)
        if isinstance(data["lead_models"].get(caller), str) and ok and r["run_id"] not in unsure:
            lead_model = data["lead_models"].get(caller, "")
            # the lead doing it itself pays for the task (what was read fresh and written), not for a second agent's
            # start-up and re-reading: pricing all of the sub-agent's tokens at the lead's price put the estimate at
            # several times the spend while measured totals were about even (PM review 2026-10-29)
            self_cost = learn.price_usd(p, caller, lead_model, task_sized(e["usage"], r["to"]))
            upper = learn.price_usd(p, caller, lead_model, e["usage"])
            bb = b if b is not None else 4
            overhead = learn.price_usd(p, caller, lead_model,
                                       {"input_tokens": 1500 + 1000 * bb, "output_tokens": 400}) or 0.0
            if self_cost is not None:
                saving = self_cost - e["ae"] - overhead
                savings.append(saving)
                uppers.append((upper or 0.0) - e["ae"] - overhead)
        run_rows.append({"run_id": r["run_id"], "day": _day(r["ts"]), "label": r.get("label") or "",
                         **({"role": r["role"]} if r.get("role") else {}),
                         "task": r.get("task") or "", "caller": caller, "agent": r["to"],
                         "rungs": r.get("rungs") or [], "status": r.get("status"), "kind": r.get("kind"),
                         "verdict": verdict,
                         "tokens": (sum(e["usage"].values()) or None) if unread else sum(e["usage"].values()),
                         **({"usage_unread": True} if unread else {}),
                         "ae": round(e["ae"], 5), **({"cost_unknown": True} if r["run_id"] in unsure else {}),
                         "quota_units": e.get("quota_units", ledger.row_quota(r)),
                         "saving": None if saving is None else round(saving, 5), "b": b})

    tot_in = sum(by_stream[s][k] for s in streams for k in ("input_tokens", "cache_write_tokens",
                                                             "cached_input_tokens"))
    cached = sum(by_stream[s]["cached_input_tokens"] for s in streams)
    sub_ae = sum(by_stream[s]["ae"] for s in streams if s[1] == "sub")
    lead_ae = sum(by_stream[s]["ae"] for s in streams if s[1] == "lead")
    sub_units = sum(by_stream[s]["quota_units"] for s in streams if s[1] == "sub")
    lead_units = sum(by_stream[s]["quota_units"] for s in streams if s[1] == "lead")
    nsub = len(run_rows)
    # the lead's own turns (H10): every turn re-reads the whole conversation, so this is where most spend goes
    from .context import turn_tokens
    lead_turns = sorted((turn_tokens(e["usage"]), e["ae"]) for e in data["events"] if e["role"] == "lead")
    mid = lead_turns[len(lead_turns) // 2] if lead_turns else None
    # J5: what the same lead turns would have cost one model rung down (the switch itself is ignored here)
    from .tiermodels import _rung_of
    ladders = tiermodels.ladder(cfg)
    down_saving = 0.0
    for e in (x for x in data["events"] if x["role"] == "lead"):
        rung, ladder = _rung_of(e["agent"], e.get("model") or "", ladders), ladders.get(e["agent"], [])
        if rung and rung != ladder[-1]:
            lower = learn.price_usd(p, e["agent"], ladder[ladder.index(rung) + 1], e["usage"])
            if lower is not None:
                down_saving += e["ae"] - lower

    # A/B: measured self-runs vs delegated runs of similar difficulty
    ab = []
    # one of unknown cost is counted apart: as $0, or as its known part, it would lower the mean (#1564)
    buckets: dict[int, dict] = defaultdict(lambda: {k: [] for k in ("self", "delegated", "self_unknown", "delegated_unknown")})
    for s in data["selfruns"]:
        b = _difficulty(s.get("b"))
        if b is not None:
            ae = ledger._ok_num(s.get("ae_usd"), None)
            buckets[round(b)]["self" if ae is not None else "self_unknown"].append(ae)
    for rr in run_rows:
        if rr["b"] is not None:
            buckets[round(rr["b"])]["delegated_unknown" if rr["run_id"] in unsure else "delegated"].append(rr["ae"])
    for b, v in sorted(buckets.items()):
        if v["self"]:
            ab.append({"b": b, "self_n": len(v["self"]), "delegated_n": len(v["delegated"]),
                       "self_mean": round(sum(v["self"]) / len(v["self"]), 5),
                       "delegated_mean": round(sum(v["delegated"]) / len(v["delegated"]), 5)
                       if v["delegated"] else None, **{k: len(v[k]) for k in ("self_unknown", "delegated_unknown") if v[k]}})

    # per-task cost: Claude Code's own sub-agents (one transcript = one task) vs ccx sub-agent runs
    per_task: dict[str, list[float]] = defaultdict(list)
    builtin: dict[tuple, float] = defaultdict(float)
    for e in data["events"]:
        if e["role"] == "builtin":
            builtin[(e["agent"], e["session"])] += e["ae"]
        elif e["role"] == "sub" and e["run"]["run_id"] not in unsure:
            per_task[f"ccx → {e['agent']}"].append(e["ae"])
    for (agent, _), v in builtin.items():
        per_task[f"{agent.capitalize()} built-in sub-agent"].append(v)
    compare = [{"kind": k, "tasks": len(v), "mean_ae": round(sum(v) / len(v), 5),
                "median_ae": round(sorted(v)[len(v) // 2], 5)} for k, v in sorted(per_task.items()) if v]

    quota = {}
    for q in sorted(data["quota"], key=lambda q: q["ts"]):
        quota[f"{q['agent']}:{q['window']}"] = q
    limit_hits = sum(1 for r in data["runs"] if r.get("kind") == "quota")
    tr = _trial(p, compressed)
    measured = tr and tr.get("enough") and tr.get("saving_per_task_usd") is not None
    # delegated runs that held up (a failed run saved nothing), the same rule as the model estimate above
    n_delegated = sum(1 for r in run_rows if (r["verdict"] if r["verdict"] is not None else r["status"] == "done"))
    by_role = {}
    if any(r.get("role") for r in run_rows):
        for r in run_rows:
            group = by_role.setdefault(r.get("role"), {"role": r.get("role"), "runs": 0, "ae": 0.0})
            group["runs"] += 1
            group["ae"] = round(group["ae"] + r["ae"], 5)

    # #1214: runs with some cost unknown, by ledger.row_cost_unknown: the count `ccx stats` (ledger.stats) shows as
    # cost_unknown_runs for the whole ledger, here within --days. Only their known part is in sub_ae
    unknown = sum(1 for r in data["runs"] if ledger.row_cost_unknown(r))
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M"), "days": data["days"], "lead_seen": data["lead_seen"],
        **({"roles": sorted(by_role.values(), key=lambda r: r["role"] or "")} if by_role else {}),
        "billing": {"mode": billing["mode"]},
        "totals": {"ae": round(sub_ae + lead_ae, 4), "sub_ae": round(sub_ae, 4), "lead_ae": round(lead_ae, 4),
                   "quota_units": round(sub_units + lead_units, 6),
                   "sub_quota_units": round(sub_units, 6), "lead_quota_units": round(lead_units, 6),
                   "quota_units_per_success": round(read_units / read_done, 6) if read_done else None,
                   "codex_credits": round(sum(by_stream[s]["ae"] for s in streams if s[0] == "codex")
                                          * CREDITS_PER_USD, 1),
                   "runs": nsub, "done_rate": round(done / nsub, 3) if nsub else None,
                   **({"sub_runs_cost_unknown": unknown} if unknown else {}),
                   "verified": len([r for r in run_rows if r["verdict"] is not None
                                    and not data["soft"].get(r["run_id"])]),
                   "soft_verified": len([r for r in run_rows if data["soft"].get(r["run_id"])]),
                   "soft_trust": data.get("soft_trust"),
                   "reasons": data["reasons"],
                   "cps": round(known_ae / known_done, 5) if known_done else None,
                   **({"runs_cost_open": len(unsure)} if unsure else {}),
                   "cache_read_share": round(cached / tot_in, 3) if tot_in else None,
                   "saving": (round(tr["saving_per_task_usd"] * n_delegated, 4) if measured
                              else round(sum(savings), 4) if savings else None),
                   "saving_kind": "measured" if measured else "model",
                   "saving_ci95": ([round(x * n_delegated, 4) for x in tr["saving_ci95"]] if measured
                                   and tr.get("saving_ci95") else
                                   [round(x, 4) for x in (_bootstrap(savings) or ())] or None),
                   "saving_n": n_delegated if measured else len(savings),
                   # the old model (all sub-agent tokens at the lead's price), for comparison only: not a bound on a
                   # real saving, and left out when a trial measured one
                   "saving_old_model": round(sum(uppers), 4) if uppers and not measured else None,
                   "saving_note": None if measured else MEASURED_NOTE, "quota_stops": limit_hits,
                   "lead_turns": len(lead_turns), "lead_turn_tokens_median": mid[0] if mid else None,
                   "lead_turn_ae_median": round(mid[1], 4) if mid else None,
                   "lead_one_rung_down_saving": round(down_saving, 2) if lead_turns else None},
        "streams": [{"agent": s[0], "role": s[1], "label": _label(s), "ae": round(v["ae"], 5),
                     "quota_units": round(v["quota_units"], 6),
                     "events": v["n"], **{k: v[k] for k, _ in BUCKETS},
                     **({"runs_usage_unread": v["unread"]} if v["unread"] else {}),
                     **({"runs_cost_open": v["open"]} if v["open"] else {})} for s, v in by_stream.items()],
        "days_series": [{"day": d, **{f"{a}:{r}": round(v.get((a, r), 0.0), 5) for a, r in streams}}
                        for d, v in sorted(by_day.items())],
        **{name: {d: {f"{a}:{r}": n for (a, r), n in v.items()} for d, v in sorted(by.items())}
           for name, by in (("days_cost_open", open_days), ("days_usage_unread", unread_days)) if by},
        "quota_days_series": [{"day": d, **{f"{a}:{r}": round(v.get((a, r), 0.0), 6) for a, r in streams}}
                              for d, v in sorted(quota_by_day.items())],
        "runs": sorted(run_rows, key=lambda r: r["run_id"], reverse=True),
        **({"relay": relay_summary(data)} if data.get("relay_usage") else {}),
        **{k: data[k] for k in ("codex_compressed_unread", "codex_format_unread", "ledger_rows_left_out",
                              "ledger_lines_damaged") if data.get(k)},
        **({"lead_not_read": data["lead_not_read"]} if data.get("lead_not_read") else {}),
        "ab": ab, "trial": tr, "quota": list(quota.values()), "compare": compare,
        "accuracy": accuracy.summary(p, include_evals=bool(data.get("include_evals"))),
    }


@once
def stats_summary(p: Paths, days: int) -> dict:
    """What `ccx stats --summary` shows. One call, so the price table, the config and the ledger are read once."""
    return output_summary(summarize(p, collect(p, days, compressed=True), compressed=True))   # #904: compressed count


def relay_summary(data: dict) -> list[dict]:
    """#524: what the relay path cost, per agent and side (new lead / old lead). Rows whose usage the CLI did not
    report count as unknown and add nothing; no number is made up. Kept apart from the totals: the lead's own turns
    are already read from the CLIs' session files, so adding these would count them twice."""
    out: dict[tuple, dict] = {}
    last: dict[tuple, dict] = {}        # a packet launched twice: the last row of each side wins, not both
    for r in sorted(data.get("relay_usage", []), key=lambda r: r.get("ts") or 0):
        last[(r.get("packet"), r.get("side"), r.get("agent"))] = r
    for r in last.values():
        g = out.setdefault((r.get("agent"), r.get("side")),
                           {"agent": r.get("agent"), "side": r.get("side"), "rows": 0, "known": 0, "unknown": 0,
                            "tokens": 0})
        g["rows"] += 1
        u = r.get("usage4")
        if isinstance(u, dict):
            g["known"] += 1
            g["tokens"] += ledger._token_total(u)
        else:
            g["unknown"] += 1
    for g in out.values():
        if not g["known"]:
            g["tokens"] = "Unknown"
    return sorted(out.values(), key=lambda g: (g["agent"] or "", g["side"] or ""))


def output_summary(s: dict) -> dict:
    """API-mode JSON retains its original schema; internal summaries still carry both accounting bases."""
    if (s.get("billing") or {}).get("mode") == "subscription":
        return s
    out = {k: v for k, v in s.items() if k not in ("billing", "quota_days_series")}
    quota_keys = ("quota_units", "sub_quota_units", "lead_quota_units", "quota_units_per_success")
    out["totals"] = {k: v for k, v in s["totals"].items() if k not in quota_keys}
    for key in ("streams", "runs"):
        out[key] = [{k: v for k, v in r.items() if k != "quota_units"} for r in s[key]]
    return out


# ------------------------------------------------------------------ HTML
CSS = """
.viz-root{color-scheme:light;--surface-1:#fcfcfb;--page:#f9f9f7;--ink:#0b0b0b;--ink-2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--ring:rgba(11,11,11,.10);--good:#006300;--bad:#d03b3b;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;--s5:#e87ba4;--s6:#008300;--s7:#6250d6;--s8:#9a6a2f;--s9:#5f6b7a;--t1:#e87ba4;--t2:#008300;--t3:#6250d6;--t4:#e34948}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface-1:#1a1a19;--page:#0d0d0d;--ink:#f0efec;--ink-2:#c3c2b7;--grid:#2c2c2a;--axis:#383835;
--ring:rgba(255,255,255,.10);--good:#0ca30c;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#008300;--s7:#9085e9;--s8:#c4955c;--s9:#98a2b0;
--t1:#d55181;--t2:#008300;--t3:#9085e9;--t4:#e66767}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#1a1a19;--page:#0d0d0d;--ink:#f0efec;
--ink-2:#c3c2b7;--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);--good:#0ca30c;--s1:#3987e5;
--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#008300;--s7:#9085e9;--s8:#c4955c;--s9:#98a2b0;--t1:#d55181;--t2:#008300;--t3:#9085e9;--t4:#e66767}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.viz-root{background:var(--page);color:var(--ink);min-height:100vh;padding:24px 16px 48px}
.chart{overflow-x:auto}.chart svg{min-width:620px}
.wrap{max-width:1080px;margin:0 auto}h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 12px}
.sub{color:var(--ink-2);margin:0 0 20px}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));
gap:12px;margin-bottom:16px}.tile,.card{background:var(--surface-1);border:1px solid var(--ring);border-radius:12px;padding:14px 16px}
.tile .k{color:var(--ink-2);font-size:12px}.tile .v{font-size:24px;font-weight:600;margin-top:2px}
.tile .n{color:var(--muted);font-size:12px;margin-top:2px}.card{margin-bottom:16px;overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:0 0 8px;color:var(--ink-2);font-size:12px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
svg{display:block;width:100%;height:auto}svg text{fill:var(--muted);font-size:11px}
.tbl{width:100%;border-collapse:collapse;font-size:12.5px}.tbl th{text-align:left;color:var(--ink-2);font-weight:500;
border-bottom:1px solid var(--grid);padding:6px 8px}.tbl td{border-bottom:1px solid var(--grid);padding:6px 8px;
font-variant-numeric:tabular-nums}.tbl td.r,.tbl th.r{text-align:right}.scroll{overflow-x:auto}
.good{color:var(--good)}.bad{color:var(--bad)}.note{color:var(--muted);font-size:12px;margin-top:8px}
#tip{position:fixed;pointer-events:none;background:var(--surface-1);color:var(--ink);border:1px solid var(--ring);
border-radius:8px;padding:6px 8px;font-size:12px;box-shadow:0 4px 16px rgba(0,0,0,.12);display:none;z-index:9}
details summary{cursor:pointer;color:var(--ink-2);font-size:12px;margin-top:8px}
"""

JS = """
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el=>{
 el.addEventListener('mousemove',e=>{tip.textContent=el.dataset.tip;tip.style.display='block';
  tip.style.left=Math.min(e.clientX+12,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=(e.clientY+12)+'px'});
 el.addEventListener('mouseleave',()=>tip.style.display='none');});
"""


def _unknown_n(row: dict, side: str) -> str:
    n = row.get(f"{side}_unknown")
    return f" + {n} of unknown cost" if n else ""


def _usd(v) -> str:
    if v is None:
        return "–"
    if v == 0:
        return "$0"
    sign, v = ("-", -v) if v < 0 else ("", v)          # -$0.14, not $-0.14
    return sign + (f"${v:,.4f}" if v < 1 else f"${v:,.2f}")


def _num(v) -> str:
    return "–" if v is None else f"{v:,}"


def _part(text: str, value, unknown) -> str:
    """`text` for a number that is only a part of the truth: "$0.12 + unknown", or "unknown" when nothing is known."""
    return text if not unknown else f"{text} + unknown" if value else "unknown"


def _esc(s) -> str:
    return html.escape(str(s))


def _keys(s: dict | None) -> list[tuple[str, str]]:
    """The page's streams: the fixed ones, then any other tool's the summary carries (#1199 step 4)."""
    got = [(x["agent"], x["role"]) for x in (s or {}).get("streams") or []]
    return got if got[:len(STREAMS)] == STREAMS else list(STREAMS)


def _color(i: int) -> str:
    return f"var(--s{i + 1})" if i < len(STREAMS) else "var(--muted)"     # a stream past the fixed slots


def _shown(days: list[dict], keys: list | None = None) -> list[int]:
    return [i for i, (a, r) in enumerate(keys or STREAMS)
            if i < BASE_STREAMS or any(d.get(f"{a}:{r}", 0) for d in days)]


def _daily_chart(days: list[dict], subscription: bool = False, streams: list | None = None) -> str:
    if not days:
        return '<p class="note">No usage in this window yet.</p>'
    W, H, L, B, T = 960, 240, 56, 28, 10
    streams = streams or STREAMS
    idx = _shown(days, streams)
    keys = [f"{streams[i][0]}:{streams[i][1]}" for i in idx]
    colors = [_color(i) for i in idx]
    peak = max(sum(d.get(k, 0.0) for k in keys) for d in days) or 1
    step = (W - L - 8) / len(days)
    bw = max(3, min(28, step * 0.62))
    fmt = _num if subscription else _usd
    label = "Quota units" if subscription else "API-equivalent dollars"
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{label} per day by stream">']
    for i in range(5):
        y = T + (H - T - B) * i / 4
        out.append(f'<line x1="{L}" x2="{W - 8}" y1="{y:.1f}" y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>')
        out.append(f'<text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end">{fmt(peak * (1 - i / 4))}</text>')
    out.append(f'<line x1="{L}" x2="{W - 8}" y1="{H - B}" y2="{H - B}" stroke="var(--axis)" stroke-width="1"/>')
    every = max(1, len(days) // 8)
    for i, d in enumerate(days):
        x = L + step * i + (step - bw) / 2
        y0 = H - B
        segs = [(k, c, d.get(k, 0.0)) for k, c in zip(keys, colors) if d.get(k, 0.0) > 0]
        for j, (k, c, v) in enumerate(segs):
            h = (H - T - B) * v / peak
            gap = 2 if j < len(segs) - 1 else 0
            top = j == len(segs) - 1
            a, r = k.split(":")
            label = _label((a, r))
            path_h = max(h - gap, 0.5)
            if top and path_h > 4:
                rr = min(4, bw / 2)
                yt = y0 - h
                out.append(f'<path d="M{x:.1f},{y0 - gap:.1f} V{yt + rr:.1f} Q{x:.1f},{yt:.1f} {x + rr:.1f},{yt:.1f} '
                           f'H{x + bw - rr:.1f} Q{x + bw:.1f},{yt:.1f} {x + bw:.1f},{yt + rr:.1f} V{y0 - gap:.1f} Z" '
                           f'fill="{c}" data-tip="{d["day"]} · {label}: {fmt(v)}"/>')
            else:
                out.append(f'<rect x="{x:.1f}" y="{y0 - h:.1f}" width="{bw:.1f}" height="{path_h:.1f}" fill="{c}" '
                           f'data-tip="{d["day"]} · {label}: {fmt(v)}"/>')
            y0 -= h
        if i % every == 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{H - 8}" text-anchor="middle">{d["day"][5:]}</text>')
    out.append("</svg>")
    return "".join(out)


def _bucket_chart(streams: list[dict]) -> str:
    rows = [s for s in streams if any(s[k] for k, _ in BUCKETS)]
    if not rows:
        return '<p class="note">No tokens recorded yet.</p>'
    colors = ["var(--t1)", "var(--t2)", "var(--t3)", "var(--t4)"]
    W, rowh, L = 960, 34, 150
    H = rowh * len(rows) + 10
    peak = max(sum(s[k] for k, _ in BUCKETS) for s in rows) or 1
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Tokens by type for each stream">']
    for i, s in enumerate(rows):
        y = 6 + i * rowh
        out.append(f'<text x="{L - 10}" y="{y + 15}" text-anchor="end" style="fill:var(--ink-2)">{_esc(s["label"])}</text>')
        x = L
        segs = [(k, n, c) for (k, n), c in zip(BUCKETS, colors) if s[k] > 0]
        for j, (k, n, c) in enumerate(segs):
            w = (W - L - 70) * s[k] / peak
            gap = 2 if j < len(segs) - 1 else 0
            out.append(f'<rect x="{x:.1f}" y="{y + 4}" width="{max(w - gap, 0.5):.1f}" height="16" rx="{4 if j == len(segs) - 1 else 0}" '
                       f'fill="{c}" data-tip="{s["label"]} · {n}: {s[k]:,} tokens"/>')
            x += w
        out.append(f'<text x="{x + 6:.1f}" y="{y + 16}" style="fill:var(--ink-2)">{sum(s[k] for k, _ in BUCKETS):,}</text>')
    out.append("</svg>")
    return "".join(out)


def render_html(s: dict) -> str:
    t = s["totals"]
    subscription = (s.get("billing") or {}).get("mode") == "subscription"
    days = s["quota_days_series"] if subscription else s["days_series"]
    ci, gap = t.get("saving_ci95"), t.get("runs_cost_open")
    saving_note = (f"95% CI {_usd(ci[0])} … {_usd(ci[1])} · n={t['saving_n']}" if ci else
                   f"n={t['saving_n']} (CI needs ≥3 runs)")
    measured = t.get("saving_kind") == "measured"
    saving_note += (" · measured by ccx trial (per task × delegated runs)" if measured else
                    " · a model, not measured; measured totals so far about even (docs/measured.md). The model: the "
                    "task-sized part of the sub-agent's tokens (fresh input + output, minus its start-up) at the lead's price"
                    + (f"; the old model (all its tokens at the lead's price, start-up included) gave "
                       f"{_usd(t['saving_old_model'])}" if t.get("saving_old_model") is not None else "")
                    + ". Measured (H11): what the lead saves is the requests it doesn't make — about one per small "
                    "task, only when it trusts ccx's check. Measure yours with `ccx trial start`")
    tiles = [
        ("Total spend (AE$)", _part(_usd(t["ae"]), t["ae"], gap), f"last {s['days']} days · lead {_usd(t['lead_ae'])}"
         if s["lead_seen"] else f"last {s['days']} days · sub-agents only"),
        ("Sub-agent spend", _part(_usd(t["sub_ae"]), t["sub_ae"], gap),
         f"{t['runs']} run{'' if t['runs'] == 1 else 's'} · cost/success {_usd(t['cps'])}"
         + (f" · {gap} of them of unknown cost, not in cost/success" if gap else "")),
        ("Success rate", "–" if t["done_rate"] is None else f"{t['done_rate'] * 100:.0f}%",
         f"{t['verified']} judged by you or the lead · {t.get('soft_verified', 0)} probable (auto)"
         + _soft_note(t.get("soft_trust"))),
        ("Lead cost per turn", "–" if not t.get("lead_turn_tokens_median") else
         f"≈{t['lead_turn_tokens_median'] / 1000:,.0f}k tokens",
         f"median of {t.get('lead_turns', 0)} turns · ≈ {_usd(t.get('lead_turn_ae_median'))} a turn · shorter "
         f"conversations cost less (`ccx lead`)"
         + (f" · estimate: one model rung down would have cost {_usd(t['lead_one_rung_down_saving'])} less "
            f"(`ccx lead --suggest`)" if t.get("lead_one_rung_down_saving") else "")),
        ("Cache-read share", "–" if t["cache_read_share"] is None else f"{t['cache_read_share'] * 100:.0f}%",
         "of all input tokens"),
        ("Codex credits", f"{t['codex_credits']:,}", f"AE$ × {CREDITS_PER_USD} · quota stops {t['quota_stops']}"),
        # after what was spent: a saving only when `ccx trial` measured it. Until then no model figure is shown
        # (P1-4); `ccx stats --summary` still carries the labelled model for scripts.
        ("Saving (measured)", _usd(t["saving"]), saving_note) if measured else
        ("Saving", "not measured yet", "`ccx trial start` measures it (the lead does a share of the tasks itself); "
         "measured totals so far about even (docs/measured.md)"),
    ]
    if subscription:
        unread = sum(bool(r.get("usage_unread")) for r in s["runs"])        # runs, not each agent of one
        left_out = f" ({unread} not read, not in units/success)" if unread else ""
        tiles[:2] = [
            ("Total usage (quota units)", _part(_num(t["quota_units"]), t["quota_units"], unread),
             f"last {s['days']} days · API-equivalent USD {_part(_usd(t['ae']), t['ae'], gap)}"),
            ("Sub-agent usage (quota units)", _part(_num(t["sub_quota_units"]), t["sub_quota_units"], unread),
             f"{t['runs']} runs{left_out} · units/success {_num(t['quota_units_per_success'])} · "
             f"AE$ {_part(_usd(t['sub_ae']), t['sub_ae'], gap)}"),
        ]
    tiles_html = "".join(f'<div class="tile"><div class="k">{_esc(k)}</div><div class="v">{_esc(v)}</div>'
                         f'<div class="n">{_esc(n)}</div></div>' for k, v, n in tiles)
    keys = _keys(s)
    shown = _shown(days, keys)
    legend1 = "".join(f'<span><i style="background:{_color(i)}"></i>{_esc(_label(keys[i]))}</span>'
                      for i in shown)
    legend2 = "".join(f'<span><i style="background:var(--t{i + 1})"></i>{_esc(n)}</span>'
                      for i, (_, n) in enumerate(BUCKETS))

    def day_cell(d: dict, key: str) -> str:
        v = d.get(key, 0.0)
        gaps = s.get("days_usage_unread" if subscription else "days_cost_open", {})
        return _part((_num if subscription else _usd)(v), v, gaps.get(d["day"], {}).get(key))
    day_rows = "".join(f"<tr><td>{d['day']}</td>" + "".join(
        f'<td class="r">{day_cell(d, f"{keys[i][0]}:{keys[i][1]}")}</td>' for i in shown) + "</tr>" for d in days)
    quota_head = '<th class="r">quota units</th>' if subscription else ""
    stream_rows = "".join(
        f"<tr><td>{_esc(x['label'])}</td>" + "".join(
            f'<td class="r">{_part(_num(x[k]), x[k], x.get("runs_usage_unread"))}</td>' for k, _ in BUCKETS)
        + (f'<td class="r">{_part(_num(x["quota_units"]), x["quota_units"], x.get("runs_usage_unread"))}</td>' if subscription else "")
        + f'<td class="r">{_part(_usd(x["ae"]), x["ae"], x.get("runs_cost_open"))}</td></tr>' for x in s["streams"] if x["events"])

    def verdict(r):
        if r["verdict"] is True:
            return '<span class="good">✓ verified</span>'
        if r["verdict"] is False:
            return '<span class="bad">✗ rejected</span>'
        return _esc(r["status"] or "")
    has_roles = any(r.get("role") for r in s["runs"])
    run_rows = "".join(
        f"<tr><td>{r['day']}</td><td>{_esc(r['label'] or r['task'] or r['run_id'])}</td><td>{_esc(r['caller'])} → "
        f"{_esc(r['agent'])}</td><td>{_esc(' → '.join(x.split(':', 1)[1] for x in r['rungs'] if x))}</td>"
        f"<td>{verdict(r)}{'' if r['kind'] in (None, 'ok') else ' · ' + _esc(r['kind'])}</td>"
        f'<td class="r">{_part(_num(r["tokens"]), r["tokens"], r.get("usage_unread"))}</td>'
        + (f'<td class="r">{_part(_num(r["quota_units"]), r["quota_units"], r.get("usage_unread"))}</td>' if subscription else "")
        + f'<td class="r">{_part(_usd(r["ae"]), r["ae"], r.get("cost_unknown"))}</td>'
        + (f'<td>{_esc(r.get("role") or "")}</td>' if has_roles else "")
        + '</tr>' for r in s["runs"][:200])
    role_head = '<th>role</th>' if has_roles else ""
    ab_html = ""
    if s.get("relay"):
        side = {"new": "new lead (after relay)", "old": "old lead (before relay)"}
        ab_html = ('<div class="card"><h2>Relay — what each side of a quota handover used</h2>'
                   '<div class="scroll"><table class="tbl"><tr><th>agent</th><th>side</th><th class="r">relays</th>'
                   '<th class="r">usage read</th><th class="r">Unknown</th><th class="r">tokens</th></tr>'
                   + "".join(f'<tr><td>{_esc(g["agent"])}</td><td>{_esc(side.get(g["side"], g["side"]))}</td>'
                             f'<td class="r">{g["rows"]}</td><td class="r">{g["known"]}</td>'
                             f'<td class="r">{g["unknown"]}</td><td class="r">{g["tokens"] if isinstance(g["tokens"], str) else _num(g["tokens"])}</td></tr>'
                             for g in s["relay"])
                   + '</table></div><p class="note">Only usage the CLI itself reported; a side it did not report is '
                     'Unknown, never an estimate. Not added to the totals above: the lead turns are already counted '
                     'from the CLI session files.</p></div>')
    if s["ab"]:
        ab_html += ('<div class="card"><h2>A/B check — lead did it itself vs delegated (same difficulty b)</h2>'
                   '<div class="scroll"><table class="tbl"><tr><th>b</th><th class="r">self-runs</th>'
                   '<th class="r">mean AE$ self</th><th class="r">delegated runs</th><th class="r">mean AE$ delegated</th></tr>'
                   + "".join(f'<tr><td>{a["b"]}</td><td class="r">{a["self_n"]}{_unknown_n(a, "self")}'
                             + f'</td><td class="r">{_usd(a["self_mean"])}</td>'
                             f'<td class="r">{a["delegated_n"]}{_unknown_n(a, "delegated")}</td><td class="r">{_usd(a["delegated_mean"])}</td></tr>'
                             for a in s["ab"])
                   + '</table></div><p class="note">Measured samples from the runs the lead did itself (`ab_self_rate`); '
                     'a few runs per difficulty are noise, `ccx trial` is the measurement.</p></div>')
    tr = s.get("trial")
    if tr:
        a, d = tr["arms"]["self"], tr["arms"]["delegated"]
        rows_t = [("tasks", str(a["n"]), str(d["n"])),
                  ("lead tokens per task", _num(a["lead_tokens_mean"]), _num(d["lead_tokens_mean"])),
                  ("lead AE$ per task", _usd(a["lead_usd_mean"]), _usd(d["lead_usd_mean"])),
                  ("sub-agent AE$ per task", _usd(a["sub_usd_mean"]), _usd(d["sub_usd_mean"])),
                  ("total AE$ per task", _usd(a["total_usd_mean"]), _usd(d["total_usd_mean"])),
                  ("minutes per task", _esc(a["minutes_mean"]), _esc(d["minutes_mean"])),
                  ("held up", "–" if a["ok_rate"] is None else f'{a["ok_rate"]:.0%}',
                   "–" if d["ok_rate"] is None else f'{d["ok_rate"]:.0%}')]
        ab_html += (f'<div class="card"><h2>Formal comparison {_esc(tr["trial"]["id"])} — lead itself vs delegated'
                    f'{"" if not tr["running"] else " (running)"}{" (void)" if tr.get("void") else ""}</h2>'
                    '<div class="scroll"><table class="tbl"><tr><th></th>'
                    '<th class="r">lead did it itself</th><th class="r">delegated with ccx</th></tr>'
                    + "".join(f'<tr><td>{n}</td><td class="r">{x}</td><td class="r">{y}</td></tr>' for n, x, y in rows_t)
                    + f'</table></div><p class="note">{_esc(tr.get("note") or "")} Both halves measure the lead '
                      'conversation in the task window; delegated runs add the sub-agent and 10 minutes for checking '
                      'the result.</p></div>')
    cmp_html = ""
    if len(s.get("compare", [])) > 1:
        cmp_html = ('<div class="card"><h2>Cost per task: built-in sub-agents vs ccx sub-agents</h2>'
                    '<div class="scroll"><table class="tbl"><tr><th>who did the sub-task</th><th class="r">tasks</th>'
                    '<th class="r">mean AE$</th><th class="r">median AE$</th></tr>' + "".join(
                        f'<tr><td>{_esc(c["kind"])}</td><td class="r">{c["tasks"]}</td><td class="r">{_usd(c["mean_ae"])}</td>'
                        f'<td class="r">{_usd(c["median_ae"])}</td></tr>' for c in s["compare"])
                    + '</table></div><p class="note">Built-in sub-agents spend the lead\'s own quota; ccx sub-agents spend '
                      'the other tool\'s quota. Compare like with like: similar tasks, same period.</p></div>')
    quota_html = ""
    if s["quota"]:
        quota_html = ('<div class="card"><h2>Quota windows (latest reading)</h2><table class="tbl"><tr><th>agent</th>'
                      '<th>window</th><th class="r">used</th></tr>' + "".join(
                          f'<tr><td>{_esc(q["agent"])}</td><td>{_esc(q["window"])} ({_esc(q.get("window_minutes") or "?")} min)'
                          f'</td><td class="r">{q["used_percent"]:.0f}%</td></tr>' for q in s["quota"]) + "</table></div>")
    lead_note = ("" if s["lead_seen"] else
                 '<p class="note">Lead-side usage not read (run with transcripts available to include it).</p>')
    n = s.get("codex_compressed_unread")
    if n:
        from . import rolloutcache
        missed = "could not be read in full" if rolloutcache.available() else "were not read"
        lead_note += (f'<p class="note">{n:,} compressed Codex session file(s) (.jsonl.zst) in this window {missed}: '
                      "lead and built-in sub-agent usage and quota readings may be missing here.</p>")
    if n := s.get("codex_format_unread"):
        lead_note += (f'<p class="note">{n:,} Codex session file(s) in this window record {UNKNOWN_FORM} (a newer Codex?): '
                      "lead and built-in sub-agent usage is missing here.</p>")
    if n := s.get("ledger_rows_left_out"):
        lead_note += (f'<p class="note">{n:,} run(s) in the ledger lack something every run has (its agent, tokens, id or date): '
                      "they are not counted here, so runs and spend may be higher.</p>")
    if n := s.get("ledger_lines_damaged"):
        lead_note += f'<p class="note">{n:,} damaged line(s) of the ledger cannot be read and are not counted here.</p>'
    for x in s.get("lead_not_read") or []:      # a tool whose reader failed: its lead usage is left out (#1199)
        lead_note += (f'<p class="note">{_esc(x["agent"])} lead usage could not be read ({_esc(x["why"])}): '
                      "it is left out here.</p>")
    basis = ("quota units are a configured token proxy, not remaining subscription quota; secondary amounts are "
             "API-equivalent USD (AE$)" if subscription else
             "amounts are API-equivalent USD (AE$), not your subscription bill")
    day_title = "Quota units per day, by who spent them" if subscription else "Spend per day, by who spent it"
    empty_run = '<tr><td colspan="8">No runs yet.</td></tr>' if subscription else '<tr><td colspan="7">No runs yet.</td></tr>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ccx Usage Dashboard</title>
<style>{CSS}</style></head><body><div class="viz-root"><div class="wrap">
<h1>Token and quota usage</h1><p class="sub">Claude Code ⇄ Codex ⇄ DeepSeek via ccx · generated {s['generated']} ·
last {s['days']} days · {basis}</p>
<div class="tiles">{tiles_html}</div>
<div class="card"><h2>{day_title}</h2><div class="legend">{legend1}</div><div class="chart">{_daily_chart(days, subscription, keys)}</div>
<details><summary>Table view</summary><div class="scroll"><table class="tbl"><tr><th>day</th>
{''.join(f'<th class="r">{_esc(_label(keys[i]))}</th>' for i in shown)}</tr>{day_rows}</table></div></details>{lead_note}</div>
<div class="card"><h2>Tokens by type</h2><div class="legend">{legend2}</div><div class="chart">{_bucket_chart(s['streams'])}</div>
<details open><summary>Table view</summary><div class="scroll"><table class="tbl"><tr><th>stream</th>
{''.join(f'<th class="r">{_esc(n)}</th>' for _, n in BUCKETS)}{quota_head}<th class="r">AE$</th></tr>{stream_rows}</table></div></details>
<p class="note">Cache reads bill at about 0.1× input; Claude's headless start-up is written to a 1-hour cache (2× input) on
first use, so delegations close together are cheaper.</p></div>
{ab_html}{cmp_html}{quota_html}{accuracy.card_html(s.get('accuracy'))}
<div class="card"><h2>Delegated runs</h2><div class="scroll"><table class="tbl"><tr><th>day</th><th>task</th><th>who</th>
<th>model → escalation</th><th>result</th><th class="r">tokens</th>{quota_head}<th class="r">AE$</th>{role_head}</tr>
{run_rows or empty_run}</table></div>
<p class="note">What each run cost. No per-run saving is shown: a saving is only reported once `ccx trial` has
measured one (measured totals so far were about even, docs/measured.md).</p></div>
</div></div><div id="tip" role="tooltip"></div><script>{JS}</script></body></html>"""


@once
def write(p: Paths, days: int = 30, out: Path | None = None, include_lead: bool = True,
          include_evals: bool = False) -> dict:
    s = summarize(p, {**collect(p, days, include_lead, compressed=True), "include_evals": include_evals},
                  compressed=True)          # #904: `ccx report` also reads compressed Codex sessions
    out = out or p.state / "report" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(s), encoding="utf-8")
    s = output_summary(s)
    atomic_json(out.parent / "summary.json", s)
    result = {"report": str(out), "summary": str(out.parent / "summary.json"), "totals": s["totals"]}
    if "billing" in s:
        result["billing"] = s["billing"]
    for key in ("relay",         # #524: only when a relay was launched in the window
                "codex_compressed_unread",           # #904: only when there are such files
                "codex_format_unread",               # #1564: the same
                "ledger_rows_left_out",              # #1895: only when a run's row lacks something
                "ledger_lines_damaged",              # the same: only when a line of the ledger cannot be read
                "lead_not_read"):                    # #1199: only when a tool's reader failed
        if key in s:
            result[key] = s[key]
    return result


PUBLISHED = ("usage/index.html", "usage/summary.json")
_PUBLISH_SUBJECT = "usage report "


def publish(p: Paths, report: Path, summary: Path) -> dict:
    """Copy the dashboard into the user's private usage repo (report.publish_dir) and commit + push those two files.
    Only numbers, run ids and labels are published — never prompts or file contents. Whatever else waits in that repo,
    staged or committed, is not ccx's to send: then nothing is written there, and the error says what it is."""
    target = (load_config(p).get("report") or {}).get("publish_dir") or ""
    if not target:
        raise ValueError("set the target first: ccx config set report.publish_dir <local clone of your private repo>")
    repo = Path(target).expanduser()
    if not (repo / ".git").exists():
        raise ValueError(f"{repo} is not a git clone")

    def run(*a) -> subprocess.CompletedProcess:
        return subprocess.run([git_exe(repo), *a], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL)

    def git(*a) -> str:
        if (r := run(*a)).returncode:
            raise ValueError(f"nothing was published: `git {a[0]}` failed in {repo}: {_said(r)}")
        return r.stdout.strip()

    branch = run("symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    remote, remote_branch = (run("config", "--get", f"branch.{branch}.{x}").stdout.strip() for x in ("remote", "merge"))
    if not (branch and remote and remote_branch):
        raise ValueError(f"nothing was published: {repo} is not on a branch that has one to push to; run `git push -u` there once")

    def waiting() -> bool:
        """Whether a commit of ccx's own waits for a push. ValueError when one of somebody else does."""
        if run("rev-parse", "-q", "--verify", "HEAD").returncode:             # a new repo: no commit yet
            return False
        pushed = run("rev-parse", "-q", "--verify", "@{upstream}").stdout.strip()
        log = ("-c", "log.showSignature=false", "log", "--no-color", *([f"^{pushed}"] if pushed else []), "HEAD")
        subjects = git(*log, "--format=%s").split("\n")
        files = set(git(*log, "-m", "--name-only", "--format=").split("\n")) - {""}
        subjects = subjects if subjects != [""] else []
        if not all(x.startswith(_PUBLISH_SUBJECT) for x in subjects) or files - set(PUBLISHED):
            raise ValueError(f"nothing was published: {repo} has commits that are not pushed yet and are not usage reports; "
                             "push them yourself first, or take them back")
        return bool(subjects)

    waiting()
    if other := set(git("diff", "--cached", "--name-only").split("\n")) - {"", *PUBLISHED}:
        raise ValueError(f"nothing was published: {repo} has other files staged ({', '.join(sorted(other)[:3])}); commit or "
                         "unstage them first")
    checked = _private(git("remote", "get-url", "--push", "--all", remote).splitlines())
    (repo / "usage").mkdir(parents=True, exist_ok=True)
    for source, name in zip((report, summary), PUBLISHED):
        shutil.copy2(source, repo / name)
    git("add", "--", *PUBLISHED)
    committed = bool(git("diff", "--cached", "--name-only", "--", *PUBLISHED))
    if committed:
        git("commit", "-m", f"{_PUBLISH_SUBJECT}{time.strftime('%Y-%m-%d %H:%M')}", "--", *PUBLISHED)
    out = {"published": str(repo / "usage"), "committed": committed, "pushed": False, "private": checked}
    if waiting():                         # looked at again: a hook of that repo may have put more into the commit
        r = run("push", "--no-follow-tags", "--recurse-submodules=no", remote, f"HEAD:{remote_branch}")
        out.update({"pushed": True} if r.returncode == 0 else {"push_error": _said(r)})
    return out


def _said(r: subprocess.CompletedProcess) -> str:
    from .transcript import COMMAND_SECRETS, redact
    return redact(r.stderr or r.stdout or f"exit {r.returncode}", *COMMAND_SECRETS).strip()[-300:]


def _private(urls: list[str]) -> str:
    """Asks GitHub about each address a push goes to; ValueError unless it says PRIVATE."""
    from .ghpriv import check_private
    asked = [m[1] for u in urls if (m := re.search(r"github\.com(?::\d+)?[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$", u, re.I))]
    for name in asked:
        check_private(name, "report.publish_dir", "ccx report --publish")
    return "yes" if len(asked) == len(urls) else "not checked: ccx can only ask GitHub"
