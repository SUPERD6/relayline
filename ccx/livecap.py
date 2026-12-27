"""`--max-usd` and `--max-tokens` while a sub-agent works (#1616): is the cap reached with what the attempt in flight has
used so far (read back by `recover.so_far`)?

Every request a CLI finished is counted; the one it is waiting for is not, so a run can end one request over its cap.
Where a CLI's usage can be read before its end is said by its adapter (`usage_live`). For one that reports only at the end
the cap is looked at between the steps, as before, and the run says so before it starts."""
from __future__ import annotations

import sys
from pathlib import Path

from . import learn, sessions
from .ledger import sum_usage

EVERY = 5.0          # seconds between two looks

REST = "rest of the attempt"          # record["max_usd"]["stopped_before"] of an attempt stopped while it worked

LATE_NOTE = ("{flag} cannot stop {who} while it works: its usage is known only when it ends. The cap is looked at "
             "after each step; a long attempt is ended by its time limit ({minutes:g} min) / "
             "{who} 只在结束时报用量，{flag} 不能中途停它，只在每一步之后检查；单次尝试最长由时间上限（{minutes:g} 分钟）结束")


BLIND_NOTE = ("ccx: its session file records usage in a form this ccx does not know: {flag} cannot stop it as long "
              "as that is all there is")


def readable(cli: str) -> bool:
    from .agents import NAMES, get
    return cli in NAMES and bool(get(cli).usage_live)


def needs_session(req, cli: str) -> bool:
    """Has `req` a cap that could not stop this CLI without its session file, the only place that says what it has used so far?"""
    from .agents import NAMES, get
    return (req.max_usd is not None or req.max_tokens is not None) and cli in NAMES and get(cli).usage_live == "session" and not getattr(sessions.of(cli), "stream_floor", None)


def over(cli: str, stdout: str) -> bool:
    """Has it done its work and is only slow to go?"""
    from .agents import get
    return bool(get(cli).ended and get(cli).ended(stdout))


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


def with_own_prices(cli: str, usage: dict, session: str | None, cwd: Path, since: float, home: Path | None, price,
                    requests: list[dict] | None, flat: float) -> float:
    """The USD of an attempt whose reported `usage` holds its sub-agents' as well (Claude's), each part at its own model's
    price, as the cap counts it while it works and `with_children` one that was cut (#1650). `requests`: its own
    conversation's; `flat`: all of it at the attempt's price, kept when the parts do not fit into the whole."""
    try:
        parts = children(cli, session, cwd, since, home) if session else []
        own = {k: v - sum(u.get(k) or 0 for _, u, _ in parts) for k, v in usage.items()}
        # a sub-agent can write the 5-minute cache where the session's total was read as 1-hour throughout
        if "cache_write_1h_tokens" in own:
            own["cache_write_1h_tokens"] = max(0, min(own["cache_write_1h_tokens"], own.get("cache_write_tokens") or 0))
        if not parts or min(own.values()) < 0:
            return flat
        return (price((None, own, requests)) or 0.0) + sum(price(x) or 0.0 for x in parts)
    except Exception:  # noqa: BLE001 — accounting must never break a run
        return flat


def blind_note(n: int) -> str:
    from .agents.codex_log import UNKNOWN_FORM
    return (f"{n} session(s) of its own sub-agents record {UNKNOWN_FORM} or cannot be read: no spending cap "
            "counts them (nor do --max-usd and --max-tokens), and the cost of this attempt is unknown")


def session_now(record: dict, resumed: str | None, forking: bool) -> str | None:
    """The session whose files to read: the one the CLI named, before that the one being resumed. A fork gets a new
    one, so until it is named there is none: the lead may be working on in its own."""
    return record.get("session_id") or (None if forking else resumed)


def tokens(usage: list[dict | None]) -> dict:
    """{"tokens": all of them, each counted once: fresh input, cache writes, cache reads and output (as [lanes]
    max_tokens does), "cache_reads": how many of them were cache reads}."""
    t = sum_usage([{"usage": u} for u in usage])
    return {"tokens": t["input"] + t["cached"] + t["output"], "cache_reads": t["cached"]}


