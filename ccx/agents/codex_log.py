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
import sys

from ..config import loads_deep_safe

# What a line that can hold such a record contains: a cheap look before it is parsed.
COUNT_MARK, REQUEST_MARK, TURN_MARK, LIMITS_MARK = ('"token_count"', '"token_usage_record"', '"turn_context"',
                                                    '"rate_limits"')
SESSION_MARKS = ('"session_meta"', TURN_MARK, COUNT_MARK)       # all that a session's usage needs
TURN_DONE, TURN_FAILED = "turn.completed", "turn.failed"        # how a `codex exec --json` turn ends
UNKNOWN_FORM = "usage in a form this ccx does not know"         # what a reader says of {}


def _whole(n: object) -> bool:
    return (type(n) is int or type(n) is float and n.is_integer()) and 0 <= n <= sys.float_info.max   # not True or "12"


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


def command_on_its_own(entry: dict, asked: dict) -> tuple[str, bool] | None:
    """(id, still running) of a command that went on after its call was answered (exec_command, unified exec), when this
    line says one or the other. `asked`: call id -> command id, kept here from one line to the next: an answer that a
    command ended does not say which. Seen with codex-cli 0.180.0 and a made-up model (2026-12-23): the turn ends while
    it runs, nothing wakes the model later, `codex exec` ends it with itself. A model that runs commands from a script
    prints what it likes: such a command is seen only when the whole result was printed."""
    pl = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
    kind, item = pl.get("type"), pl.get("item") if isinstance(pl.get("item"), dict) else {}
    if kind == "exec_command_end" or kind == "item_completed" and item.get("type") == "CommandExecution":
        done = pl.get("process_id") or item.get("process_id")
        return (str(done), False) if done else None
    if kind == "function_call" and pl.get("name") == "write_stdin":
        try:
            asked[pl.get("call_id")] = str(loads_deep_safe(pl["arguments"])["session_id"])
        except (ValueError, KeyError, TypeError):
            pass
    if kind not in ("function_call_output", "custom_tool_call_output"):
        return None
    out, of = pl.get("output"), asked.pop(pl.get("call_id"), None)
    for text in [out] if isinstance(out, str) else [x.get("text") for x in out or [] if isinstance(x, dict)]:
        if not isinstance(text, str):
            continue
        if m := _RUNS.match(text):
            return (m[1], True) if m[1] else (of, False) if of else None
        for line in (x for x in text.splitlines() if x.startswith("{") and '"session_id"' in x):
            try:
                got = loads_deep_safe(line)
            except ValueError:
                continue
            if isinstance(got, dict) and "output" in got and type(got.get("session_id")) is int:
                return str(got["session_id"]), got.get("exit_code") is None
    return None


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
