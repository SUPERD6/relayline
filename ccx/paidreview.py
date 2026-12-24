"""A reviewer billed per token ([providers.*], dsh): whether it can be asked now and what one review may cost. ccx
never picks one by itself; it reviews where the person wrote it in [review] or named it (ccx/review.py)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import daymoney
from .config import provider_env, provider_of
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
        if per_token(cfg, agent) and not daymoney.limits(cfg, agent):
            return (f"{agent}: billed per token and no daily_usd is set, so nothing would limit what its reviews cost; "
                    f"set daily_usd for it in your tiers.toml")
        if provider_of(cfg, agent):
            provider_env(cfg, agent)
        if p is not None:
            _within_budget(p, cfg, [{"agent": agent, "model": model}])
    except (TypeError, ValueError) as e:
        return f"{agent}: {e}" if agent not in str(e) else str(e)
    return ""


def done_for_today(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple) -> list[dict]:
    """Those of `unusable` (review.reviewers) that are only out of today's daily_usd: [{who, why}]. They can review the
    work of `writers` again tomorrow, as a subscription can when its quota is back."""
    from .writers import writer_vendor
    out = {}
    for rung, why in unusable.items():
        agent = str(rung).split(":")[0]
        try:
            left = daymoney.left(p, cfg, agent)[0] if writer_vendor(agent, writers, cfg) is False else None
            if left is not None and left <= 0:
                out[agent] = {"who": agent, "why": why if why.startswith(agent) else f"{agent}: {why}"}
        except (TypeError, ValueError):
            continue
    return list(out.values())


def not_today(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple, named: bool = False) -> list[dict]:
    """Agents of other companies than `writers` that review.reviewers leaves out, but only for now: [{who, why}]. Out of
    today's daily_usd, or its read-only limit did not hold when it was last looked at (ccx/selfcheck.py). `named`: only those of `unusable`, the person asked for nobody else."""
    from .agents import find_bin, others, unsafe_to_read
    from .writers import writer_vendor
    out = {x["who"]: x for x in done_for_today(p, cfg, unusable, writers)}
    for agent in dict.fromkeys([*(str(rung).split(":")[0] for rung in unusable), *([] if named else others("", cfg, tier="T1"))]):
        if agent not in out and writer_vendor(agent, writers, cfg) is False and (why := unsafe_to_read(p, cfg, agent)):
            out[agent] = {"who": agent, "why": why}
    return list(out.values())


def may_come_back(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple) -> bool:
    """Is one of `unusable` barred only by its key or its money, which may be there in another terminal or tomorrow?"""
    from .rungs import split_spec                           # one named for a run may be the agent alone
    from .writers import writer_vendor
    for rung in unusable:
        try:
            agent, model, _ = split_spec(rung)
            if writer_vendor(agent, writers, cfg) is False and not_payable(cfg, agent, model, p if model else None):       # no model has no price: no money is short
                return True
        except (TypeError, ValueError):
            continue
    return False


def limits(p: Paths, cfg: dict, agent: str, model: str, req: Request, record: dict, usd: float) -> tuple[dict, str]:
    """(the Request fields that keep one review by `agent` within what is left, why there is nothing left for it). Left:
    of its daily_usd after what it spent today and in this run, and of the run's --max-usd after the run's attempts and
    `usd` for its reviews so far. ({}, "") for a subscription. The session is kept: that is where ccx reads what a
    review used while it works (ccx/recover.py so_far), so that it can be stopped at the cap."""
    if why := not_payable(cfg, agent, model, p):
        return {}, why
    if not daymoney.limits(cfg, agent):
        return {}, ""
    left = [daymoney.left(p, cfg, agent, record)]
    if req.max_usd is not None:
        left.append((req.max_usd - req.chain_usd - _spent(record) - usd,
                     f"{agent}: nothing is left of --max-usd {req.max_usd:g} for a review billed per token"))
    usd_left, why = min(left)
    return ({}, why) if usd_left <= 0 else ({"max_usd": usd_left, "keep_session": True}, "")
