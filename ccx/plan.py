"""Which rungs a run tries, in order: the plan from tier or route, budget and provider checks, unusable
models swapped out, and the first rung on another vendor after a quota stop (from delegate.py)."""
from __future__ import annotations

import functools
import sys
from typing import TYPE_CHECKING

from . import beside, daymoney, learn, ledger, modeltable, pictures
from .config import Paths, next_tier, provider_env, provider_of
from .tiermodels import tier_spec
from .rungs import split_rung, split_spec

if TYPE_CHECKING:
    from .request import Request

def other(agent: str, cfg: dict | None = None) -> str | None:
    """Quota fallback target when nothing better is known: an installed agent of another vendor, official first
    (ccx/agents). With a difficulty, _fallback_plan lets routing choose among all of them by total cost. None when
    no other one is installed: a tool that is not there is never named (#1199 step 4)."""
    from .agents import others
    got = others(agent, cfg)
    return got[0] if got else None


def quota_routing(cfg: dict) -> bool:
    return str((cfg.get("quota") or {}).get("routing", "on")).lower() not in ("off", "false", "0")


def auto_quota_agents(cfg: dict, agents: list[str]) -> list[str]:
    """Quota pressure cannot opt into another CLI; ready provider candidates were authorised by cash_ready."""
    from .config import AGENTS
    if not quota_routing(cfg):
        return agents
    return [ag for ag in agents if ag in AGENTS or ag in (cfg.get("providers") or {})]


def quota_candidates(p: Paths, cfg: dict, agents: list[str], given: dict | None = None) -> dict:
    """Stable partition: tight subscriptions last; unknown readings remain eligible, explicitly labelled.
    Filtering the first group before the cost pick prevents a cheap but exhausted subscription winning again."""
    from . import available, overflow, quota
    from .agents import readiness, require_ready
    agents = list(dict.fromkeys(agents))
    states = readiness(p, cfg, agents) if require_ready(cfg) else {}
    broken = {ag for ag, state in states.items() if state.get("broken")}        # by its self-check (ccx/selfcheck.py)
    ready_agents = [ag for ag in agents if states.get(ag, {}).get("installed") and
                    states[ag]["logged_in"] is not False and ag not in broken]
    unready = {ag: state["why"] for ag, state in states.items()
               if not state["installed"] or state["logged_in"] is False or ag in broken}
    unknown = {ag: state["why"] for ag, state in states.items()
               if state["installed"] and state["logged_in"] is None and ag not in broken}
    why = "; ".join([*unready.values(), *unknown.values()])
    if states and not ready_agents:
        why += "; all candidates lack readiness evidence; retaining the existing fallback order"
        why += "; " + "; ".join(f"no login evidence for {ag}, trying anyway" for ag in agents if ag not in broken)
    # Only stable three-state evidence is public; cache timestamps, paths and sources stay internal.
    public_states = {ag: {"state": "broken" if ag in broken else "ready" if state["ready"] else
                         "not_logged_in" if state["logged_in"] is False else "unknown", "why": state["why"]}
                     for ag, state in states.items()}
    readiness_info = {"readiness": public_states, "unready": unready, "unknown": unknown,
                      "all_unready": bool(states) and not ready_agents,
                      "why": why} if states else {}
    # Ready and Unknown share the original priority: missing files may mean a keychain/env login.
    # Only explicit negative signals are demoted; routing keeps the existing order if every signal is negative.
    # A quota stop's switch to another tool does not: it skips the ones known to be logged out and says so when
    # that leaves none (_switch_candidates, no_switch_reason; #1199 step 4).
    eligible_agents = ready_agents or agents
    agents = eligible_agents + [ag for ag in agents if ag not in eligible_agents]
    # nearly used up, and then for real money: never picked, whatever quota.routing says, unless the person agreed
    over = {ag: got for ag in agents if (got := available.over_plan(p, cfg, ag))}
    held = {ag for ag, (paid, _, _) in over.items() if overflow.held(paid)}
    if not quota_routing(cfg):
        return {"candidates": agents, "eligible": [ag for ag in eligible_agents if ag not in held] or eligible_agents,
                "tight": {}, "all_tight": False, **readiness_info}
    pr = quota.pressure(p, given)
    tight = {}
    for ag in agents:
        wins = pr["pace"].get(ag) or {}
        if ag in (given or {}):
            wins = {"given": {"used": given[ag], "projected": given[ag]}}
        hit = [w for w in wins.values() if w.get("used") is not None and
               quota.is_tight(w, quota.avoid_above(cfg))]
        if hit:
            tight[ag] = {"used": max(w["used"] for w in hit),
                         "projected_at_reset": max(w.get("projected", w["used"]) for w in hit),
                         "resets_at": max((w.get("resets_at") or 0 for w in hit), default=0) or None}
    for ag, (_, _, w) in over.items():         # also of a tool whose quota only its own program says
        tight.setdefault(ag, {"used": w["used"], "projected_at_reset": w["projected"], "resets_at": w["resets_at"]})
    room = [ag for ag in eligible_agents if ag not in tight]
    if not room:
        # No ready subscription has room: missing login evidence must not discard a healthy fallback.
        room = [ag for ag in agents if ag not in tight and ag not in broken]
        if room and readiness_info:
            readiness_info["why"] += "; " + "; ".join(
                f"no login evidence for {ag}, trying anyway" for ag in room if ag in unready)
    room = room or [ag for ag in eligible_agents if ag in over and ag not in held and ag not in broken]     # the person said it may go on
    out = {"candidates": sorted(agents, key=lambda ag: (bool(ready_agents) and ag not in ready_agents, ag in tight)),
           "eligible": room, "tight": tight, "all_tight": bool(eligible_agents) and not room,
           **readiness_info}
    if tight:
        why = "; ".join(f"{ag} quota {w['used']:.0%}, projected {w['projected_at_reset']:.0%}"
                        for ag, w in tight.items())
        if room:
            out["message"] = f"{why}; prefer {', '.join(room)}"
        else:
            resets = [w["resets_at"] for w in tight.values() if w["resets_at"]]
            reset = min(resets) if resets else None
            out["resets_at"] = reset
            out["message"] = f"{why}; all quotas tight: do it yourself or wait until {quota.reset_text(reset)}"
    if ready_agents and unready:
        out["message"] = "; ".join(filter(None, (out.get("message"), readiness_info["why"])))
    return out


def _provider_envs(cfg: dict, plan: list[dict]) -> dict:
    """agent -> (cli, env) for every provider agent in the plan. A missing key fails the run up front when the
    first rung needs it; later rungs that need it are simply not reached (their entry is left out)."""
    out = {}
    for k, spec in enumerate(plan):
        ag = spec["agent"]
        if ag in out or not provider_of(cfg, ag):
            continue
        try:
            out[ag] = provider_env(cfg, ag)
        except ValueError:
            if k == 0:
                raise
            plan[k:] = [x for x in plan[k:] if x["agent"] != ag]
    return out


class NoRungLeft(ValueError):
    """Every rung of the plan was taken out before anything started (today's budget; the reviewer in a fix round).
    `resets_at`: when the first of the plans that are nearly used up is full again, where a tool said so."""
    resets_at: float | None = None


class DayUsedUp(NoRungLeft):
    """One of them only for today: its account has no money left until tomorrow."""


