"""Quota times from stored and live sources are Unix seconds (#1424)."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import runners  # noqa: F401  load adapters before quota
from ccx import quota
from ccx.config import codex_home, paths

NOW = 1_900_000_000


def test_codex_rechecks_bad_cache_and_counts_once_per_line(monkeypatch):
    monkeypatch.setattr(quota.time, "time", lambda: NOW)
    p = paths()
    f = codex_home() / "sessions" / "rollout-1424.jsonl"
    f.parent.mkdir(parents=True)
    stamp = datetime.fromtimestamp(NOW - 60, timezone.utc).isoformat()
    good = {"used_percent": 25, "resets_at": NOW + 3600.5}
    bad = {"used_percent": 99, "resets_at": NOW * 1000}

    def line(ts, primary, secondary):
        return json.dumps({"timestamp": ts, "payload": {"type": "token_count", "rate_limits": {
            "primary": primary, "secondary": secondary}}}) + "\n"

    f.write_text(line(stamp, bad, good) + line(stamp, bad, bad) + line("2500-01-01T00:00:00Z", good, good),
                 encoding="utf-8", newline="")
    os.utime(f, (NOW, NOW))
    p.state.mkdir(parents=True, exist_ok=True)
    cache = p.state / "codex-quota-cache.json"
    st = f.stat()
    old = {"window": "primary", "used": 0.99, "ts": NOW * 1000, "resets_at": NOW + 3600}
    cache.write_text(json.dumps({str(f): [st.st_mtime, st.st_size, [old], 0]}), encoding="utf-8")
    for _ in range(2):  # repaired cache must give the same readings as the file
        result = quota.pressure(p)
        assert result["sources"]["codex"] == {"state": "ok", "bad_lines": 3}
        assert set(result["pace"]["codex"]) == {"secondary"}
        assert result["quota"]["codex"] == 0.25
    entry, = json.loads(cache.read_text(encoding="utf-8")).values()
    assert [row["window"] for row in entry[2]] == ["secondary"]


def test_claude_live_scope_and_saved_rows_keep_only_usable_windows(monkeypatch):
    monkeypatch.setattr(quota.time, "time", lambda: NOW)
    p = paths()
    event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
        "five_hour": {"utilization": 0.99, "resetsAt": NOW * 1000},
        "seven_day": {"utilization": 0.35, "resetsAt": None}}}}
    with quota.reading_scope():
        assert "claude" not in quota.pressure(p)["quota"]
        assert quota.save_claude(p, [event]) == 1
        assert quota.pressure(p)["quota"]["claude"] == 0.35
    assert [r["window"] for r in quota.claude_readings(p)] == ["seven_day"]


def test_backfill_writes_only_logs_with_in_range_seconds(monkeypatch):
    p = paths()
    event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
        "five_hour": {"utilization": 0.25},
        "seven_day": {"utilization": 0.99, "resetsAt": NOW * 1000}}}}
    times = {}
    for i, ts in enumerate([-1, 0, 9_999_999_999.5, 10_000_000_000, NOW * 1000]):
        log = p.runs / f"run{i}" / "events.1.log"
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps(event), encoding="utf-8")
        times[log] = ts

    # Filesystems differ in which modification times they can store.
    stat = Path.stat

    def log_stat(path, *args, **kwargs):
        if path in times:
            return SimpleNamespace(st_mtime=times[path])
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", log_stat)
    assert quota.backfill(p) == 2
    saved = (p.state / "quota.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in saved]
    assert [(r["ts"], r["window"]) for r in rows] == [(0, "five_hour"), (9_999_999_999.5, "five_hour")]


def test_pace_preserves_real_seconds_and_skips_impossible_times():
    good = {"window": "primary", "ts": NOW - 60.5, "used": 0.4, "resets_at": 4_102_444_800}
    rows = [good, dict(good, ts=NOW, used=0.85, resets_at=-1), dict(good, ts=NOW * 1000, used=0.99)]
    assert quota.pace(rows, now=NOW)["primary"]["used"] == 0.4


@pytest.mark.parametrize("ts", [NOW * 1000, -1, True, "soon", float("nan"), pytest.param(10**400, id="huge")])
def test_invalid_reset_is_unknown(ts):
    assert quota.reset_text(ts) == "Unknown reset time"


@pytest.mark.parametrize("exc", [ValueError, OverflowError])
def test_reset_text_survives_format_error(monkeypatch, exc):
    expected = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(NOW))
    assert quota.reset_text(NOW) == expected

    def unavailable(*args):
        raise exc

    monkeypatch.setattr(quota.time, "strftime", unavailable)
    assert quota.reset_text(NOW) == "Unknown reset time"
