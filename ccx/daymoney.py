"""The day's money of an account billed per token ([providers.*], dsh): `daily_usd` caps what all agents that spend from the
same account cost together, and runs that work at the same time each take a part of it before they start.

Which agents share an account is told by the names in the settings, never by a key's value. Nothing is kept beside the
ledger and the run records: a run's part is `day_part` in its own record (metering.day_part), so what it did not use is
free again when the run ends, and when its ccx process died."""
from __future__ import annotations

import socket
import time
from contextlib import suppress
from urllib.parse import urlsplit

from . import ledger, livecap, oslock
from .childenv import CLAUDE_LOGIN, GEMINI_LOGIN, OPENAI_LOGIN, args_key_names, override_values
from .config import MODULES, LimitWrong, billing_table, daily_cap, paid_total, unknown_run_usd, warn_once
from .metering import amount, day_known, day_lost, day_part, day_rest, day_settle
from .runners import ccx_alive

LOCK = "day-money.lock"
TOTAL = "run.paid_daily_usd"
SPARE = 0.25            # of a cap: kept for the requests already on their way when the rest is used up. What one costs is known when it is over
TILL_READ = "until it can be read or, for a damaged one, until midnight"
WAIT = 30.0             # the lock is held for a look at the ledger and one record written
CLOSING = 10.0          # reading an ended run's files back takes a moment
SIGN_IN = (*CLAUDE_LOGIN, *OPENAI_LOGIN, *GEMINI_LOGIN)       # what the CLIs a provider can run on sign in with


def _marks(cfg: dict, agent: str) -> set[str]:
    """What names the account of `agent`: `account` where the person wrote one, else the variable of the key it signs in
    with and the address that is sent to; without either, its vendor."""
    from . import agents
    pv = (cfg.get("providers") or {}).get(agent)
    own = billing_table(cfg, agent) or {}
    if own.get("account"):
        return {f"account {own['account']}"}
    if pv is None:
        keys, places = {k.upper() for k in agents.get(agent).login_env}, []
    else:
        env = {str(k).upper(): str(v) for k, v in (pv.get("env") or {}).items()}
        keys = args_key_names(pv) | {env[k][1:].upper() for k in SIGN_IN if env.get(k, "").startswith("$") and env[k][1:]}
        places = [v for k, v in env.items() if k.endswith("_BASE_URL")] + override_values(pv, "base_url")
    hosts = {h for x in places if (h := _host(x))}
    return {f"key {k}" for k in keys} | {f"host {h}" for h in hosts} or {f"vendor {agents.vendor(agent, cfg)}"}


def _host(address: str) -> str:
    try:
        return urlsplit(address).netloc.rpartition("@")[2].lower() if "://" in address else ""
    except ValueError:              # not an address: the CLI itself says so when it is used
        return ""


def paid(cfg: dict) -> list[str]:
    from .agents import all_adapters
    return [*dict.fromkeys([*(cfg.get("providers") or {}), *(a.name for a in all_adapters() if a.pay_per_token)])]


def wrong(cfg: dict) -> dict[str, str]:
    """{agent: why} of those whose limit is no amount: none of them starts."""
    said = {}
    for a in paid(cfg):
        try:
            limits(cfg, a)
        except ValueError as e:
            said[a] = str(e)
    return said


def account(cfg: dict, agent: str) -> list[str]:
    """`agent` and every other one that spends from the same account."""
    marks = {a: _marks(cfg, a) for a in dict.fromkeys([agent, *paid(cfg)])}
    same, seen = {agent}, set(marks[agent])
    while more := {a for a, m in marks.items() if a not in same and m & seen}:
        same |= more
        seen = seen.union(*(marks[a] for a in more))
    return sorted(same)


def limits(cfg: dict, agent: str) -> list[tuple[float, list[str], str]]:
    """What holds `agent` to an amount a day: [(USD, whose money counts, the setting)]; [] for a subscription."""
    out = []
    if (cap := daily_cap(cfg, agent)) is not None:
        unknown_run_usd(cfg, agent)              # a wrong amount there is said before anything starts
        out.append((cap, account(cfg, agent), "daily_usd"))
    if agent in (everyone := paid(cfg)) and (total := paid_total(cfg)):
        out.append((total, sorted(everyone), TOTAL))
    return out