def _within_budget(p: Paths, cfg: dict, plan: list[dict]) -> list[dict]:
    """Drop pay-per-token rungs once today's money for them is used up (ccx/daymoney.py), and rungs whose model has
    no price: ccx could not count what they spend, so the cap could not hold. And the rungs of a subscription that
    is nearly used up and would then go on for money (available.why_not_paid)."""
    from . import available
    keep, why, today, past = [], "", False, {}
    for spec in plan:
        ag = spec["agent"]
        try:
            held = daymoney.limits(cfg, ag)
        except ValueError as e:                    # its limit is written wrong: the others may work
            why = why or str(e)
            continue
        if not held:
            if (key := (ag, spec["model"])) not in past:
                past[key] = available.why_not_paid(p, cfg, *key)
            why = why or past[key]
            if past[key]:
                spec["past_plan"] = True           # for plan_changes
            else:
                keep.append(spec)
        elif learn.price_usd(p, ag, spec["model"], {"output_tokens": 1}) is None:
            why = why or (f"{ag}: no price for model {spec['model']!r}, so its daily_usd cap can't be kept; add "
                          f"prices.\"{spec['model']}\" = {{ input = .., cached = .., output = .. }} (USD per 1M tokens) "
                          f"to [{'providers' if provider_of(cfg, ag) else 'pay_per_token'}.{ag}] in your tiers.toml"
                          + (", and name that model with --model" if spec["model"] == "default" else ""))
        elif spec["model"] in modeltable.in_use(p).get(ag, {}).values() and not modeltable.followed(p):
            why = why or (f"{ag}: the routing table in use has the old model's price for {spec['model']!r}, so its "
                          f"daily_usd cap can't be kept: {modeltable.NOT_FOLLOWED}")
        elif used_up := daymoney.left(p, cfg, ag)[1]:
            today = True
            why = why or used_up + ("" if daymoney.TILL_READ in used_up else "; raise it, wait until tomorrow, or pick another agent")
        else:
            keep.append(spec)
    if not keep:
        no = (DayUsedUp if today else NoRungLeft)(why)
        no.resets_at = min((h[2]["resets_at"] for key, said in past.items() if said and (h := available.paid_hold(p, cfg, *key))
                            and h[2]["resets_at"]), default=None)
        raise no
    return keep


def _rung_spec(rung: str) -> dict:
    agent, model, effort = split_rung(rung)       # #1223: a model name may hold ':'
    return {"agent": agent, "model": model, "effort": effort, "lean": effort == "low", "rung": rung}


def careful(req: Request, p: Paths, cfg: dict, plan: list[dict]) -> list[dict]:
    """`plan` with no `routine` rung (a low effort whose ability is only guessed) for a review and for work at
    `--risk critical`: its model runs at its next effort instead, whichever step put it there. What the request names
    stays: `--effort`, a role or `[review]` that writes one, a preset."""
    route, own = req.route or {}, req.caller in ("ccx-review", "ccx-test-review")          # ccx's own review run
    review = own or (req.label or "").startswith("review:") or route.get("role") == "review"
    if req.pinned or not (review or req.risk == "critical" or route.get("careful")):
        return plan
    named = (req.model, req.effort)          # a role can write an effort and leave the model to ccx
    if own:                                  # its model and effort are named only where [review] writes them
        rc = cfg.get("review") or {} if req.caller == "ccx-test-review" else {}
        rung = f"{req.to}:{req.model}:{req.effort}"
        if not (modeltable.in_review(p, cfg, rung) or req.effort == rc.get("tests_effort")
                or rung == rc.get("tests_model")):
            named = None
    out, raised = [], set()
    for x in plan:
        effort = x["effort"]
        if named is None or effort != named[1] or named[0] not in (None, x["model"]):
            effort = learn.not_routine(p, x["agent"], x["model"], effort, functools.partial(skill_failed, req))
        if effort != x["effort"]:
            x = {**x, **_rung_spec(f"{x['agent']}:{x['model']}:{effort}"), "careful_from": x["rung"]}
            raised.add(x["rung"])
        if x["rung"] not in raised or x["rung"] not in [o["rung"] for o in out]:
            out.append(x)
    if len(out) < len(plan):                 # two became one: the climb goes on above it
        out += [_rung_spec(r) for r in _ladder(req, p, out[-1]["rung"], len(plan) - len(out))]
    return out


def _ladder(req: Request, p: Paths, rung: str, n: int) -> list[str]:
    """`learn.ladder_after`, or no escalation path when the installed skill breaks or is not there (`skill_failed`)."""
    try:
        return learn.ladder_after(p, rung, n)
    except (learn.SkillError, OSError) as e:
        skill_failed(req, e)
        return []


def _plan(req: Request, p: Paths, cfg: dict, max_esc: int) -> list[dict]:
    """Ordered list of rung specs: first attempt, then the escalation path."""
    if req.model:
        effort = req.effort or "medium"
        rung = f"{req.to}:{req.model}:{effort}"
        if req.pinned:      # #917: one rung, the name as given (splitting the text would cut a model that holds ':')
            return [{"agent": req.to, "model": req.model, "effort": effort, "lean": effort == "low", "rung": rung}]
        ladder = list((req.route or {}).get("ladder") or [])
        if rung in ladder:                            # a run that goes on with the model an earlier one climbed to: up from there
            ladder = ladder[ladder.index(rung) + 1:]
        elif (req.route or {}).get("rung") not in (None, rung):        # it climbed past that ladder: what is in it is weaker
            ladder = []
        if not ladder and not (req.route or {}).get("role_fixed_model"):
            ladder = _ladder(req, p, rung, max_esc)
        nxt = learn.escalates_to(p, req.to)           # e.g. a DeepSeek ladder continues on Claude
        # the first rung is the user's own model and effort as given, not text cut again (`--effort a:b` would move
        # a part of the effort into the model, #1223)
        first = {"agent": req.to, "model": req.model, "effort": effort, "lean": effort == "low", "rung": rung}
        return _strict_start(req, p, cfg, [first] + [_rung_spec(r) for r in ladder[:max_esc]
                                     if r.split(":", 1)[0] in (req.to, nxt)])
    out, tier = [], req.tier
    while tier and len(out) <= max_esc:
        if not cfg["tiers"].get(tier, {}).get(req.to):
            break
        spec = tier_spec(cfg, tier, req.to)
        effort = (req.effort if not out and (req.route or {}).get("role") and req.effort
                  else spec["effort"])
        out.append({"agent": req.to, "model": spec["model"], "effort": effort,
                    "lean": bool(spec.get("lean", False)), "tier": tier,
                    "rung": f"{req.to}:{spec['model']}:{effort}"})
        tier = next_tier(tier)
    if not out:
        from .agents import model_hint, own_model
        own = own_model(req.to)
        if own:        # one rung: there is no stronger one to climb to when the account picks the model
            if req.effort and (req.route or {}).get("role"):       # as above for a tier row
                own["effort"] = req.effort
            return [{"agent": req.to, **own, "lean": False, "rung": f"{req.to}:{own['model']}:{own['effort']}"}]
        raise ValueError(f"tier {req.tier} has no {req.to} model configured{model_hint(req.to)}")
    return _strict_start(req, p, cfg, out)


def _strict_start(req: Request, p: Paths, cfg: dict, out: list[dict]) -> list[dict]:
    """Opt-in floor: skip the configured T1 rung (or Luna low), never lower a stronger start.

    Interface rule is deliberately lexical, not a claim of semantic understanding.
    """
    import re
    from .small_tasks import enabled
    if req.pinned or not enabled(cfg, "strict_escalate"):
        return out
    strict = bool(re.search(r"strict[ -]+interface|exact[ -]+(?:signature|output|match)|"
                            r"must\s+(?:return|raise|accept|match)|严格接口|精确匹配|必须返回", req.brief, re.I))
    unchecked = req.mode == "write" and not req.check
    if not (strict or unchecked):
        return out
    first = out[0]
    cheap = (cfg.get("tiers", {}).get("T1", {}).get(first["agent"]) or {})
    if not ((first["model"], first["effort"]) == (cheap.get("model"), cheap.get("effort"))
            or (first["model"] in ("gpt-6-luna", modeltable.in_use(p).get(first["agent"], {}).get("gpt-6-luna"))
                and first["effort"] == "low")):
        return out
    stronger = out[1:]
    if not stronger:
        if ladder := _ladder(req, p, first["rung"], 1):          # none: the configured T2 floor still applies
            stronger = [_rung_spec(ladder[0])]
        else:
            spec = tier_spec(cfg, "T2", first["agent"])
            stronger = [_rung_spec(f"{first['agent']}:{spec['model']}:{spec['effort']}")]
    if stronger[0]["rung"] == first["rung"]:
        raise ValueError("strict_escalate: no stronger starting rung is available")
    if req.route is None:
        req.route = {}
    req.route["strict_escalate"] = {"from": first["rung"], "to": stronger[0]["rung"],
                                    "unchecked_write": unchecked, "strict_interface": strict}
    # a marker only (#379): the rung routing chose before this floor, for planned_first_rung and the reasons
    return [{**stronger[0], "raised_from": first["rung"]}, *stronger[1:]]


COLD_START_TIERS = ("T1", "T2", "T3", "T4")


FIXED_FLAGS = ("to", "model", "effort", "tier", "provider")


