"""How ccx reads Claude Code's own conversations (#1199 step 4): the functions stay where they were
(transcript.py, usage.py); this names them for the adapter's `sessions` field."""
from __future__ import annotations

import re

from ..sessions import Sessions

ANSWER_FILES, ANSWER_FILES_MAX, ANSWER_TAIL = 5, 20, 256 * 1024     # at most 20 opened to find 5 that say something
# How the CLI words a quota that is used up for every model (code.claude.com/docs/en/errors, read 2026-12-22, and
# tests/data/real_signals). Not "your Opus limit": the other models still run
_SPENT = re.compile(r"^\s*(?:api error:\s*)?(?:you['\u2019]ve (?:hit|reached) your\s+(?:(?:session|daily|weekly|monthly|usage|"
                    r"\d+[- ]hour|individual|org['\u2019]s|spend)\s+)*limit\b|(?:claude (?:ai )?)?(?:session|daily|weekly|usage|"
                    r"\d+[- ]hour) limit reached\b)", re.I)
# refused as "rate_limit" for a reason that is not the plan's quota: one model's own limit, a busy server, a bare 429
_NOT_SPENT = re.compile(r"\b(?:opus|sonnet|haiku|fable)\b[^\u00b7]*\blimit|temporarily limiting|not your usage limit|"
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
    out, files = {}, 0
    for _, f in sorted(_recent(since, home), reverse=True)[:ANSWER_FILES_MAX]:
        said = {word: at for word, at in _file_answer(f).items() if at[0] >= since}
        for word, at in said.items():
            out[word] = max(out.get(word, at), at)
        files += bool(said)
        if files == ANSWER_FILES:
            break
    return out


def _file_answer(f) -> dict:
    """The last answer of a Claude model in this conversation and what was refused after it, as in `last_answer`."""
    from ..config import loads_deep_safe
    from ..usage import _ts
    try:
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - ANSWER_TAIL))
            lines = fh.read().split(b"\n")
    except OSError:
        return {}
    said: dict = {}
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
            word, window = _refusal(e)
            said.setdefault("failed", (at, ""))            # going back: the newest of each kind stays
            said.setdefault(word, (at, window))
        elif model.startswith("claude"):
            return {**said, "ok": (at, "")}
        elif model != "<synthetic>":       # the CLI's own words without the mark are neither
            said = {}
    # no model named: another vendor behind Claude Code can answer 429 or refuse a key too
    return {word: at for word, at in said.items() if word not in ("unsure", "auth")}


def _refusal(e: dict) -> tuple[str, str]:
    """(what an error line says about the quota, the window it names): "spent" in the CLI's own words, "auth" for a
    refused login, "unsure" for a `rate_limit` in words ccx does not know, else "failed"."""
    from .takeover_claude import _text
    text = _text(e["message"].get("content"))
    if m := _SPENT.search(text):
        said = m.group(0).lower()
        return "spent", "five_hour" if "session" in said or "5-hour" in said or "5 hour" in said else (
            "seven_day" if "weekly" in said else "")
    if e.get("error") == "authentication_failed":
        return "auth", ""
    return "unsure" if e.get("error") == "rate_limit" and not _NOT_SPENT.search(text) else "failed", ""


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


def _by_request(session, cwd, since, home=None):
    from ..recover import _claude_partial
    from ..reqstats import claude_request_usages
    usage, lines = _claude_partial(session, cwd, since, home)
    return usage, claude_request_usages(lines)


def _children(session, cwd, since, home=None, kids=None, unread=None):
    from ..subagents import claude_children
    return [(c["model"] or None, c["usage"], [c["usage"]]) for c in claude_children(session, cwd, home, since)]


SESSIONS = Sessions(find=_find, read=_read, events=_events, session_file=_session_file, last_turn=_last_turn,
                    latest_user=_latest_user, session_id=lambda f: f.stem, stream_floor=_stream_floor,
                    has_session=_has_session, turn_parts=True, recent=_recent, skill_loads=_skill_loads,
                    live_tokens=_live_tokens, last_answer=_last_answer, by_request=_by_request, children=_children)
