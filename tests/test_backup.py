"""ccx/backup.py: ccx's own data in one pack before another version writes to it, and back, here or on another computer."""
import json
import os
import re
import threading
import zipfile
from pathlib import Path

import pytest

from ccx import backup, cli, doctor, ledger, memory, packs, settings
from ccx.commands import install
from ccx.config import paths

ROOT = Path(__file__).resolve().parents[1]
# built here, so no scanner takes this file for a leak
KEYS = ["sk-" + "a1B2" * 6, "ghp_" + "a1B2" * 6, "github_pat_" + "a1B2" * 6, "AKIA" + "ABCD" * 4, "xoxb-" + "12345-" * 3,
        "AIza" + "a1B2" * 9, "sk_live_" + "a1B2" * 5, "Bearer " + "a1B2" * 6, "eyJ" + "a1B2" * 3 + ".eyJ" + "a1B2" * 3 + ".a1B2",
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"]


@pytest.fixture
def hub(monkeypatch):
    """A hub somebody worked with, as a ccx before backups left it."""
    p = paths()
    install.init_hub()
    ledger.append_event(p, {"type": "test", "n": 1})
    memory.add(p, "the build needs node 22", "codex")
    settings.set_setting(p, "defaults.tradeoff", "fast")
    (p.skills / "mine").mkdir(parents=True)
    (p.skills / "mine" / "SKILL.md").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(backup, "this_version", lambda: "2")
    return p


def found(p):
    return sorted(backup.folder(p).glob("ccx-*.zip"))


def names(pack):
    return {r["name"] for r in packs.listing(pack)["files"]}


def data(p):
    return {n: (p.hub / n).read_bytes() for n in backup._names(p)[0]}


def test_the_first_command_of_a_version_packs_before_it_does_anything(hub, capsys):
    was = data(hub)
    assert cli.main(["config", "set", "defaults.tradeoff", "save"]) == 0
    [pack] = found(hub)
    assert names(pack) == set(was) >= {"ccx/ledger.jsonl", "ccx/settings.toml", "memory/journal.jsonl", "skills/mine/SKILL.md"}
    with zipfile.ZipFile(pack) as z:
        assert {n: z.read("files/" + n) for n in was} == was, "as it was before the command"
    cli.main(["config", "set", "defaults.tradeoff", "fast"])
    assert found(hub) == [pack] and dict(doctor_rows(hub))["backup of ccx's data"][0] == "ok"


def doctor_rows(p):
    row = backup.status(p)
    return [("backup of ccx's data", row)] if row else []


def test_two_versions_in_turn_make_two_packs(hub, monkeypatch):
    for n in range(20):
        monkeypatch.setattr(backup, "this_version", lambda n=n: str(n % 2))
        assert backup.before_upgrade(hub) is None
    assert len(found(hub)) == 2


def test_two_first_commands_at_once_make_one_pack(hub):
    todo = [threading.Thread(target=backup.before_upgrade, args=(hub,)) for _ in range(6)]
    [t.start() for t in todo], [t.join() for t in todo]
    assert len(found(hub)) == 1


@pytest.mark.parametrize("why", ["off", "sub-agent", "no hub", "a hub just created", "a hook"])
def test_where_no_pack_is_made(hub, monkeypatch, capsys, why):
    if why == "off":
        settings.set_setting(hub, "backup.before_upgrade", "false")
    elif why == "sub-agent":
        monkeypatch.setenv("CCX_DEPTH", "1")
    elif why == "no hub":
        hub = type(hub)(hub.hub / "none")
    elif why == "a hub just created":
        hub.ledger.unlink()
        (hub.memory / "journal.jsonl").unlink()
    if why == "a hook":
        cli.main(["mem", "delta", "--as", "claude"])
    else:
        assert backup.before_upgrade(hub) is None
    assert not found(hub) and (hub.state.exists() or why == "no hub")


def test_a_pack_that_cannot_be_made_stops_nobody_and_is_said(hub, monkeypatch, capsys):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    real = packs.pack
    monkeypatch.setattr(packs, "pack", full)
    assert cli.main(["config", "set", "defaults.tradeoff", "save"]) == 0
    assert "could not back up" in capsys.readouterr().err and "tradeoff = " in hub.settings.read_text(encoding="utf-8")
    assert backup.status(hub)[0] == "WARN" and "No space left" in backup.status(hub)[1]
    cli.main(["config", "get", "defaults.tradeoff"])
    assert not capsys.readouterr().err, "not again at every command"
    monkeypatch.setattr(packs, "pack", real)
    monkeypatch.setattr(backup.time, "time", lambda now=backup.time.time: now() + backup.AGAIN_S + 1)
    assert backup.before_upgrade(paths()) is None and len(found(hub)) == 1 and backup.status(hub)[0] == "ok"


def test_the_format_does_not_change_without_a_pack(hub, monkeypatch, capsys):
    f = hub.state / "version.json"
    f.write_text('{"hub_format": 1}', encoding="utf-8")
    real = packs.pack
    monkeypatch.setattr(packs, "pack", lambda *a, **k: (_ for _ in ()).throw(OSError("no room")))
    assert cli.main(["init"]) == 3
    assert json.loads(f.read_text(encoding="utf-8")) == {"hub_format": 1} and "no room" in capsys.readouterr().out
    monkeypatch.setattr(packs, "pack", real)
    assert cli.main(["init"]) == 0 and doctor.hub_format(hub) == doctor.HUB_FORMAT
    with zipfile.ZipFile(found(hub)[-1]) as z:
        assert json.loads(z.read("files/ccx/version.json")) == {"hub_format": 1}


@pytest.mark.parametrize("n", range(len(KEYS)))
def test_a_file_with_a_key_stays_out_and_is_named(hub, n):
    at = {0: hub.user_tiers, 1: hub.mcp_registry, 2: hub.skills / "mine" / "SKILL.md"}.get(n % 3)
    at.write_text(json.dumps({"x": KEYS[n]}) if n % 3 == 1 else f"# {KEYS[n]}\n", encoding="utf-8")
    made = backup.make(hub, "test")
    name = at.relative_to(hub.hub).as_posix()
    assert made["about"]["left_out"] == [{"name": name, "why": "key"}] and name not in names(Path(made["pack"]))
    assert KEYS[n].split()[-1].encode() not in Path(made["pack"]).read_bytes()
    assert at.exists()


def test_a_password_by_its_name_and_what_is_none(hub):
    hub.mcp_registry.write_text('{"mcpServers": {"a": {"env": {"SOME_TOKEN": "hunter2hunter2"}}}}', encoding="utf-8")
    assert [x["name"] for x in backup._names(hub)[1]] == ["mcp/servers.json"]
    hub.mcp_registry.write_text('{"mcpServers": {"a": {"env": {"SOME_TOKEN": "${SOME_TOKEN}", "KEY_FROM": "MY_API_KEY"}}}}',
                                encoding="utf-8")
    hub.user_tiers.write_text('[providers.x]\nenv_key = "X_API_KEY"\n', encoding="utf-8")
    ledger.append_event(hub, {"type": "test", "commit": "0123456789abcdef" * 3, "tokens": 123456789, "note": "token: used 12 of 30"})
    assert backup._names(hub)[1] == []


def test_links_and_big_files_are_named_and_not_followed(hub, tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "private.txt").write_text("private", encoding="utf-8")
    try:
        os.symlink(tmp_path / "out", hub.skills / "linked", target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    with open(hub.memory / "big.bin", "wb") as f:
        f.truncate(backup.BIG + 1)
    got = backup._names(hub)
    assert not any("private" in n for n in got[0])
    assert sorted((x["name"], x["why"]) for x in got[1]) == [("memory/big.bin", "big"), ("skills/linked", "link")]


def test_restored_on_another_computer(hub, monkeypatch, tmp_path, capsys):
    was, pack = data(hub), tmp_path / "carried.zip"
    pack.write_bytes(Path(backup.make(hub, "test")["pack"]).read_bytes())
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "new"))
    p = paths()
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    assert cli.main(["setup", "--restore", str(pack)]) == 0             # not on a terminal: it only shows
    assert "Nothing was changed" in capsys.readouterr().out and "node 22" not in (p.memory / "journal.jsonl").read_text(encoding="utf-8")
    assert cli.main(["setup", "--restore", str(pack), "--yes"]) == 0
    assert data(p) == was
    assert "ccx sync" in capsys.readouterr().out
    first = data(p)
    assert cli.main(["setup", "--restore", str(pack), "--yes"]) == 0 and data(p) == first, "twice is once"


