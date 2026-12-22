"""The lead's own context (proposal H10). Almost all spend is the lead re-reading its whole conversation every turn
(2026-10-24: sub-agents $0.34 vs the lead's own $5111 API-equivalent), so the cheapest saving is a short lead
conversation: big reads go to a sub-agent that hands back a conclusion, and a long conversation hands over to a fresh
one. This module measures it from the tools' own session files (no model calls) and words a hint."""
from __future__ import annotations

import json
import os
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
    """Recent lead conversations, newest first: turns, what the last and the largest turn read, cost per turn."""
    from . import learn, ledger, usage
    since = time.time() - hours * 3600
    mine = {s for r in ledger.rows(p) if not r.get("type") for s in r.get("sessions", [])}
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
        out.append({"agent": agent, "session": sid, "model": last.get("model"), "turns": len(es),
                    "last_turn_tokens": turn_tokens(last["usage"]),
                    "peak_turn_tokens": max(turn_tokens(e["usage"]) for e in es),
                    "usd_per_turn": round(learn.price_usd(p, agent, last.get("model") or "", read_only) or 0, 4),
                    "usd_total": round(sum(learn.price_usd(p, agent, e.get("model") or "", e["usage"]) or 0
                                           for e in es), 2),
                    "last_ts": last["ts"]})
    out.sort(key=lambda s: s["last_ts"], reverse=True)
    return out


def advice(s: dict, threshold: int = THRESHOLD) -> str:
    if s["last_turn_tokens"] < threshold:
        return ""
    from .lang import say
    return say("hint_context", k=f"{s['last_turn_tokens'] / 1000:,.0f}", usd=f"{s['usd_per_turn']:.3f}",
               turns=s["turns"], agent=s["agent"])


def _last_turn_claude(transcript: Path, state: Path | None = None) -> tuple[dict, str, int] | None:
    """(usage, model, turns) from a Claude Code transcript, reading only that file. With `state` (a file in the hub)
    only what was appended since the last call is read (#842); any trouble with that state reads the whole file."""
    if state is not None:
        try:
            return _last_turn_claude_inc(Path(transcript), state)
        except Exception:  # noqa: BLE001 — a state that cannot be used must never cost the answer
            pass
    return _last_turn_claude_whole(transcript)


def _id_key(m: dict) -> str:
    """A message id as kept in the saved state: 8 bytes of its hash (None, a message without an id, is one id)."""
    import hashlib
    return hashlib.sha1(repr(m.get("id")).encode("utf-8", "replace")).hexdigest()[:16]


STATE_KEEP = 5            # transcripts whose state is kept, newest first


def _last_turn_claude_inc(transcript: Path, statef: Path):
    """The same answer as reading the whole file, from the state of the last call plus the bytes appended since:
    {off, turns, last (usage, model), ids: the hashes of every message id seen} for the file as far as `off`, and the
    fingerprint that says the file still is that file (ccx/tailread.py). A smaller file, another inode or other bytes
    before `off` start over from byte 0; a last line still being written counts in the answer, not in the state.
    Known difference from reading it whole: an in-place edit in the middle that keeps size, inode, the first 4 KB and
    the 64 bytes before `off` (no tool that writes these files does that) is not seen, so `turns` can then be off by
    the messages it touched."""
    import json
    from . import tailread
    from .hookbudget import check
    from .runners import usage_dict
    key = str(transcript)
    try:
        allst = json.loads(statef.read_text(encoding="utf-8"))
        if not isinstance(allst, dict):
            allst = {}
    except (OSError, ValueError):
        allst = {}
    st = allst.get(key)
    ok = isinstance(st, dict) and tailread.fresh(transcript, st) and isinstance(st.get("ids"), str) \
        and len(st["ids"]) % 16 == 0 and isinstance(st.get("turns"), int) \
        and (st.get("last") is None or (isinstance(st["last"], list) and len(st["last"]) == 2))
    if not ok:
        st = {"off": 0, "turns": 0, "ids": "", "last": None}
    seen = {st["ids"][i:i + 16] for i in range(0, len(st["ids"]), 16)}
    turns, last, ids, off = st["turns"], st["last"], [st["ids"]], st["off"]

    def feed(text: str, keep: bool):
        nonlocal turns, last
        for line in text.splitlines():
            if '"assistant"' not in line or '"usage"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = e.get("message") or {}
            if e.get("type") != "assistant" or e.get("isSidechain") or not m.get("usage"):
                continue
            k = _id_key(m)
            if k in seen:                    # one reply can span several lines with the same id
                continue
            seen.add(k)
            if keep:
                ids.append(k)
            turns += 1
            u = m["usage"]
            last = [usage_dict(fresh=u.get("input_tokens", 0) or 0, write=u.get("cache_creation_input_tokens", 0) or 0,
                               cached=u.get("cache_read_input_tokens", 0) or 0, out=u.get("output_tokens", 0) or 0),
                    m.get("model") or ""]

    def save():
        allst.pop(key, None)
        allst[key] = {**tailread.stamp(transcript, off), "turns": turns, "last": last, "ids": "".join(ids)}
        while len(allst) > STATE_KEEP:
            allst.pop(next(iter(allst)))
        tailread.write_json(statef, allst)

    while True:
        text, off, more, rest = tailread.read_lines(transcript, off)
        feed(text, True)
        if more:                             # a long file is taken in pieces; each piece is saved, so a turn that runs out
            save()                           # of time still moves the next one on
            check()
            continue
        save()
        feed(rest, False)
        break
    return (last[0], last[1], turns) if last else None


