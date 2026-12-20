"""A damaged suggestions store is not a valid empty result from advanced setup."""
from ccx import memsuggest, sessions, setup
from ccx.config import Paths


def test_setup_reports_unreadable_store_without_overwriting_it(tmp_path, monkeypatch, capsys):
    p = Paths(tmp_path)
    p.state.mkdir(parents=True, exist_ok=True)
    store = p.state / "mem-suggestions.json"
    damaged = b'[{"text": "broken'
    store.write_bytes(damaged)
    wizard = setup.Wizard(yes=False, interactive=True)
    monkeypatch.setattr(wizard, "ask", lambda *a, **kw: True)
    monkeypatch.setattr(setup, "find_bin", lambda name: None)
    monkeypatch.setattr(setup, "recent_sessions", lambda: [("codex", tmp_path / "session")])
    monkeypatch.setattr(sessions, "read", lambda *a: {})
    monkeypatch.setattr(memsuggest, "gather", lambda *a: [{"text": "Synthetic test note"}])

    setup.cold_start(wizard, p)

    assert store.read_bytes() == damaged
    output = capsys.readouterr().out.lower()
    assert store.name in output
    assert "nothing found" not in output