def test_restored_over_newer_data(hub):
    pack = Path(backup.make(hub, "test")["pack"])
    ledger.append_event(hub, {"type": "test", "n": 2})
    memory.add(hub, "a later note", "codex")
    hub.settings.write_text("damaged [", encoding="utf-8")
    (hub.state / "autonomy.json").write_text('{"kept": 1}', encoding="utf-8")
    now = data(hub)
    got = backup.restore(hub, pack)
    assert [r["n"] for r in ledger.rows(hub) if r.get("type") == "test"] == [1, 2] and got["ledger_rows_kept"] == 1
    assert "damaged" not in hub.settings.read_text(encoding="utf-8")
    assert (hub.state / "autonomy.json").read_text(encoding="utf-8") == '{"kept": 1}'
    assert got["notes_changed"] == ["memory/journal.jsonl"]
    aside = Path(got["aside"])
    assert "a later note" in (aside / "memory" / "journal.jsonl").read_text(encoding="utf-8")
    with zipfile.ZipFile(got["before"]) as z:
        assert {n: z.read("files/" + n) for n in now} == now
    assert not list(backup.folder(hub).glob("incoming-*"))


def test_a_restore_that_fails_half_way_leaves_everything_as_it_was(hub, monkeypatch):
    pack = Path(backup.make(hub, "test")["pack"])
    hub.settings.write_text("x = 1\n", encoding="utf-8")
    was, real = data(hub), os.rename
    for fails_at in range(1, 2 * len(was) + 1):
        n = iter(range(1, 1000))

        def rename(a, b):
            if next(n) == fails_at:
                raise PermissionError("in use")
            real(a, b)
        monkeypatch.setattr(backup.os, "rename", rename)
        with pytest.raises(PermissionError):
            backup.restore(hub, pack)
        monkeypatch.setattr(backup.os, "rename", real)
        assert data(hub) == was, fails_at


