"""A reviewer billed per token ([providers.*], dsh): whether it can be asked now and what one review may cost. ccx
never picks one by itself; it reviews where the person wrote it in [review] or named it (ccx/review.py). Also why any
reviewer that the person wrote there cannot be asked (`cannot_review`)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import daymoney, quota, quotaprobe
from .config import daily_cap_written, provider_env, provider_of
from .receipt import _spent

if TYPE_CHECKING:
    from .config import Paths
    from .request import Request


class NotPayable(ValueError):
    """The reviewer named for a run cannot be asked now (`not_payable`). `rung`: with the model ccx took for it."""
    def __init__(self, why: str, rung: str):
        super().__init__(why)
        self.rung = rung


def per_token(cfg: dict, agent: str) -> bool:
    from .agents import NAMES, get
    return provider_of(cfg, agent) is not None or agent in NAMES and get(agent).pay_per_token


def _here(cfg: dict, agent: str, model: str) -> bool:
    """Is its program installed and the model allowed? What is not is not waited for."""
    from . import allowlist
    from .agents import NAMES, find_bin
    cli = pv.get("agent", "claude") if (pv := provider_of(cfg, agent)) else agent
    return cli in NAMES and bool(find_bin(cli)) and (not model or allowlist.verdict(cfg, agent, model)["allowed"])


def _limit_written(cfg: dict, agent: str) -> bool:
    """Did the person say what it may cost a day (no question for a subscription)? The usual cap that holds without is for work
    they named it for."""
    return not per_token(cfg, agent) or daily_cap_written(cfg, agent) or bool((cfg.get("run") or {}).get("paid_daily_usd"))


def not_payable(cfg: dict, agent: str, model: str, p: Paths | None) -> str:
    """Why it cannot be asked now: no key, no daily_usd, no price, today's money spent; "" when it can, or is a
    subscription."""
    from .plan import _within_budget
    try:
        if not _limit_written(cfg, agent):
            return (f"{agent}: billed per token and no daily_usd is set, so nobody said what its reviews may cost; "
                    f"set daily_usd for it in your tiers.toml")
        daymoney.limits(cfg, agent)              # one that is no amount is said here
        if provider_of(cfg, agent):
            provider_env(cfg, agent)
        if p is not None:
            _within_budget(p, cfg, [{"agent": agent, "model": model}])
    except (TypeError, ValueError) as e:
        return f"{agent}: {e}" if agent not in str(e) else str(e)
    return ""


def cannot_review(cfg: dict, rung, installed, p: Paths | None = None) -> str:
    """Why a reviewer written in [review] by or also cannot be asked as it stands, in words; "" when it can."""
    from .rungs import split_rung
    try:
        agent, model, _ = split_rung(rung)
    except ValueError:
        return "not written as agent:model:effort"
    from .agents import unsafe_to_read
    return (not_here(cfg, agent, installed) or not_payable(cfg, agent, model, p)
            or p is not None and unsafe_to_read(p, cfg, agent) or "")


def not_here(cfg: dict, agent: str, installed) -> str:
    """Why nobody of that name can review here; "" when there is one. A provider runs on another agent's program."""
    from .agents import NAMES
    pv = provider_of(cfg, agent)
    cli = pv.get("agent", "claude") if pv else agent
    if cli not in NAMES:
        names = ", ".join((*NAMES, *(cfg.get("providers") or {})))
        return f"ccx knows no tool named {cli!r} that can review; these can: {names}"
    if pv and (cfg.get("review") or {}).get("mode") == "tests":
        return "a provider reviews by reading only, and [review] mode = \"tests\" has the reviewer write tests"
    return "" if installed(cli) else f"{cli} is not installed here"