def _effort_counts(d: dict) -> bool:
    """--effort alone is ignored (EFFORT_ALONE_NOTE: the route picks model and effort), so it fixes nothing then."""
    return bool(d.get("model") or d.get("provider"))


def fixed_by_user(spec: dict) -> list[str]:
    """What the person or a role table fixed for this pick (#426): --to/--model/--tier/--provider, --effort together
    with --model or --provider, a role (any role, even auto:auto:auto). Automatic selection (the cold-start table)
    then changes none of it."""
    out = [f"--{k} {spec[k]}" for k in FIXED_FLAGS
           if spec.get(k) and spec.get(k) != "auto" and (k != "effort" or _effort_counts(spec))]
    if spec.get("role"):
        out.append(f"role {spec['role']}")
    return out


def user_fixed_text(route: dict | None, given: dict | None) -> str | None:
    """The rung reasons' line for a pick the person fixed (#426), or None. Names flags and the role only: a role's
    source may be a path with a user name in it, so it is left out. `given` comes from `ccx run`; a run without it
    (batch, queue) falls back to what the cold-start table recorded when it stepped aside (only while it is on)."""
    route, given = route or {}, given or {}
    items = [f"--{k} {given[k]}" for k in FIXED_FLAGS if given.get(k) and (k != "effort" or _effort_counts(given))]
    if route.get("role"):
        items.append(f"role {route['role']}")
    cs = route.get("cold_start") or {}
    if not items and not cs.get("applied") and str(cs.get("why", "")).startswith("user-fixed: "):
        items = [cs["why"][len("user-fixed: "):]]
    if not items:
        return None
    return f"user-fixed / 用户固定: {', '.join(items)}; automatic selection keeps them as given"


def tier_for_difficulty(cfg: dict, kind: str, b: float) -> str | None:
    """The tier difficulty `b` maps to by the [cold_start] bands (the table for `kind`, else `default`): the first of
    T1..T3 whose bound `b` does not pass, else T4. None when there is no such table. Only reads the table; whether
    routing.cold_start is switched on is for the caller (#426 uses it for the first rung, #1235 for an agent the price
    table has no rows for, where nothing else maps a difficulty to a tier)."""
    table = cfg.get("cold_start") or {}
    bands = table.get(kind) if isinstance(table.get(kind), dict) else table.get("default")
    if not isinstance(bands, dict):
        return None
    tier = COLD_START_TIERS[-1]
    for t in COLD_START_TIERS:
        try:
            if t in bands and float(b) <= float(bands[t]):
                tier = t
                break
        except (TypeError, ValueError):
            continue                                  # a bad hand-edited bound is skipped, not fatal
    return tier


def cold_start(p: Paths, cfg: dict, spec: dict, route: dict, pk: dict, agents: list[str],
               max_esc: int = 1) -> dict | None:
    """Experimental, off unless routing.cold_start is on (#426). When task-routing has no learned outcome yet of this
    kind of work for any candidate vendor (#437; its pick is then priors only), the first rung's tier comes from the
    [cold_start] table: by the kind of work and difficulty b, at most bound -> tier. The table names tiers, never a vendor: the vendor stays
    task-routing's pick, its model and effort for that tier come from [tiers]. A person's or role's fixed choice is
    left alone. Returns the replacement {rung, agent, model, effort, ladder, tier, ...}, or None (pick unchanged);
    when on and not applied, route["cold_start"] says why."""
    from .small_tasks import enabled
    if not enabled(cfg, "cold_start") or route.get("b") is None:
        return None
    fixed = fixed_by_user(spec)
    if fixed:
        route["cold_start"] = {"applied": False, "why": f"user-fixed: {', '.join(fixed)}"}
        return None
    try:
        state = learn.module(p, "routing").load_state() or {}
    except Exception:  # noqa: BLE001 — no routing skill / unreadable state: leave the pick as it is
        return None
    counts = state.get("counts") or {}
    kind = learn.task_kind(spec.get("mode"), spec.get("kind"))
    names = ", ".join(agents)
    # agents = the candidates task-routing chose among, after quota / readiness filtering: a vendor filtered out this
    # time is not counted, so its history does not make this pick warm. #437: judged per kind of work; runs the state
    # recorded with no kind (before #437) count as history, so an old state file is never taken for "cold"
    hist = learn.kind_history(state, agents, kind)
    if hist is None:      # defensive only: task_kind never returns None today; then per vendor, as #426 shipped it
        seen = sum(int(n or 0) for rung, n in counts.items() if str(rung).split(":", 1)[0] in agents)
        if seen:
            route["cold_start"] = {"applied": False,
                                   "why": f"{seen} learned outcome(s) for {names}: task-routing's pick"}
            return None
        cold_why, by_kind = f"no learned outcome for {names}", {}
    else:
        by_kind = {"by_kind": kind}
        if hist["kind"] or hist["unknown"]:
            parts = ([f"{hist['kind']} learned outcome(s) of kind {kind}"] if hist["kind"] else []) + \
                    ([f"{hist['unknown']} learned outcome(s) with no recorded kind"] if hist["unknown"] else [])
            route["cold_start"] = {"applied": False, **by_kind,
                                   "why": f"judged by kind {kind}: {' + '.join(parts)} for {names}: "
                                          f"task-routing's pick"}
            return None
        cold_why = (f"judged by kind {kind}: no learned outcome of kind {kind} for {names}"
                    + (f" ({hist['other']} of other kinds)" if hist["other"] else ""))
    b = float(route["b"])
    tier = tier_for_difficulty(cfg, kind, b)
    if tier is None:
        route["cold_start"] = {"applied": False, "why": f"no [cold_start] table for {kind} or default"}
        return None
    agent = pk["agent"]
    if not (cfg.get("tiers") or {}).get(tier, {}).get(agent):
        route["cold_start"] = {"applied": False, "why": f"no tiers.{tier}.{agent} configured: task-routing's pick"}
        return None
    ts = tier_spec(cfg, tier, agent)
    ladder, nxt = [], next_tier(tier)
    while nxt and len(ladder) < max_esc and cfg["tiers"].get(nxt, {}).get(agent):
        s = tier_spec(cfg, nxt, agent)
        rung = f"{agent}:{s['model']}:{s['effort']}"
        if rung not in ladder:
            ladder.append(rung)
        nxt = next_tier(nxt)
    rung = f"{agent}:{ts['model']}:{ts['effort']}"
    route["cold_start"] = {"applied": True, "kind": kind, "b": b, "tier": tier, "from": pk["rung"], **by_kind,
                           "why": cold_why}
    return {"rung": rung, "agent": agent, "model": ts["model"], "effort": ts["effort"],
            "ladder": [r for r in ladder if r != rung], "tier": tier}