def test_work_at_hand_keeps_a_restore_from_starting(hub):
    pack = Path(backup.make(hub, "test")["pack"])
    d = hub.runs / "20260101-000000-abcd"
    d.mkdir(parents=True)
    ledger.write_record(d, {"run_id": d.name, "state": "running"})
    with pytest.raises(RuntimeError, match="work is running"):
        backup.restore(hub, pack)


@pytest.mark.parametrize("name", ["ccx/autonomy.json", "ccx/grants.jsonl", "ccx/held/x.json", "ccx/runs/a/run.json", "ccx/x.py"])
def test_a_pack_with_what_does_not_belong_is_refused_whole(hub, tmp_path, name):
    (tmp_path / "src" / name).parent.mkdir(parents=True)
    (tmp_path / "src" / name).write_text("{}", encoding="utf-8")
    made = packs.pack(tmp_path / "src", [name], tmp_path / "p.zip", about={"kind": backup.KIND})
    was = data(hub)
    with pytest.raises(ValueError, match="do not belong"):
        backup.restore(hub, Path(made["pack"]))
    made = packs.pack(tmp_path / "src", [name], tmp_path / "q.zip", about={"kind": "runs"})
    with pytest.raises(ValueError, match="not of its data"):
        backup.restore(hub, Path(made["pack"]))
    assert data(hub) == was


def test_a_sub_agent_does_not_replace_the_data(hub, monkeypatch, capsys):
    pack = backup.make(hub, "test")["pack"]
    monkeypatch.setenv("CCX_DEPTH", "1")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 3 and "sub-agent" in capsys.readouterr().out


# what is below <hub>/ccx and not in a pack: at work, a reading or cache, made again by itself, or what a person allowed
LEFT = set("""runs backups backup.json backup.lock ledger.lock settings.lock autonomy.lock takeover.lock autonomy.json grants.jsonl
    held held.more codex-zst-usage takeover-seen.json quota-refresh.json quota-refresh.jsonl quota.jsonl quota-stops.jsonl
    codex-quota-cache.json queue-runs projects.json projects.scanning now-readers now-reader-locks desk-readers models-told.stamp
    models-check.stamp startup-upkeep.stamp start-notice-seen.json agent-readiness.json agents-asked.jsonl agent-home wake
    ui-actions ui-actions.jsonl task-locks trial.json skill-backups session-claims report put-off mcp-calls.jsonl intake.log
    hook-timeouts.jsonl hook-errors.jsonl notify-hooks.jsonl dispatch-stopped.json discussions context-turns.json
    context-hints.json codex-hooks-anchor.txt codex-catalogs README.md""".split())


def test_every_name_below_the_state_folder_is_sorted():
    used = {m for f in (ROOT / "ccx").rglob("*.py") for m in re.findall(r'\.state / "([^"]+)"', f.read_text(encoding="utf-8"))}
    known = {*backup.FILES, *backup.FOLDERS}
    assert used - known - LEFT == set(), "new: put it into ccx/backup.py FILES / FOLDERS, or into LEFT here"
    assert not known & LEFT
