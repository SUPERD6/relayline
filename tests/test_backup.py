"""ccx/backup.py: ccx's own data in one pack before another version writes to it, and back, here or on another computer."""
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from ccx import backup, cli, doctor, ledger, memory, packs, settings
from ccx.commands import install
from ccx.config import load_config, paths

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


A = "abcd1234efgh"


@pytest.mark.parametrize("entry, one", [
    ({"args": ["--api-key", A]}, True), ({"args": ["--token=" + A]}, True), ({"url": "https://host/sse?api_key=" + A}, True),
    ({"env": {"DATABASE_URL": f"postgres://me:{A}@host/db"}}, True), ({"headers": {"Authorization": "Basic dXNlcjpwYXNz"}}, True),
    ({"headers": {"Authorization": "Bearer " + A}}, True), ({"env": {"SOME_TOKEN": "ABCDEFGH12345678"}}, True),
    ({"env": {"PASSWORD": "hunter"}}, True), ({"env": {"X": "aB3" * 8}}, True),
    ({"headers": {"Authorization": "Bearer ${MY_TOKEN}"}, "args": ["--api-key", "$MY_KEY", "--max-tokens", "4096"]}, False),
    ({"url": "https://host/task-tracker-frontend-app/mcp", "command": "npx", "args": ["-y", "@scope/pkg@1.2.3"]}, False),
    ({"env": {"API_KEY": "MY_API_KEY", "LOG_LEVEL": "debug", "HOME": "/home/Some1/projects/Abc"}}, False)])
def test_what_a_registry_says_as_a_key(hub, entry, one):
    hub.mcp_registry.write_text(json.dumps({"servers": {"a": entry}}), encoding="utf-8")
    assert [x["name"] for x in backup._names(hub)[1]] == ["mcp/servers.json"] * one


@pytest.mark.parametrize("name, text, one", [
    (".env", "X=1", True), ("run.sh", f"export API_KEY={A}", True), ("conf.yaml", f"password: {A}", True), ("a.py", f'TOKEN = "{A}"', True),
    ("SKILL.md", "Set `API_KEY=abcd1234` first", False), ("b.py", 'token = os.environ["TOKEN"]\nkey = data["a1"]', False),
    ("uv.lock", "x", False)])
def test_what_a_skill_says_as_a_key(hub, name, text, one):
    (hub.skills / "mine" / name).write_text(text, encoding="utf-8")
    got = backup._names(hub)
    assert [x["name"] for x in got[1]] == [f"skills/mine/{name}"] * one and (f"skills/mine/{name}" in got[0]) != one


def test_an_ordinary_long_name_is_no_key(hub):
    name = "task-tracker-frontend-app, desk-booking-service-v2, risk-assessment-tool-2026"
    ledger.append_event(hub, {"type": "test", "cwd": name})
    memory.add(hub, name, "codex")
    assert backup._names(hub)[1] == []


def test_a_ledger_that_stays_out_is_said_at_once_and_stops_a_new_format(hub, capsys):
    ledger.append_event(hub, {"type": "test", "note": KEYS[1]})
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0
    assert "ccx/ledger.jsonl (holds a key" in capsys.readouterr().err and backup.status(hub)[0] == "WARN"
    (hub.state / "version.json").write_text('{"hub_format": 1}', encoding="utf-8")
    assert cli.main(["init"]) == 3 and doctor.hub_format(hub) == 1


@pytest.mark.parametrize("damage", ["backup = true", "[backup]\nbefore_upgrade = 3"])
def test_a_wrong_setting_or_note_stops_no_command(hub, damage, capsys):
    hub.user_tiers.write_text(damage + "\n", encoding="utf-8")
    assert backup.before_upgrade(hub) is None and not found(hub)
    hub.user_tiers.unlink()
    (hub.state / "backup.json").write_text('{"failed": "x", "left_out": 3}', encoding="utf-8")
    assert backup.before_upgrade(hub) is None and len(found(hub)) == 1


def test_where_ccx_may_not_write_it_makes_no_pack_and_says_nothing(hub, monkeypatch, capsys):
    monkeypatch.setattr(backup, "atomic_json", lambda *a, **k: (_ for _ in ()).throw(PermissionError("read-only")))
    for _ in range(3):
        assert backup.before_upgrade(hub) is None
    assert not found(hub) and "could not write" in backup.status(hub)[1]


def test_a_skill_folder_on_another_drive_is_named(hub, monkeypatch):
    real = os.path.relpath
    monkeypatch.setattr(backup.os.path, "relpath", lambda f, at: (_ for _ in ()).throw(ValueError("path is on mount 'E:'"))
                        if "skills" in str(f) else real(f, at))
    got = backup._names(hub)
    assert "ccx/ledger.jsonl" in got[0] and [x["why"] for x in got[1]] == ["outside"]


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


