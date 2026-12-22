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


def next_plan(req, p, cfg: dict, plan: list[dict], index: int, attempts: list[dict],
              fallback_used: bool, why: dict[str, str] | None = None) -> tuple[list[dict], dict | None, bool]:
    """Skip every effort of failed models; keep existing ladder and budget constraints. `why` gets the reason of each
    agent that could work but has no model fit to go on."""
    from . import allowlist
    from .plan import _fallback_plan, _model_named, _provider_envs, _usable, _within_budget, not_listed
    from .takeover_run import MOVED

    if sum(a.get("kind") == "capacity" for a in attempts) > MAX_SWITCHES:
        return [], None, fallback_used
    seen = {(a["agent"], a["model"]) for a in attempts}
    remaining = [s for s in plan[index + 1:] if (s["agent"], s["model"]) not in seen]
    if remaining:
        return remaining, None, fallback_used
    if not req.fallback or fallback_used:
        if fallback_used and why is not None:
            why[""] = MOVED
        return [], None, fallback_used
    if ((req.route or {}).get("b") is None and plan[index].get("tier") not in cfg["tiers"]
            and ((req.resume_run and not req.continued) or _model_named(req))):
        if why is not None:        # a crowd may be over in a moment, and nothing here waits and asks that model again
            why[""] = "a model named without a difficulty is not moved to another vendor because it is at capacity; try again later"
        return [], None, fallback_used
    fb = _fallback_plan(req, p, cfg, plan[index], why=why)
    if not fb:
        return [], None, fallback_used
    allow = allowlist.predicate(cfg)          # #1059: None = no list, and the call below is as it was
    fb = _usable(p, fb) if allow is None else _usable(p, fb, allow)
    if allow is not None and not_listed(req, cfg, fb, "the capacity switch"):
        return [], None, fallback_used
    if (fb["agent"], fb["model"]) in seen:
        return [], None, fallback_used
    try:
        envs = _provider_envs(cfg, [fb])
        _within_budget(p, cfg, [fb])
    except ValueError:
        return [], None, fallback_used
    return [fb], envs, True
