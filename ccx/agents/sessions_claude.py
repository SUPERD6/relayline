"""How ccx reads Claude Code's own conversations (#1199 step 4): the functions stay where they were
(transcript.py, usage.py); this names them for the adapter's `sessions` field."""
from __future__ import annotations

from ..sessions import Sessions


def _find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False):
    from ..transcript import find_claude_session
    return find_claude_session(root, exclude, session, home, since_mtime, unread, compressed)


def _read(path):
    from ..transcript import read_claude
    return read_claude(path)


def _events(since, exclude, home=None, skipped=None, unread=None, compressed=False, memo=None):
    """Claude Code keeps no quota in its files: no samples. `unread` and `compressed` are about Codex's files."""
    from ..usage import claude_events
    return claude_events(since, exclude, home, skipped=skipped, memo=memo), []


def _session_file(session, home=None):
    from ..transcript import claude_session_file
    return claude_session_file(session, home)


def _last_turn(path, state_file=None):
    from ..context import _last_turn_claude
    return _last_turn_claude(path, state_file) if state_file is not None else _last_turn_claude(path)


def _latest_user(path):
    from ..user_words import latest_claude
    return latest_claude(path)


def _stream_floor(stdout):
    from ..recover import claude_stream_floor
    return claude_stream_floor(stdout)


def _has_session(session, compressed=False):
    from ..usage import session_files
    return bool(session_files(session))


def _recent(since, home=None):
    """Every main conversation under projects/ changed since `since` (a sub-agent's file is deeper down)."""
    from ..config import claude_home
    root = (home or claude_home()) / "projects"
    out = []
    for f in (root.glob("*/*.jsonl") if root.exists() else []):
        try:
            if (mt := f.stat().st_mtime) >= since:
                out.append((mt, f))
        except OSError:
            continue
    return out


def _skill_loads(home, since):
    from ..skillstats import claude_loads
    return claude_loads(home, since)


def _live_tokens(state, line):
    """Every request's four buckets, each message id once (its lines repeat the same usage)."""
    import json
    if '"assistant"' in line and '"usage"' in line:
        try:
            e = json.loads(line)
        except ValueError:
            return state
        m = e.get("message") or {}
        u = m.get("usage") or {}
        seen = state.setdefault("ids", set())
        if e.get("type") == "assistant" and u and m.get("id") not in seen:
            seen.add(m.get("id"))
            state["tokens"] += sum(int(u.get(k, 0) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                                    "cache_read_input_tokens", "output_tokens"))
    return state


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_file=_session_file, last_turn=_last_turn,
                    latest_user=_latest_user, session_id=lambda f: f.stem, stream_floor=_stream_floor,
                    has_session=_has_session, turn_parts=True, recent=_recent, skill_loads=_skill_loads,
                    live_tokens=_live_tokens)
