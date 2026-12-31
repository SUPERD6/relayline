"""Codex's own words for usage, quota, the model and the end of a turn: the one place that spells them (#1564). A
Codex release that renames or moves a field is fixed here; the readers ask this module.

Where they come from, one JSON object a line: `codex exec --json` prints `turn.completed` (usage) and `turn.failed`;
the session files (rollout-*.jsonl) hold `turn_context` (model, folder), `token_usage_record` (one request) and `token_count`
(info.total_token_usage: the session's running total; info.last_token_usage: the last request; rate_limits).

Usage is returned as {"input", "cached", "output"}, the cached part inside input, as Codex counts it. None = nothing was
reported there; {} = usage is there in a form not known here, which a reader has to say as unknown, never as 0 (an
attempt whose usage is {} already means that). Field by field:
  input_tokens, output_tokens   required, whole numbers >= 0
  cached_input_tokens           optional, absent or null = 0; but another key about the cache in its place, or more
                                cached than input, says that the counts mean something else now: not known
  info                          null, {} or absent is normal (a line that only refreshes the quota); absent next to a
                                key that is not known here = it moved
  total_token_usage             absent in older logs, which have last_token_usage only; neither of the two = not known
  last_token_usage              absent although the total says that something was used = not known
  rate_limits                   absent or null is normal, so is a window that is null; neither window named = not known
A request record whose usage is null, {} or absent reported nothing, like info; absent next to an unknown key = it moved.

What was read with these words is cached for compressed session files: a change here that reads a session differently
also needs a higher FOLD_VERSION in ccx/rolloutcache.py."""
from __future__ import annotations

import re
from typing import Callable, Iterable, Sequence

from ..config import loads_deep_safe

# What a line that can hold such a record contains: a cheap look before it is parsed.
COUNT_MARK, REQUEST_MARK, TURN_MARK, LIMITS_MARK = ('"token_count"', '"token_usage_record"', '"turn_context"',
                                                    '"rate_limits"')
SESSION_MARKS = ('"session_meta"', TURN_MARK, COUNT_MARK, REQUEST_MARK)       # all that a session's usage needs
TURN_DONE, TURN_FAILED = "turn.completed", "turn.failed"        # how a `codex exec --json` turn ends
UNKNOWN_FORM = "usage in a form this ccx does not know"         # what a reader says of {}


def _escaped_mark(mark: str) -> str:
    """A quoted ASCII event name, each letter literal or Unicode-escaped. Only hex digits ignore case."""
    def either(c: str) -> str:
        code = "".join(f"[{d}{d.upper()}]" if d.isalpha() else d for d in f"{ord(c):04x}")
        return rf"(?:{re.escape(c)}|\\u{code})"
    return '"' + "".join(either(c) for c in mark[1:-1]) + '"'


_ESCAPED = {m: _escaped_mark(m) for m in SESSION_MARKS}


def escaped_marks(marks: Iterable[str]) -> str:
    """Same fallback pattern for Python and Node (#2305). Other needles stay literal."""
    return "|".join(_ESCAPED[m] for m in marks if m in _ESCAPED)


def byte_matcher(marks: Sequence[bytes]) -> Callable[[bytes], bool]:
    """Filter plain and decompressed lines before decoding. Only ASCII escapes can spell a session mark."""
    escaped = escaped_marks(m.decode("utf-8") for m in marks).encode("ascii")

    def hit(data: bytes) -> bool:
        for mark in marks:
            if mark in data:
                return True
        return bool(escaped and b"\\u00" in data and re.search(escaped, data))
    return hit


def _whole(n: object) -> bool:
    return (type(n) is int or type(n) is float and n.is_integer()) and 0 <= n < 10 ** 15   # not True or "12"; a larger one breaks every sum


def tokens(usage: object) -> dict | None:
    """One usage object's counts (see above for None and {})."""
    if usage is None or usage == {}:
        return None
    if not isinstance(usage, dict):
        return {}
    used, cached, out = usage.get("input_tokens"), usage.get("cached_input_tokens"), usage.get("output_tokens")
    if cached is None and not any("cache" in k and v for k, v in usage.items()):
        cached = 0
    if not (_whole(used) and _whole(cached) and _whole(out)) or cached > used:
        return {}
    return {"input": int(used), "cached": int(cached), "output": int(out)}


def turn_usage(event: dict) -> dict | None:
    """What a finished turn of `codex exec --json` used; None for any other event. (After `exec resume` it is the
    session's running total: agents/codex.py counts the growth.)"""
    return (tokens(event.get("usage")) or {}) if event.get("type") == TURN_DONE else None


