"""The lead's own context (proposal H10). Almost all spend is the lead re-reading its whole conversation every turn
(2026-10-24: sub-agents $0.34 vs the lead's own $5111 API-equivalent), so the cheapest saving is a short lead
conversation: big reads go to a sub-agent that hands back a conclusion, and a long conversation hands over to a fresh
one. This module measures it from the tools' own session files (no model calls) and words a hint."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .readscope import once

THRESHOLD = 150_000         # tokens a turn re-reads before the hint shows (about $0.03–0.60 a turn, by model)
EVERY = 20                  # then again this many turns later, and the gap doubles each time (#838)


def turn_tokens(u: dict) -> int:
    """What one request read: new input + cache writes + cache reads (output excluded)."""
    return int(u.get("input_tokens", 0) or 0) + int(u.get("cache_write_tokens", 0) or 0) \
        + int(u.get("cached_input_tokens", 0) or 0)


@once
def sessions(p, hours: float = 24.0, unread: list | None = None, compressed: bool = False) -> list[dict]:
    """Recent lead conversations, newest first: turns, what the last and the largest turn read, cost per turn (None: it
    is not known, no price for the model)."""
    from . import ledger, usage
    since = time.time() - hours * 3600
    mine = ledger.run_sessions(ledger.rows(p))
    evs, _ = usage.lead_events(since, mine, unread=unread, compressed=compressed)
    by: dict[tuple, list] = {}
    for e in evs:
        if e.get("role") == "lead":
            by.setdefault((e["agent"], e["session"]), []).append(e)
    out = []
    for (agent, sid), es in by.items():
        es.sort(key=lambda e: e["ts"])
        last = es[-1]
        read_only = {k: v for k, v in last["usage"].items() if k != "output_tokens"}
        spent = [request_usd(p, agent, e.get("model"), e["usage"]) for e in es]
        turn = request_usd(p, agent, last.get("model"), read_only)
        out.append({"agent": agent, "session": sid, "model": last.get("model"), "turns": len(es),
                    "last_turn_tokens": turn_tokens(last["usage"]),
                    "peak_turn_tokens": max(turn_tokens(e["usage"]) for e in es),
                    "usd_per_turn": None if turn is None else round(turn, 4),
                    "usd_total": None if None in spent else round(sum(spent), 2),
                    "last_ts": last["ts"]})
    out.sort(key=lambda s: s["last_ts"], reverse=True)
    return out


def request_usd(p, agent: str, model: str | None, usage: dict) -> float | None:
    """The price of one request, by its own length (some models take more for a long one); None: not known."""
    from . import learn
    usd = learn.price_usd(p, agent, model or "", usage, requests=[usage])
    return usd if any(usage.values()) else 0.0          # an API error's line names no model, and used nothing


def advice(s: dict, threshold: int = THRESHOLD) -> str:
    if s["last_turn_tokens"] < threshold:
        return ""
    from .lang import say
    usd = s["usd_per_turn"]
    return say("hint_context", k=f"{s['last_turn_tokens'] / 1000:,.0f}",
               usd=say("hint_usd_unknown") if usd is None else say("hint_usd", usd=f"{usd:.3f}"),
               turns=s["turns"], agent=s["agent"])


def lead_now(agent: str, session: str | None, home: Path | None = None) -> int | None:
    """Tokens the lead's conversation reads per request right now (its last request), from that conversation's own
    file; None when it can't be found."""
    from . import sessions
    s = sessions.of(agent)                  # its adapter's reader (#1199 step 4); None: not read, so not known
    if not session or s is None:
        return None
    if s.session_file and s.last_turn:      # its file by id, read from the end
        for f in filter(None, [s.session_file(session, home)]):
            got = s.last_turn(f)
            if got:
                return turn_tokens(got[0])
        return None
    evs = [e for e in s.events(time.time() - 6 * 3600, set(), home)[0]
           if e["session"] == session and e.get("role") == "lead"]
    return turn_tokens(max(evs, key=lambda e: e["ts"])["usage"]) if evs else None


def _in_subagent() -> bool:
    try:
        return int(os.environ.get("CCX_DEPTH", "0") or 0) > 0
    except ValueError:
        return False


_NOTICE = re.compile(
    r"<(?:task-notification|cross-session-message)(?=\s|/?>)"
    r"|\[SYSTEM NOTIFICATION(?: - NOT USER INPUT)?\]"
    r"|Another Claude session sent a message(?=:|[\r\n]|$)"
)


