"""Conservative quota and model-capacity evidence; legacy quota verdicts remain unchanged.

Claude fixtures are captured CLI events. Codex quota coverage is synthetic.
Ordinary model/tool prose, HTTP 429 alone, auth and transport errors are not quota.
"""
from __future__ import annotations

import re

from .agents.codex_log import TURN_DONE, TURN_FAILED
from .config import loads_deep_safe


def _usage_window(info) -> bool:
    if not isinstance(info, dict):
        return False
    windows = {"five_hour", "seven_day", "daily", "weekly", "monthly"}
    window_type, unified = info.get("rateLimitType"), info.get("unifiedWindows")
    rejected = ("rejected", "exceeded", "blocked")
    return bool((isinstance(window_type, str) and window_type in windows and info.get("status") in rejected)
                or isinstance(unified, dict) and any(isinstance(window, dict) and window.get("status") in rejected
                    for name, window in unified.items() if name in windows))


def _hook_usage(value: dict) -> bool:
    details = value.get("error_details")
    info = value.get("rate_limit_info")
    if isinstance(details, dict):
        info = info or details.get("rate_limit_info")
        if details.get("code") == "usage_limit_reached":
            return True
        if details.get("code") in ("billing_error", "authentication_failed", "network_error"):
            return False
        details = details.get("message", "")
    if _usage_window(info):
        return True
    if isinstance(details, str):
        if identify(details)["kind"] == "quota":
            return True
        # Captured Claude wording is in tests/data/real_signals; hook delivery is not measured.
        return bool(re.match(r"^you['’]ve hit your (?:\d+[- ]hour|daily|weekly|monthly) (?:usage )?limit\b",
                             details.strip().lower()))
    return False


_MONTHS = {name: n for n, names in enumerate((
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
    ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
    ("dec", "december")), 1) for name in names}
# "try again at Dec 19th, 2026 12:30 AM" (Codex's usage-limit text; wording of the reset time made up around the
# captured sentence, see tests/fakes/fake_codex.py quota_real). Only this full form: month, day (optional
# st/nd/rd/th), year, hour:minute and AM/PM.
_RESET_RE = re.compile(r"try again at\s+([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\s+"
                       r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])(?![A-Za-z])", re.I)
# The same sentence with the time alone, "try again at 3:05 PM": Codex drops the date when the reset is today in the
# machine's own zone (openai/codex, codex-rs/protocol/src/error.rs, format_retry_timestamp, read 2026-12-22).
_RESET_TODAY_RE = re.compile(r"try again at\s+(\d{1,2}):(\d{2})\s*([AaPp][Mm])(?![A-Za-z])", re.I)
# Google's CLIs give a span instead: Gemini "Your quota will reset after 19h14m47s." (google-gemini/gemini-cli,
# packages/core/src/utils/googleQuotaErrors.test.ts, read 2026-12-22), agy "Resets in 111h1m51s." (listed by
# Enderfga/claw-orchestrator, THIRD_PARTY_NOTICES.md; ccx has not captured one itself).
_RESET_IN_RE = re.compile(r"\bresets?\s+(?:in|after)\s+(?=\d)(?:(\d{1,3})d\s?)?(?:(\d{1,4})h\s?)?(?:(\d{1,4})m\s?)?"
                          r"(?:(\d{1,6})(?:\.\d+)?s)?(?!\w|[\s,-]+(?:and\s+)?\d)", re.I)


