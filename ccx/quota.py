"""Subscription quota by pace: how much of each window will be used by the time it resets.

Readings:
  Codex  — every token_count line of its own session logs carries rate_limits.{primary,secondary}: used_percent,
           window_minutes, resets_at (codex-cli 0.164). Whatever windows the plan has (weekly; Plus also 5 hours)
           are read as they come; the plan's name is never needed.
  Claude — its logs carry no quota. A Claude sub-agent's stream-json has rate_limit_event.rate_limit_info
           .unifiedWindows.{five_hour, seven_day}: utilization 0..1, resetsAt (Claude Code 2.1.309). ccx keeps each
           one in <hub>/ccx/quota.jsonl when it runs Claude; quotaprobe.py asks a tiny question just to get one.

Pace: within the current window (readings since its reset only — a drop in use or a later reset time means a new
window, e.g. after a plan change), the rate over the last 48 hours is projected to the reset. With less than six
hours of readings it is too early to project and the current share is used as it is."""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from .memory import collect_lines, loads_line, log_lines, read_log_text
from .config import loads_deep_safe
from .jsonfile import atomic_json

WINDOW_MIN = {"five_hour": 300, "seven_day": 10080}
RATE_HOURS = 48
MIN_SPAN_HOURS = 6
PROBE_AFTER_S = 3600
_READINGS = ContextVar("quota_readings", default=None)


@contextmanager
def reading_scope():
    """Share disk readings inside one route/run, including nested helpers; never across calls or threads."""
    token = _READINGS.set({}) if _READINGS.get() is None else None
    try:
        yield
    finally:
        if token is not None:
            _READINGS.reset(token)


@contextmanager
def fresh_readings():
    """Read the disk again inside this block, for a decision made long after the run began."""
    token = _READINGS.set({})
    try:
        yield
    finally:
        _READINGS.reset(token)


def read_again(p, agent: str) -> None:
    """Read this tool's quota from the disk again the next time: it has just worked, or hours went by since."""
    cache = _READINGS.get()
    if cache is not None:
        cache.pop((p.state, agent), None)


@dataclass
class _Source:
    bad_lines: int = 0
    unreadable: bool = False

    def report(self, rows) -> dict:
        state = "ok" if rows else "empty"
        if self.unreadable:
            state = "partial" if rows else "unreadable"
        return {"state": state, "bad_lines": self.bad_lines}


def _readings(p, agent: str, *, write_cache: bool = True) -> list[dict]:
    cache, key = _READINGS.get(), (p.state, agent)
    if cache is not None and key in cache:
        return cache[key][0]
    source = _Source()
    rows = (codex_readings(p=p, write_cache=write_cache, _source=source) if agent == "codex" else
            claude_readings(p, _source=source) if agent == "claude" else [])
    if cache is not None:
        cache[key] = rows, source
    return rows


def _file(p) -> Path:
    return p.state / "quota.jsonl"


def _finite(value) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:      # JSON integers can exceed the float range
        return False


def _unix_seconds(value) -> bool:
    """Allow fractional seconds from 1970 through most of 2286, excluding modern millisecond timestamps."""
    return _finite(value) and 0 <= value < 10_000_000_000


def window_name(name):
    """Keep only displayable window identifiers. A path or free text is not a label."""
    return name if name is not None and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name) else None


def window_minutes(value):
    """A damaged duration must not invalidate a usable quota or leak NaN/Infinity into JSON."""
    return value if _finite(value) and value > 0 else None


def valid_reading(r) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("window"), str)
            and _unix_seconds(r.get("ts")) and _finite(r.get("used")) and r["used"] >= 0
            and (r.get("resets_at") is None or _unix_seconds(r["resets_at"])))


def _utilization(w) -> float | None:
    """A Claude window's utilization as a finite float, or None for a bad reading or reset (#1115, #1399)."""
    if not isinstance(w, dict) or (w.get("resetsAt") is not None and not _unix_seconds(w["resetsAt"])):
        return None
    u = w.get("utilization")
    if u is None or isinstance(u, bool):
        return None
    try:
        u = float(u)
    except (TypeError, ValueError, OverflowError):      # OverflowError: an integer too big for a float
        return None
    return u if math.isfinite(u) else None


