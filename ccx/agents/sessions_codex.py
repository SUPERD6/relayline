"""How ccx reads Codex's own conversations (#1199 step 4): the functions stay where they were (transcript.py,
usage.py, with the compressed and archived rollouts of #904/#961); this names them for the adapter's `sessions`
field."""
from __future__ import annotations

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


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_id=_session_id, has_session=_has_session,
                    turn_parts=True)