def held(cfg: dict, plan: list[dict]) -> set[str]:
    """The agents of a plan that an amount a day holds."""
    return {x["agent"] for x in plan if limits(cfg, x["agent"])}


def _died(rec: dict, run_dir) -> bool:
    """Is the ccx process of a `running` record gone? Before its agent starts only `started_by` names that process."""
    from .recover import gone
    by = rec.get("started_by")
    if not rec.get("ccx_pid") and isinstance(by, dict) and by.get("host") == socket.gethostname():
        return not ccx_alive({"ccx_pid": by.get("pid"), "ccx_start": by.get("start"), "host": by["host"]})
    return gone(rec, run_dir, time.time())


def _shares(x, names: list[str]) -> bool:
    """Is the part `x` (or what was lost of one) of this account's money?"""
    return isinstance(x, dict) and isinstance(x.get("with"), list) and any(a in names for a in x["with"])


def _unsaid(cfg: dict, module, usd) -> float:
    """What a run of `module` counts as when it did not say what it used: what the settings say now, and what they said
    when it started (`usd`) once it is turned off, or while its own limit is written wrong."""
    with suppress(LimitWrong):
        if isinstance(module, str) and module in MODULES:
            return unknown_run_usd(cfg, module)
    return amount(usd)


def _lost(cfg: dict, parts, names: list[str]) -> float:
    """What of them (metering.day_lost) was this account's money."""
    return sum(_unsaid(cfg, x["module"], x.get("usd")) if x.get("module") else amount(x.get("usd"))
               for x in parts if _shares(x, names)) if isinstance(parts, list) else 0.0


def _holds(cfg: dict, rec: dict) -> float:
    """What a run at work keeps from the others. A module's: never less than it counts as if it does not say what it used."""
    part = day_part(rec)
    return max(day_rest(rec), _unsaid(cfg, part["module"], part.get("unknown_usd")) if part.get("module") else 0.0)


def _turned_off(cfg: dict, whose, names: list[str], total: bool) -> list[str]:
    """Those of `whose` that are no agents any more (a module that was turned off) and spent this money today."""
    if not isinstance(whose, list) or not (total or any(a in names for a in whose)):
        return []
    known = {*names, *paid(cfg)}
    return [a for a in whose if isinstance(a, str) and a not in known]


def _count(p, cfg: dict, names: list[str], total: bool, mine: dict | None) -> tuple[float, dict[str, float], list[str], list, list[str]]:
    """(USD spent today, {run at work: what it holds}, runs with a cost nobody knows, folders of dead ones not closed, runs
    that had to do with today and whose record cannot be read).
    total: of all accounts together."""
    from .recover import seen_last
    # read once: a run whose row is written meanwhile is met below by its record, and only there
    rows, midnight = [r for r in ledger.rows(p) if not r.get("type")], ledger.midnight()
    spent, held, unknown, dead, dark = ledger.spent_today(p, *names, among=rows), {}, [], [], []
    for r in rows:
        if not (r.get("day_lost") or r.get("day_with")) or ledger.day_of(r) < midnight:
            continue
        gone = _turned_off(cfg, r.get("day_with"), names, total)
        spent += ledger.spent_today(p, *gone, among=[r])
        if lost := _lost(cfg, r.get("day_lost"), [*names, *gone]):
            spent += lost
            unknown.append(r["run_id"])
    every = names                                             # the loop adds to `names` what a record was shared with
    done, own = {r.get("run_id") for r in rows}, (mine or {}).get("run_id")
    if mine and own not in done:
        lost = _lost(cfg, day_lost(mine), names)
        spent += day_known(mine, names) + lost
        unknown += [own or "this run"] if lost else []
    first = time.strftime("%Y%m%d", time.localtime(midnight - 2 * 86400))
    for f in ledger.record_files(p):
        rid = f.parent.name
        if rid in done or rid == own or rid[:8] < first:
            continue
        rec, why = ledger.look_record(f)
        if rec is None and why != ledger.MISSING:
            if _alive_since(f.parent, midnight):
                dark.append(rid)
            else:
                warn_once(f"{ledger.cannot_read(rid)}: it was last at work before today, so it is not counted")
        rec = rec or {}
        part = day_part(rec)
        names = [*every, *(_turned_off(cfg, part["with"], every, total) if part.get("module") else ())]
        part, lost = part if _shares(part, names) else {}, _lost(cfg, part.get("lost"), names)
        if not part and not lost and not any(a.get("agent") in names for a in ledger.attempts_of(rec)):
            continue
        working, when = rec.get("state") == "running", ledger.day_of({"day_ts": part.get("till") or part.get("since"), "ts": rec.get("ts")})
        cut = working and _died(rec, f.parent)
        if cut:                 # counted as it will be when it is closed: all of its part if its agent had started
            dead.append(f.parent)
            working, when = False, seen_last(f.parent)
        holds = working and part.get("held")
        if not holds and when < midnight:
            continue
        lost = _lost(cfg, day_lost(rec, at_work=cut and bool(rec.get("ccx_pid"))), names)
        spent += day_known(rec, names) + lost
        if lost:
            unknown.append(rid)
        if holds:
            held[rid] = _holds(cfg, rec)
    return spent, held, unknown, dead, dark