def rate_limit_events(text: str) -> list[dict]:
    """The rate_limit_event objects in a run's output; a line not valid JSON or not an object is skipped (#1115)."""
    out = []
    for x in text.splitlines():
        if '"rate_limit_event"' not in x:
            continue
        try:
            ev = json.loads(x)
        except (ValueError, RecursionError):        # RecursionError: a line nested too deeply
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def _claude_rows(info, ts: float) -> list[dict]:
    """One reading per window of a rate_limit_event; `paid`: whether it would go on for money past the plan, if it says."""
    from .agents.claude import paid_overflow
    wins = info.get("unifiedWindows") if isinstance(info, dict) else None
    if not isinstance(wins, dict):                                              # (#1109)
        return []
    paid = paid_overflow(info)
    return [{"ts": ts, "agent": "claude", "window": win, "used": used, "resets_at": w.get("resetsAt"),
             "window_minutes": WINDOW_MIN.get(win), **({} if paid is None else {"paid": paid})}
            for win, w in wins.items() if (used := _utilization(w)) is not None]


def save_claude(p, events: list[dict]) -> int:
    """Keep the Claude windows from a run's stream events (rate_limit_event). Returns how many were kept."""
    out = []
    for ev in events:
        if not isinstance(ev, dict):        # a line that is JSON but not an event (#1109)
            continue
        info = (ev.get("rate_limit_info") or {}) if ev.get("type") == "rate_limit_event" else {}
        out += _claude_rows(info, time.time())
    if out:
        f = _file(p)
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            for r in out:
                fh.write(json.dumps(r) + "\n")
        cache = _READINGS.get()
        if cache is not None and (p.state, "claude") in cache:
            rows, source = cache[p.state, "claude"]
            if source.unreadable:
                del cache[p.state, "claude"]
            else:
                cache[p.state, "claude"] = rows + out, source
    return len(out)


def claude_readings(p, days: float = 8, *, _source: _Source | None = None) -> list[dict]:
    since = time.time() - days * 86400
    out = []

    def collect(r):
        if not valid_reading(r):
            return False
        if r["ts"] >= since:
            if "window_minutes" in r:
                r["window_minutes"] = window_minutes(r["window_minutes"])
            out.append(r)
        return True

    try:
        with _file(p).open(encoding="utf-8", errors="surrogateescape") as lines:
            bad = collect_lines((line for line in lines if line.strip()), collect)
    except FileNotFoundError:
        return []
    except OSError:
        if _source is not None:
            _source.unreadable = True
        return []
    if _source is not None:
        _source.bad_lines = bad
    return out


TAIL_BYTES = 64 * 1024     # a session file's quota lines are near its end: read only this much of each
RECENT_FILES = 40          # session files changed within RATE_HOURS, newest first, at most this many ...
MORE_FILES = 5             # ... and when none of them has a quota line, up to this many older ones
SAMPLE_BYTES = 32 * 1024


