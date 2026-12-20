"""A bogus millisecond timestamp cannot hide a real quota reading (#1424)."""
import json
import time

from ccx import runners  # noqa: F401  load adapters before quota
from ccx import quota
from ccx.config import Paths


def test_millisecond_readings_are_counted_and_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "fake"))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "fake-sqlite"))
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    now = time.time()
    row = {"agent": "claude", "window": "five_hour", "ts": now - 60, "used": 0.2,
           "resets_at": now + 7200, "window_minutes": 300}
    rows = [row, dict(row, ts=now * 1000, used=0.99),
            dict(row, ts=now - 30, resets_at=(now + 3600) * 1000, used=0.91)]
    (p.state / "quota.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    out = quota.pressure(p, write_cache=False)
    assert out["sources"]["claude"]["bad_lines"] == 2
    assert out["pace"]["claude"]["five_hour"]["used"] == 0.2


def test_reset_text_survives_host_clock_error(monkeypatch):
    def unavailable(_ts):
        raise OSError("out of range")

    monkeypatch.setattr(quota.time, "localtime", unavailable)
    assert quota.reset_text(1_900_000_000) == quota.reset_text(None)
