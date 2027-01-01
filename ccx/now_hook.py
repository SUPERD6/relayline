"""Optional offline project card for SessionStart and per-reader changes for UserPromptSubmit."""
from __future__ import annotations

import hashlib
import json
import os
import time
import unicodedata
from collections import Counter
from pathlib import Path

from . import hookbudget, hooktimeout
from .config import lead_name, load_config


def enabled(p):
    try:
        return (load_config(p).get("lead") or {}).get("now_inject") is True
    except Exception:  # an unreadable setting means off; quiet, like minimal_context_on
        return False


def start_input(p):
    """None leaves takeover's lazy stdin read alone. When both need it, read only once."""
    if enabled(p):
        from . import takeover
        try:
            return takeover._hook_input()
        except Exception as e:
            hooktimeout.note(e, "now input")
            return {}
    return None


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _reader(p, agent, data, cwd):
    from . import agents
    from .runroot import project_root
    agent = lead_name(agent)
    sid = data.get("session_id") or os.environ.get("CCX_LEAD_SESSION")
    if not sid:
        sid = next((os.environ[k] for k in agents.get(agent).session_env if os.environ.get(k)), None)
    if isinstance(sid, str) and sid.strip():
        key = _digest([agent, sid, str(project_root(str(cwd)))])
        return (agent, sid), p.state / "now-readers" / (key + ".json")
    return None, None  # never share an anonymous cursor across sessions


def _safe_text(text):
    """Neutralize markup and invisible formatting in every field of the injected card, preserving its length."""
    return "".join(" " if unicodedata.category(c) == "Cf" else c for c in text.replace("<", "‹"))


def _read(path):
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not isinstance(state.get("items"), dict):
            raise ValueError
        if not all(isinstance(v, list) and all(isinstance(s, str) for s in v) for v in state["items"].values()):
            raise ValueError
        sessions = state.get("sessions", {})
        if not isinstance(sessions, dict) or not all(
                isinstance(v, list) and len(v) == 2 and all(isinstance(s, str) for s in v) for v in sessions.values()):
            raise ValueError
        return state
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError) as e:
        hooktimeout.note(e, "now reader")
        return {}


def _ref(row):
    from .now import _short
    if row["source"] == "github":
        return f"PR #{row['number']}"
    if row["source"] == "session":
        return f"{row['worker']} session {row['session_id']}"
    if row["source"] == "ask":
        return f"{row['status']} {_short(row['ask'], 64)}"
    key = row.get("queue_id") or row.get("run_id") or row.get("task") or f"#{row['message_id']}"
    return f"{row['source']} {_short(key, 64)}"


def _line(row):
    from .now import CODES, _short
    label = f"{row['group']} · {_ref(row)}"
    if row.get("later"):     # #1550, early and short: a turn's card has 300 characters and cuts a long line
        label += " · may be out of date (newer runs or PRs)"
    if row["source"] == "session":
        edit = row["facts"]["edit_call"]   # None: not read (Antigravity), never "no edit call seen"
        edits = "edits not read" if edit is None else "signs of file edits" if edit else "no edit call seen"
        return f"{label} · {edits} · {row['status']}"     # "not linked", or "not linked, busy" for Antigravity
    if row["source"] == "ask":
        return f"{label} · {_short(row['title'])} · the person: {row['do']}"
    label += f" · {_short(row['title'])} · {row['status']}"
    if row["source"] == "github":
        return f"{label} · CI {row['facts']['ci']} · review {_short(row['facts']['review'] or 'none')}"
    blocked = ", ".join(map(str, row.get("blocked_by") or []))
    why, said = row.get("why") or "", str(row.get("next") or "")
    if said in CODES:
        said = ""
    again = bool(said) and why.startswith(said.rstrip("…"))
    return (f"{label} · worker {_short(row.get('worker') or 'unknown', 32)}"
            f" · blocked by {_short(blocked or 'unknown')} · next: {_short(said or 'unknown')}"
            + (f" · why: {_short(why)}" if why and not again else ""))


def _changes(items, old, session_keys):
    # Linked checkouts can each have a q1. Match unchanged records first, independent of their order.
    previous, prior_sessions = old.get("items", {}), old.get("sessions", {})
    remaining = {ref: Counter(values) for ref, values in previous.items()}
    current, sessions, changed = {}, {}, []
    for row in items:
        ref = _ref(row)
        # Session mtimes advance every turn. Display prefixes grow or shrink as neighbours come and go.
        # `later` counts newer runs: it goes up with every new one, so only its turning on is a change (#1550).
        digest = _digest({k: (bool(v) if k == "later" else v) for k, v in row.items() if k not in ("at", "session_id")})
        if row["source"] == "session":
            key = session_keys[row["worker"], row["session_id"]]
            sessions[key] = [ref, digest]  # remember the last short name for a future removal
            if key not in prior_sessions or prior_sessions[key][1] != digest:
                changed.append(row)
            continue
        current.setdefault(ref, []).append(digest)
        if ref in remaining and remaining[ref][digest]:
            remaining[ref][digest] -= 1
        else:
            changed.append(row)
    for values in current.values():
        values.sort()
    removed = [ref for ref, values in previous.items() for _ in range(len(values) - len(current.get(ref, [])))]
    removed.extend(label for key, (label, _) in prior_sessions.items() if key not in sessions)
    return current, sessions, changed, removed