def _sample_lines(f: Path):
    """Quota readings in the last TAIL_BYTES of one Codex session file, plus small pieces further back at twice the
    distance each time (128 KB, 256 KB, ... from the end, and the start): a session open for days keeps readings
    from every age, which the pace over RATE_HOURS needs. Only lines with rate_limits are parsed."""
    with open(f, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        spots = [(max(0, size - TAIL_BYTES), TAIL_BYTES)]
        back = 2 * TAIL_BYTES
        while back < size:
            spots.append((size - back, SAMPLE_BYTES))
            back *= 2
        if size > TAIL_BYTES:
            spots.append((0, SAMPLE_BYTES))
        end = size
        for at, n in spots:
            # Do not count a line twice where samples overlap, or count a cut line as damaged.
            fh.seek(max(0, at - 1))
            partial = at and fh.read(1) != b"\n"
            chunk = fh.read(min(n, end - at))
            if at + len(chunk) < size:
                chunk = chunk[:chunk.rfind(b"\n") + 1]
            end = at + (chunk.find(b"\n") + 1 if partial else 0)
            part = log_lines(chunk.decode("utf-8", errors="surrogateescape"))
            yield from (part[1:] if partial else part)


def _codex_sample(e, out: list, *, token_only=False) -> bool:
    """Append usable windows, returning False once for a damaged record (also used by the UI)."""
    from .agents import codex_log
    from .usage import _ts
    payload = e.get("payload") if isinstance(e, dict) else None
    if not isinstance(payload, dict):
        return False
    windows = codex_log.rate_windows(payload)
    if windows is None:                # token_count without a quota snapshot
        return True
    if not isinstance(e.get("timestamp"), str):
        return False
    if token_only and codex_log.token_count(payload) is None:
        return True
    try:
        t = _ts(e["timestamp"])
    except (OverflowError, OSError):
        return False
    if not _unix_seconds(t):
        return False
    valid, paid = True, codex_log.paid_overflow(payload)
    for win, used, minutes, resets in windows:         # a plan may have only one window, or none
        if (not _finite(used) or used < 0              # over 100 is real: the plan is overdrawn
                or (resets is not None and not _unix_seconds(resets))):
            valid = False
            continue
        out.append({"ts": t, "agent": "codex", "window": win, "used": used / 100, "resets_at": resets,
                    "window_minutes": window_minutes(minutes), **({} if paid is None else {"paid": paid})})
    return valid


def _tail_readings(f: Path, *, _source: _Source | None = None) -> list[dict]:
    from .agents.codex_log import LIMITS_MARK
    out = []
    bad = collect_lines((line for line in _sample_lines(f) if LIMITS_MARK in line),
                        lambda e: _codex_sample(e, out))
    if _source is not None:
        _source.bad_lines = bad
    return out


def codex_readings(days: float = 8, p=None, home: Path | None = None, now: float | None = None,
                   *, write_cache: bool = True, _source: _Source | None = None) -> list[dict]:
    """Codex's quota readings, read only from the end of its newest session files (seconds -> milliseconds: a week
    of logs was read whole before, 9.65 of `ccx route`'s 10 s, PR #30). With a hub `p`, each file's readings are
    kept by (path, mtime, size) in <hub>/ccx/codex-quota-cache.json, so a later call re-reads only changed files.
    The key relies on Codex rollout files being append-only (a new reading always changes the size)."""
    from .config import codex_home, hub_away
    now = now or time.time()
    files = []
    from .usage import CODEX_DIRS, _scan_path, codex_rollouts
    source = _source or _Source()
    skipped = []
    home = Path(home) if home else codex_home()
    rollouts = codex_rollouts(home, skipped=skipped)
    # usage.walk reports skipped subdirectories only. Either root can fail independently.
    for name in CODEX_DIRS:
        try:
            with os.scandir(_scan_path(home / name)):
                pass
        except FileNotFoundError:
            continue
        except OSError:
            source.unreadable = True
    for f in rollouts:
        try:
            st = f.stat()
        except FileNotFoundError:
            continue
        except OSError:
            source.unreadable = True
            continue
        if st.st_mtime >= now - days * 86400:
            files.append((st.st_mtime, st.st_size, f))
    if any(reason != "files gone" for _, reason in skipped):
        source.unreadable = True
    files.sort(reverse=True)
    cf = p.state / "codex-quota-cache.json" if p is not None else None
    try:
        cache = loads_deep_safe(cf.read_text(encoding="utf-8")) if cf else {}
    except (OSError, ValueError):
        cache = {}
    if not isinstance(cache, dict):
        cache = {}                 # valid JSON, but not what ccx wrote (a list, a number): start the cache over
    new_cache, out, extra = {}, [], 0
    for k, (mtime, size, f) in enumerate(files):
        recent = mtime >= now - RATE_HOURS * 3600 and k < RECENT_FILES
        if not recent:
            if out or extra >= MORE_FILES:
                break
            extra += 1                     # nothing recent says anything: look a little further back
        hit = cache.get(str(f))
        # Re-read old cache entries once: they have no damaged-line count, or do not say whether credits are there.
        if (isinstance(hit, list) and len(hit) == 5 and hit[0] == mtime and hit[1] == size
                and isinstance(hit[2], list) and all(map(valid_reading, hit[2]))
                and type(hit[3]) is int and hit[3] >= 0):
            rs, bad = hit[2:4]
        else:
            sample = _Source()
            try:
                rs = _tail_readings(f, _source=sample)
            except FileNotFoundError:
                continue
            except OSError:
                source.unreadable = True
                continue
            bad = sample.bad_lines
        source.bad_lines += bad
        new_cache[str(f)] = [mtime, size, rs, bad, "paid"]
        out += rs
    if write_cache and cf and new_cache != cache and not hub_away(p):
        try:
            atomic_json(cf, new_cache, cache=True)
        except OSError:
            pass
    return [r for r in out if r["ts"] >= now - days * 86400]


def expired_window(reset: float | None, now: float) -> dict | None:
    """Fields that stop applying at reset, even when the last reading is still recent."""
    if reset and reset <= now:
        return {"used": None, "projected": 0.0, "projected_at_reset": None, "resets_at": reset,
                "hours_left": 0.0, "note": "window has reset since the last reading"}
    return None


def pace(readings: list[dict], now: float | None = None) -> dict:
    """window -> {used, projected, resets_at, hours_left, per_day, note}."""
    now = now or time.time()
    out = {}
    readings = [r for r in readings if valid_reading(r)]
    for win in sorted({r["window"] for r in readings}):
        rs = sorted((r for r in readings if r["window"] == win), key=lambda r: r["ts"])
        last = rs[-1]
        reset = last.get("resets_at")
        freshness = round(max(0, now - last["ts"]) / 60, 1)
        if expired := expired_window(reset, now):
            out[win] = {**expired, "freshness": freshness, "reading_age_min": round(freshness)}
            continue
        # the current window: same reset time as the latest reading, and no drop in use since
        cur = [r for r in rs if r.get("resets_at") is None or reset is None or abs(r["resets_at"] - reset) < 120]
        for i in range(len(cur) - 1, 0, -1):
            if cur[i]["used"] + 0.02 < cur[i - 1]["used"]:
                cur = cur[i:]
                break
        hours_left = max(0.0, (reset - now) / 3600) if reset else None
        recent = [r for r in cur if r["ts"] >= last["ts"] - RATE_HOURS * 3600]
        span = (last["ts"] - recent[0]["ts"]) / 3600 if recent else 0
        try:
            read_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(last["ts"]))
        except (OverflowError, OSError, ValueError):    # finite but outside the platform calendar
            read_at = None
        row = {"used": round(last["used"], 3), "resets_at": reset,
               "hours_left": round(hours_left, 1) if hours_left is not None else None,
               "reading_age_min": round((now - last["ts"]) / 60),
               "freshness": freshness,
               "read_at": read_at}
        if span >= MIN_SPAN_HOURS and hours_left is not None:
            per_h = max(0.0, (last["used"] - recent[0]["used"]) / span)
            row.update(per_day=round(per_h * 24, 3), projected=round(last["used"] + per_h * hours_left, 3))
        else:
            row.update(projected=round(last["used"], 3), note="too early to project (less than 6 h of readings)")
        row["projected_at_reset"] = row["projected"]
        out[win] = row
    return out


