"""#1363: Windows can refuse a settings reader while another process replaces the file."""
import json
import os
import tomllib
from types import SimpleNamespace

import pytest

from ccx import cli, config, settings


@pytest.fixture
def waits(monkeypatch):
    calls = []
    monkeypatch.setattr(config, "time", SimpleNamespace(sleep=calls.append), raising=False)
    return calls


@pytest.fixture
def hub(tmp_path, monkeypatch, waits):
    p = config.Paths(tmp_path)
    p.state.mkdir()
    p.settings.write_text('[ui]\nlang = "zh"\n', encoding="utf-8")
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.setattr(config, "os", SimpleNamespace(name="nt", path=os.path, environ=os.environ))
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


@pytest.mark.parametrize("denials", [0, 3])
def test_config_get_during_first_save(hub, monkeypatch, capsys, waits, denials):
    hub.settings.unlink()
    attempts = []

    def first_save(file, mode):
        if file != hub.settings:
            return open(file, mode)
        attempts.append(file)
        if len(attempts) == 1:
            try:
                return open(file, mode)
            except FileNotFoundError:
                # The first save lands before the reader checks whether the path exists.
                settings._write_settings(file, '[ui]\nlang = "en"\n')
                raise
        if len(attempts) <= 1 + denials:
            raise PermissionError("settings in use")
        return open(file, mode)

    monkeypatch.setattr(config, "open", first_save, raising=False)
    assert cli.main(["config", "get", "ui.lang"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ui.lang": "en"}
    assert len(attempts) == 2 + denials
    assert waits == [0.01] * denials


def test_normal_read_does_not_wait(hub, waits):
    assert config.load_config(hub)["ui"]["lang"] == "zh"
    assert waits == []


def test_busy_then_readable_keeps_the_override(hub, monkeypatch):
    deny_opens(monkeypatch, hub.settings, 2)
    docs, unread = {}, []
    cfg = config.load_config(hub, documents=docs, unread=unread)
    assert unread == []
    assert cfg["ui"]["lang"] == docs[hub.settings]["ui"]["lang"] == "zh"


def test_persistent_denial_stops_or_reports_the_unread_file(hub, monkeypatch, waits):
    attempts = deny_opens(monkeypatch, hub.settings, 10)
    with pytest.raises(PermissionError, match="settings in use"):
        config.load_config(hub)
    assert len(attempts) == 4
    assert waits == [0.01, 0.01, 0.01]
    unread = []
    config.load_config(hub, unread=unread)
    assert unread == [hub.settings]


def test_denied_metadata_must_not_hide_denied_settings(hub, monkeypatch):
    # lexists also returns False when the metadata lookup is denied.
    monkeypatch.setattr(config.os, "path", SimpleNamespace(lexists=lambda path: False))
    deny_opens(monkeypatch, hub.settings, 10)
    with pytest.raises(PermissionError):
        config.load_config(hub)


def test_missing_is_optional_but_a_dangling_link_is_an_error(hub, monkeypatch, waits):
    hub.settings.unlink()
    docs = {}
    config.load_config(hub, documents=docs)
    assert hub.settings not in docs
    assert waits == []
    # Simulate a link without needing symlink privileges on Windows.
    monkeypatch.setattr(config.os, "path", SimpleNamespace(lexists=lambda path: path == hub.settings))
    with pytest.raises(FileNotFoundError):
        config.load_config(hub)
    assert waits == []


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
def test_other_denials_are_immediate(hub, monkeypatch, system, attr, waits):
    monkeypatch.setattr(config.os, "name", system)
    path = getattr(hub, attr)
    path.write_text("", encoding="utf-8")
    attempts = deny_opens(monkeypatch, path, 1)
    with pytest.raises(PermissionError):
        config.load_config(hub)
    assert len(attempts) == 1
    assert waits == []
