"""The polling assistant may acknowledge one event, never the human's whole feed (#1316)."""
import json

from ccx import cli, desk_seen
from ccx.config import Paths
from test_workbench import _run


def test_reader_ack_is_per_event_and_private_to_the_reader(tmp_path, monkeypatch, capsys):
    p = Paths(tmp_path / "hub")
    for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        monkeypatch.setenv(key, str(tmp_path / "fake" / key))
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    monkeypatch.delenv("CHECKPOINT_ROOT", raising=False)
    monkeypatch.setattr(desk_seen, "host", lambda: "machine-one")

    def poll(*args):
        assert cli.main(["ui", "--changes", *args]) == 0
        return {item["run_id"]: item for item in json.loads(capsys.readouterr().out)["changes"]}

    _run(p, tmp_path / "work", "first", check={"passed": True})
    _run(p, tmp_path / "work", "second", check={"passed": True})
    alice = ("--reader", "alice")
    first = poll(*alice)
    assert set(first) == {"first", "second"}
    event = first["first"]["event_id"]
    assert event and first["second"]["event_id"] != event
    assert poll(*alice)["first"]["event_id"] == event
    assert not (p.state / "desk-seen.json").exists()
    assert cli.main(["ui", "--changes", *alice, "--ack", event]) == 0
    capsys.readouterr()
    assert set(poll(*alice)) == {"second"}
    assert set(poll("--reader", "bob")) == {"first", "second"}
    assert set(poll()) == {"first", "second"}