def _last_turn_claude_whole(transcript: Path) -> tuple[dict, str, int] | None:
    from .runners import usage_dict
    last, turns, seen = None, 0, set()
    try:
        lines = transcript.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        if '"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = e.get("message") or {}
        if e.get("type") != "assistant" or e.get("isSidechain") or not m.get("usage"):
            continue
        if m.get("id") in seen:              # one reply can span several lines with the same id
            continue
        seen.add(m.get("id"))
        turns += 1
        u = m["usage"]
        last = (usage_dict(fresh=u.get("input_tokens", 0) or 0, write=u.get("cache_creation_input_tokens", 0) or 0,
                           cached=u.get("cache_read_input_tokens", 0) or 0, out=u.get("output_tokens", 0) or 0),
                m.get("model") or "")
    return (last[0], last[1], turns) if last else None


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


def _machine_turn(hook_input: dict) -> bool:
    """True when the prompt is a known machine message, not a person speaking: Claude Code's background-task notice
    (an observed wrapper, not documented) or a message ccx pushed. The hook has no field for the source, so anything
    else (scheduled prompts, messages from other sessions) counts as a person's turn.
    The MARK test is the same one `turn_output` in ccx/commands/board.py makes before board.human_turn; keep the two
    in step (#843 is about that one)."""
    from .board import MARK
    return str(hook_input.get("prompt") or "").lstrip().startswith(("<task-notification", MARK))


SHOWN = "#shown"            # key in context-hints.json: {conversation: hints so far}
HINTS_KEEP = 100            # conversations kept there, latest hint last; a dropped one starts over with a first hint


def _hint_state(path: Path) -> tuple[dict, dict]:
    """(context-hints.json, its SHOWN part). A conversation's own entry stays the bare turn number of its last hint:
    an older ccx does int() on it, and failing there would drop everything its `ccx turn` had to say (#838).
    A part that is not a JSON object counts as empty; so does the file, which is kept beside it (tailread.read_json)."""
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
    from . import learn, oslock, sessions
    if not turn_hint_for(agent) or not hook_input.get("transcript_path") or _in_subagent():
        return ""
    got = sessions.of(agent).last_turn(Path(hook_input["transcript_path"]), p.state / "context-turns.json")
    if not got:
        return ""
    u, model, turns = got
    read_only = {k: v for k, v in u.items() if k != "output_tokens"}
    s = {"agent": agent, "turns": turns, "last_turn_tokens": turn_tokens(u),
         "usd_per_turn": learn.price_usd(p, agent, model, read_only) or 0.0}
    text = advice(s, threshold)
    if not text or _machine_turn(hook_input):     # after the read: its saved offset moves on every turn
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
    """Is it time for this conversation's next hint? If so, write that down (`save`)."""
    from . import tailread
    try:
        state, shown = _hint_state(state_f)
    except OSError:                           # not to be written over: nothing to say until it can be read
        return False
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
        tailread.write_json(state_f, {**kept, SHOWN: {k: v for k, v in shown.items() if k in kept}})
    return True