def pick_reasons(route: dict | None, kw: dict, caller: str, given: dict | None) -> dict:
    """Why this vendor, model and effort (#379), from the signals the pick actually used: what the person named
    (given: --to/--model/--effort/--tier/--provider), the role table, task-routing's difficulty, learned pass rate and
    candidates, the tier table or keywords, quota and readiness. Text only: it changes no choice."""
    route, given = route or {}, given or {}
    src = str(route.get("source") or "")
    agent, model, effort, tier = kw.get("to"), kw.get("model"), kw.get("effort"), kw.get("tier") or route.get("tier")
    role = route.get("role")
    flags = set(route.get("explicit_flags") or [])
    ranked = route.get("quota_routing") or {}
    quota = route.get("quota_note") or ""
    if src.startswith("provider:"):
        why_agent = f"--provider {src.split(':', 1)[1]}"
    elif role and "--to" not in flags and not given.get("to"):
        why_agent = (f"role {role}: {route['role_fallback']}" if route.get("role_fallback")
                     else f"role {role} ({_role_where(route.get('role_source'))} role table)")
    elif given.get("to"):
        why_agent = f"--to {given['to']} (named)"
    elif src == "explicit":
        why_agent = f"vendor of --model {model}"
    elif src == "task-routing":
        cands = ", ".join(ranked.get("eligible") or []) or agent
        b, pr = route.get("b"), route.get("p")
        why_agent = (f"task-routing (tradeoff {route.get('tradeoff', 'save')}) among {cands}"
                     + (f": difficulty b={b:.2f}" if isinstance(b, (int, float)) else "")
                     + (f", learned pass rate p={pr:.2f}" if isinstance(pr, (int, float)) else ""))
    else:
        # the rule of pickable._target, stated as the code has it; then the swap resolve() makes when that
        # target's quota is tight or it is known not logged in (the first eligible candidate instead)
        from .pickable import _target
        default = _target("auto", caller)
        why_agent = f"--to auto: codex unless the caller is codex, then claude (caller {caller}: {default})"
        if agent and agent != default:
            if default in (ranked.get("tight") or {}):
                why = "quota tight" + (f" ({quota})" if quota else "")
            elif default in (ranked.get("unready") or {}):
                why = f"not logged in ({ranked['unready'][default]})"
            else:
                why = "not eligible"
            if (ranked.get("readiness") or {}).get(default, {}).get("state") == "broken":
                why = ranked["unready"][default]
            why_agent += f"; {default} skipped: {why}; first eligible: {agent}"
    if quota and src == "task-routing":
        why_agent += f"; quota: {quota}"
    b = route.get("b")
    tier_src = (("difficulty b=%g through the [cold_start] bands (task-routing has no price rows for the agent; route.unrated says "
                 "when the nearest tier with a usable model was taken instead)") % b
                if route.get("unrated") and src == "tier" and not given.get("tier") and isinstance(b, (int, float))
                else "--tier" if given.get("tier") or src == "tier" else
                "keywords: " + "; ".join((route.get("why") or {}).get("reasons") or ["none matched"])
                if isinstance(route.get("why"), dict) and "reasons" in route["why"] else "keywords")
    if given.get("model"):
        why_model = "--model (named)"
    elif src.startswith("provider:"):
        why_model = "the provider's last listed model"
    elif route.get("role_fixed_model"):
        why_model = f"role {role} fixes the model"
    elif src == "task-routing" and (route.get("cold_start") or {}).get("applied"):
        cs = route["cold_start"]
        why_model = (f"cold-start table (experimental): {cs['why']}; kind {cs['kind']}, b={cs['b']:.2f} -> "
                     f"{cs['tier']}, tiers.{cs['tier']}.{agent} in tiers.toml (task-routing had {cs['from']})")
    elif src == "task-routing":
        why_model = f"task-routing pick (tradeoff {route.get('tradeoff', 'save')})"
    elif tier:
        from .agents import own_model
        why_model = (f"tiers.{tier}.{agent} in tiers.toml (tier {tier} from {tier_src})"
                     + ("; the account's own model when it has no row there" if own_model(agent) else ""))
    else:
        why_model = "routing"
    if given.get("effort"):
        why_effort = "--effort (named)"
    elif route.get("role_effort_reason"):
        why_effort = str(route["role_effort_reason"])
    elif src == "explicit":
        why_effort = f"default ({effort}) when --effort is not given"
    elif src.startswith("provider:"):
        why_effort = f"provider default ({effort})"
    elif src == "task-routing" and (route.get("cold_start") or {}).get("applied"):
        why_effort = f"cold-start table (experimental): tiers.{route['cold_start']['tier']}.{agent} in tiers.toml"
    elif src == "task-routing":
        why_effort = "task-routing pick"
    elif tier:
        why_effort = f"tiers.{tier}.{agent} in tiers.toml"
    else:
        why_effort = "routing"
    return {"agent": why_agent, "model": why_model, "effort": why_effort}


def _role_where(source) -> str:
    """Where a role came from, without a path (paths carry user names): project, global, or the word given."""
    import re
    s = str(source or "")
    parts = [x for x in re.split(r"[\\/]", s) if x]
    if len(parts) < 2:
        return s or "global"
    return "project" if parts[-2] == ".ccx" else "global"


def plan_changes(planned: str, plan: list[dict], cheap: bool, routed: dict | None = None,
                 before_budget: list[dict] | None = None) -> list[str]:
    """What moved the first rung between routing's pick and the start (#379): the strict floor, cheap-first dispatch,
    a model this account lacks, the daily budget or a plan that is nearly used up (before_budget: the rungs before that
    check). Text only."""
    out = []
    routed = routed or {}
    pre = (before_budget or plan or [{}])[0]
    first = plan[0] if plan else {}
    if routed.get("raised_from"):
        out.append(f"strict_escalate: {routed['raised_from']} -> {routed['rung']}")
    if cheap and pre.get("rung") != routed.get("rung"):
        out.append(f"cheap-first dispatch: starts on {pre.get('rung')}, then the planned rungs")
    if pre.get("substituted_for"):
        out.append(f"model not available on this account: {pre['substituted_for']} -> {pre['rung']}")
    if pre.get("careful_from"):
        out.append(f"a review or critical work, never an effort whose ability is only guessed: {pre['careful_from']} "
                   f"-> {pre['rung']}")
    if first.get("rung") and pre.get("rung") and first["rung"] != pre["rung"]:
        out.append(f"{'paid use past the plan' if pre.get('past_plan') else 'daily budget'}: {pre['rung']} skipped, starts on {first['rung']}")
    return out


def reasons_text(why: dict) -> str:
    """One plain line of the reasons (a person's terminal, a dry-run's tail)."""
    head = why.get("first_rung") or why.get("planned_first_rung") or "?"
    text = f"{head}: vendor {why.get('agent')}; model {why.get('model')}; effort {why.get('effort')}"
    if why.get("changes"):
        text += "; changed: " + "; ".join(why["changes"])
    return text


def not_listed(req: Request, cfg: dict, spec: dict, step: str) -> bool:
    """security.allowed_models (#1059): True when `spec`'s model is not in the list. Then the reason is left on
    req.allowlist_note["stopped"] (the caller writes it into the run record); the step is the caller's to name."""
    from . import allowlist
    v = allowlist.verdict(cfg, spec["agent"], spec["model"])
    if v["allowed"]:
        return False
    note = req.allowlist_note if req.allowlist_note is not None else {}
    req.allowlist_note = note
    note["stopped"] = {"step": step, "agent": v["agent"], "wanted": v["wanted"], "why": v["why"], "action": "stop"}
    return True


NOT_KNOWN = "unknown"   # the agent in a review receipt that does not say who reviewed (writers.reviewer_receipt)


def who(cfg: dict) -> frozenset[str] | None:
    """The agents a job may move between after a sudden stop (defaults.crash_fallback): None = every one, empty = none.
    A name ccx does not know counts for nothing (see takeover_run.wrong)."""
    from .agents import NAMES
    value = (cfg.get("defaults") or {}).get("crash_fallback", False)
    if value is True:
        return None
    return frozenset(x for x in value if x in NAMES) if isinstance(value, list) else frozenset()


def _fallback_plan(req: Request, p: Paths, cfg: dict, failed: dict, *, exclude: tuple[str, ...] = (),
                   takeover: bool | str = False, why: dict[str, str] | None = None) -> dict | None:
    """First rung on another vendor's agent after a quota stop (also the capacity switch's last resort), but not
    one security.allowed_models does not list: then there is no fallback (#1059). `exclude`: agents that may not take
    it, nor any other of their vendors' (who had the job already; who reviewed it, while somebody else can). `takeover`: "crash" (or
    True) = the agents defaults.crash_fallback names; "quota" = those and the two that quota pressure may switch between;
    empty = only these two. `why` gets, for each agent that could work but has no model fit to go on, the reason."""
    from . import quota
    with quota.fresh_readings():         # the run may have begun hours ago
        fb = _fallback_target(req, p, cfg, failed, exclude, takeover, why)
    if fb and not_listed(req, cfg, fb, "the fallback to another agent"):
        return None
    return fb


def _switch_candidates(p: Paths, cfg: dict, agent: str, exclude: tuple[str, ...] = (),
                       takeover: bool | str = False) -> tuple[dict, list[str], list[str]]:
    """(ranked, who a quota stop of `agent` may switch to, who was left out as known to be logged out or broken). Such
    a one is not tried (#1199 step 4); Unknown still is, as quota_candidates keeps it."""
    from .agents import has_any_model, others, same_vendor
    pool = others(agent, cfg, model=has_any_model) if takeover else others(agent, cfg)
    if takeover:
        named = who(cfg)
        always = auto_quota_agents(cfg, pool) if takeover == "quota" else []
        pool = [ag for ag in pool if named is None or ag in named or ag in always]
    else:
        pool = auto_quota_agents(cfg, pool)
    if NOT_KNOWN in exclude:             # whoever that is may be any of them (#1677)
        pool = []
    pool = [ag for ag in pool
            if not any(same_vendor(ag, x, cfg) for x in exclude)]
    ranked = quota_candidates(p, cfg, pool)
    out = sorted(ag for ag, st in (ranked.get("readiness") or {}).items() if st.get("state") in ("not_logged_in", "broken"))
    return ranked, [ag for ag in ranked["eligible"] if ag not in out], out


