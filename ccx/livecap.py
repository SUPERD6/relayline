"""`--max-usd` while a sub-agent works (#1616): what the attempt in flight has used so far, and whether the cap is reached.

Every request a CLI finished is counted; the one it is waiting for is not, so a run can end one request over its cap.
Where a CLI's usage can be read before its end is said by its adapter (`usage_live`). For one that reports only at the end
the cap is looked at between the steps, as before, and the run says so before it starts."""
from __future__ import annotations

import sys
from pathlib import Path

from . import learn, sessions

EVERY = 5.0          # seconds between two looks

REST = "rest of the attempt"          # record["max_usd"]["stopped_before"] of an attempt stopped while it worked

LATE_NOTE = ("--max-usd cannot stop {who} while it works: its usage is known only when it ends. The cap is looked at "
             "after each step; a long attempt is ended by its time limit ({minutes:g} min) / "
             "{who} 只在结束时报用量，--max-usd 不能中途停它，只在每一步之后检查；单次尝试最长由时间上限（{minutes:g} 分钟）结束")


BLIND_NOTE = ("ccx: its session file records usage in a form this ccx does not know: --max-usd cannot stop it as long "
              "as that is all there is")


def readable(cli: str) -> bool:
    from .agents import NAMES, get
    return cli in NAMES and bool(get(cli).usage_live)


def over(cli: str, stdout: str) -> bool:
    """Has it done its work and is only slow to go?"""
    from .agents import get
    return bool(get(cli).ended and get(cli).ended(stdout))


def so_far(cli: str, session: str | None, stdout: str, cwd: Path, since: float, before: dict | None = None,
           home: Path | None = None, kids: dict | None = None) -> list[tuple]:
    """What this attempt's finished requests used, as (model or None for the attempt's own, usage, the usage of each
    request or None); [] when nothing can be read yet. `kids`: Codex's own sub-agents counted so far; None when the
    attempt may have none, of either CLI (their files are then not looked for)."""
    from .agents import get
    from .recover import partial_usage, stream_floor
    # nothing left to stop. Not taken from the parsed result: what a CLI at work says can hold JSON that looks like one
    if over(cli, stdout):
        return []
    if get(cli).usage_live == "stream":
        usage = get(cli).parse(stdout, "", 0, None).usage
        return [(None, usage, None)] if usage else []
    by_request = getattr(sessions.of(cli), "by_request", None)
    if by_request and session:
        usage, requests = by_request(session, cwd, since, home)
        own = [(None, usage, requests)] if any(usage.values()) else []
    else:
        usage = partial_usage(cli, session, stdout, cwd, since=since, before=before, home=home)[0]
        own = [(None, usage, None)] if usage else []
    if not own:                                   # no transcript (an ephemeral run): what its stream surely shows, its
        floor = stream_floor(cli, stdout)         # sub-agents' requests possibly among it
        if floor and get(cli).turns_after_result and before is None:      # with its first turn's, as on the receipt
            floor = at_least(get(cli).parse(stdout, "", 0, None).usage, floor)
        return [(None, floor, None)] if floor else []
    return own + (children(cli, session, cwd, since, home, kids) if session and kids is not None else [])


def at_least(usage: dict | None, floor: dict) -> dict:
    """`usage` with every count raised to `floor`'s: two readings of one attempt, each of which may miss a part."""
    return {**(usage or {}), **{k: max(v, (usage or {}).get(k) or 0) for k, v in floor.items()}}


def children(cli: str, session: str, cwd: Path, since: float, home: Path | None = None, kids: dict | None = None,
             counted: bool = False, unread: list | None = None) -> list[tuple]:
    """The same for the attempt's own sub-agents, whose requests are in files of their own. `counted`: they go on the
    receipt now, so a tool that keeps what it counted in `kids` notes them there. `unread` gets the ids of those whose
    usage cannot be read."""
    read = getattr(sessions.of(cli), "children", None)
    return read(session, cwd, since, home, kids if counted else dict(kids or {}), unread) if read else []


def with_children(cli: str, usage: dict, session: str | None, cwd: Path, since: float, home: Path | None, kids: dict,
                  price, unread: list | None = None) -> tuple[dict, float]:
    """(the usage read back for an attempt that ended without its final usage line, with its own sub-agents' added,
    their USD): --max-usd counts them, and so does a normal end (#1734). The price is the cap's: Claude's each at its own
    model's, Codex's (their files are summed without a model) at the attempt's. Marks Codex's as counted in `kids`. With
    ids in `unread` the sum is a lower bound."""
    try:
        parts = children(cli, session, cwd, since, home, kids, counted=True, unread=unread) if session else []
        usd = sum(price(x) or 0.0 for x in parts)
    except Exception:  # noqa: BLE001 — accounting must never break a run
        parts, usd = [], 0.0
        if unread is not None:
            unread.append(session)
    out = dict(usage)
    for _model, u, _requests in parts:
        for k, v in u.items():
            out[k] = (out.get(k) or 0) + v
    return out, usd