def reached(req, record: dict, usd: float, used: int) -> dict | None:
    """The cap this delegation is at or over, as record["max_usd"] says it (`unit` only for the one in tokens); `usd`,
    `used`: what its attempts and its review came to."""
    if getattr(req, "max_usd", None) is not None and req.max_usd <= (spent := getattr(req, "chain_usd", 0.0) + usd):
        return {"cap": req.max_usd, "spent": round(spent, 4)}
    if getattr(req, "max_tokens", None) is not None and req.max_tokens <= (spent := getattr(req, "chain_tokens", 0) + used):
        return {"cap": req.max_tokens, "spent": spent, "unit": "tokens"}
    return None


def flag(cap: dict) -> str:
    return "--max-tokens" if cap.get("unit") == "tokens" else "--max-usd"


def flags(usd: float | None, tokens: int | None) -> str:
    """The caps that are set, as one names them."""
    return " / ".join(f for f, x in (("--max-usd", usd), ("--max-tokens", tokens)) if x is not None)


def amount(cap: dict, key: str = "cap", digits: str = "g") -> str:
    """`cap` or `spent` of such a record, for a sentence."""
    return f"{cap[key]:,} tokens" if cap.get("unit") == "tokens" else f"${cap[key]:{digits}}"


def said(hit: dict) -> str:
    """A stop at the run's part of the day's money (ccx/daymoney.py), in words."""
    day = hit["day"]
    return day.get("why") or (
            f"its part of today's money for {', '.join(day['with'])} is used up: about {amount(hit, 'spent', '.4f')} of "
            f"{amount(hit, 'cap', '.4f')} ({day.get('setting') or 'daily_usd'} = {day['daily_usd']:g})")


def go_on(hit: dict) -> str:
    """What going on after such a stop does, for a sentence."""
    return "takes a new part of today's money once that record can be read" if hit["day"].get("unreadable") else GO_ON


GO_ON = "takes a new part of what is left today (when nothing is: wait until tomorrow, or raise daily_usd, or run.paid_daily_usd, in your ccx/settings.toml or, where it is not there, tiers.toml)"


class Cap:
    """The caps of one attempt. `spent`: what the delegation had cost before it; `usage(text)`: so_far; `price(part)`:
    its USD; `tokens`: (the cap in tokens or None, those used before it). `cap` is None when only the other one can hold.
    `day`: {"cap", "spent", "day"} of its part of the day's money, as `hit` has it (daymoney.take), a third cap.
    `unread(text)`: whether it has used something that cannot be read. watch() is `runners.execute`'s, called in another
    thread than add()."""

    def __init__(self, cap: float | None, spent: float, price, usage, unread=None,
                 tokens: tuple[int | None, int] = (None, 0), day: dict | None = None):
        self.day = day
        self.cap, self.spent, self.price, self.usage, self.tokens, self.unread = cap, spent, price, usage, tokens, unread
        self.lines: list[str] = []
        self.hit = None              # the cap that was reached and what the delegation had come to by then

    def add(self, line: str) -> None:
        self.lines.append(line)

    def watch(self):
        text = "".join(self.lines)
        parts = self.usage(text)
        usd = [x for x in map(self.price, parts) if x is not None] if self.cap is not None or self.day else []
        most, before = self.tokens
        used = tokens([x[1] for x in parts])["tokens"] if most is not None else 0
        if not usd and not used and self.unread and self.unread(text):
            self.unread = None         # said once; what can be read later still counts
            print(BLIND_NOTE.format(flag=flags(self.cap, most) or "daily_usd"), file=sys.stderr, flush=True)
        if usd and self.cap is not None and self.spent + sum(usd) >= self.cap:
            self.hit = {"cap": self.cap, "spent": round(self.spent + sum(usd), 4)}
        elif used and before + used >= most:
            self.hit = {"cap": most, "spent": before + used, "unit": "tokens"}
        elif usd and self.day and self.day["spent"] + sum(usd) >= self.day["cap"]:
            self.hit = {**self.day, "spent": round(self.day["spent"] + sum(usd), 4)}
            return "max_usd", f"{said(self.hit)}; what it changed is kept"
        else:
            return None
        return "max_usd", (f"budget cap reached while it worked: about {amount(self.hit, 'spent', '.4f')} of "
                           f"{amount(self.hit)} ({flag(self.hit)}); what it changed is kept")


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
                unread=None, tokens: tuple[int | None, int] = (None, 0), day: dict | None = None) -> Cap | None:
    """None: no cap, a CLI that reports only at its end, or a model without a price and no cap in tokens (the receipt says
    both)."""
    if (cap is not None or day) and learn.price_usd(p, agent, model, {"output_tokens": 1}) is None:
        cap = day = None
    if (cap is None and tokens[0] is None and not day) or not readable(cli):
        return None
    return Cap(cap, spent, pricer(p, agent, model, since), usage, unread, tokens, day)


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