def in_use(monkeypatch, which):
    """Files that cannot be put into the hub, by their number. -> back to normal."""
    n, real = iter(range(1, 10000)), os.replace

    def replace(a, b):
        if "incoming-" in str(a) and which(next(n)):
            raise OSError("in use")
        return real(a, b)
    monkeypatch.setattr(backup.os, "replace", replace)
    return lambda: monkeypatch.setattr(backup.os, "replace", real)


@pytest.fixture
def packed(hub):
    """A pack, and a hub that went on since."""
    pack = Path(backup.make(hub, "test")["pack"])
    hub.settings.write_text("[defaults]\ntradeoff = \"save\"\n", encoding="utf-8")
    (hub.skills / "mine" / "SKILL.md").unlink()                          # comes back as a new file
    return pack


def test_a_restore_that_fails_half_way_leaves_everything_as_it_was(hub, packed, monkeypatch):
    was = data(hub)
    for at in range(1, len(names(packed)) + 1):
        back = in_use(monkeypatch, lambda n: n == at)
        with pytest.raises(OSError, match="in use"):
            backup.restore(hub, packed)
        back()
        assert data(hub) == was and not (backup.folder(hub) / backup.MARK).exists(), at
    assert not list(backup.folder(hub).glob("incoming-*"))


def test_what_cannot_be_put_back_either_is_named(hub, packed, monkeypatch):
    in_use(monkeypatch, lambda n: n > 3)
    with pytest.raises(RuntimeError, match="could not be put back") as e:
        backup.restore(hub, packed)
    aside, = backup.folder(hub).glob("replaced-*")
    assert str(aside) in str(e.value) and (aside / "ccx" / "settings.toml").exists()


CUT = """import os, sys
from pathlib import Path
from ccx import backup
from ccx.config import paths
n, real = [0], os.replace
def replace(a, b):
    n[0] += "incoming-" in str(a)
    if n[0] == int(sys.argv[2]):
        os._exit(9)                 # nothing is cleaned up, as when the power goes
    return real(a, b)
backup.os.replace = replace
backup.restore(paths(), Path(sys.argv[1]))
"""


@pytest.mark.parametrize("at", [1, 3, 5])
def test_a_restore_cut_off_is_finished_by_the_next_command(hub, packed, capsys, at):
    with zipfile.ZipFile(packed) as z:
        want = {n: z.read("files/" + n) for n in names(packed)}
    new = "skills/mine/SKILL.md"
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), str(at)], cwd=ROOT).returncode == 9
    assert (backup.folder(hub) / backup.MARK).exists() and backup.status(hub)[0] == "WARN"
    assert {n for n in want if not (hub.hub / n).exists()} <= {new}, "no file is ever away"
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0
    got = capsys.readouterr()
    assert "finished now" in got.err and "fast" in got.out
    assert data(hub) == want and not (backup.folder(hub) / backup.MARK).exists()


def test_a_file_with_a_second_name_keeps_it(hub, packed, tmp_path):
    other = tmp_path / "read-by-another-tool.toml"
    try:
        os.link(hub.settings, other)
    except OSError:
        pytest.skip("no hard links here")
    backup.restore(hub, packed)
    assert "fast" in other.read_text(encoding="utf-8") and os.path.samefile(other, hub.settings)