def blind_note(n: int) -> str:
    from .agents.codex_log import UNKNOWN_FORM
    return (f"{n} session(s) of its own sub-agents record {UNKNOWN_FORM} or cannot be read: no spending cap "
            "counts them (nor does --max-usd), and the cost of this attempt is unknown")


def session_now(record: dict, resumed: str | None, forking: bool) -> str | None:
    """The session whose files to read: the one the CLI named, before that the one being resumed. A fork gets a new
    one, so until it is named there is none: the lead may be working on in its own."""
    return record.get("session_id") or (None if forking else resumed)


class Cap:
    """The cap of one attempt. `spent`: what the delegation had cost before it; `usage(text)`: so_far; `price(part)`:
    its USD. `unread(text)`: whether it has used something that cannot be read. watch() is `runners.execute`'s, called in another
    thread than add()."""

    def __init__(self, cap: float, spent: float, price, usage, unread=None):
        self.cap, self.spent, self.price, self.usage, self.unread = cap, spent, price, usage, unread
        self.lines: list[str] = []
        self.total = None            # what the delegation had cost when the cap was reached

    def add(self, line: str) -> None:
        self.lines.append(line)

    def watch(self):
        text = "".join(self.lines)
        usd = [x for x in map(self.price, self.usage(text)) if x is not None]
        if not usd and self.unread and self.unread(text):
            self.unread = None         # said once; what can be read later still counts
            print(BLIND_NOTE, file=sys.stderr, flush=True)
        if not usd or self.spent + sum(usd) < self.cap:
            return None
        self.total = round(self.spent + sum(usd), 4)
        return "max_usd", (f"budget cap reached while it worked: about ${self.total:.4f} of ${self.cap:g} (--max-usd); "
                           "what it changed is kept")


def pricer(p, agent: str, model: str, since: float | None):
    """The USD of a part of so_far or children, as the attempt is priced at its end: Haiku's long prompts, off-peak
    hours."""
    def price(part):
        its_model, used, requests = part
        usd = learn.price_usd(p, agent, its_model, used, ts=since, requests=requests) if its_model else None
        # a sub-agent's model without a price counts at the attempt's own, never as nothing
        return learn.price_usd(p, agent, model, used, ts=since, requests=requests) if usd is None else usd
    return price


def for_attempt(p, cap: float | None, spent: float, agent: str, cli: str, model: str, usage, since: float | None = None,
                unread=None) -> Cap | None:
    """None: no cap, a CLI that reports only at its end, or a model without a price (the receipt says both)."""
    if cap is None or not readable(cli) or learn.price_usd(p, agent, model, {"output_tokens": 1}) is None:
        return None
    return Cap(cap, spent, pricer(p, agent, model, since), usage, unread)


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
        try:
            why = cap.watch()
        except Exception:  # noqa: BLE001 — a look that fails must not keep the other one from being made
            why = None
        if not why and monotonic() >= due[0]:
            due[0] = monotonic() + every
            why = other()
        return why
    return both, min(EVERY, every)


def late(cap: float | None, plan: list[dict], clis: dict, minutes: float) -> dict | None:
    """The agents of a plan the cap cannot stop while they work, for the receipt, the dry run and stderr."""
    who = [] if cap is None else sorted({x["agent"] for x in plan if not readable(clis.get(x["agent"], x["agent"]))})
    return {"cap": cap, "agents": who, "note": LATE_NOTE.format(who=", ".join(who), minutes=minutes)} if who else None


def unpriced(p, cap: float | None, plan: list[dict], minutes: float) -> dict | None:
    """#1060: with --max-usd set, the rungs of the plan that have no price: their cost is unknown, so the cap holds
    for the priced part only (the run is not stopped because of it). None without a cap or without such a rung."""
    bad = [] if cap is None else [f"{x['agent']}:{x.get('model') or '(default)'}" for x in plan
                                  if learn.price_usd(p, x["agent"], x.get("model") or "", {"input_tokens": 1}) is None]
    if not bad:
        return None
    return {"cap": cap, "unpriced": bad,
            "note": (f"--max-usd counts only priced attempts; no price for {', '.join(bad)}, so if a run reaches them "
                     "their cost may be unknown and the cap may not fully hold; a long attempt of theirs is ended by its "
                     f"time limit ({minutes:g} min) / 走到这些型号时费用可能未知，上限可能只按已知部分计算；"
                     f"它们的单次尝试最长由时间上限（{minutes:g} 分钟）结束")}