def windows(readings: list[dict]) -> dict:
    """pace(), with each window's `at` (when its last reading was taken) and `minutes` (its length) as numbers. For
    `ccx agents --now` and the page alike."""
    last = {}
    for r in readings:                   # in no order: Codex's come file by file, newest file first
        if valid_reading(r) and (r["window"] not in last or r["ts"] >= last[r["window"]]["ts"]):
            last[r["window"]] = r
    return {win: {**w, "at": last[win]["ts"], "minutes": last[win].get("window_minutes")}
            for win, w in pace(readings).items()}


AVOID_ABOVE = 0.8
_no_share: set[str] = set()         # said once each


def avoid_above(cfg: dict) -> float:
    """The setting of that name. What is no share from 0 to 1 (80 for 80 %, written by hand) would never be reached: the
    default counts then, and ccx says so."""
    raw = (cfg.get("quota") or {}).get("avoid_above", AVOID_ABOVE)
    with suppress(TypeError, ValueError):
        if type(raw) is not bool and 0 <= float(raw) <= 1:
            return float(raw)
    if repr(raw) not in _no_share:
        _no_share.add(repr(raw))
        print(f"ccx: quota.avoid_above = {raw!r} is no share from 0 to 1; ccx goes by {AVOID_ABOVE}", file=sys.stderr, flush=True)
    return AVOID_ABOVE