def _who_can_now(p: Paths, cfg: dict, ranked: dict, candidates: list[str],
                 fresh: bool = False) -> tuple[list[list[str]], dict[str, str]]:
    """(who of `ranked` can take a job over now, in groups, best first; agent -> what is known about it), from the one
    answer `ccx agents --now` gives too, read again from the disk: the run may have begun an hour ago. fresh: a quota
    reading that is too old is asked for again first, as `ccx run` does. Last come those that lack only a model in
    every tier: one tier may have it, or task-routing may know one the model list allows. When the person switched
    quota.routing or routing.require_ready off, or nothing can be read, it is `candidates`, as before."""
    from . import available, quota
    from .agents import require_ready
    before = [candidates] if candidates else []
    if not ranked["candidates"] or not quota_routing(cfg) or not require_ready(cfg):
        return before, {}
    with quota.fresh_readings():
        for refresh in ("stale", False) if fresh else (False,):
            try:
                rows = available.rows(p, cfg, ranked["candidates"], refresh=refresh)
                break
            except Exception:  # noqa: BLE001 — a full disk or a damaged file must not end the run that needs someone
                continue
        else:
            return before, {}
    groups = [[r["agent"] for r in g] for g in available.by_preference(rows, cfg)]
    last = [r["agent"] for r in rows if r.get("no_model")]
    return groups + ([last] if last else []), {r["agent"]: r["why"] for r in rows if not r.get("no_model")}


def _without_a_model(cfg: dict, agent: str, exclude: tuple[str, ...]) -> list[str]:
    """The installed tools that could take over from `agent` if the person had set a model for them in some tier."""
    from .agents import has_any_model, others, same_vendor
    named = who(cfg)
    return [ag for ag in others(agent, cfg, model=lambda name, cfg: not has_any_model(name, cfg))
            if (not named or ag in named) and not any(same_vendor(ag, x, cfg) for x in exclude)]


def _little(p: Paths, cfg: dict, agent: str) -> str:
    from . import quota
    from .available import paid_hold, paid_why
    quota.read_again(p, agent)
    return paid_why(held) if (held := paid_hold(p, cfg, agent)) else "little quota left"


def no_switch_reason(p: Paths, cfg: dict, agent: str, exclude: tuple[str, ...] = (), takeover: bool | str = False,
                     unfit: dict[str, str] | None = None) -> str | None:
    """Why a stop of `agent` did not switch: each other tool with its own reason. `unfit`: what _fallback_plan said about
    the ones that can work but have no model fit to go on. None: nothing is known against any of them."""
    from .agents import others, same_vendor
    ranked, candidates, out = _switch_candidates(p, cfg, agent, exclude, takeover)
    unfit, empty = unfit or {}, _without_a_model(cfg, agent, exclude)

    def left_out(ag: str) -> str:
        return ranked["unready"][ag] if ranked["readiness"][ag]["state"] == "broken" else "not logged in"
    if not takeover:
        why = {ag: unfit.get(ag) or (left_out(ag) if ag in out else None if ag in candidates else _little(p, cfg, ag))
               for ag in ranked["candidates"]}
        for ag in others(agent, cfg):
            if ag not in why and not any(same_vendor(ag, x, cfg) for x in exclude):
                why[ag] = "takes over only with defaults.crash_fallback on"
        for ag in empty:
            why.setdefault(ag, "takes over only with defaults.crash_fallback on, and " + unfit.get(ag, "with a model set up for it"))
        return _each_reason(why)
    groups, known = _who_can_now(p, cfg, ranked, candidates)
    able = {ag for g in groups for ag in g}
    none = "no model is set up for it that ccx may use"
    why = {ag: unfit.get(ag, none) if ag in able else known.get(ag) or (left_out(ag) if ag in out else _little(p, cfg, ag))
           for ag in ranked["candidates"]}
    for ag in empty:
        why.setdefault(ag, unfit.get(ag, none))
    for ag in others(agent, cfg):
        if not any(same_vendor(ag, x, cfg) for x in exclude):
            why.setdefault(ag, "not named in defaults.crash_fallback")
    return _each_reason(why)


def _each_reason(why: dict[str, str | None]) -> str | None:
    """"codex, gemini: <reason>; dsh: <reason>": a reason that several share is said once."""
    from .agents import not_proven
    said: dict[str, list[str]] = {}
    for ag, w in why.items():
        if w:
            w = "goes on only when you name it, it was not tried with a real account" if not_proven(ag) else w
            said.setdefault(w, []).append(ag)
    return "; ".join(f"{', '.join(agents)}: {w}" for w, agents in said.items()) or None


def _fallback_target(req: Request, p: Paths, cfg: dict, failed: dict, exclude: tuple[str, ...] = (),
                     takeover: bool | str = False, why: dict[str, str] | None = None) -> dict | None:
    """First rung on another vendor's agent after a quota stop: routing picks the cheapest in total among the
    installed ones that can work (I4); without a difficulty, the first of them with a model fit for the job
    (`_rung_among`), among the models security.allowed_models allows (#1059). Those known to be logged out are left out
    first (#1199).
    A takeover asks who can take work now (`_who_can_now`): one that cannot is never tried, and one whose quota is
    unknown or nearly gone only when none with quota left can be used."""
    from . import allowlist
    from .agents import unsafe_to_read
    allow = allowlist.predicate(cfg)
    ranked, candidates, _ = _switch_candidates(p, cfg, failed["agent"], exclude, takeover)
    without = _without_a_model(cfg, failed["agent"], exclude) if why is not None else []
    unsafe = {ag: line for ag in dict.fromkeys([*(ranked.get("candidates") or []), *candidates])
              if (line := unsafe_to_read(p, cfg, ag))} if req.mode == "read" else {}
    if getattr(req, "also", None):       # nor one that cannot be let into the job's second folder
        unsafe |= {ag: line for ag in dict.fromkeys([*(ranked.get("candidates") or []), *candidates]) if (line := beside.cannot(ag, cfg))}
    if getattr(req, "pictures", None):   # nor one that would have to guess what is in them
        unsafe |= {ag: line for ag in dict.fromkeys([*(ranked.get("candidates") or []), *candidates]) if (line := pictures.cannot(ag, cfg))}
    if why is not None:
        why.update(unsafe)
    if without:                          # only to say which tier to give them a model in
        _rung_among(req, p, cfg, failed, without, allow, takeover, why)
    groups, known = _who_can_now(p, cfg, ranked, candidates, fresh=True) if takeover else ([candidates], {})
    groups = [[ag for ag in group if ag not in unsafe] for group in groups]
    if not any(groups):
        return None
    if ranked.get("why") and req.route is not None:
        req.route.setdefault("fallback", {}).update(candidates=ranked["candidates"], why=ranked["why"])
    left_out = None
    for group in groups:
        spec, turned_down = _rung_among(req, p, cfg, failed, group, allow, takeover, {} if why is None else why)
        if spec:
            return spec | {"instead_of": failed.get("rung"),
                           "why": spec.get("why") or known.get(spec["agent"]) or ranked.get("why", "")}
        left_out = left_out or turned_down
    if left_out:        # the list is what left no fallback: the run record says so (the first candidate it turned down)
        not_listed(req, cfg, left_out, "the fallback to another agent")
    return None