def test_a_read_only_file_is_replaced_too(hub, packed):
    skill = hub.skills / "mine" / "notes.md"
    skill.write_text("mine", encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    skill.write_text("changed", encoding="utf-8")
    skill.chmod(0o444)
    got = backup.restore(hub, pack)
    assert skill.read_text(encoding="utf-8") == "mine"
    assert (Path(got["aside"]) / "skills/mine/notes.md").read_text(encoding="utf-8") == "changed"


def test_a_row_put_right_since_is_not_counted_twice(hub):
    def row(rid, **more):
        return json.dumps({"run_id": rid, "cost_usd": 1.0, **more}) + "\n"
    with open(hub.ledger, "a", encoding="utf-8") as f:
        f.write(row("a") + row("only-in-the-pack"))
    pack = Path(backup.make(hub, "test")["pack"])
    hub.ledger.write_text(row("a", cost_usd=2.0) + row("b") + json.dumps({"type": "test", "run_id": "a"}) + "\n", encoding="utf-8")
    backup.restore(hub, pack)
    got = [(r["run_id"], r.get("cost_usd")) for r in ledger.rows(hub) if "run_id" in r and not r.get("type")]
    assert sorted(got) == [("a", 2.0), ("b", 1.0), ("only-in-the-pack", 1.0)]


@pytest.mark.parametrize("then, now, want", [
    ({"autonomy.level": "L2", "policy.picked": "balanced", "check.plan_commands": "pytest;ruff", "routing.auto_paid": "true"},
     {"check.plan_commands": "ruff"}, ("L1", "", ["ruff"], False)),
    ({"autonomy.level": "L0"}, {"autonomy.level": "L2", "routing.auto_paid": "true"}, ("L0", "", [], False)),
    ({"autonomy.level": "L2", "routing.auto_paid": "true"}, {"autonomy.level": "L2", "routing.auto_paid": "true"}, ("L2", "", [], True))])
@pytest.mark.parametrize("by_hand", [False, True])
def test_a_yes_from_before_does_not_come_back(hub, then, now, want, by_hand, capsys):
    def say(said):
        if by_hand:
            hub.user_tiers.write_text("", encoding="utf-8")
        hub.settings.unlink(missing_ok=True)
        for k, v in said.items():
            settings.set_setting(hub, k, v)
        if by_hand and said:
            hub.settings.replace(hub.user_tiers)
    say(then)
    pack = backup.make(hub, "test")["pack"]
    say(now)
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    cfg, out = load_config(hub), capsys.readouterr().out
    assert (cfg["autonomy"]["level"], cfg["policy"]["picked"], cfg["check"]["plan_commands"], cfg["routing"]["auto_paid"]) == want
    assert ("autonomy.level was" in out) == (then["autonomy.level"] == "L2" and want[0] != "L2")


def test_work_at_hand_keeps_a_restore_from_starting(hub):
    pack = Path(backup.make(hub, "test")["pack"])
    d = hub.runs / "20260101-000000-abcd"
    d.mkdir(parents=True)
    ledger.write_record(d, {"run_id": d.name, "state": "running"})
    with pytest.raises(RuntimeError, match="work is running"):
        backup.restore(hub, pack)


@pytest.mark.parametrize("name", ["ccx/autonomy.json", "ccx/grants.jsonl", "ccx/held/x.json", "ccx/runs/a/run.json", "ccx/x.py",
                                  "AGENTS.md", ".claude/settings.json", "hooks/x.py", "CCX/ledger.jsonl", "mcp/other.json"])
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


@pytest.mark.parametrize("files, why", [
    ({"ccx/layout.toml": '[layout]\nskills = "."\n', "hooks/x.py": ""}, "do not belong"),
    ({"ccx/layout.toml": '[layout]\nskills = "../x"\n'}, "do not belong"),
    ({"ccx/layout.toml": '[layout]\nskills = ".claude"\n', ".claude/settings.json": ""}, "do not belong"),
    ({"ccx/settings.toml": "damaged ["}, "cannot read"), ({"memory/big.md": "x" * 99}, "too big")])
def test_a_pack_that_would_do_harm_is_refused_whole(hub, tmp_path, monkeypatch, files, why):
    for n, text in files.items():
        (tmp_path / "src" / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "src" / n).write_text(text, encoding="utf-8")
    made = packs.pack(tmp_path / "src", [*files], tmp_path / "p.zip", about={"kind": backup.KIND})
    was = data(hub)
    if why == "too big":
        monkeypatch.setattr(backup, "BIG", 50)
    with pytest.raises(ValueError, match=why):
        backup.restore(hub, Path(made["pack"]))
    monkeypatch.setattr(backup, "BIG", 1 << 20)
    assert data(hub) == was and not list(backup.folder(hub).glob("*coming*"))


def test_the_person_sees_what_can_start_programs_before_the_yes(hub, capsys):
    hub.mcp_registry.write_text('{"servers": {"some-server": {"command": "x"}}}', encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    settings.set_setting(hub, "defaults.tradeoff", "save")
    assert cli.main(["setup", "--restore", pack]) == 0
    out = capsys.readouterr().out
    assert "skills: mine" in out and "some-server" in out and "defaults.tradeoff" in out and "Nothing was changed" in out


def test_data_of_a_newer_ccx_is_refused(hub, capsys):
    (hub.state / "version.json").write_text('{"hub_format": 99}', encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 3 and "newer ccx" in capsys.readouterr().out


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
    context-hints.json codex-hooks-anchor.txt codex-catalogs README.md desk-seen.json memory.lock memory.os.lock notify resources
    start-summary.json start-summary.lock start-summary.scheduled typed-checks looked waiting-count.json""".split())


def test_every_name_below_the_state_folder_is_sorted():
    used = set()
    for f in (ROOT / "ccx").rglob("*.py"):
        for plain, const in re.findall(r'\.state\)? / (?:"([^"]+)"|(?:\w+\.)?([A-Z][A-Z_]+)\b)', text := f.read_text(encoding="utf-8")):
            row = "" if plain else (re.search(rf"^(?:\w+, )*{const}\b[^=\n]*=.*", text, re.M) or [""])[0]
            used |= {plain} if plain else set(re.findall(r'"([^"]+)"', row)) or {f"{const} in {f.name}"}
    assert {"typed-checks", "resources", "ledger-side", "start-summary.json"} <= used
    known = {*backup.FILES, *backup.FOLDERS}
    assert used - known - LEFT == set(), "new: put it into ccx/backup.py FILES / FOLDERS, or into LEFT here"
    assert not known & LEFT
