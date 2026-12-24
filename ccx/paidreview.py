"""A reviewer billed per token ([providers.*], dsh): whether it can be asked now and what one review may cost. ccx
never picks one by itself; it reviews where the person wrote it in [review] or named it (ccx/review.py)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import ledger, quota, quotaprobe
from .config import daily_cap, provider_env, provider_of
from .receipt import _spent

if TYPE_CHECKING:
    from .config import Paths
    from .request import Request


def per_token(cfg: dict, agent: str) -> bool:
    from .agents import NAMES, get
    return provider_of(cfg, agent) is not None or agent in NAMES and get(agent).pay_per_token


def not_payable(cfg: dict, agent: str, model: str, p: Paths | None) -> str:
    """Why it cannot be asked now: no key, no daily_usd, no price, today's money spent; "" when it can, or is a
    subscription."""
    from .plan import _within_budget
    try:
        if per_token(cfg, agent) and daily_cap(cfg, agent) is None:
            return (f"{agent}: billed per token and no daily_usd is set, so nothing would limit what its reviews cost; "
                    f"set daily_usd for it in your tiers.toml")
        if provider_of(cfg, agent):
            provider_env(cfg, agent)
        if p is not None:
            _within_budget(p, cfg, [{"agent": agent, "model": model}])
    except (TypeError, ValueError) as e:
        return f"{agent}: {e}" if agent not in str(e) else str(e)
    return ""


def limits(p: Paths, cfg: dict, agent: str, model: str, req: Request, record: dict, usd: float) -> tuple[dict, str]:
    """(the Request fields that keep one review by `agent` within what is left, why there is nothing left for it). Left:
    of its daily_usd after what it spent today and in this run, and of the run's --max-usd after the run's attempts and
    `usd` for its reviews so far. ({}, "") for a subscription. The session is kept: that is where ccx reads what a
    review used while it works (ccx/recover.py so_far), so that it can be stopped at the cap."""
    quota.read_again(p, agent)            # the work it reviews may have taken hours
    quotaprobe.maybe_refresh(p, cfg, [agent])       # as its run would, too late for another reviewer
    if why := not_payable(cfg, agent, model, p):
        return {}, why
    cap = daily_cap(cfg, agent)
    if cap is None:
        return {}, ""
    here = sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(record) if a.get("agent") == agent)     # not in the ledger yet
    left = [(cap - ledger.spent_today(p, agent) - here, f"{agent}: today's budget is used up (daily_usd = {cap:g})")]
    if req.max_usd is not None:
        left.append((req.max_usd - req.chain_usd - _spent(record) - usd,
                     f"{agent}: nothing is left of --max-usd {req.max_usd:g} for a review billed per token"))
    usd_left, why = min(left)
    return ({}, why) if usd_left <= 0 else ({"max_usd": usd_left, "keep_session": True}, "")