def _alive_since(folder, midnight: float) -> bool:
    """Has a run whose record cannot be read shown a sign of life since then? True when nobody can tell."""
    for files in ((folder / "beat", folder / "run.json"), (folder,)):       # closed to this user: a record is replaced whole, which its folder shows
        seen = []
        for f in files:
            with suppress(OSError):
                seen.append(f.stat().st_mtime)
        if seen:
            return max(seen) >= midnight
    return True


def _least(p, cfg: dict, held_to: list[tuple], agent: str, mine: dict | None) -> tuple[float, str, list, tuple, float, list[str]]:
    """(USD the tightest of `held_to` leaves, why there is nothing, dead runs not closed, that limit, what of it is taken, runs
    whose record cannot be read)."""
    found = [(*_rest(p, cfg, *x, agent, mine), x) for x in held_to]
    rest, why, _, taken, dark, tightest = min(found, key=lambda x: x[0])
    return rest, why, [d for x in found for d in x[2]], tightest, taken, dark


def _rest(p, cfg: dict, cap: float, names: list[str], key: str, agent: str, mine: dict | None) -> tuple[float, str, list, float, list[str]]:
    spent, held, unknown, dead, dark = _count(p, cfg, names, key == TOTAL, mine)
    taken = spent + sum(held.values())
    rest = cap * (1 - SPARE) - taken
    if dark:
        return min(rest, 0.0), (f"{agent}: {'; '.join(map(ledger.cannot_read, dark))}. What it holds or has cost is not known, so all of "
                                f"today's budget counts as taken ({key} = {cap:g}), {TILL_READ}; or pick another agent"), dead, max(taken, cap), dark
    if rest > 0:
        return rest, "", dead, taken, dark
    others = f", shared by {', '.join(names)}" if len(names) > 1 else ""
    why = f"{agent}: today's budget is used up ({key} = {cap:g}{others}, {SPARE:.0%} of it kept for a request on its way; ${spent:.4f} spent"
    if held:
        why += f", ${sum(held.values()):.4f} held by {', '.join(sorted(held))} until it ends"
    if unknown:
        why += f"; what {', '.join(unknown)} cost is not known, so all it was given counts"
    for a in names if unknown or held else ():
        if a in MODULES and a not in wrong(cfg):
            why += f"; a run of {a} that does not say what it used counts as {unknown_run_usd(cfg, a):g} ([pay_per_token.{a}] unknown_run_usd)"
    return rest, why + ")", dead, taken, dark


def left(p, cfg: dict, agent: str, mine: dict | None = None) -> tuple[float | None, str]:
    """(USD of the day `agent` may still take, why there is nothing). None: nothing limits it. `mine`: the record of the run
    that asks, counted as it is now and without what it holds."""
    held_to = limits(cfg, agent)
    if not held_to:
        return None, ""
    rest, why, dead, *_ = _least(p, cfg, held_to, agent, mine)
    if dead:                                      # what it cost can be read back, and the rest of its part is free again
        from .recover import being_closed
        from .snapshots import sweep
        sweep(p)
        rest, why, dead, *_ = _least(p, cfg, held_to, agent, mine)
        end = time.monotonic() + CLOSING
        while any(map(being_closed, dead)) and time.monotonic() < end:         # another ccx reads back what it cost
            time.sleep(0.2)
            rest, why, dead, *_ = _least(p, cfg, held_to, agent, mine)
    return rest, why


