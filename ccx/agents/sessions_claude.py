"""How ccx reads Claude Code's own conversations (#1199 step 4): most functions stay where they were
(transcript.py, usage.py); this names them for the adapter's `sessions` field. The last turn and a stopped run's usage
are read here."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import loads_deep_safe
from ..logfile import WRONG_FORM, log_lines, text_or_none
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
    """Claude Code keeps no quota in its files: no samples. `compressed` is about Codex's files."""
    from ..usage import claude_events
    return claude_events(since, exclude, home, skipped=skipped, memo=memo, unread=unread), []


def _lost(start, end, exclude, session=None, compressed=False, memo=None):
    from ..usage import claude_lost
    return claude_lost(start, end, exclude, session, memo=memo)


def _session_file(session, home=None):
    from ..transcript import claude_session_file
    return claude_session_file(session, home)


def _last_turn(path, state_file=None):
    return _last_turn_claude(path, state_file) if state_file is not None else _last_turn_claude(path)


_ADDED = ("[ccx ", "[ccx-", "<system-reminder>", "<command-name>", "<local-command")       # what a tool or ccx puts in the person's place


def _latest_user(path: Path) -> str:
    """Read only user text, never tool results or meta/hook/ccx-injected turns."""
    from .. import transcript
    latest = ""
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                event = loads_deep_safe(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "user":
                continue
            if any(event.get(k) for k in ("isMeta", "isSidechain", "isCompactSummary")):
                continue
            message = event.get("message")
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str):
                raw = content
            elif isinstance(content, list):
                raw = "\n".join(c["text"] for c in content if isinstance(c, dict)
                                and c.get("type") == "text" and isinstance(c.get("text"), str))
            else:
                continue
            # Remove known injected blocks before checking for injected whole messages.
            raw = transcript._ADDED_BLOCKS.sub("", raw)
            if not raw.strip() or raw.lstrip().startswith((*transcript._INJECTED, *_ADDED)):
                continue
            latest = raw
    return latest


def _stream_floor(stdout):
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
    """Every request's four buckets, each message id once: the numbers of its last line, as the ones before it can be
    from while it was still being written (usage.claude_events counts the same way)."""
    from ..usage import token_count
    if '"assistant"' in line and '"usage"' in line:
        try:
            e = loads_deep_safe(line)
            m = e.get("message") or {}
            u = m.get("usage") or {}
            key = text_or_none(m.get("id") or e.get("uuid"))
            now = sum(token_count(u.get(k)) for k in ("input_tokens", "cache_creation_input_tokens",
                                                      "cache_read_input_tokens", "output_tokens"))
        except WRONG_FORM:
            return state
        if e.get("type") == "assistant" and u:
            seen = state.setdefault("ids", {})
            state["tokens"] += now - seen.get(key, 0)
            seen[key] = now
    return state


def _by_request(session, cwd, since, home=None):
    from ..reqstats import claude_request_usages
    usage, lines = _claude_partial(session, cwd, since, home)
    return usage, claude_request_usages(lines)


def _children(session, cwd, since, home=None, kids=None, unread=None):
    from ..subagents import claude_children
    return [(c["model"] or None, c["usage"], [c["usage"]]) for c in claude_children(session, cwd, home, since, unread)]


SESSIONS = Sessions(find=_find, read=_read, events=_events, lost=_lost, session_file=_session_file, last_turn=_last_turn,
                    latest_user=_latest_user, session_id=lambda f: f.stem, stream_floor=_stream_floor,
                    has_session=_has_session, turn_parts=True, recent=_recent, skill_loads=_skill_loads,
                    live_tokens=_live_tokens, last_answer=_last_answer, by_request=_by_request, children=_children)


