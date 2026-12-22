"""How ccx reads Codex's own conversations (#1199 step 4): the functions stay where they were (transcript.py,
usage.py, with the compressed and archived rollouts of #904/#961); this names them for the adapter's `sessions`
field."""
from __future__ import annotations

from pathlib import Path

from ..sessions import Sessions


def _find(root, exclude, session=None, home=None, since_mtime=None, unread=None, compressed=False):
    from ..transcript import find_codex_session
    return find_codex_session(root, exclude, session, home, since_mtime, unread, compressed)


def _read(path):
    from ..transcript import read_codex
    return read_codex(path)


def _events(since, exclude, home=None, skipped=None, unread=None, compressed=False, memo=None):
    from ..usage import codex_events
    return codex_events(since, exclude, home, skipped=skipped, unread=unread, compressed=compressed, memo=memo)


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
    from ..usage import codex_parent, codex_rollouts
    out = []
    for f in codex_rollouts(home or codex_home()):
        try:
            if (mt := f.stat().st_mtime) < since:
                continue
            with open(f, encoding="utf-8", errors="replace") as fh:
                meta = (json.loads(fh.readline() or "{}").get("payload") or {})
        except (OSError, ValueError):
            continue
        if meta.get("originator") == "codex_exec" or codex_parent(meta):
            continue
        out.append((mt, f))
    return out


def _skill_loads(home, since):
    from ..skillstats import codex_loads
    return codex_loads(home, since)


def _live_tokens(state, line):
    """A rollout's newest token_count line: the session's running total."""
    import json
    if '"token_count"' in line:
        try:
            info = ((json.loads(line).get("payload") or {}).get("info") or {})
        except ValueError:
            return state
        tot = info.get("total_token_usage")
        if tot:
            state = {**state, "tokens": int(tot.get("input_tokens", 0) or 0) + int(tot.get("output_tokens", 0) or 0)}
    return state


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_id=_session_id, has_session=_has_session,
                    turn_parts=True, live_file=_live_file, recent=_recent, skill_loads=_skill_loads,
                    live_tokens=_live_tokens)
