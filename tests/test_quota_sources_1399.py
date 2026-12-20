"""#1399: quota source status, sampling and cache recovery. Only the temporary homes from conftest."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from ccx import runners  # noqa: F401  import before agents
from ccx import quota, workspace
from ccx.config import codex_home, paths


def line(used):
    return json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(),
                       "payload": {"rate_limits": {"primary": {"used_percent": used}}}}) + "\n"


def rollout(text, folder="sessions"):
    f = codex_home() / folder / "rollout-test.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(text, encoding="utf-8", newline="")
    return f


def test_old_cache_is_replaced_once_and_then_reused():
    f = rollout(line(20) + line("bad"))
    cache = paths().state / "codex-quota-cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    st = f.stat()
    cache.write_text(json.dumps({str(f): [st.st_mtime, st.st_size, []]}), encoding="utf-8")
    with patch.object(quota, "_tail_readings", wraps=quota._tail_readings) as read:
        for _ in range(2):
            result = quota.pressure(paths())
            assert result["quota"]["codex"] == 0.2
            assert result["sources"]["codex"] == {"state": "ok", "bad_lines": 1}
        assert read.call_count == 1
    entry, = json.loads(cache.read_text(encoding="utf-8")).values()
    assert len(entry) == 4


def test_overlapping_samples_and_cut_lines(monkeypatch):
    first, bad, last = line(10), line("bad"), line(20)
    data = first + bad + last
    f = rollout(data)
    # The tail begins inside the first record. The head includes the bad record and cuts the last.
    monkeypatch.setattr(quota, "TAIL_BYTES", len(data) - 5)
    monkeypatch.setattr(quota, "SAMPLE_BYTES", len(data) - 5)
    assert sorted(r["used"] for r in quota._tail_readings(f)) == [0.1, 0.2]
    assert quota.pressure(paths(), write_cache=False)["sources"]["codex"]["bad_lines"] == 1
    # Neither sample now has the complete first record, though both pieces mention rate_limits.
    monkeypatch.setattr(quota, "SAMPLE_BYTES", len(first) - 5)
    assert quota.pressure(paths(), write_cache=False)["sources"]["codex"]["bad_lines"] == 1


@pytest.mark.parametrize("folder", ["sessions", "sessions/day"])
def test_inaccessible_folder_keeps_archived_reading(folder, monkeypatch):
    rollout(line(30), "archived_sessions")
    locked = workspace.canonical(codex_home() / folder)
    locked.mkdir(parents=True)
    scandir = os.scandir

    def scan(path):
        if workspace.canonical(path) == locked:
            raise PermissionError
        return scandir(path)

    monkeypatch.setattr(os, "scandir", scan)
    result = quota.pressure(paths())
    assert result["quota"]["codex"] == 0.3
    assert result["sources"]["codex"]["state"] == "partial"
    assert "partial" in quota.summary(paths())


def test_old_locked_file_is_outside_the_read_window():
    f = rollout(line(10))
    old = time.time() - 10 * 86400
    os.utime(f, (old, old))
    with patch.object(quota, "_tail_readings", side_effect=PermissionError):
        assert quota.pressure(paths())["sources"]["codex"]["state"] == "empty"


def test_cli_ignores_blank_lines_and_counts_invalid_utf8(tmp_path):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "quota.jsonl").write_bytes(b"\n \t\r\n[]\n\n")
    f = rollout(line(20))
    f.write_bytes(f.read_bytes().replace(b'"payload"', b'"note":"\xff","payload"'))
    cli = workspace.canonical(__file__).parents[1] / "ccx.py"
    out = subprocess.check_output([sys.executable, str(cli), "quota"], cwd=tmp_path)
    sources = json.loads(out)["sources"]
    assert sources["claude"] == sources["codex"] == {"state": "empty", "bad_lines": 1}


def test_save_after_failed_read_recovers_in_same_scope():
    p = paths()
    log = p.state / "quota.jsonl"
    log.mkdir(parents=True)
    with quota.reading_scope():
        assert quota.pressure(p)["sources"]["claude"]["state"] == "unreadable"
        log.rmdir()
        quota.save_claude(p, [{"type": "rate_limit_event", "rate_limit_info": {
            "unifiedWindows": {"five_hour": {"utilization": 0.4}}}}])
        result = quota.pressure(p)
        assert result["sources"]["claude"]["state"] == "ok"
        assert result["quota"]["claude"] == 0.4