def late(cap: float | None, plan: list[dict], clis: dict, minutes: float, tokens: int | None = None, daily=()) -> dict | None:
    """The agents of a plan the caps cannot stop while they work, for the receipt, the dry run and stderr. `daily`: those that
    the day's money holds (daymoney.held)."""
    who = sorted({x["agent"] for x in plan if (cap is not None or tokens is not None or x["agent"] in daily)
                  and not readable(clis.get(x["agent"], x["agent"]))})
    given = " / ".join(filter(None, (flags(cap, tokens), "daily_usd" if set(who) & set(daily) else "")))
    return {"cap": cap, **({"max_tokens": tokens} if tokens is not None else {}), "agents": who,
            "note": LATE_NOTE.format(flag=given, who=", ".join(who), minutes=minutes)} if who else None


def unpriced(p, cap: float | None, plan: list[dict], minutes: float, tokens: int | None = None) -> dict | None:
    """#1060: with --max-usd set, the rungs of the plan that have no price: their cost is unknown, so the cap holds
    for the priced part only (the run is not stopped because of it). None without a cap or without such a rung."""
    bad = [] if cap is None else [f"{x['agent']}:{x.get('model') or '(default)'}" for x in plan
                                  if learn.price_usd(p, x["agent"], x.get("model") or "", {"input_tokens": 1}) is None]
    if not bad:
        return None
    en, zh = ((f"a long attempt of theirs is ended by its time limit ({minutes:g} min)",
               f"它们的单次尝试最长由时间上限（{minutes:g} 分钟）结束") if tokens is None else
              (f"for them --max-tokens {tokens} is the cap that counts", f"管住它们的是 --max-tokens {tokens}"))
    return {"cap": cap, "unpriced": bad,
            "note": (f"--max-usd counts only priced attempts; no price for {', '.join(bad)}, so if a run reaches them "
                     f"their cost may be unknown and the cap may not fully hold; {en} / "
                     f"走到这些型号时费用可能未知，上限可能只按已知部分计算；{zh}")}


def say_on_the_way(p, req, record: dict, spec: dict, cli: str, minutes: float, daily=()) -> None:
    """`late` and `unpriced` for the attempt that starts now, when the run moved to an agent or a model it did not say it of
    at the start."""
    now = late(req.max_usd, [spec], {spec["agent"]: cli}, minutes, req.max_tokens, daily)
    if now and spec["agent"] not in (record.get("max_usd_late") or {}).get("agents", ()):
        print(f"ccx: {now['note']}", file=sys.stderr, flush=True)
        record["max_usd_late"] = now
    none, said_of = unpriced(p, req.max_usd, [spec], minutes, req.max_tokens), set(record.get("max_usd_no_price") or ())
    if none and not said_of.issuperset(none["unpriced"]):
        print(f"ccx: {none['note']}", file=sys.stderr, flush=True)
        record["max_usd_no_price"] = sorted(said_of | set(none["unpriced"]))
