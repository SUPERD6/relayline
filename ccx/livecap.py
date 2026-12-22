"""`--max-usd` while a sub-agent works (#1616): what the attempt in flight has used so far, and whether the cap is reached.

Every request a CLI finished is counted; the one it is waiting for is not, so a run can end one request over its cap.
Where a CLI's usage can be read before its end is said by its adapter (`usage_live`). For one that reports only at the end
the cap is looked at between the steps, as before, and the run says so before it starts."""
from __future__ import annotations

from pathlib import Path

from . import learn

EVERY = 5.0          # seconds between two looks

LATE_NOTE = ("--max-usd cannot stop {who} while it works: its usage is known only when it ends. The cap is looked at "
             "after each step; a long attempt is ended by its time limit ({minutes:g} min) / "
             "{who} 只在结束时报用量，--max-usd 不能中途停它，只在每一步之后检查；单次尝试最长由时间上限（{minutes:g} 分钟）结束")


def readable(cli: str) -> bool:
    from .agents import NAMES, get
    return cli in NAMES and bool(get(cli).usage_live)


def so_far(cli: str, session: str | None, stdout: str, cwd: Path, since: float, before: dict | None = None,
           home: Path | None = None, kids: dict | None = None) -> dict:
    """The usage of this attempt's finished requests; {} when nothing can be read yet. `kids`: Codex's own sub-agents
    counted so far, None when it may have none (their session files are then not looked for)."""
    from .agents import get
    from .recover import partial_usage, stream_floor
    if get(cli).usage_live == "stream":
        return get(cli).parse(stdout, "", 0, None).usage or {}
    usage = partial_usage(cli, session, stdout, cwd, since=since, before=before, home=home)[0]
    if usage and cli == "codex" and session and kids is not None:
        from .agents.codex import _add_children
        usage = _add_children(usage, session, since, dict(kids))
    return usage or stream_floor(cli, stdout)     # no transcript (an ephemeral run): what its stream surely shows


class Cap:
    """The cap of one attempt. `spent`: what the delegation had cost before it. watch() is `runners.execute`'s."""

    def __init__(self, cap: float, spent: float, price, usage):
        self.cap, self.spent, self.price, self.usage = cap, spent, price, usage
        self.lines: list[str] = []
        self.total = None            # what the delegation had cost when the cap was reached

    def add(self, line: str) -> None:
        self.lines.append(line)

    def watch(self):
        usd = self.price(self.usage("".join(self.lines)))
        if usd is None or self.spent + usd < self.cap:
            return None
        self.total = round(self.spent + usd, 4)
        return "max_usd", (f"budget cap reached while it worked: about ${self.total:.4f} of ${self.cap:g} (--max-usd); "
                           "what it changed is kept")


def for_attempt(p, cap: float | None, spent: float, agent: str, cli: str, model: str, usage) -> Cap | None:
    """None: no cap, a CLI that reports only at its end, or a model without a price (the receipt says both)."""
    if cap is None or not readable(cli) or learn.price_usd(p, agent, model, {"output_tokens": 1}) is None:
        return None
    return Cap(cap, spent, lambda u: learn.price_usd(p, agent, model, u) if u else None, usage)


def together(cap: Cap | None, other, every: float):
    """(watch, how often to call it) for `execute`: the cap's look every EVERY seconds, `other` (the spending of its own
    sub-agents) as often as before."""
    if cap is None:
        return other, every
    from time import monotonic
    if other is None:
        return cap.watch, EVERY
    due = [monotonic() + every]

    def both():
        why = cap.watch()
        if not why and monotonic() >= due[0]:
            due[0] = monotonic() + every
            why = other()
        return why
    return both, min(EVERY, every)


def late(cap: float | None, plan: list[dict], clis: dict, minutes: float) -> dict | None:
    """The agents of a plan the cap cannot stop while they work, for the receipt, the dry run and stderr."""
    who = [] if cap is None else sorted({x["agent"] for x in plan if not readable(clis.get(x["agent"], x["agent"]))})
    return {"cap": cap, "agents": who, "note": LATE_NOTE.format(who=", ".join(who), minutes=minutes)} if who else None


def unpriced(p, cap: float | None, plan: list[dict]) -> dict | None:
    """#1060: with --max-usd set, the rungs of the plan that have no price: their cost is unknown, so the cap holds
    for the priced part only (the run is not stopped because of it). None without a cap or without such a rung."""
    bad = [] if cap is None else [f"{x['agent']}:{x.get('model') or '(default)'}" for x in plan
                                  if learn.price_usd(p, x["agent"], x.get("model") or "", {"input_tokens": 1}) is None]
    if not bad:
        return None
    return {"cap": cap, "unpriced": bad,
            "note": (f"--max-usd counts only priced attempts; no price for {', '.join(bad)}, so if a run reaches them "
                     "their cost may be unknown and the cap may not fully hold / "
                     "走到这些型号时费用可能未知，上限可能只按已知部分计算")}