def take(p, cfg: dict, agent: str, record: dict, write, most: float | None = None, named: bool = False) -> tuple[dict | None, dict | None]:
    """Before an attempt by `agent`: (the limit livecap.Cap holds it to, None), or (None, why it may not start: what
    record["max_usd"] says, or {"busy": ...}); (None, None) when nothing limits it. The first attempt sets the part of the
    whole run: `most`, what is left of its own cap, when that was `named` for this job; else no more than half of what is left
    of the day, so that others can start beside it. Looked up and written down (`write`) under one lock."""
    held_to = limits(cfg, agent)
    if not held_to:
        return None, None
    names = account(cfg, agent)                   # the part is this account's, also when only the total holds it
    left(p, cfg, agent, record)                   # closes what died, which can take a while: not under the lock
    try:
        with oslock.hold(p.state / LOCK, WAIT, "today's spending"):
            rest, why, _, (cap, whose, key), taken, dark = _least(p, cfg, held_to, agent, record)
            if rest <= 0:
                return None, {"cap": cap, "spent": round(taken, 4),
                              "day": {"with": whose, "daily_usd": cap, "setting": key, "why": why, **({"unreadable": dark} if dark else {})}}
            part, known = day_part(record), day_known(record, names)
            if part.get("over") or not _shares(part, names):
                usd = min(rest if named else rest / 2, most if most and most > 0 else rest)
                part = {"usd": round(usd, 6), "with": names, "daily_usd": cap, "setting": key, "since": time.time(), "base": round(known, 6),
                        **({"lost": part["lost"]} if part.get("lost") else {})}
            day, used = {k: part[k] for k in ("usd", "with", "daily_usd", "setting") if k in part}, round(known - amount(part.get("base")), 6)
            if part["usd"] <= used:
                return None, {"cap": part["usd"], "spent": used, "day": day}
            record["day_part"] = {**{k: v for k, v in part.items() if k not in ("module", "unknown_usd")}, "held": True,
                                  "n": len(ledger.attempts_of(record)),
                                  **({"module": agent, "unknown_usd": unknown_run_usd(cfg, agent)} if agent in MODULES else {})}
            write()
            return {"cap": min(part["usd"], used + rest), "spent": used, "day": day}, None
    except oslock.Busy as e:
        return None, {"busy": f"{agent}: {e}"}


def start(p, cfg: dict, agent: str, req, record: dict, write, later: list[dict], spent: float) -> tuple[dict | None, dict | None]:
    """`take` for the next attempt of a run that has `spent` so much and has the rungs `later` after this one: (the limit, None),
    or (None, {"why", "kind": how the run ends, "skip": how many of `later` to pass over}). What is left of the day can have
    changed since the plan was made. `skip` is None when the run ends here: only a run that has worked goes on with an agent
    this money is not for."""
    day, none_left = take(p, cfg, agent, record, write, None if req.max_usd is None else req.max_usd - req.chain_usd - spent,
                          named=req.max_usd is not None and "max_usd" in req.caps_given and not req.usual_cap)
    if not none_left:
        return day, None
    if "busy" in none_left:
        return None, {"why": none_left["busy"], "kind": "error", "skip": None}
    others = [n for n, x in enumerate(later) if x["agent"] not in none_left["day"]["with"]] if record["attempts"] else []
    if not others:
        record["max_usd"] = {**none_left, "stopped_before": "attempt"}
    return None, {"why": livecap.said(none_left), "kind": "max_usd", "skip": others[0] if others else None}


def used(record: dict) -> float:
    """What this run has used of its part."""
    part = day_part(record)
    return round(day_known(record, part.get("with", ())) - amount(part.get("base")), 6)


def give(record: dict) -> None:
    """The attempt ended: what it did not use is free again with the next write of the record."""
    day_settle(record, time.time())