def is_tight(w: dict, limit: float) -> bool:
    """A window with a known share that is over `limit` (quota.avoid_above) or on course to run out before its reset."""
    return w["used"] > limit or (w.get("projected") or 0) > 1


@reading_scope()
def pressure(p, given: dict | None = None, *, write_cache: bool = True) -> dict:
    """agent -> projected share of its tightest window by its reset (what the total cost prices quota with).
    Explicit values (--quota claude=0.8) win; else Codex from its logs and Claude from kept readings.
    sources describes the disk readings only. Bad lines include invalid UTF-8. Codex counts only
    quota lines in the sampled ranges, retaining usable readings even when some files are unreadable."""
    from .agents import quota_readers
    q = dict(given or {})
    detail, sources = {}, {}
    for agent in quota_readers():           # every tool whose quota ccx reads (adapter `quota_readable`, #1199)
        readings = _readings(p, agent, write_cache=write_cache)
        _, source = _READINGS.get().get((p.state, agent), (None, _Source()))
        sources[agent] = source.report(readings)
        if not readings:
            continue
        pc = pace(readings)
        if pc:
            detail[agent] = pc
            if agent not in q and any(w.get("used") is not None for w in pc.values()):
                q[agent] = max(w["projected"] for w in pc.values())
    return {"quota": q, "pace": detail, "sources": sources,
            "freshness": {ag: min((w["freshness"] for w in detail.get(ag, {}).values()), default=None)
                          for ag in refresh_order()}}