def _rung_among(req: Request, p: Paths, cfg: dict, failed: dict, candidates: list[str], allow,
                takeover: bool | str, why: dict[str, str]) -> tuple[dict | None, dict | None]:
    """(the rung to go on with on one of `candidates`, the first model security.allowed_models turned down). A job picked
    by its difficulty is picked by it again. Any other, and one that had climbed above its pick, goes on no weaker than
    what stopped: with the model its tier gives the next agent (a takeover: or a stronger one's, when that agent has none
    there), else, a model somebody named included, by how able that model is (`_no_weaker`). Of a tool with several
    quotas only the models whose own quota is not used up (`_own_quotas`)."""
    from .agents import model_hint
    route, work = req.route or {}, _working_tiers(cfg)
    b, tier = route.get("b"), failed.get("tier") if failed.get("tier") in cfg["tiers"] else None
    if tier:                    # not the lower one of a cheap first attempt (dispatch.cheap_first)
        tier = max((t for t in (tier, req.tier, route.get("tier")) if t in cfg["tiers"]), key=list(cfg["tiers"]).index)
    own, can = _own_quotas(p, cfg, candidates, allow)

    def told(spec: dict) -> dict:                   # what is left of the quota it will use, not of its tool's other one
        row = own(spec["agent"], spec["model"])
        return {**spec, "why": row["why"]} if row else spec
    named, stood = _model_named(req), failed.get("floor") or failed      # one that took over itself: the one it went on for
    if not tier and not named and (not req.resume_run or req.continued or req.handover) and (b is None or route.get("source") == "tier"):
        tier = next((t for t in (req.tier, route.get("tier")) if t in cfg["tiers"]), None)     # it ran on the account's own model
    if (b is not None and not named and route.get("source") != "tier"
            and not learn.stronger(p, failed["agent"], failed.get("model"), failed.get("effort"), route.get("rung"))):
        try:
            pk = learn.pick(p, float(b), candidates, route.get("tradeoff", "save"), mode=req.mode, allow=can)
            if pk.get("not_considered"):
                _fallback_note(req, "not_considered", pk["not_considered"], "the fallback")
            return told(_rung_spec(pk["rung"])), None
        except ValueError:                  # none of them has a rung that may be used: by tier
            pass
        except Exception as e:              # #1565: the run goes on by tier; what broke is said and recorded
            _fallback_note(req, "routing_error", str(e) if isinstance(e, learn.SkillError) else f"{type(e).__name__}: {e}",
                           "the fallback cannot be picked by difficulty")
        tier = tier_for_difficulty(cfg, learn.task_kind(req.mode), b) or tier
    if tier and tier not in work:
        tier = work[0] if work else None            # T0, "do it yourself": the lightest that delegates
    named = named or tier is None                   # a resumed run has the model it had got to, no tier of its own
    left_out, refused = None, {}
    broke = functools.partial(skill_failed, req)    # #1565: said once and recorded

    def leave_out(to: str, kind: str, text: str) -> None:       # not its ability is what left it out: the first of each kind
        refused.setdefault(to, {}).setdefault(kind, text)
        why[to] = "; ".join(refused[to][k] for k in ("list", "quota", "account") if k in refused[to])
    for to in candidates:
        if named:
            rungs, why[to] = _no_weaker(p, cfg, stood, to, can, broke)
        else:
            rungs = _tier_rungs(cfg, tier, to)
            rungs = rungs if takeover else [r for r in rungs if r["tier"] == tier]
            why[to] = f"no model is set up for it at {tier}{' or above' if takeover else ''}{model_hint(to, tier)}"
        for spec in rungs:
            if can is None or can(to, spec["model"]):
                spec = {**spec, "floor": stood if named else spec}
                if not named and learn.is_unavailable(p, to, spec["model"], broke):   # known: what would be swapped in later
                    spec = swap_no_weaker(p, cfg, spec, allow, broke)
                    if spec is None:
                        leave_out(to, "account", "this account lacks its model for the job, and no other of it is known to be as able")
                        continue
                return told(spec), None
            if allow is None or allow(to, spec["model"]):
                leave_out(to, "quota", f"{spec['model']}: {own(to, spec['model'])['why']}")
                continue
            leave_out(to, "list", f"{spec['model']} is not in security.allowed_models")
            left_out = left_out or {"agent": to, "model": spec["model"]}
    return None, left_out


def _own_quotas(p: Paths, cfg: dict, tools: list[str], allow) -> tuple:
    """A tool whose models are on several quotas can work while one of them is used up, only not with the models on that one
    (#1675); the same for a model at a limit of its own (#1665). (function (agent, model) -> what `ccx agents --now` would say
    of it with that model alone; None for a tool with one quota, when the person switched such checks off and when nothing
    can be read; `allow` with the models left out that cannot run now). Whatever is switched off: not one that would go on
    for money past its plan (available.paid_hold)."""
    from . import available, overflow
    from .agents import own_model, require_ready
    several = {ag for ag in tools if available.by_model(p, cfg, ag)}
    if not quota_routing(cfg) or not require_ready(cfg):
        several = set()
    money = {ag for ag in tools if (st := available.paid_state(p, cfg, ag)) and overflow.held(st)}
    if not several and not money:
        return (lambda agent, model: None), allow
    seen: dict = {}

    def own(agent: str, model: str) -> dict | None:
        if agent in money:
            if (agent, model, "money") not in seen:
                held = available.paid_hold(p, cfg, agent, model)
                seen[agent, model, "money"] = {"usable": "no", "why": available.paid_why(held)} if held else None
            if seen[agent, model, "money"]:
                return seen[agent, model, "money"]
        if agent not in several:
            return None
        if model == (own_model(agent) or {}).get("model"):
            return {"usable": "unknown", "why": "it is not known which of its quotas the account's own model uses"}
        key = agent, model
        if key not in seen:
            try:
                seen[key] = available.row_for(p, cfg, agent, model)
            except Exception:  # noqa: BLE001 — as _who_can_now: what cannot be read stops no run
                seen[key] = None
        return seen[key]

    def can(agent: str, model: str) -> bool:
        return (allow is None or allow(agent, model)) and (own(agent, model) or {}).get("usable") != "no"
    return own, can


def _fallback_note(req: Request, key: str, text: str, said: str) -> None:
    """Keep `text` in route.fallback; on stderr once, however often the next agent is asked for."""
    kept = req.route.setdefault("fallback", {})
    if kept.get(key) != text:
        kept[key] = text
        print(f"ccx: {said}: {text}", file=sys.stderr)


def _model_named(req: Request) -> bool:
    """Did the person, the lead or a role name the model, so that it says how strong the job's agent has to be?"""
    route = req.route or {}
    return bool(req.model_named or (req.given or {}).get("model") or route.get("source") == "explicit"
                or route.get("role_fixed_model"))


def _working_tiers(cfg: dict) -> list[str]:
    return [t for t, row in cfg["tiers"].items() if row.get("delegate") is not False]


def _tier_rungs(cfg: dict, tier: str | None, to: str) -> list[dict]:
    """The models tiers.toml gives `to` at `tier` and the stronger ones, that tier's first."""
    work = _working_tiers(cfg)
    out = []
    for t in work[work.index(tier):] if tier in work else []:
        if not cfg["tiers"][t].get(to):
            continue
        spec = tier_spec(cfg, t, to)
        out.append({"agent": to, "model": spec["model"], "effort": spec["effort"], "lean": bool(spec.get("lean", False)),
                    "tier": t, "rung": f"{to}:{spec['model']}:{spec['effort']}"})
    return out


def _no_weaker(p: Paths, cfg: dict, failed: dict, to: str, allow, broke=None) -> tuple[list[dict], str]:
    """(rungs of `to` that are not weaker than the model that stopped, what to say when none is taken). task-routing's
    ability values decide when they rate both; else the tiers do: a model the person put in a tier counts as good enough
    for it. The job's tier is then the lowest whose model of the agent that stopped is no weaker than the one at work, or
    the highest that has that same model: it was good enough for all of them. `broke`: gets the error of an
    installed skill that breaks (learn._say)."""
    from .agents import model_hint
    agent, model, effort = failed["agent"], failed.get("model") or "", failed.get("effort") or ""
    asked = f"{agent}:{model}:{effort}"
    rungs = learn.as_able(p, agent, model, effort, to, None if allow is None else lambda m: allow(to, m), broke)
    if rungs is not None:
        if not rungs and allow is not None:        # is it the list that leaves none? then the caller says so
            rungs = learn.as_able(p, agent, model, effort, to, None, broke) or []
        return [_rung_spec(f"{to}:{m}:{e}") for m, e in rungs], f"no model of it is known to be as able as {asked}"
    rank = learn.EFFORT_RANK.get
    rows = {t: tier_spec(cfg, t, agent) for t in _working_tiers(cfg) if cfg["tiers"][t].get(agent)}
    tier = next((t for t, row in rows.items() if rank(row["effort"], 9) >= rank(effort, 0) and (
        row["model"] == model or learn.stronger(p, agent, row["model"], row["effort"], asked, or_equal=True))), None)
    tier = next((t for t in reversed(rows) if tier and (rows[t]["model"], rows[t]["effort"]) == (
        rows[tier]["model"], rows[tier]["effort"])), None)
    if tier is None:
        return [], (f"nothing says how able its models are next to {asked}: that is in no tier of tiers.toml, and above all of them "
                    "or not rated")
    if rungs := _tier_rungs(cfg, tier, to):
        return [r for r in rungs if not learn.is_unavailable(p, to, r["model"], broke)], "this account lacks its model for the job"
    return ([], f"no model is set up for it at {tier} or above, where {asked} is{model_hint(to, tier)}")


