"""Bounded model-capacity recovery, independent of exhausted subscription quota."""
from __future__ import annotations

from .quota_signals import identify, terminal_error

MAX_SWITCHES = 2


def signal(cfg: dict, outcome, stdout: str, stderr: str) -> dict | None:
    if (cfg.get("defaults") or {}).get("capacity_fallback", True) is not True:
        return None
    if outcome.ok or outcome.auth_problem or outcome.kind not in ("error", "ok", "capacity"):
        return None
    # A final unknown error still supersedes an earlier capacity error and stderr prose.
    evidence = terminal_error(stdout)
    if evidence is None:
        lines = stderr.strip().splitlines()
        evidence = identify(lines[-1]) if lines else {"kind": "unknown"}
    return evidence if evidence["kind"] == "capacity" else None


def transition(failed: dict, target: dict | None, cfg: dict | None = None) -> dict:
    """Expose configured tier changes; unknown rung ranks or prices remain unknown."""
    from .config import TIER_ORDER
    from .agents import same_vendor

    before, after = failed.get("tier"), (target or {}).get("tier")
    same = bool(target and same_vendor(failed["agent"], target["agent"], cfg))
    raised = (TIER_ORDER.index(after) > TIER_ORDER.index(before)
              if same and before in TIER_ORDER and after in TIER_ORDER else None)
    return {"same_vendor": same, "from_tier": before, "to_tier": after,
            "tier_upgrade": raised, "cost_increase": None}


def next_plan(req, p, cfg: dict, plan: list[dict], index: int, attempts: list[dict], someone_else,
              why: dict[str, str] | None = None) -> tuple[list[dict], dict | None]:
    """(the rungs to go on with, their environments). Skip every effort of failed models; keep existing ladder and budget
    constraints. `someone_else()`: (the rung of another vendor's agent that has not had this job yet, what the model list turned
    down, the reasons of those that could work but have no model fit to go on), as after a quota stop. `why` gets the reasons."""
    from . import allowlist
    from .plan import _model_named, _provider_envs, _usable, _within_budget, not_listed

    seen = {(a["agent"], a["model"]) for a in attempts}
    remaining = [s for s in plan[index + 1:] if (s["agent"], s["model"]) not in seen]
    if remaining and sum(a.get("kind") == "capacity" and a["agent"] == plan[index]["agent"] for a in attempts) <= MAX_SWITCHES:
        return remaining, None
    if not req.fallback:
        return [], None
    if (len({a["agent"] for a in attempts}) == 1 and (req.route or {}).get("b") is None and plan[index].get("tier") not in cfg["tiers"]
            and ((req.resume_run and not req.continued and not req.handover) or _model_named(req))):
        if why is not None:        # a crowd may be over in a moment, and nothing here waits and asks that model again
            why[""] = "a model named without a difficulty is not moved to another vendor because it is at capacity; try again later"
        return [], None
    fb, listed, unfit = someone_else()
    if listed:                                # #1059: the caller says which model the list turned down
        req.allowlist_note = {**(req.allowlist_note or {}), "stopped": listed}
    if why is not None:
        why.update(unfit)
    if not fb:
        return [], None
    allow = allowlist.predicate(cfg)          # #1059: None = no list, and the call below is as it was
    fb = _usable(p, fb, allow, req)
    if allow is not None and not_listed(req, cfg, fb, "the capacity switch"):
        return [], None
    if (fb["agent"], fb["model"]) in seen:
        return [], None
    try:
        envs = _provider_envs(cfg, [fb])
        _within_budget(p, cfg, [fb])
    except ValueError:
        return [], None
    return [fb], envs
