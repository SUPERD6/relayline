"""How ccx reads Claude Code's own conversations (#1199 step 4): the functions stay where they were
(transcript.py, usage.py); this names them for the adapter's `sessions` field."""
from __future__ import annotations

import re

from ..sessions import Sessions

ANSWER_FILES, ANSWER_FILES_MAX, ANSWER_TAIL = 5, 20, 256 * 1024     # at most 20 opened to find 5 that say something
# how the CLI words a used-up quota (code.claude.com/docs/en/errors, read 2026-12-22), and what is refused for another
# reason: one model's own limit leaves the others, a busy server or a bare 429 says nothing about the quota
_SPENT = re.compile(r"hit your .{0,40}limit|usage limit reached|limit reached", re.I)
_NOT_SPENT = re.compile(r"hit your (?:opus|sonnet|haiku|fable) limit|temporarily limiting|not your usage limit|"
                        r"request rejected \(429\)", re.I)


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
    """From the ends of the newest conversations. An error ("limit reached", an API error) is a line with
    `isApiErrorMessage` and no model of its own: it is about the model that answered before it, and about Claude when
    none did. Another vendor's model behind Claude Code says nothing about Claude's own service. Whether a Claude model
    was reached through a gateway or an API key instead of the subscription is not told apart."""
    said = []
    for _, f in sorted(_recent(since, home), reverse=True)[:ANSWER_FILES_MAX]:
        if (got := _file_answer(f)) and got[0] >= since:
            said.append(got)
            if len(said) == ANSWER_FILES:
                break
    return max(said, default=None)


def _file_answer(f):
    """(when, "ok" / "quota" / "error") of the last word of a Claude model in this conversation, None = nothing found."""
    from ..config import loads_deep_safe
    from ..usage import _ts
    try:
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - ANSWER_TAIL))
            lines = fh.read().split(b"\n")
    except OSError:
        return None
    refused = None
    for line in reversed(lines):
        if b'"assistant"' not in line:
            continue
        try:
            e = loads_deep_safe(line.decode("utf-8", "replace"))
            model = str(e["message"]["model"]) if e.get("type") == "assistant" else ""
            at = _ts(e["timestamp"]) if model else 0
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
            continue                       # a line cut at the start, or not an answer
        if not at:
            continue
        if e.get("isApiErrorMessage"):
            refused = refused or (at, *_refusal(e))
        elif model.startswith("claude"):
            return (refused[0], refused[1]) if refused else (at, "ok")
        elif model != "<synthetic>":       # the CLI's own words without the mark are neither
            refused = None
    return (refused[0], refused[2]) if refused else None


def _refusal(e: dict) -> tuple[str, str]:
    """What an error line says: (when a Claude model answered before it, when no model did: then only the CLI's own
    wording says that the quota is used up, since another vendor behind Claude Code can answer 429 too)."""
    from .takeover_claude import _text
    said = _text(e["message"].get("content"))
    if _NOT_SPENT.search(said):
        return "error", "error"
    own = "quota" if _SPENT.search(said) else "error"
    return "quota" if e.get("error") == "rate_limit" else own, own


def _skill_loads(home, since):
    from ..skillstats import claude_loads
    return claude_loads(home, since)


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_file=_session_file, last_turn=_last_turn,
                    latest_user=_latest_user, session_id=lambda f: f.stem, stream_floor=_stream_floor,
                    has_session=_has_session, turn_parts=True, recent=_recent, skill_loads=_skill_loads,
                    last_answer=_last_answer)