def request(entry: dict) -> dict | None:
    """What one request used; None for a line that is not a request record, or one that reports no usage."""
    if entry.get("type") != "token_usage_record":
        return None
    payload = entry.get("payload")
    if not isinstance(payload, dict) or ("usage" not in payload and any(k != "thread_id" for k in payload)):
        return {}
    return tokens(payload.get("usage"))


def token_count(payload: object) -> tuple[dict | None, dict | None] | None:
    """(the session's running total, the last request) of a token_count payload; None for any other payload."""
    if not isinstance(payload, dict) or payload.get("type") != "token_count":
        return None
    info = payload.get("info")
    if info is None or info == {}:
        moved = "info" not in payload and any(k not in ("type", "rate_limits") for k in payload)
        return ({}, {}) if moved else (None, None)
    if not isinstance(info, dict) or not ("total_token_usage" in info or "last_token_usage" in info):
        return {}, {}
    total = tokens(info.get("total_token_usage"))
    if "last_token_usage" not in info and total is not None and (not total or total["input"] or total["output"]):
        return total, {}
    return total, tokens(info.get("last_token_usage"))


def turn_model(entry: dict) -> str | None:
    """The model a turn_context line names, "" when it cannot be read; None for any other line."""
    if entry.get("type") != "turn_context":
        return None
    payload = entry.get("payload")
    model = payload.get("model") if isinstance(payload, dict) else None
    return model if isinstance(model, str) else ""


def turn_folder(entry: dict) -> str | None:
    """The folder a turn_context line says the turn works in; None for any other line, or one that names none."""
    payload = entry.get("payload") if entry.get("type") == "turn_context" else None
    folder = payload.get("cwd") if isinstance(payload, dict) else None
    return folder if isinstance(folder, str) else None


def turn_only_reads(entry: dict) -> bool | None:
    """Whether a turn_context line says the turn may change no file; None for any other line, or one that does not say.
    `permission_profile`, before that `sandbox_policy` (codex-rs/protocol/src/protocol.rs, main, 2026-12-23)."""
    p = entry.get("payload") if entry.get("type") == "turn_context" else None
    if not isinstance(p, dict):
        return None
    named, now, was = (x if isinstance(x, dict) else {} for x in (
        p.get("active_permission_profile"), p.get("permission_profile"), p.get("sandbox_policy")))
    if named.get("id") == ":read-only":         # as it comes; one the person made from it may let more
        return True
    if now.get("type"):
        files = now.get("file_system") if isinstance(now.get("file_system"), dict) else {}
        entries = files.get("entries") if files.get("type") == "restricted" else None
        return isinstance(entries, list) and not any(isinstance(x, dict) and x.get("access") == "write" for x in entries)
    kind = was.get("type") or was.get("mode")
    return kind == "read-only" if kind else None


_RUNS = re.compile(r"\A(?:Chunk ID: .*\n)?Wall time: .*\nProcess (?:running with session ID (\d+)|exited with code)")
_SCRIPT = re.compile(r"\AScript (?:running with cell ID (\S+)|\w+)\nWall time ")


def _results(text: str) -> list[dict]:
    """The results of exec_command that a script printed, each whole and as JSON, alone or in a list."""
    found = []
    for line in (x for x in (text.splitlines() if '"wall_time_seconds"' in text else ()) if x[:1] in ("{", "[") and '"wall_time_seconds"' in x):
        try:
            got = loads_deep_safe(line)
        except ValueError:
            continue
        found += [x for x in (got if isinstance(got, list) else [got]) if isinstance(x, dict) and "wall_time_seconds" in x]
    return found


def _asks_about(pl: dict) -> str | None:
    """The id of the command or script this call waits for or writes to."""
    key = {"write_stdin": "session_id", "wait": "cell_id"}.get(pl.get("name")) if isinstance(pl.get("name"), str) else None
    try:
        got = loads_deep_safe(pl["arguments"])[key] if key else None
    except (ValueError, KeyError, TypeError):
        return None
    return None if got is None else f"cell {got}" if key == "cell_id" else str(got)