def _hold(old, current, sessions):
    """#1719: with records unreadable this turn, a row not seen is not taken for gone (#1607): keep it in the cursor
    as it was, and say nothing about it. Once the record reads again it matches and is not told as new."""
    for ref, values in old.get("items", {}).items():
        have = current.setdefault(ref, [])
        short = len(values) - len(have)       # rows missing, not values changed: a changed row is still one row
        if short > 0:
            have.extend(sorted((Counter(values) - Counter(have)).elements())[:short])
            have.sort()
    for key, kept in old.get("sessions", {}).items():
        sessions.setdefault(key, kept)
    return current, sessions


def _render(card, rows, removed, start, slim):
    from .now import HEADINGS, LIMIT, NOTICE, _short
    header = "ccx now · " + (_short(card["project"]) if start else "changes")
    if card["incomplete"]:
        header += f" · incomplete ({card['incomplete']})"
    elif not start and not rows and not removed:
        header += " · complete"
    if card["github"] != "not applicable":
        header += f" · GitHub {card['github']}"
    if slim:
        counts = Counter(r["group"] for r in rows)
        groups = " · ".join(f"{g} {counts[g]}" for g in HEADINGS if g != "merged")
        return f"{header} · {groups} · ccx now for details\n{NOTICE}"
    lines = [header]
    total = len(rows) + len(removed)
    if not total and start:
        lines.append("No open work found.")
    limit = LIMIT if start else 300
    for i in range(total):
        line = _line(rows[i]) if i < len(rows) else f"{_short(removed[i - len(rows)], 80)} no longer listed"
        left = total - i - 1
        tail = [f"{left} more · ccx now --all"] if left else []
        # stdout translates every newline on Windows, including the one added by print.
        if len(os.linesep.join([*lines, line, *tail, NOTICE, ""])) > limit:
            # The first change is cut to fit rather than folded away, so a turn always says what changed first.
            room = limit - len(os.linesep.join([*lines, "", *tail, NOTICE, ""]))
            if len(lines) == 1 and room >= 40:
                if i < len(rows) and rows[i]["source"] == "ask":           # half a command is worse than none
                    line = f"{_ref(rows[i])} waits for the person: `ccx now --all` says what to do"
                lines.append(_short(line, room))
                if left:
                    lines.append(f"{left} more · ccx now --all")
            else:
                lines.append(f"{left + 1} more · ccx now --all")
            break
        lines.append(line)
    return "\n".join([*lines, NOTICE])


def append(parts, p, agent, data, *, start=False, slim=False, peek=False):
    """Run last, under the hook's existing deadline. Save complete output before advancing a reader."""
    lock = None
    try:
        from . import now, oslock
        from .jsonfile import atomic_json
        cwd = Path(data.get("cwd") or Path.cwd())
        reader, path = _reader(p, agent, data, cwd)
        if not start and not path:
            return
        if path and not peek:
            # Serialize only this reader. Lock before the scan so a slow hook cannot roll back a newer
            # snapshot. The OS releases the lock even on a hard hook timeout.
            try:
                lock = oslock.take(p.state / "now-reader-locks" / (path.stem + ".lock"), 0.1, TimeoutError)
            except TimeoutError:
                return  # leave any further changes for the next turn
            hookbudget.check()
        old = _read(path) if path and not start else {}
        session_keys = {}
        card = now.collect(p, cwd, offline=True, exclude_session=reader, session_keys=session_keys)
        hookbudget.check()
        items = [r for r in card["items"] if r["group"] != "merged" and not r.get("told")]
        current, sessions, changed, removed = _changes(items, old, session_keys)
        from .agents.now_github import INCOMPLETE
        if removed and card["incomplete"] > (card["github"] in INCOMPLETE):   # records unreadable, not only GitHub
            current, sessions = _hold(old, current, sessions)
            removed = []
        status = {"incomplete": card["incomplete"], "github": card["github"]}
        state = {"items": current, "sessions": sessions, **status}
        if start or changed or removed or (old and any(old.get(k) != v for k, v in status.items())):
            parts.append(_safe_text(_render(card, changed, removed, start, slim)))
            hookbudget.hints(parts, agent)
        # Refresh an active but unchanged reader once a day, well before the seven-day expiry.
        if path and not peek and (state != old or time.time() - path.stat().st_mtime >= 86400):
            atomic_json(path, state, until=time.monotonic())
    except Exception as e:
        hooktimeout.note(e, "now card")
    finally:
        if lock is not None:
            oslock.let_go(lock)