def _machine_turn(hook_input: dict) -> bool:
    """The hook has no source field. Recognize only known notice prefixes, after leading whitespace (#843)."""
    from .board import MARK
    prompt = hook_input.get("prompt")
    if not isinstance(prompt, str):
        return False
    text = prompt.lstrip()
    return text.startswith(MARK) or _NOTICE.match(text) is not None


def is_human_turn(hook_input: dict) -> bool:
    """Only a usable prompt can reset the board limit or receive a long-conversation hint."""
    prompt = hook_input.get("prompt")
    return isinstance(prompt, str) and bool(prompt.strip()) and not _machine_turn(hook_input)


SHOWN = "#shown"            # key in context-hints.json: {conversation: hints so far}
HINTS_KEEP = 100            # conversations kept there, latest hint last; a dropped one starts over with a first hint


def _hint_state(path: Path) -> tuple[dict, dict]:
    """(context-hints.json, its SHOWN part). A conversation's own entry stays the bare turn number of its last hint:
    an older ccx does int() on it, and failing there would drop everything its `ccx turn` had to say (#838).
    A file or part that is not a JSON object counts as empty."""
    from . import tailread
    state = tailread.read_json(path)
    shown = state.get(SHOWN)
    return state, shown if isinstance(shown, dict) else {}


def _count(v) -> int:
    """Hints so far from a saved count; missing (written before #838) or unreadable means one."""
    return v if type(v) is int and v > 0 else 1


def turn_hint_for(agent: str) -> bool:
    """The long-conversation hint is for a lead with a per-turn hook (turn_hook) whose last turn ccx reads from its
    own file (its sessions reader's last_turn); #1199 step 4, was Claude Code by name."""
    from . import sessions
    from .agents import NAMES, get
    s = sessions.of(agent)
    return agent in NAMES and get(agent).turn_hook and s is not None and s.last_turn is not None


def hint(p, agent: str, hook_input: dict, threshold: int = THRESHOLD, every: int = EVERY) -> str:
    """One line for the lead's next turn when its conversation is long; '' otherwise. Per conversation the next one
    comes `every` turns after the first, then after twice that gap each time (state in the hub). Nothing on a machine
    turn, which also leaves the schedule as it was. Advice for the lead only: a ccx sub-agent (CCX_DEPTH > 0)
    gets nothing, since handing over to a fresh conversation is not its call."""
    from . import oslock, sessions
    if not turn_hint_for(agent) or not hook_input.get("transcript_path") or _in_subagent():
        return ""
    got = sessions.of(agent).last_turn(Path(hook_input["transcript_path"]), p.state / "context-turns.json")
    if not got:
        return ""
    u, model, turns = got
    read_only = {k: v for k, v in u.items() if k != "output_tokens"}
    s = {"agent": agent, "turns": turns, "last_turn_tokens": turn_tokens(u),
         "usd_per_turn": request_usd(p, agent, model, read_only)}
    text = advice(s, threshold)
    if not text or not is_human_turn(hook_input):     # after the read: its saved offset moves on every turn
        return ""
    state_f = p.state / "context-hints.json"
    sid = hook_input.get("session_id") or hook_input["transcript_path"]
    lock = None
    try:
        lock = oslock.take(state_f.with_suffix(".lock"), 0, BlockingIOError)
    except oslock.Unlockable:
        pass                                  # no locks here: as before there was one
    except BlockingIOError:                   # another conversation is writing: this hint is not counted
        return text if _hint_due(state_f, sid, turns, every, save=False) else ""
    try:
        return text if _hint_due(state_f, sid, turns, every) else ""
    finally:
        if lock:
            oslock.let_go(lock)


def _hint_due(state_f: Path, sid: str, turns: int, every: int, save: bool = True) -> bool:
    """Is it time for this conversation's next hint? If so, write that down (`save`). OSError when that fails: a hint
    that cannot be counted would come back every turn."""
    from . import tailread
    state, shown = _hint_state(state_f)
    last, n = state.get(sid), 0
    if type(last) is int and last >= 0:                 # anything else: as never shown
        n = _count(shown.get(sid))
        if turns - last < every << min(n - 1, 30):      # the cap only keeps a damaged count from a huge number
            return False
    if save:
        state.pop(SHOWN, None)
        state.pop(sid, None)
        state[sid], shown[sid] = turns, n + 1                       # the latest goes last
        kept = dict(list(state.items())[-HINTS_KEEP:])
        tailread.save_json(state_f, {**kept, SHOWN: {k: v for k, v in shown.items() if k in kept}})
    return True
