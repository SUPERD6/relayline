"""Offline checks for session and storage failures during advanced setup."""
import pytest

from ccx import memsuggest, sessions, setup
from ccx.config import Paths


@pytest.fixture
def scan(tmp_path, monkeypatch, capsys):
    p = Paths(tmp_path)
    p.state.mkdir(parents=True, exist_ok=True)
    wizard = setup.Wizard(yes=False, interactive=True)
    monkeypatch.setattr(wizard, "ask", lambda question, **kw: question != "Keep it?")
    monkeypatch.setattr(setup, "find_bin", lambda name: None)
    files = [("codex", tmp_path / name) for name in ("first", "second")]
    monkeypatch.setattr(setup, "recent_sessions", lambda: files)
    monkeypatch.setattr(sessions, "read", lambda *a: {})
    monkeypatch.setattr(memsuggest, "gather", lambda *a: [{"text": "private", "kind": "pitfall"}])

    def run():
        setup.cold_start(wizard, p)
        captured = capsys.readouterr()
        return (captured.out + captured.err).lower()

    return p.state / "mem-suggestions.json", run


@pytest.mark.parametrize("damaged", [b'["private"', b'{}', b'[{}]'])
def test_warn_once_for_two_sessions(scan, damaged):
    store, run = scan
    store.write_bytes(damaged)
    output = run()
    assert store.read_bytes() == damaged
    assert output.count(store.name) == 1
    assert "could not read" in output
    assert "nothing found" not in output and "private" not in output


def test_write_error_is_not_reported_as_read_error(scan, monkeypatch):
    store, run = scan

    def fail(*args):
        raise PermissionError("private")

    monkeypatch.setattr(memsuggest, "_save", fail)
    output = run()
    assert output.count(store.name) == 1 and "write" in output
    assert "could not read" not in output
    assert "nothing found" not in output and "private" not in output


@pytest.mark.parametrize("stage", ["read", "gather"])
def test_bad_session_does_not_hide_next_candidate(scan, monkeypatch, stage):
    _, run = scan

    def sometimes_bad(data, path):
        if path.name == "first":
            raise ValueError("secret")
        return {} if stage == "read" else [{"text": "example", "kind": "pitfall"}]

    monkeypatch.setattr(sessions if stage == "read" else memsuggest, stage, sometimes_bad)
    output = run()
    assert "1 candidate" in output
    assert "secret" not in output and "mem-suggestions.json" not in output


def test_empty_scan(scan, monkeypatch):
    store, run = scan
    monkeypatch.setattr(memsuggest, "gather", lambda *a: [])
    output = run()
    assert "nothing found" in output and store.name not in output
