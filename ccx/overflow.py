"""Paid use past a subscription: Claude's extra usage, Codex's credits, Antigravity's AI credits. With that switch on, a
tool does not stop when the plan's quota is used up: it goes on, for real money, and no error says so. So a tool whose
switch is on, or not known, gets no new work once little of its quota is left, unless the person agreed.

Where the switch is read (never from a key or a login file): in the quota readings ccx keeps anyway (`paid` on a row, put
there by the adapters), or where the tool's own settings say it (an adapter's `paid_overflow`). What cannot be read is
what the person said in quota.paid_overflow, and until they have looked it counts as on."""
from __future__ import annotations

import os
import re
import time

KEY = "quota.paid_overflow"
ALONE = "CCX_ALONE"             # set for what ccx's alarm starts with nobody there (ccx/commands/go_on.py)
WORDS = ("on", "off", "ok")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def fits(word: str) -> bool:
    if word in WORDS:
        return True
    try:
        return bool(_DAY.fullmatch(word)) and bool(time.strptime(word, "%Y-%m-%d"))
    except ValueError:
        return False


def said(cfg: dict) -> dict[str, str]:
    """{agent: what the person said of it}; an entry in another form says nothing."""
    items = (cfg.get("quota") or {}).get("paid_overflow")
    out = {}
    for item in items if isinstance(items, list) else ():
        agent, _, word = str(item).partition("=")
        if fits(word.strip()):
            out[agent.strip()] = word.strip()
    return out


def both(here: dict, there: dict) -> list[str]:
    """What holds after settings from elsewhere came in: a yes to go on only where both say it; of the rest, this computer's
    word, else an "on" from there. `here`, `there`: {"quota.paid_overflow": ...}."""
    a, b = (said({"quota": {"paid_overflow": x.get(KEY)}}) for x in (here, there))
    return [f"{k}={v}" for k, v in {**b, **a}.items() if v == "on" or k in a and (v == "off" or b.get(k) == v)]


def subscription(cfg: dict, agent: str) -> bool:
    """A tool on a plan whose quota ccx can read. The others are counted per token, or nothing says what is left."""
    from . import agents
    if agent not in agents.NAMES or agent in (cfg.get("providers") or {}):
        return False
    ad = agents.get(agent)
    return not ad.pay_per_token and bool(ad.quota_source or ad.ask_quota)


def state(cfg: dict, agent: str, readings: list[dict]) -> dict:
    """{"on": bool, "source": "read" | "person" | "assumed", "agreed": may it go on past the plan}, with "at" (when it
    was read) and "until" (the last day of a yes that ends). A reading holds before "off"; "on" holds before a reading,
    which may be from before the person switched it on."""
    from . import agents
    word, ad = said(cfg).get(agent), agents.get(agent)
    out: dict = {"on": True, "source": "assumed", "agreed": word == "ok"}
    if word and word not in WORDS:
        out.update(agreed=time.strftime("%Y-%m-%d") <= word, until=word)
    if word == "on":
        return {**out, "source": "person"}
    if ad.paid_overflow:
        now = ad.paid_overflow()
        if now is not None:
            return {**out, "on": now, "source": "read", "at": time.time()}
    else:
        last = max((r for r in readings if type(r.get("paid")) is bool), key=lambda r: r["ts"], default=None)
        if last:
            return {**out, "on": last["paid"], "source": "read", "at": last["ts"]}
    if word:                                   # a yes to go on is one for a switch that is on
        out.update(on=word != "off", source="person")
    return out


def held(st: dict) -> bool:
    """No new work for it once little of its quota is left. A yes is for work the person starts: with nobody there ccx waits
    for the reset instead."""
    return st["on"] and not (st["agreed"] and not os.environ.get(ALONE))


def command(cfg: dict, agent: str, word: str) -> str:
    """The `ccx config set` that says this of one tool and keeps what was said of the others."""
    items = ";".join(f"{a}={w}" for a, w in {**said(cfg), agent: word}.items())
    return f'ccx config set {KEY} "{items}"'