def backfill(p) -> int:
    """Read the Claude windows out of past run logs (once, to start with some history)."""
    n = 0
    for f in sorted(p.runs.glob("*/events.*.log")) if p.runs.exists() else []:
        try:
            lines = [x for x in log_lines(f.read_text(encoding="utf-8", errors="replace"))
                     if '"rate_limit_event"' in x]
        except OSError:
            continue
        evs = []
        for x in lines:
            try:
                ev = json.loads(x)
            except (ValueError, RecursionError):    # RecursionError: a line nested too deeply (#1148)
                continue
            if isinstance(ev, dict):        # (#1019)
                evs.append(ev)
        if evs:
            ts = f.stat().st_mtime
            if not _unix_seconds(ts):
                continue
            for ev in evs:
                for row in _claude_rows(ev.get("rate_limit_info"), ts):
                    with open(_file(p), "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(row) + "\n")
                    n += 1
    return n


def _stops_file(p) -> Path:
    return p.state / "quota-stops.jsonl"


def stop_evidence(cli: str, stdout: str, stderr: str, error: str | None) -> dict:
    """Why an attempt was taken for a quota stop (H2): Claude's rejected rate_limit_event as it came, else the hint
    (cliparts.quota_hint) that matched and the words around it. Kept so a wrong call ("quota" in a task's own
    text, a new wording of a real limit) can be found and the hints corrected, without spending quota to test."""
    from .quota_signals import _RESET_RE, _RESET_TODAY_RE
    from .cliparts import quota_hint
    from .agents.claude import model_limit
    met = None
    if cli == "claude":
        for line in stdout.splitlines():
            if '"rate_limit_event"' not in line:
                continue
            try:
                ev = loads_deep_safe(line)
            except ValueError:
                continue
            info = ev.get("rate_limit_info") if isinstance(ev, dict) else None
            if not isinstance(info, dict):      # not an object, or no such field: nothing to read here (#1109)
                continue
            if str(info.get("status", "")).lower() in ("rejected", "exceeded", "blocked"):
                now = {"by": "rate_limit_event", "event": {k: info.get(k) for k in (
                    "status", "rateLimitType", "resetsAt", "overageStatus", "isUsingOverage") if k in info}}
                # the last one, as its reset time (parse_claude); one model's limit does not hide the whole tool's (#1665)
                if met is None or model_limit(met) or not model_limit(now):
                    met = now
        if met:
            return met
    text = " ".join(x for x in (error, stderr[-4000:], stdout[-4000:]) if x)
    match = quota_hint(text)
    if match:
        hint, i = match
        end = i + 160
        # #1190: Codex's reset time sits after the hint; keep that sentence, but only a whole "try again at [<date>]
        # <time>" within 600 characters of the hint, so the text stays bounded whatever else the output holds
        again = _RESET_RE.search(text, i, i + 600) or _RESET_TODAY_RE.search(text, i, i + 600)
        if again:
            end = max(end, again.end())
        return {"by": "hint", "hint": hint, "text": " ".join(text[max(0, i - 160): end].split())}
    return {"by": "unknown"}


def log_stop(p, run_id: str, attempt: dict, evidence: dict) -> None:
    """One line per quota stop in <hub>/ccx/quota-stops.jsonl (shown by `ccx quota`)."""
    row = {"ts": time.time(), "run_id": run_id, "agent": attempt.get("agent"), "model": attempt.get("model"),
           "effort": attempt.get("effort"), "retry_after": attempt.get("retry_after"),
           "seconds": attempt.get("seconds"), **evidence}
    f = _stops_file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def recent_stops(p, n: int = 5) -> list[dict]:
    try:
        lines = log_lines(read_log_text(_stops_file(p)))
    except OSError:
        return []
    out = []
    for line in lines[-n:]:
        try:
            out.append(loads_line(line))
        except ValueError:
            continue
    return out


def refresh_order() -> list[str]:
    """The subscriptions ccx reads quota for (adapter `quota_readable`), listed claude first as refresh, doctor and
    routing always have: the reverse of the adapter list, the order lead_identity checks leads in (#1199)."""
    from .agents import quota_readers
    return list(reversed(quota_readers()))


def at_start(p) -> dict:
    """Read the snapshot for run.json only; no probe, run directory or ledger row."""
    return pressure(p, write_cache=False)


def summary(p) -> str:
    """Read-only doctor line: Unknown stays Unknown and expired windows never imply zero use."""
    from .agents import find_bin
    pr = pressure(p)
    parts = []
    for ag in refresh_order():
        wins = pr["pace"].get(ag) or {}
        state = pr["sources"][ag]["state"]
        if state == "unreadable":
            parts.append(f"{ag}: quota could not be read")
            continue
        if not wins and not find_bin(ag):
            continue                           # not installed and never read: not this machine's (#1199)
        desc = ", ".join(f"{win} {w['used']:.0%}" if w.get("used") is not None else f"{win} Unknown"
                         for win, w in wins.items()) or "Unknown"
        if state == "partial":
            desc += " (partial read)"
        age = pr["freshness"].get(ag)
        parts.append(f"{ag}: {desc}" + (f" ({age:g} min old)" if age is not None else ""))
    return "; ".join(parts)


def reset_text(ts) -> str:
    if _unix_seconds(ts) and ts:
        try:
            return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(ts))
        except (OSError, OverflowError, ValueError):  # supported calendar ranges vary by platform
            pass
    return "Unknown reset time"
