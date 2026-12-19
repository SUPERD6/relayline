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
    from . import agents, ui
    agent = lead_name(agent)
    sid = data.get("session_id") or os.environ.get("CCX_LEAD_SESSION")
    if not sid:
        sid = next((os.environ[k] for k in agents.get(agent).session_env if os.environ.get(k)), None)
    if isinstance(sid, str) and sid.strip():
        key = _digest([agent, sid, str(ui.project_root(str(cwd)))])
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
    key = row.get("queue_id") or row.get("run_id") or row.get("task") or f"#{row['message_id']}"
    return f"{row['source']} {_short(key, 64)}"


def _line(row):
    from .now import _short
    label = f"{row['group']} · {_ref(row)}"
    if row["source"] == "session":
        edits = "signs of file edits" if row["facts"]["edit_call"] else "no edit call seen"
        return f"{label} · {edits} · not linked"
    label += f" · {_short(row['title'])} · {row['status']}"
    if row["source"] == "github":
        return f"{label} · CI {row['facts']['ci']} · review {_short(row['facts']['review'] or 'none')}"
    blocked = ", ".join(map(str, row.get("blocked_by") or []))
    return (f"{label} · worker {_short(row.get('worker') or 'unknown', 32)}"
            f" · blocked by {_short(blocked or 'unknown')} · next: {_short(row.get('next') or 'unknown')}")


def _changes(items, previous):
    # Linked checkouts can each have a q1. Match unchanged records first, independent of their order.
    remaining = {ref: Counter(values) for ref, values in previous.items()}
    current, changed = {}, []
    for row in items:
        ref = _ref(row)
        # A session file's mtime advances on every turn, even when nothing on the card changed.
        digest = _digest({k: v for k, v in row.items() if k != "at"})
        current.setdefault(ref, []).append(digest)
        if ref in remaining and remaining[ref][digest]:
            remaining[ref][digest] -= 1
        else:
            changed.append(row)
    for values in current.values():
        values.sort()
    removed = [ref for ref, values in previous.items() for _ in range(len(values) - len(current.get(ref, [])))]
    return current, changed, removed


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
        if len("\n".join([*lines, line, *tail, NOTICE])) >= limit:  # include print's final newline
            lines.append(f"{left + 1} more · ccx now --all")
            break
        lines.append(line)
    return "\n".join([*lines, NOTICE])


def append(parts, p, agent, data, *, start=False, slim=False, peek=False):
    """Run last, under the hook's existing deadline. Save complete output before advancing a reader."""
    try:
        from . import now
        from .relay_state import atomic_json
        cwd = Path(data.get("cwd") or Path.cwd())
        reader, path = _reader(p, agent, data, cwd)
        if not start and not path:
            return
        old = _read(path) if path and not start else {}
        card = now.collect(p, cwd, offline=True, exclude_session=reader)
        hookbudget.check()
        items = [r for r in card["items"] if r["group"] != "merged"]
        current, changed, removed = _changes(items, old.get("items", {}))
        state = {"items": current, "incomplete": card["incomplete"], "github": card["github"]}
        if start or changed or removed or (old and state != old):
            parts.append(_safe_text(_render(card, changed, removed, start, slim)))
            hookbudget.hints(parts, agent)
        if path and not peek and state != old:
            atomic_json(path, state, until=time.monotonic())
    except Exception as e:
        hooktimeout.note(e, "now card")