def _claude_usage(lines, short: list | None = None) -> dict:
    """Sum of assistant messages' usage, each message once (one message spans several events/lines): its last line, which
    in a transcript holds the final output count (#818; an early row has the stream's placeholder)."""
    from ..cliparts import usage_dict
    from .claude import said_usage
    by_id, tot = {}, usage_dict()
    for line in lines:
        if '"usage"' not in line or '"assistant"' not in line:
            continue
        try:
            e = loads_deep_safe(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        m = e.get("message") or {}
        if e.get("type") == "assistant" and not isinstance(m, dict) and short is not None:
            short.append(None)                   # another form: what it used is not known
        u = m.get("usage") if isinstance(m, dict) else None
        if e.get("type") != "assistant" or not u:
            continue
        used, whole = said_usage(u)
        if short is not None and not whole:
            short.append(m.get("id"))
        by_id[str(m.get("id") or len(by_id))] = usage_dict(*used)
    for one in by_id.values():
        for k, v in one.items():
            tot[k] += v
    return tot


def _claude_partial(sid: str | None, cwd: Path | None, since: float = 0.0,
                    home: Path | None = None, short: list | None = None) -> tuple[dict, list[str]]:
    """(usage summed from the assistant rows, the lines they were read from): the session's transcript, only the rows
    stamped at or after `since` (this attempt's start; a resumed session's transcript also holds the earlier attempts,
    #813; see reqstats.attempt_lines), `home` the CLI's config folder (CLAUDE_CONFIG_DIR) when not this process's.
    Never the stream (#818): its output_tokens are placeholders written when a message starts. No transcript (no
    session id, an ephemeral run, a file moved or gone) or nothing in the window: nothing, so the usage is unknown. The
    lines also give each request's own usage (`close_dead` prices them per request)."""
    from ..cliparts import usage_dict
    if not (sid and cwd):
        return usage_dict(), []
    from ..reqstats import attempt_lines
    lines = attempt_lines("", sid, cwd, since, home)       # "": no stream to fall back on
    return _claude_usage(lines, short), lines


def claude_stream_floor(stdout: str) -> dict:
    """Claude's assistant events give the input and cache counts as they are; their output_tokens are placeholders
    (#818), so output is left at 0."""
    u = _claude_usage(log_lines(stdout))
    u["output_tokens"] = 0
    return u if any(u.values()) else {}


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


def _answer_in(line: str) -> tuple[str, dict, str] | None:
    """(message id as `_id_key`, usage, model) of a line of the person's own conversation that holds an answer, else None: also
    for one that is damaged or of a form this ccx does not know, which costs that answer and not the file (#1026)."""
    from ..cliparts import usage_dict
    from ..usage import token_count
    from .claude import said_usage
    if '"assistant"' not in line or '"usage"' not in line:
        return None
    try:
        e = loads_deep_safe(line)
        m = e.get("message") or {}
        if e.get("type") != "assistant" or e.get("isSidechain") or not m.get("usage"):
            return None
        if not isinstance(m["usage"], dict):
            raise TypeError("no table")
        return _id_key(m), usage_dict(*map(token_count, said_usage(m["usage"])[0])), text_or_none(m.get("model")) or ""
    except WRONG_FORM:
        return None


STATE_KEEP = 5            # transcripts whose state is kept, newest first


def _last_turn_claude_inc(transcript: Path, statef: Path):
    """The same answer as reading the whole file, from the state of the last call plus the bytes appended since:
    {off, turns, last (usage, model), ids: the hashes of every message id seen} for the file as far as `off`, and the
    fingerprint that says the file still is that file (ccx/tailread.py). A smaller file, another inode or other bytes
    before `off` start over from byte 0; a last line still being written counts in the answer, not in the state.
    Known difference from reading it whole: an in-place edit in the middle that keeps size, inode, the first 4 KB and
    the 64 bytes before `off` (no tool that writes these files does that) is not seen, so `turns` can then be off by
    the messages it touched."""
    from .. import tailread
    from ..hookbudget import check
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
        for line in log_lines(text):         # cut at \n only: a text with U+2028 in it is one line (#1026)
            if (answer := _answer_in(line)) is None:
                continue
            k, used, model = answer
            if k in seen:                    # one reply can span several lines with the same id
                continue
            seen.add(k)
            if keep:
                ids.append(k)
            turns += 1
            last = [used, model]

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
    last, turns, seen = None, 0, set()
    try:
        lines = log_lines(transcript.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    for line in lines:
        if (answer := _answer_in(line)) is None or answer[0] in seen:      # one reply can span several lines with the same id
            continue
        seen.add(answer[0])
        turns += 1
        last = answer[1:]
    return (last[0], last[1], turns) if last else None
