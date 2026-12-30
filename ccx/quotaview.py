"""The quota of every tool as a page shows it: the readings already on disk, their age and which could not be read.
The web page and its quota panel both ask here. Never probes and never starts a tool."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import agents, quota
from .config import codex_home
from .viewdata import _clip
from .viewreader import Reader, _later

QUOTA_EVERY_S = 60


def _fold_rate(state: dict, line: str) -> dict:
    """Codex quota samples, as usage.codex_events reads them (token_count lines carry rate_limits)."""
    if agents.codex_log.LIMITS_MARK not in line:
        return state
    from .quota import _codex_sample, collect_lines
    state["bad"] += collect_lines([line], lambda e: _codex_sample(e, state["rows"], token_only=True))
    return state


def _codex_rates(rd: Reader, days: float = 8) -> list[dict]:
    """quota.codex_readings(), but only the new part of each session file is read on later calls."""
    from .quota import _Source
    source = _Source()
    root, now = codex_home() / "sessions", time.time()
    since = now - days * 86400
    active = set()
    out = []
    dates = {time.strftime("%Y/%m/%d", time.localtime(now - k * 86400)) for k in range(int(days) + 2)}
    for date in sorted(dates, reverse=True):
        # glob/is_dir can silently swallow a permission error.
        try:
            with os.scandir(root / date) as entries:
                for entry in entries:
                    if not (entry.name.startswith("rollout-") and entry.name.endswith(".jsonl")):
                        continue
                    try:
                        if entry.stat().st_mtime < since:
                            continue
                        path = Path(entry.path)
                        sample = rd.lines(path, _fold_rate, {"rows": [], "bad": 0}, strict=True)
                        active.add(path)
                    except FileNotFoundError:      # archived while we looked
                        continue
                    except OSError:
                        source.unreadable = True
                        continue
                    source.bad_lines += sample["bad"]
                    out.extend(r for r in sample["rows"] if r["ts"] >= since)
        except FileNotFoundError:
            continue
        except OSError:
            source.unreadable = True
    # Quota scans own only these cursors. The same reader may follow live activity in the same files.
    for key in list(rd._tail):
        if key[1] == _fold_rate.__name__ and key[0] not in active:
            rd._tail.pop(key, None)
    rd.codex_source = source.report(out)
    return out


def quota_view(rd: Reader, wait: bool = True, *, sources: dict | None = None) -> list[dict]:
    """Pace of every quota window from the readings already on disk. wait=False (the server): the first read of
    a week of Codex logs takes seconds, so it runs in the background and the page shows quota a moment later."""
    names = agents.quota_readers() if sources is not None else tuple(dict.fromkeys((*agents.NAMES, *_ui_providers(rd))))

    def placeholders(error=None):
        return [{"agent": agent, "window": None, "used": None, "projected": None, "resets_at": None,
                 "read_at": None, "loading": error is None,
                 "read_error": _clip(f"{type(error).__name__}: {error}", 240) if error is not None else None}
                for agent in names]

    def make():
        out = []
        for agent in names:
            readings, unreadable = [], False
            if agent == "codex":
                readings = _codex_rates(rd)
                report = rd.codex_source or quota._Source().report(readings)
                unreadable = report["state"] == "unreadable"
                if sources is not None:
                    sources[agent] = report
            elif agent == "claude":
                source = quota._Source()
                readings = quota.claude_readings(rd.p, **({} if sources is None else {"_source": source}))
                if sources is not None:
                    sources[agent] = source.report(readings)
            for win, w in quota.windows(readings).items():
                out.append({"agent": agent, "window": quota.window_name(win), **{k: w.get(k) for k in (
                    "used", "projected", "projected_at_reset", "resets_at", "hours_left", "reading_age_min",
                    "freshness", "note")},
                    "read_at": w["at"], "minutes": w["minutes"]})
            if not any(w["agent"] == agent for w in out):
                out.append({"agent": agent, "window": None, "used": None, "projected": None,
                            "resets_at": None, "read_at": None, "freshness": None, "reading_age_min": None})
                if sources is None and unreadable:
                    out[-1]["read_error"] = "unreadable"
        return out

    # Reading errors and freshness change independently of the cached session-file scan. Never probe here.
    if sources is not None:
        # The panel has its own worker and last good snapshot. Recheck even a failed scan on the next poll.
        # No probe metadata, local CLI lookup or display strings are needed.
        return make()
    rows = _later(rd, "quota", QUOTA_EVERY_S, make, wait, placeholders(), placeholders)
    probes = rd.json_file(rd.p.state / "quota-refresh.json") or {}
    try:
        threshold = float((rd.cfg().get("quota") or {}).get("auto_refresh_min", 60) or 60)
    except (TypeError, ValueError):
        threshold = 60
    threshold = threshold if threshold > 0 else 60
    now, out = time.time(), []
    readers = agents.quota_readers()          # the adapters ccx reads quota for (#1199)
    for row in rows:
        row = dict(row)
        if (row["agent"] in readers and row.get("read_at") is None and not row.get("loading") and not row.get("read_error")
                and not (isinstance(probes, dict) and probes.get(row["agent"]))
                and not rd.every(f"{row['agent']}-bin", 60, lambda a=row["agent"]: _lead_ready(a))):
            continue                          # not installed, never read or probed: no row asking to probe it
        # A window can reset between session scans. Only change this response's copy.
        if expired := quota.expired_window(row["resets_at"], now):
            row.update(expired)
        stamp = row.get("read_at")
        age = max(0, (now - stamp) / 60) if stamp is not None else None
        probe = probes.get(row["agent"]) if isinstance(probes, dict) else None
        row.update(freshness=round(age, 1) if age is not None else None,
                   reading_age_min=round(age) if age is not None else None,
                   stale=age is not None and age > threshold, auto_refresh_min=threshold,
                   loading=bool(row.get("loading")), read_error=row.get("read_error"),
                   unknown=row.get("used") is None and not row.get("loading") and not row.get("read_error"),
                   error=(_clip(probe.get("error"), 240) or None) if isinstance(probe, dict) else None,
                   probe_at=probe.get("ts") if isinstance(probe, dict) else None)
        row["reader"] = row["agent"] in readers
        row["refresh_command"] = {"claude": "ccx quota --probe", "codex": "ccx quota --refresh"}.get(row["agent"])
        out.append(row)
    return out


def _ui_providers(rd: Reader) -> tuple:
    return tuple((rd.cfg().get("providers") or {}).keys())


def _lead_ready(agent: str) -> bool:
    """A lead is offered on the switch-lead panel only where its CLI is installed (dsh since U7, all of them #1199)."""
    try:
        from .agents import find_bin
        return bool(find_bin(agent))
    except Exception:  # noqa: BLE001
        return False