def parse_reset_time(text: str, tz=None, now: float | None = None) -> int | None:
    """Epoch seconds of the reset time an agent's usage-limit text names: Codex's "try again at <Mon> <d>, <yyyy>
    <h:mm> AM/PM", or the time alone for today, both read in `tz` (default: this machine's time zone), or a span from
    `now` (default: the clock), "resets in 1h2m3s". None for any other wording or an impossible date. Never guesses."""
    import time
    from datetime import datetime
    now = time.time() if now is None else now
    m = _RESET_RE.search(text or "")
    if m:
        month = _MONTHS.get(m.group(1).lower())
        if not month:
            return None
        year, day, clock = int(m.group(3)), int(m.group(2)), m.groups()[3:]
    elif m := _RESET_TODAY_RE.search(text or ""):
        today = datetime.fromtimestamp(now, tz)
        year, month, day, clock = today.year, today.month, today.day, m.groups()
    else:
        m = _RESET_IN_RE.search(text or "")
        return int(now + sum(int(n or 0) * unit for n, unit in zip(m.groups(), (86400, 3600, 60, 1)))) if m else None
    hour, minute = int(clock[0]), int(clock[1])
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour = hour % 12 + (12 if clock[2].lower() == "pm" else 0)
    try:
        when = datetime(year, month, day, hour, minute)
        return int(when.replace(tzinfo=tz).timestamp() if tz else when.astimezone().timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def identify(value: dict | str) -> dict:
    """Return evidence, never infer exhausted subscription quota from HTTP status alone."""
    if isinstance(value, str):
        rows = []
        for line in value.splitlines():
            try:
                item = loads_deep_safe(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(identify(item))
        # Protocol evidence takes precedence over human-readable wording.
        if rows:
            terminal = terminal_error(value)
            if terminal and terminal["kind"] == "capacity":
                return terminal
            return next((r for r in rows if r["kind"] == "quota"),
                        next((r for r in rows if r["kind"] not in ("unknown", "capacity")),
                             {"kind": "unknown"}))
        low = value.strip().lower()
        if re.match(r"^(?:api error:\s*)?(?:401|403|authentication|unauthorized|network|connection|timeout)\b", low):
            return {"kind": "unknown"}
        if re.match(r"^(?:api error:\s*)?(?:429 too many requests:\s*)?(?:usage limit (?:reached|exceeded)\b|you['’]ve hit your usage limit\b)", low):
            return {"kind": "quota", "source": "explicit_usage_text"}
        if re.match(r"^(?:api error:\s*)?(?:(?:429|503)(?:\s+[^:]+)?:\s*)?"
                    r"(?:(?:the )?(?:selected )?model(?: [\w.:-]+)? is (?:at capacity|overloaded)\b|"
                    r"model capacity (?:exceeded|exhausted)\b)", low):
            return {"kind": "capacity", "source": "explicit_capacity_text"}
        return {"kind": "unknown"}

    event = value.get("type")
    error = value.get("error")
    code = error.get("code", error.get("type")) if isinstance(error, dict) else value.get("code", error)
    if code in ("authentication_failed", "authentication_error", "invalid_api_key", "unauthorized") or value.get("status") in (401, 403):
        return {"kind": "auth", "source": "structured_error"}
    if code in ("network_error", "connection_error", "timeout"):
        return {"kind": "network", "source": "structured_error"}
    if code == "billing_error":
        return {"kind": "billing", "source": "structured_error"}
    protocol_error = event in ("error", TURN_FAILED, "result") or value.get("is_api_error_message") is True
    if protocol_error and (code == "usage_limit_reached" or value.get("api_error") == "usage_limit_reached"):
        return {"kind": "quota", "source": "usage_limit_reached"}
    if protocol_error and code in ("model_capacity_exceeded", "model_overloaded", "overloaded_error"):
        return {"kind": "capacity", "source": "structured_error"}
    if value.get("hook_event_name") == "StopFailure" and error == "rate_limit":
        confirmed = _hook_usage(value)
        return {"kind": "quota" if confirmed else "rate_limit_unconfirmed", "source": "StopFailure",
                **({"usage_confirmed": True} if confirmed else {})}
    if event == "rate_limit_event":
        info = value.get("rate_limit_info") or {}
        if isinstance(info, dict) and info.get("status") == "rejected":
            confirmed = _usage_window(info)
            return {"kind": "quota" if confirmed else "rate_limit_unconfirmed",
                    "source": "rate_limit_event", "resets_at": info.get("resetsAt"),
                    **({"usage_confirmed": True} if confirmed else {})}
    if code is not None:
        if protocol_error and code in ("server_error", "rate_limit_error"):
            message = error.get("message", "") if isinstance(error, dict) else value.get("message", "")
            signal = identify(message) if isinstance(message, str) else {"kind": "unknown"}
            if signal["kind"] == "capacity":
                return signal
        return {"kind": "unknown"}  # explicit non-quota error type beats its free-form message
    if event == "result" and value.get("is_error") is True:
        messages = [value.get("result", "")]
        errors = value.get("errors") or []
        messages.extend(errors if isinstance(errors, list) else [errors])
        messages = [message for message in messages if isinstance(message, str) and message.strip()]
        evidence = identify(messages[-1]) if messages else {"kind": "unknown"}
        if evidence["kind"] == "capacity":
            return evidence
    # Only error envelopes may use the conservative text fallback, never assistant/tool/user prose.
    if event in ("error", TURN_FAILED):
        message = error.get("message", "") if isinstance(error, dict) else value.get("message", "")
        return identify(message) if isinstance(message, str) else {"kind": "unknown"}
    return {"kind": "unknown"}


def terminal_error(text: str) -> dict | None:
    """Last CLI error/turn result only; transient errors and ordinary agent prose cannot win."""
    terminal = None
    for line in text.splitlines():
        try:
            event = loads_deep_safe(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") in ("error", TURN_FAILED, "result", TURN_DONE):
            terminal = identify(event)
    return terminal