def swap_no_weaker(p: Paths, cfg: dict, spec: dict, allow, broke=None) -> dict | None:
    """The model to use instead of `spec`'s, which this account turned out not to have, when `spec` went on with a job
    whose next model may not be weaker than spec["floor"]. None: nothing of that agent is known to be as able."""
    allow = _own_quotas(p, cfg, [spec["agent"]], allow)[1]
    for r in _no_weaker(p, cfg, spec["floor"], spec["agent"], allow, broke)[0]:
        if r["model"] != spec["model"] and (allow is None or allow(r["agent"], r["model"])):
            return {**r, "floor": spec["floor"], "instead_of": spec.get("instead_of"), "substituted_for": spec["rung"]}
    return None


def skill_failed(req: Request, e: Exception) -> None:
    """#1565: a run goes on without an answer the installed skill broke on: said once on stderr and kept in the run
    record (`route.routing_error`)."""
    if req.route is None:
        req.route = {}
    had = req.route.get("routing_error")
    if str(e) in (had or ""):
        return
    req.route["routing_error"] = f"{had}; {e}" if had else str(e)
    print(f"ccx: the run goes on, but {e}", file=sys.stderr)


def _usable(p: Paths, spec: dict, allow=None, req: Request | None = None) -> dict:
    """Swap a model this account is known not to have (learned from an earlier 'not supported' error).
    `allow` (security.allowed_models, #1059): a function (agent, model) -> bool; the swap is chosen among the models it
    allows. None = no limit, which leaves the call as it was. `req`: the run that notes a broken skill
    (skill_failed)."""
    from .agents import NAMES
    said = {} if req is None else {"failed": lambda e: skill_failed(req, e)}
    if spec["agent"] in NAMES and learn.is_unavailable(p, spec["agent"], spec["model"], **said):
        agent = spec["agent"]
        sub = (learn.substitute(p, agent, spec["model"], spec["effort"], **said) if allow is None else
               learn.substitute(p, agent, spec["model"], spec["effort"], allow=lambda m: allow(agent, m), **said))
        if sub:
            new = _rung_spec(f"{spec['agent']}:{sub[0]}:{sub[1]}")
            new["substituted_for"] = spec["rung"]
            return new | {k: spec[k] for k in ("tier", "instead_of") if spec.get(k)}
    return spec


def routing_mode(cfg: dict) -> str:
    """`[routing] mode` (P0-9): auto (shipped) = route and delegate as before; off = ccx delegates no new work:
    `ccx route` / `ccx propose` say do it yourself; `ccx run` (except an explicit --mode read: a cross-vendor review
    or second opinion edits nothing), `batch`, `q run` / `q resume` (they start queued pieces) and `way` refuse
    without --force. `ccx ask`, `ccx discuss`, mem, board, and `ccx resume` / `ccx task resume` of a run already
    started work as before. Any other value counts as auto (`ccx config set` checks it)."""
    m = str((cfg.get("routing") or {}).get("mode", "auto")).strip().lower()
    return "off" if m in ("off", "false", "no", "0") else "auto"


OFF_WHY = ("routing.mode=off: you do the work yourself; ccx is for cross-vendor review and talk only "
           "(ccx ask, ccx discuss, ccx run --mode read)")
OFF_HOW = "`ccx config set routing.mode auto` delegates again; --force delegates this one anyway"


def off_refusal(cfg: dict, force: bool, what: str) -> dict | None:
    """What `what` (ccx run, ccx batch, ...) prints instead of delegating under routing.mode=off; None when it may
    delegate (auto, or --force)."""
    if force or routing_mode(cfg) != "off":
        return None
    return {"delegated": False, "routing_mode": "off", "advice": f"do-it-yourself: {OFF_WHY}",
            "hint": f"{what}: {OFF_HOW}"}


def _rnum(rc: dict, key: str, default: float) -> float:
    """A [routing] number; a hand-edited bad value falls back (a bad entry must not stop routing)."""
    try:
        return float(rc.get(key, default))
    except (TypeError, ValueError):
        return float(default)


def self_cost(p: Paths, cfg: dict, lead: str, files: int, requests: float | None, lead_ctx: int) -> dict | None:
    """P0-6 proxy, what doing the task yourself would cost in your own conversation: requests x what each re-reads
    (your conversation now, plus the files you read, half of them on average) at the cache-read price, the files and
    output written into the cache once, plus a little output. Requests = --requests, else self_requests_base +
    self_requests_per_file x files; the context = lead_ctx (given or read from your conversation, as `ccx lead`),
    else self_ctx_default (a fresh conversation). Calibrated on the eval ledgers (hc1 / pg1 self runs on a Sonnet
    lead: one-file tasks 3-4 requests, ~25k tokens a turn).
    It is compared with delegating's fixed cost on your side, small_self_overhead_usd (the pg1 median of the lead's
    own share of a delegation: brief, wait, acceptance; about small_self_overhead_requests requests of a fresh
    conversation on small_self_overhead_on). Those are your turns too: the constant is scaled by your model's price
    against that one, and the extra your longer conversation adds to each of those requests is added, so what
    decides is your requests and file reads against delegating's few, not the model. A lead with no price (a plain
    terminal, an unknown model) is priced on the reference model."""
    from . import context
    rc = cfg.get("routing") or {}

    def priced(rung: str, usage: dict, n: float) -> float | None:         # n times one request of that length (n: 3.5)
        agent, model, _ = split_spec(rung or "")
        model = model or str((cfg.get("lead") or {}).get(agent) or "")
        usd = context.request_usd(p, agent, model, {k: v / n for k, v in usage.items()} if n > 0 else {})
        return None if usd is None else n * usd

    if requests:
        reqs, reqs_from = float(requests), "--requests"
    else:
        reqs = _rnum(rc, "self_requests_base", 2) + _rnum(rc, "self_requests_per_file", 1.5) * files
        reqs_from = "files"
    fresh = _rnum(rc, "self_ctx_default", 25000)
    ctx, ctx_from = (lead_ctx, "lead") if lead_ctx else (fresh, "default")
    per_out = _rnum(rc, "self_output_per_request", 100)
    new = _rnum(rc, "self_tokens_per_file", 3000) * files
    out = reqs * per_out
    mine = {"cached_input_tokens": int(reqs * (ctx + new / 2)), "cache_write_tokens": int(new + out),
            "output_tokens": int(out)}
    ro = _rnum(rc, "small_self_overhead_requests", 3)

    def delegating(c: float) -> dict:          # delegating's own requests on your side, at context c
        return {"cached_input_tokens": int(ro * c), "cache_write_tokens": int(ro * per_out),
                "output_tokens": int(ro * per_out)}

    ref = str(rc.get("small_self_overhead_on") or "claude:sonnet")
    rung, usd = lead, priced(lead, mine, reqs)
    if usd is None:
        rung, usd = ref, priced(ref, mine, reqs)
        if usd is None:
            return None
    overhead = _rnum(rc, "small_self_overhead_usd", 0.035)
    at_ref, at_mine = priced(ref, delegating(fresh), ro), priced(rung, delegating(fresh), ro)
    if at_ref and at_mine:                      # no price for the reference model: the constant as it is
        overhead = overhead * at_mine / at_ref
    if ctx > fresh:                             # those requests re-read your longer conversation too
        overhead += (priced(rung, delegating(ctx), ro) or 0.0) - (at_mine or 0.0)
    agent, model, _ = split_spec(rung or "")
    model = model or str((cfg.get("lead") or {}).get(agent) or "")
    return {"usd": round(usd, 5), "requests": round(reqs, 1), "requests_from": reqs_from, "ctx_tokens": int(ctx),
            "ctx_from": ctx_from, "model": f"{agent}:{model}" + (" (reference)" if rung != lead else ""),
            "overhead_usd": round(overhead, 5), "overhead_on": ref}


