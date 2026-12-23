"""#1401: two `ccx config set` at once keep both changes; a lock somebody holds means nothing is written."""
import threading
import tomllib

import pytest

from ccx import oslock, settings
from ccx.config import Paths


def test_changes_made_at_the_same_time_are_all_kept(tmp_path, monkeypatch):
    p = Paths(tmp_path)
    write, met = settings._write_settings, threading.Barrier(2)

    def slow(path, text):
        try:
            met.wait(1)                       # without the lock both have read the file by now
        except threading.BrokenBarrierError:
            pass
        write(path, text)
    monkeypatch.setattr(settings, "_write_settings", slow)
    failed = []

    def change(key, raw):
        try:
            settings.set_setting(p, key, raw)
        except Exception as e:  # noqa: BLE001 - looked at below
            failed.append(e)
    both = [threading.Thread(target=change, args=a) for a in (("ui.lang", "zh"), ("lead.codex", "m"))]
    for t in both:
        t.start()
    for t in both:
        t.join()
    got = tomllib.loads(p.settings.read_text(encoding="utf-8"))
    assert not failed and got["ui"]["lang"] == "zh" and got["lead"]["codex"] == "m", (failed, got)


def test_a_busy_lock_writes_nothing_and_says_so(tmp_path, monkeypatch):
    p = Paths(tmp_path)
    settings.set_setting(p, "ui.lang", "en")
    before = p.settings.read_bytes()
    monkeypatch.setattr(settings, "LOCK_WAIT_S", 0.1)
    f = oslock.take(p.state / "settings.lock", 1, AssertionError)
    try:
        with pytest.raises(oslock.Busy, match="ccx's settings is busy.*nothing was written"):
            settings.set_setting(p, "ui.lang", "zh")
    finally:
        oslock.let_go(f)
    assert p.settings.read_bytes() == before
    settings.set_setting(p, "ui.lang", "zh")
