"""How ccx reads Claude Code's own conversations (#1199 step 4): the functions stay where they were
(transcript.py, usage.py); this names them for the adapter's `sessions` field."""
from __future__ import annotations

from ..sessions import Sessions

ANSWER_FILES, ANSWER_TAIL = 5, 256 * 1024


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


def _last_answer(since, home=None):
    """From the ends of the newest conversations. The CLI writes a refusal ("limit reached", an API error) as a line of
    the model `<synthetic>`; another vendor's model behind Claude Code says nothing about Claude's own service. Whether
    a Claude model was reached through a gateway or an API key instead of the subscription is not told apart."""
    from ..config import loads_deep_safe
    from ..usage import _ts
    newest = (0.0, False)
    for _, f in sorted(_recent(since, home), reverse=True)[:ANSWER_FILES]:
        try:
            with open(f, "rb") as fh:
                fh.seek(max(0, f.stat().st_size - ANSWER_TAIL))
                lines = fh.read().split(b"\n")
        except OSError:
            continue
        for line in reversed(lines):
            if b'"assistant"' not in line:
                continue
            try:
                e = loads_deep_safe(line.decode("utf-8", "replace"))
                model = str(e["message"]["model"]) if e.get("type") == "assistant" else ""
                at = _ts(e["timestamp"]) if model else 0
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
                continue                   # a line cut at the start, or not an answer
            refused = bool(e.get("isApiErrorMessage")) or model == "<synthetic>"
            if at and (refused or model.startswith("claude")):
                newest = max(newest, (at, not refused))
                break
    return newest if newest[0] >= since and newest[0] else None


def _skill_loads(home, since):
    from ..skillstats import claude_loads
    return claude_loads(home, since)


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_file=_session_file, last_turn=_last_turn,
                    latest_user=_latest_user, session_id=lambda f: f.stem, stream_floor=_stream_floor,
                    has_session=_has_session, turn_parts=True, recent=_recent, skill_loads=_skill_loads,
                    last_answer=_last_answer)