def runs_on(entry: dict, seen: dict) -> dict[str, bool]:
    """{id: still running} of the commands that go on after their call was answered (exec_command, unified exec), and of
    the scripts that start them ("cell N"), as far as this line tells. `seen` is kept from one line to the next: which id
    a call asks about, since the answer that says one ended does not say which; and in what order calls began and
    commands ended, since a script that looked twice prints "running" after the end was written.
    Seen with codex-cli 0.180.0 and a made-up model (2026-12-23): the turn ends while they run, nothing wakes the model
    later, `codex exec` ends them with itself. Before each request to the model a `world_state` line lists the commands
    that run and names with null one that is gone. The answers are read as well: they come first, only they tell of a
    script, and an older version may not write that list. The words of a stopped script ("terminated") were seen, those of
    a failed one were not: any but "running" is taken as its end."""
    pl = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
    kind, item, call = pl.get("type"), pl.get("item") if isinstance(pl.get("item"), dict) else {}, pl.get("call_id")
    asked, began, ended = (seen.setdefault(k, {}) for k in ("asked", "began", "ended"))
    if entry.get("type") == "world_state":
        listed = pl["state"].get("command_sessions") if isinstance(pl.get("state"), dict) else None
        listed = listed if isinstance(listed, dict) else {}
        each = listed["sessions"] if isinstance(listed.get("sessions"), dict) else {}
        says = {k: "exited" if v is None else str(v.get("status")).lower() if isinstance(v, dict) else "" for k, v in each.items()}
        told = {str(k): v == "running" for k, v in says.items() if v in ("running", "exited")}
        if isinstance(listed.get("omitted"), int):      # the list was cut short
            told["others"] = listed["omitted"] > 0
        return told
    if str(pl.get("source") or item.get("source")).endswith("interaction"):     # an older one: a look at it, or words for it
        return {}
    if kind == "exec_command_end" or kind == "item_completed" and item.get("type") == "CommandExecution":
        done = pl.get("process_id") or item.get("process_id")
        if done:
            ended[str(done)] = len(began)
        return {str(done): False} if done else {}
    if not isinstance(call, str):
        return {}
    if kind in ("function_call", "custom_tool_call"):
        began.setdefault(call, len(began))
    if kind == "function_call" and (about := _asks_about(pl)):
        asked[call] = about
    if kind not in ("function_call_output", "custom_tool_call_output"):
        return {}
    out, of, told = pl.get("output"), asked.pop(call, None), {}
    texts = [out] if isinstance(out, str) else [x.get("text") for x in out if isinstance(x, dict)] if isinstance(out, list) else []
    def late(key: str) -> bool:                         # it ended while this call was at work
        return began.get(call, -1) < ended.get(key, -1)
    for n, text in enumerate(x for x in texts if isinstance(x, str)):
        m = _RUNS.match(text) or _SCRIPT.match(text) if not n else None
        if m and m[1]:
            told[m[1] if m.re is _RUNS else f"cell {m[1]}"] = m.re is _SCRIPT or not late(m[1])
        elif m and of and (m.re is _SCRIPT) == of.startswith("cell "):
            told[of] = False
        for got in _results(text):
            if type(got.get("session_id")) is int:
                key = str(got["session_id"])
                told[key] = got.get("exit_code") is None and not late(key)
    return told


def last_model(lines: list[str]) -> str:
    """The model of the last turn in these session lines, "" when there is none or it cannot be read."""
    for line in reversed(lines):
        if TURN_MARK in line:
            try:
                entry = loads_deep_safe(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and (model := turn_model(entry)) is not None:
                return model
    return ""


def rate_windows(payload: dict) -> list[tuple] | None:
    """The quota windows a payload carries, as (name, used percent, window minutes, resets at) with the values as they
    are written; None without a quota snapshot. What cannot be read comes as a window whose used percent is None."""
    limits = payload.get("rate_limits")
    if limits is None:
        return None
    names = ("primary", "secondary")
    if not isinstance(limits, dict) or (limits and not any(n in limits for n in names)):
        return [("?", None, None, None)]
    return [(n, w.get("used_percent"), w.get("window_minutes"), w.get("resets_at")) if isinstance(w, dict) else
            (n, None, None, None) for n in names if (w := limits.get(n)) is not None]


def paid_overflow(payload: dict) -> bool | None:
    """Would Codex go on for money once the plan is used up? It uses the credits the account has by itself, with no switch
    of its own (help.openai.com/articles/12642688, read 2026-12-24). `credits` of the payload's quota snapshot, as the
    session files (has_credits) and the app-server (hasCredits, codex-cli 0.180.0 `generate-ts`) spell it; None: not given."""
    limits = payload.get("rate_limits", payload)          # or that snapshot itself
    credits = limits.get("credits") if isinstance(limits, dict) else None
    if not isinstance(credits, dict):
        return None
    has = credits.get("has_credits", credits.get("hasCredits"))
    if has is True or credits.get("unlimited") is True:
        return True
    return False if has is False else None