def resolve_role(spec: dict, caller: str, p: Paths, cfg: dict, resolve) -> tuple[dict | None, dict]:
    """Role constraints surround `resolve` (commands.common.resolve, given by the command); without --role it is called
    unchanged.

    A fixed model uses the ordinary difficulty pick's effort (a configured T1..T4 effort for keyword/tier
    routing). Model=auto keeps the ordinary selection and refusal rules. Explicit CLI choices win.
    """
    from pathlib import Path
    import os
    from . import roles
    name = spec.get("role")
    if not name:
        return resolve(spec, caller, p, cfg)
    cwd = Path(spec.get("cwd") or os.getcwd())
    role = roles.get(p, cwd, name, cfg)
    explicit = spec.get("explicit", set())
    selected = dict(spec)
    if "--to" not in explicit and selected.get("to", "auto") == "auto":
        selected["to"] = role["agent"]
    different, fallback, ready_why = None, None, ""
    if selected.get("to") == "other":
        from .agents import others
        # Use the executed attempt, never the initial target, across the checkout's worktrees.
        root, previous = roles.repository(cwd), None
        for row in reversed(ledger.rows(p)):
            if row.get("type") or row.get("role") != "build":
                continue
            try:
                record = ledger.load_run(p, row["run_id"])
            except (FileNotFoundError, ValueError):
                record = {}
            origin = record.get("source_cwd") or row.get("cwd")
            if not origin or roles.repository(Path(origin)) != root:
                continue
            last = (record.get("attempts") or [{}])[-1]
            rungs = [r for r in row.get("rungs") or [] if r]
            text = last.get("rung") or (rungs[-1] if rungs else "")
            parts = split_rung(text) if text.count(":") >= 2 else ()
            agent = last.get("agent") or (parts[0] if parts else None)
            model = last.get("model") or (parts[1] if parts else None)
            if agent and model:
                previous = {"agent": agent, "model": model}
                break
        build = next((r for r in roles.table(p, cwd, cfg)["roles"] if r["name"] == "build"), {})
        build_agent = (previous or {}).get("agent") or build.get("agent") or caller
        if build_agent in ("auto", "other", "user"):
            build_agent = other(caller, cfg) or caller      # an installed tool of another vendor (#1199 step 4)
        build_model = (previous or {}).get("model") or build.get("model")
        candidates = others(build_agent, cfg)
        from . import quotaprobe
        quotaprobe.maybe_refresh(p, cfg, [build_agent, *candidates], spec.get("quota"))
        ranked = quota_candidates(p, cfg, candidates, spec.get("quota"))
        ready_why = ranked.get("why", "")
        from .agents import require_ready
        if (require_ready(cfg) and ranked["eligible"] and
                all(ranked.get("readiness", {}).get(ag, {}).get("state") in ("not_logged_in", "broken")
                    for ag in ranked["eligible"])):
            # Only an explicit negative login result vetoes a review vendor; Unknown still crosses vendors.
            reviewers = ranked["eligible"]
            ranked["eligible"] = []
            ready_why = "; ".join([*(ranked.get("unready") or {}).values(), *(
                f"reviewer vendor {ag}: {'self-check failed' if ranked['readiness'][ag]['state'] == 'broken' else 'no login evidence'}"
                " → same-vendor other model" for ag in reviewers)])
        if ranked["eligible"]:
            selected["to"] = ranked["eligible"][0]
        else:
            from .agents import find_bin
            if not find_bin(build_agent):
                raise ValueError("role other: no available reviewer CLI")
            selected["to"], different = build_agent, build_model
            fallback = "other: no eligible other vendor; same vendor, different model"
    fixed = spec.get("model") or (role["model"] if role["model"] != "auto" else None)
    model_fallback = None
    if fallback and fixed:
        from .pickable import _agent_of_model
        if _agent_of_model(fixed, cfg) not in (None, selected["to"]):
            model_fallback, fixed = fixed, None
            selected["model"] = None
    # An explicit --to chooses another vendor; do not pass it the role's model for the old vendor.
    if "--to" in explicit and spec.get("to") not in ("auto", role["agent"]) and not spec.get("model"):
        fixed = None
    if spec.get("provider"):
        fixed = spec.get("model")
    if fixed and selected.get("to", "auto") == "auto":
        from .pickable import _agent_of_model
        selected["to"] = _agent_of_model(fixed, cfg) or "auto"
    sized = {**selected, "model": None, "effort": None} if fixed else selected
    if fixed:
        # Naming the model is the person's assignment, as with --model. Force ONLY the sizing lookup;
        # routing.mode, autonomy and budget gates still run outside it. No A/B task is opened for sizing.
        # force is for sizing; the positive CLI _user_force marker is copied unchanged for self_first.
        sized.update(force=True, _sizing_only=True)   # #1314: the list is checked for the fixed model, not here
    kw, route = resolve(sized, caller, p, cfg)
    route.update(role=name, role_spec=role["spec"], role_source=role["source"])
    if ready_why:
        if isinstance(route.get("why"), dict):
            route["why"]["readiness"] = ready_why
        else:
            route["why"] = {"readiness": "; ".join(filter(None, (route.get("why"), ready_why)))}
    route["explicit_flags"] = sorted(explicit)
    if (route.get("quota_routing") or {}).get("all_tight") and not spec.get("force"):
        return None, route
    if kw is None:
        return kw, route
    agent = kw["to"]
    tier = kw.get("tier")
    from .agents import own_model
    if tier in cfg.get("tiers", {}) and tier != "T0":
        base = (None if cfg["tiers"][tier].get(agent) else own_model(agent)) or tier_spec(cfg, tier, agent)
    else:
        base = kw
    effort = spec.get("effort") or (role["effort"] if role["effort"] != "auto" else base.get("effort"))
    model = fixed or kw.get("model") or base.get("model")
    if different and model == different:
        model = next((cfg["tiers"][t][agent]["model"] for t in ("T2", "T1", "T3", "T4")
                      if agent in cfg["tiers"].get(t, {}) and cfg["tiers"][t][agent]["model"] != different), None)
        if not model:
            raise ValueError("role other: no different model configured for the only available vendor")
    if not model or not effort:
        raise ValueError(f"role {name}: no model/effort configured for {agent}")
    if (name == "review" or spec.get("risk") == "critical") and not spec.get("effort") and role["effort"] == "auto":
        effort = learn.not_routine(p, agent, model, effort)      # as the run itself does (`careful`)
    if model_fallback:
        default_tier = next((t for t in (tier, "T1", "T2", "T3", "T4")
                             if cfg["tiers"].get(t, {}).get(agent, {}).get("model") == model), tier)
        note = f"review model {model_fallback} → {agent}:{model} (tiers.{default_tier} default for fallback vendor)"
        if isinstance(route.get("why"), dict):
            route["why"]["model_fallback"] = note
        else:
            route["why"] = {"model_fallback": "; ".join(filter(None, (route.get("why"), note)))}
    rung = f"{agent}:{model}:{effort}"
    changed = route.get("rung") != rung
    if changed:
        # Probabilities/costs for the routing model do not describe the user's different model.
        for key in ("p", "chain_p", "expected_usd", "stale"):
            route.pop(key, None)
    route.update(rung=rung, role_effort_auto=not spec.get("effort") and role["effort"] == "auto")
    if fixed:
        route["role_fixed_model"] = True
        order = ["low", "medium", "high", "xhigh", "max", "ultra"]
        efforts = [cfg["tiers"][t][agent]["effort"] for t in ("T1", "T2", "T3", "T4")
                   if agent in cfg["tiers"].get(t, {})]
        route["ladder"] = [f"{agent}:{model}:{e}" for e in dict.fromkeys(efforts)
                           if e in order and effort in order and order.index(e) > order.index(effort)]
    if fallback:
        route["role_fallback"] = fallback
    if fixed or kw.get("model") or (different and model != base.get("model")):
        kw.update(model=model, effort=effort)
    elif spec.get("effort") or role["effort"] != "auto":
        kw["effort"] = effort
    kw["route"] = route
    return kw, route