def done_for_today(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple) -> list[dict]:
    """Those of `unusable` (review.reviewers) that are only out of today's daily_usd: [{who, why}]. They can review the
    work of `writers` again tomorrow, as a subscription can when its quota is back."""
    from .writers import writer_vendor
    out = {}
    for rung, why in unusable.items():
        agent = str(rung).split(":")[0]
        try:
            left = daymoney.left(p, cfg, agent)[0] if writer_vendor(agent, writers, cfg) is False and _limit_written(cfg, agent) else None
            if left is not None and left <= 0:
                out[agent] = {"who": agent, "why": why if why.startswith(agent) else f"{agent}: {why}"}
        except (TypeError, ValueError):
            continue
    return list(out.values())


def _past_plan(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple) -> list[dict]:
    """Those of `unusable` whose plan is nearly used up and would go on for money: [{who, why, until}]. They can review
    once it is reset, or the person agrees."""
    from .available import paid_hold, paid_why
    from .rungs import split_spec
    from .writers import writer_vendor
    out: dict[str, dict] = {}
    for rung in unusable:
        try:
            agent, model, _ = split_spec(rung)
            could = writer_vendor(agent, writers, cfg) is False and _here(cfg, agent, model)
            held = paid_hold(p, cfg, agent, model) if could else None
        except (TypeError, ValueError):
            continue
        if held:
            ends = held[2]["resets_at"]
            out.setdefault(agent, {"who": agent, "why": f"{agent}: {paid_why(held)}", **({"until": ends} if ends else {})})
    return list(out.values())


def not_today(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple, named: bool = False) -> list[dict]:
    """Agents of other companies than `writers` that review.reviewers leaves out, but only for now: [{who, why}]. Out of
    today's daily_usd, its plan would go on for money (`until` its reset), or its read-only limit did not hold when it was last
    looked at (ccx/selfcheck.py). `named`: only those of `unusable`, the person asked for nobody else."""
    from .agents import others, unsafe_to_read
    from .writers import writer_vendor
    # A quota reset or a repaired CLI cannot lift the person's exclusion, even for a saved reviewer.
    excluded = (cfg.get("review") or {}).get("takes_no_part") or ()
    if excluded:
        unusable = {r: why for r, why in unusable.items() if str(r).strip().partition(":")[0] not in excluded}
    out = {x["who"]: x for x in done_for_today(p, cfg, unusable, writers) + _past_plan(p, cfg, unusable, writers)}
    for agent in dict.fromkeys([*(str(rung).split(":")[0] for rung in unusable), *([] if named else others("", cfg, tier="T1"))]):
        if agent in excluded:
            continue
        if agent not in out and writer_vendor(agent, writers, cfg) is False and (why := unsafe_to_read(p, cfg, agent)):
            out[agent] = {"who": agent, "why": why}
    return list(out.values())


def may_come_back(p: Paths, cfg: dict, unusable: dict[str, str], writers: tuple) -> bool:
    """Is one of `unusable` barred only by its key or its money, which may be there in another terminal or tomorrow?"""
    from .rungs import split_spec                           # one named for a run may be the agent alone
    from .writers import writer_vendor
    for rung in unusable:
        try:
            agent, model, _ = split_spec(str(rung).strip())
            if agent in ((cfg.get("review") or {}).get("takes_no_part") or ()):
                continue
            if writer_vendor(agent, writers, cfg) is False and _here(cfg, agent, model) and not_payable(
                    cfg, agent, model, p if model else None):                      # no model has no price: no money is short
                return True
        except (TypeError, ValueError):
            continue
    return False


def limits(p: Paths, cfg: dict, agent: str, model: str, req: Request, record: dict, usd: float) -> tuple[dict, str]:
    """(the Request fields that keep one review by `agent` within what is left, why there is nothing left for it). Left:
    of its daily_usd after what it spent today and in this run, and of the run's --max-usd after the run's attempts and
    `usd` for its reviews so far. ({}, "") for a subscription. The session is kept: that is where ccx reads what a
    review used while it works (ccx/recover.py so_far), so that it can be stopped at the cap."""
    quota.read_again(p, agent)            # the work it reviews may have taken hours
    quotaprobe.maybe_refresh(p, cfg, [agent])       # as its run would, too late for another reviewer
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
