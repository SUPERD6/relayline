"""#1363: Windows can refuse a settings reader while another process replaces the file."""
import os
import tomllib
from types import SimpleNamespace

import pytest

from ccx import config


@pytest.fixture
def hub(tmp_path, monkeypatch):
    p = config.Paths(tmp_path)
    p.state.mkdir()
    p.settings.write_text('[ui]\nlang = "zh"\n', encoding="utf-8")
    monkeypatch.setattr(config, "os", SimpleNamespace(name="nt", path=os.path))
    monkeypatch.setattr(config, "time", SimpleNamespace(sleep=lambda seconds: None), raising=False)
    return p


def deny_opens(monkeypatch, path, count):
    attempts = []

    def busy(file, mode):
        if file == path:
            attempts.append(file)
            if len(attempts) <= count:
                raise PermissionError("settings in use")
        return open(file, mode)

    monkeypatch.setattr(config, "open", busy, raising=False)
    return attempts


def test_busy_then_readable_keeps_the_override(hub, monkeypatch):
    deny_opens(monkeypatch, hub.settings, 2)
    docs, unread = {}, []
    cfg = config.load_config(hub, documents=docs, unread=unread)
    assert unread == []
    assert cfg["ui"]["lang"] == docs[hub.settings]["ui"]["lang"] == "zh"


def test_persistent_denial_stops_or_reports_the_unread_file(hub, monkeypatch):
    attempts = deny_opens(monkeypatch, hub.settings, 10)
    with pytest.raises(PermissionError, match="settings in use"):
        config.load_config(hub)
    assert len(attempts) == 4
    unread = []
    config.load_config(hub, unread=unread)
    assert unread == [hub.settings]


def test_denied_metadata_must_not_hide_denied_settings(hub, monkeypatch):
    # lexists also returns False when the metadata lookup is denied.
    monkeypatch.setattr(config.os, "path", SimpleNamespace(lexists=lambda path: False))
    deny_opens(monkeypatch, hub.settings, 10)
    with pytest.raises(PermissionError):
        config.load_config(hub)


def test_missing_is_optional_but_a_dangling_link_is_an_error(hub, monkeypatch):
    hub.settings.unlink()
    docs = {}
    config.load_config(hub, documents=docs)
    assert hub.settings not in docs
    # Simulate a link without needing symlink privileges on Windows.
    monkeypatch.setattr(config.os, "path", SimpleNamespace(lexists=lambda path: path == hub.settings))
    with pytest.raises(FileNotFoundError):
        config.load_config(hub)


def test_disappearance_after_denial_is_not_an_absent_override(hub, monkeypatch):
    hub.settings.unlink()
    deny_opens(monkeypatch, hub.settings, 1)
    with pytest.raises(FileNotFoundError):
        config.load_config(hub)


def test_malformed_settings_after_contention_still_fail(hub, monkeypatch):
    hub.settings.write_text("[broken", encoding="utf-8")
    attempts = deny_opens(monkeypatch, hub.settings, 1)
    with pytest.raises(tomllib.TOMLDecodeError):
        config.load_config(hub)
    assert len(attempts) == 2


@pytest.mark.parametrize("system, attr", [("posix", "settings"), ("nt", "user_tiers")])
def test_other_denials_are_immediate(hub, monkeypatch, system, attr):
    monkeypatch.setattr(config.os, "name", system)
    path = getattr(hub, attr)
    path.write_text("", encoding="utf-8")
    attempts = deny_opens(monkeypatch, path, 1)
    with pytest.raises(PermissionError):
        config.load_config(hub)
    assert len(attempts) == 1
