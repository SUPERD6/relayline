"""How ccx reads Codex's own conversations (#1199 step 4): the functions stay where they were (transcript.py,
usage.py, with the compressed and archived rollouts of #904/#961); this names them for the adapter's `sessions`
field."""
from __future__ import annotations

from pathlib import Path

from ..sessions import Sessions
from . import codex_log


def _find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False):
    from ..transcript import find_codex_session
    return find_codex_session(root, exclude, session, home, since_mtime, unread, compressed)


def _read(path):
    from ..transcript import read_codex
    return read_codex(path)


def _events(since, exclude, home=None, skipped=None, unread=None, compressed=False, memo=None):
    from ..usage import codex_events
    return codex_events(since, exclude, home, skipped=skipped, unread=unread, compressed=compressed, memo=memo)


def _lost(start, end, exclude, session=None, compressed=False, memo=None):
    from ..usage import codex_lost
    return codex_lost(start, end, exclude, session, compressed, memo)


def _session_id(f):
    if f.name.endswith(".zst"):               # compressed (#904): its id is the end of its name
        return f.name.partition(".jsonl")[0][-36:]
    try:
        from ..sessionmeta import header
        return str(header(f).get("id") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _has_session(session, compressed=False):
    from ..usage import has_codex_session
    return has_codex_session(session, compressed)


def _live_file(session, home=None):
    """A rollout by the id in its name, the newest when several (a resumed one)."""
    from ..config import codex_home
    from ..usage import walk
    hits = sorted(walk((home or codex_home()) / "sessions", f"rollout-*{session}.jsonl"),   # a \\?\ prefix aside
                  key=lambda f: Path(str(f).removeprefix("\\\\?\\")))
    return hits[-1] if hits else None


def _recent(since, home=None):
    """The person's own rollouts changed since `since`: not `codex exec` runs (ccx's), not a spawned sub-agent's."""
    import json
    from ..config import codex_home
    from ..usage import codex_headless, codex_rollouts, codex_spawned
    out = []
    for f in codex_rollouts(home or codex_home()):
        try:
            if (mt := f.stat().st_mtime) < since:
                continue
            with open(f, encoding="utf-8", errors="replace") as fh:
                meta = (json.loads(fh.readline() or "{}").get("payload") or {})
        except (OSError, ValueError):
            continue
        if codex_headless(meta) or codex_spawned(meta):
            continue
        out.append((mt, f))
    return out


def _skill_loads(home, since):
    from ..skillstats import codex_loads
    return codex_loads(home, since)


def _live_tokens(state, line):
    """A rollout's newest token_count line: the session's running total; None when it cannot be read (#1564)."""
    import json
    if codex_log.COUNT_MARK in line:
        try:
            total, last = codex_log.token_count(json.loads(line).get("payload")) or (None, None)
        except ValueError:
            return state
        if total:
            state = {**state, "tokens": total["input"] + total["output"]}
        elif total is not None or last is not None:      # used, but no total that can be read: unknown
            state = {**state, "tokens": None}
    return state


def _children(session, cwd, since, home=None, kids=None, unread=None):
    from .codex import _add_children
    usage = _add_children({}, session, since, {} if kids is None else kids, unread, home)
    return [(None, usage, None)] if any(usage.values()) else []


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_id=_session_id, has_session=_has_session,
                    turn_parts=True, live_file=_live_file, recent=_recent, skill_loads=_skill_loads,
                    lost=_lost, live_tokens=_live_tokens, children=_children)
