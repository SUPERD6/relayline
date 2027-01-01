"""ccx/backup.py: ccx's own data in one pack before another version writes to it, and back, here or on another computer."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import backup, cli, doctor, ledger, memory, onlyperson, packs, personcheck, restored, settings, tighter
from ccx.commands import install
from ccx.config import LimitWrong, daily_cap, load_config, paths
from ccx.sync import sync_all
from ccx.transcript import redact

ROOT = Path(__file__).resolve().parents[1]
# built here, so no scanner takes this file for a leak
KEYS = ["sk-" + "a1B2" * 6, "ghp_" + "a1B2" * 6, "github_pat_" + "a1B2" * 6, "AKIA" + "ABCD" * 4, "xoxb-" + "12345-" * 3,
        "AIza" + "a1B2" * 9, "sk_live_" + "a1B2" * 5, "Bearer " + "a1B2" * 6, "eyJ" + "a1B2" * 3 + ".eyJ" + "a1B2" * 3 + ".a1B2",
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"]


@pytest.fixture(autouse=True)
def packs_are_made(monkeypatch):
    monkeypatch.delenv(backup.UNHEARD)                  # tests/conftest.py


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


def test_another_commit_of_a_checkout_makes_a_pack_once_a_day(hub, monkeypatch, capsys):
    def runs(version, later=0.0):
        monkeypatch.setattr(backup, "this_version", lambda: version)
        monkeypatch.setattr(backup, "time", SimpleNamespace(**{**vars(time), "time": lambda: time.time() + later}))
        assert cli.main(["config", "set", "defaults.tradeoff", "save"]) == 0
        assert capsys.readouterr().err == ""
        return len(found(hub))
    day = backup.DAY_S
    assert runs("1") == 1 and runs("1@aaa") == 2, "the first time its commit counts"
    assert runs("1@bbb") == 2 and runs("1@ccc", day / 2) == 2, "the last pack is younger than a day"
    assert dict(doctor_rows(hub))["backup of ccx's data"][0] == "ok"
    assert runs("1@ccc", day * 2) == 2, "it has written here already"
    assert runs("1@ddd", day * 2) == 3 and runs("2@eee", day * 2) == 4, "another number is always packed for"
    assert runs("2@fff", day) == 5, "the clock was put back"
    Path(json.loads(backup._state(hub).read_text(encoding="utf-8"))["pack"]).unlink()
    assert runs("2@ggg", day) == 5, "the last pack is gone"
    assert len(json.loads(backup._state(hub).read_text(encoding="utf-8"))["seen"]) == 8


def test_two_checkouts_with_different_numbers_in_turn_make_one_pack_each(hub, monkeypatch):
    for n in range(12):
        monkeypatch.setattr(backup, "this_version", lambda n=n: f"{n % 2}@{n}")
        assert n < 2 or backup.status(hub)[0] == "ok"
        assert backup.before_upgrade(hub) is None
    assert len(found(hub)) == 2


def test_what_the_last_pack_lacks_is_not_said_again_for_a_commit_that_needs_none(hub, monkeypatch):
    with hub.ledger.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "test", "note": KEYS[0]}) + "\n")
    monkeypatch.setattr(backup, "this_version", lambda: "1@aaa")
    assert "ccx/ledger.jsonl" in backup.before_upgrade(hub)
    state = json.loads(backup._state(hub).read_text(encoding="utf-8"))
    backup._note(hub, {**state, "failed": {"version": "1@bbb", "at": 0, "why": "full"}})
    monkeypatch.setattr(backup, "this_version", lambda: "1@ccc")
    assert backup.before_upgrade(hub) is None and len(found(hub)) == 1
    assert backup.status(hub)[0] == "WARN" and "ccx/ledger.jsonl" in backup.status(hub)[1], "ccx doctor says it, and not that one failed"


def test_a_pack_that_failed_is_made_up_for_at_the_next_commit(hub, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    real = packs.pack
    monkeypatch.setattr(backup, "this_version", lambda: "1@aaa")
    monkeypatch.setattr(packs, "pack", full)
    assert "could not back up" in backup.before_upgrade(hub)
    monkeypatch.setattr(packs, "pack", real)
    monkeypatch.setattr(backup, "this_version", lambda: "1@bbb")
    assert backup.before_upgrade(hub) is None and len(found(hub)) == 1


def test_which_commit_is_checked_out(tmp_path, monkeypatch):
    def git(at, *a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=at, check=True, capture_output=True,
                              text=True).stdout.strip()
    top, more = tmp_path / "a", tmp_path / "b"
    top.mkdir()
    assert backup._commit(top) is None, "no repository"
    git(top, "init", "-q", "-b", "side/main")
    assert backup._commit(top) is None, "no commit yet"
    git(top, "commit", "-q", "--allow-empty", "-m", "1")
    first = git(top, "rev-parse", "HEAD")[:12]
    assert backup._commit(top) == first
    git(top, "pack-refs", "--all")
    assert not (top / ".git/refs/heads/side/main").exists() and backup._commit(top) == first
    git(top, "worktree", "add", "-q", "-b", "more", str(more))
    git(more, "commit", "-q", "--allow-empty", "-m", "2")
    second = git(more, "rev-parse", "HEAD")[:12]
    assert (backup._commit(top), backup._commit(more)) == (first, second) and first != second
    git(top, "checkout", "-q", "--detach", second)
    assert backup._commit(top) == second
    (top / "below").mkdir()
    assert backup._commit(top / "below") is None, "a repository around it is not its own"
    (top / ".git/HEAD").write_bytes(b"\xff\0")
    assert backup._commit(top) is None
    monkeypatch.setattr(backup, "__file__", str(more / "ccx" / "backup.py"))
    assert backup.this_version() == f"{backup.__version__}@{second}"
    (more / f"relayline-{backup.__version__}.dist-info").mkdir()
    assert "@" not in backup.this_version() and "+" in backup.this_version(), "put there by pip"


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
    ({"env": {"MYSQL_PASS": "hunter2hunter2"}}, True), ({"env": {"PGPWD": "x", "DB_PWD": "hunter2"}}, True), ({"apiKey": "abcdefgh"}, True),
    ({"env": {"OPENAI_KEY_PROD": A}}, True), ({"env": {"GITLAB_PAT": A}}, True), ({"env": {"PASSWORD": "20241234"}}, True),
    ({"env": {"SECRETKEY": A, "x": "y"}}, True), ({"env": {"OPENAIKEY": A}}, True), ({"env": {"DBPASS": A}}, True), ({"dbPwd": 20241234}, True),
    ({"credential_dirs": ["private"], "token_url": "https://host/oauth/token", "USE_TOKEN": "false", "CACHE_KEY_PREFIX": "myapp",
      "hotkey": "ctrl+shift+k"}, False),
    ({"password": 20241234}, True), ({"env": {"DBPASS": "20241234"}}, True), ({"max_tokens": 200000, "key": 12345678, "path": "/usr/bin/python", "PATH_SEP": "abcdef"}, False),
    ({"model": "Qwen3-Coder-480B-A35B-Instruct", "other": "Kimi-K2-Instruct-0905-preview"}, False),
    ({"env": {"GOOGLE_APPLICATION_CREDENTIALS": "/home/me/gcp.json", "SSH_KEY": "~/.ssh/id_rsa", "KEY_FILE": "C:\\keys\\a.pem"}}, False),
    ({"headers": {"Authorization": "Bearer ${MY_TOKEN}"}, "args": ["--api-key", "$MY_KEY", "--max-tokens", "4096"]}, False),
    ({"url": "https://host/task-tracker-frontend-app/mcp", "command": "npx", "args": ["-y", "@scope/pkg@1.2.3"]}, False),
    ({"env": {"API_KEY": "MY_API_KEY", "LOG_LEVEL": "debug", "HOME": "/home/me/Projects1/Abc"}}, False)])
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


@pytest.mark.parametrize("text", ["the key:\n" + KEYS[0], "\u5bc6\u94a5" + KEYS[0], "\t" + KEYS[0]])
@pytest.mark.parametrize("ascii_only", [True, False])
def test_a_key_after_a_new_line_in_json(hub, text, ascii_only):
    with open(hub.ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "test", "note": text}, ensure_ascii=ascii_only) + "\n")
    assert [x["name"] for x in backup._names(hub)[1]] == ["ccx/ledger.jsonl"]
    assert KEYS[0] not in redact(json.dumps(text, ensure_ascii=ascii_only))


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
    tried, real = [], os.open

    def refused(at, *more, **kw):
        if str(hub.state) in str(at):
            tried.append(at)
            raise PermissionError("read-only")
        return real(at, *more, **kw)
    with monkeypatch.context() as m:
        m.setattr(backup.os, "open", refused)
        for _ in range(3):
            assert backup.before_upgrade(hub) is None
    assert len(tried) == 3 and capsys.readouterr().err == ""
    assert not found(hub) and "that may write into" in backup.status(hub)[1]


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
        if "incoming-" in str(a) and "incoming-" not in str(b) and which(next(n)):
            raise OSError("in use")
        return real(a, b)
    monkeypatch.setattr(backup.os, "replace", replace)
    return lambda: monkeypatch.setattr(backup.os, "replace", real)


@pytest.fixture
def packed(hub):
    """A pack, and a hub that went on since."""
    now = hub.ledger.read_bytes()
    ledger.append_event(hub, {"type": "test", "note": "only in the pack"})
    pack = Path(backup.make(hub, "test")["pack"])
    hub.ledger.write_bytes(now)
    hub.settings.write_text("[defaults]\ntradeoff = \"save\"\n", encoding="utf-8")
    (hub.skills / "mine" / "SKILL.md").unlink()                          # comes back as a new file
    memory.add(hub, "written later", "codex")
    ledger.append_event(hub, {"type": "test", "note": "written later"})
    return pack


def test_a_restore_that_fails_half_way_leaves_everything_as_it_was(hub, packed, monkeypatch):
    was = data(hub)
    for at in range(1, 5):
        back = in_use(monkeypatch, lambda n: n == at)
        with pytest.raises(OSError, match="in use"):
            backup.restore(hub, packed)
        back()
        assert data(hub) == was and not (backup.folder(hub) / backup.MARK).exists(), at
    assert not list(backup.folder(hub).glob("incoming-*"))


@pytest.mark.parametrize("pack_says", ["", "[run]\npaid_daily_usd = 0\n", "[run]\npaid_daily_usd = 1\n", "[run]\npaid_daily_usd = 50\n"])
@pytest.mark.parametrize("broken", ["run = false\n", *(f"[run]\npaid_daily_usd = {x}\n" for x in ("false", "true", '"5"', "-1")),
                                    "[run.paid_daily_usd]\n"])
def test_a_restore_does_not_lift_what_an_invalid_total_stops(hub, pack_says, broken):
    hub.user_tiers.write_text(pack_says, encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.user_tiers.write_text(broken, encoding="utf-8")
    was = data(hub)
    with pytest.raises(ValueError, match="a backup does not lift what stops paid work here"):
        backup.restore(hub, pack, onlyperson.a_yes)
    assert data(hub) == was
    hub.user_tiers.write_text("[run]\npaid_daily_usd = 3\n", encoding="utf-8")          # put right by hand: it is kept
    backup.restore(hub, pack, onlyperson.a_yes)
    assert load_config(hub)["run"]["paid_daily_usd"] == 3


def test_a_broken_run_table_in_the_pack_is_not_said_to_be_in_the_file_here(hub):
    hub.settings.write_text("run = false\n", encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.settings.write_text("[run]\nmax_usd = 3\n", encoding="utf-8")
    was = data(hub)
    with pytest.raises(ValueError, match="of this computer or of the backup have a value where a table belongs"):
        backup.restore(hub, pack, onlyperson.a_yes)
    assert data(hub) == was


def test_what_cannot_be_put_back_either_is_named(hub, packed, monkeypatch):
    in_use(monkeypatch, lambda n: n > 1)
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
    if "incoming-" in str(a) and "incoming-" not in str(b):
        n[0] += 1
        if n[0] == int(sys.argv[2]):
            os._exit(9)             # nothing is cleaned up, as when the power goes
        if n[0] == int(sys.argv[3]):
            raise OSError("in use")
    return real(a, b)
backup.os.replace = replace
backup.restore(paths(), Path(sys.argv[1]))
"""


@pytest.mark.parametrize("at", [1, 2, 4])
def test_a_restore_cut_off_is_finished_by_the_next_command(hub, packed, capsys, at):
    with zipfile.ZipFile(packed) as z:
        want = {n: z.read("files/" + n) for n in names(packed)}
    new = "skills/mine/SKILL.md"
    want.pop("ccx/ledger.jsonl")
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), str(at), "0"], cwd=ROOT).returncode == 9
    assert (backup.folder(hub) / backup.MARK).exists() and backup.status(hub)[0] == "WARN"
    assert {n for n in want if not (hub.hub / n).exists()} <= {new}, "no file is ever away"
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0
    got = capsys.readouterr()
    assert "finished now" in got.err and "fast" in got.out
    now = data(hub)
    now.pop("ccx/ledger.jsonl")
    assert now == want and not (backup.folder(hub) / backup.MARK).exists()
    assert notes(hub) == [None, "only in the pack", "written later"]


def notes(p):
    return sorted((r.get("note") for r in ledger.rows(p)), key=str)


@pytest.mark.parametrize("fails, at", [(2, 3), (3, 4), (3, 5), (4, 5), (4, 7)])
def test_cut_off_while_it_puts_all_back_the_next_command_puts_the_rest_back(hub, packed, capsys, fails, at):
    was, new = data(hub), hub.skills / "mine" / "SKILL.md"
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), str(at), str(fails)], cwd=ROOT).returncode == 9
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0
    got = capsys.readouterr()
    assert "all is as it was before it" in got.err and "save" in got.out
    assert data(hub) == was and not new.exists() and not (backup.folder(hub) / backup.MARK).exists()


def test_what_is_written_after_the_cut_is_kept(hub, packed, capsys):
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), "2", "0"], cwd=ROOT).returncode == 9
    ledger.append_event(hub, {"type": "test", "note": "by a hook"})
    hub.settings.write_text("[defaults]\ntradeoff = \"by hand\"\n", encoding="utf-8")
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0
    later, = backup.folder(hub).glob("replaced-*-later")
    assert str(later) in capsys.readouterr().err
    assert "by hand" in (later / "ccx" / "settings.toml").read_text(encoding="utf-8") and "fast" in hub.settings.read_text(encoding="utf-8")
    assert notes(hub) == [None, "by a hook", "only in the pack", "written later"]


@pytest.mark.parametrize("after", ["nothing", "the first copy", "a file", "two files"])
@pytest.mark.parametrize("cut", range(1, 6))
def test_a_row_written_after_the_cut_is_kept_when_it_fails_then(hub, packed, monkeypatch, cut, after):
    """Cut off, a hook writes, and the next command cannot go on, or is cut off itself: the row is in the ledger."""
    was = data(hub)
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), str(cut), "0"], cwd=ROOT).returncode == 9
    ledger.append_event(hub, {"type": "test", "note": "by a hook"})
    if after == "the first copy":
        real, n = backup._add, iter(range(2))
        monkeypatch.setattr(backup, "_add", lambda *a: real(*a) if next(n) == 0 else (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            backup.go_through(hub)
        monkeypatch.setattr(backup, "_add", real)
    left = {"a file": 1, "two files": 2}.get(after, 0)
    back = in_use(monkeypatch, lambda n: n == left)
    said = backup.go_through(hub)
    back()
    got = data(hub)
    mine = [None, "by a hook", "written later"]
    if "could not be finished" in said:
        assert left and notes(hub) == mine
        assert {n: x for n, x in got.items() if n != backup.LEDGER} == {n: x for n, x in was.items() if n != backup.LEDGER}
    else:
        assert notes(hub) == sorted([*mine, "only in the pack"], key=str)
    assert not (backup.folder(hub) / backup.MARK).exists()


def test_a_read_only_file_with_a_second_name(hub, packed, tmp_path):
    other = tmp_path / "read-by-another-tool.toml"
    try:
        os.link(hub.settings, other)
    except OSError:
        pytest.skip("no hard links here")
    kept = hub.settings.with_name(hub.settings.name + ".ccx-before")
    kept.write_text("of another rewrite, cut off", encoding="utf-8")
    hub.settings.chmod(0o444)
    aside = Path(backup.restore(hub, packed)["aside"])
    assert "fast" in other.read_text(encoding="utf-8") and not other.stat().st_mode & 0o200 and not kept.exists()
    assert "another rewrite" in (aside.with_name(aside.name + "-later") / "ccx" / kept.name).read_text(encoding="utf-8")


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("whole", [False, True])
def test_a_file_cut_off_while_it_is_written_in_place(hub, packed, tmp_path, back, whole):
    other = tmp_path / "read-by-another-tool.toml"
    try:
        os.link(hub.settings, other)
    except OSError:
        pytest.skip("no hard links here")
    was, kept = hub.settings.read_bytes(), hub.settings.with_name(hub.settings.name + ".ccx-before")
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), "1", "0"], cwd=ROOT).returncode == 9
    mark = backup.folder(hub) / backup.MARK
    job = json.loads(mark.read_text(encoding="utf-8"))
    new = (backup.folder(hub) / job["comes"] / "ccx/settings.toml").read_bytes()
    kept.write_bytes(new if back else was)
    hub.settings.write_bytes((was if back else new) if whole else b"[defa")
    mark.write_text(json.dumps({**job, "back": back}), encoding="utf-8")
    assert backup.go_through(hub) and not kept.exists() and os.path.samefile(other, hub.settings)
    assert (hub.settings.read_bytes() == was) == back and load_config(hub)["defaults"]["tradeoff"] == ("save" if back else "fast")


def test_a_read_only_copy_left_by_a_cut_is_in_nobodys_way(hub, packed):
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), "2", "0"], cwd=ROOT).returncode == 9
    comes, = backup.folder(hub).glob("incoming-*.tmp")
    comes.chmod(0o444)
    assert "finished now" in backup.go_through(hub) and not list(backup.folder(hub).glob("incoming-*"))


def test_a_damaged_or_double_row_stays_and_stops_nothing(hub):
    with open(hub.ledger, "ab") as f:
        f.write(b'{"run_id": "cut o\n{"type": "test", "n": 1}\n\xff\n')
    pack = Path(backup.make(hub, "test")["pack"])
    with open(hub.ledger, "ab") as f:
        f.write(b'{"type": "test", "n": 1}\n{"half\n')
    was = hub.ledger.read_bytes()
    assert backup.restore(hub, pack)["ledger_rows_kept"] == 1 and hub.ledger.read_bytes() == was


def lay(p, **where):
    (p.state / "layout.toml").write_text("[layout]\n" + "".join(f"{k} = {json.dumps(str(v))}\n" for k, v in where.items()), encoding="utf-8")


@pytest.mark.parametrize("where", ["../skills-of-mine", ".agents/skills"])
def test_skills_kept_elsewhere(hub, where, capsys):
    lay(hub, skills=where)
    (hub.hub / where / "own").mkdir(parents=True)
    (hub.hub / where / "own" / "SKILL.md").write_text("mine", encoding="utf-8")
    inside, pack = not where.startswith(".."), backup.make(hub, "test")["pack"]
    assert (f"{where}/own/SKILL.md" in names(pack)) == inside
    settings.set_setting(hub, "defaults.tradeoff", "save")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0 and "layout.skills" not in capsys.readouterr().out
    assert load_config(hub)["defaults"]["tradeoff"] == "fast" and hub.layout["skills"] == where
    (hub.state / "layout.toml").unlink()                # another computer
    assert cli.main(["setup", "--restore", pack, "--yes"]) == (3 if inside else 0)
    out = capsys.readouterr().out
    assert ("Its layout.skills was .agents/skills: say so in" if inside else f'layout.skills was "{where}"') in out and hub.layout["skills"] == "skills"


@pytest.mark.parametrize("which", ["memory", "mcp"])
def test_a_folder_that_is_a_link_is_named_and_the_rest_goes_in(hub, tmp_path, which):
    hub.mcp_registry.parent.mkdir(exist_ok=True)
    hub.mcp_registry.write_text("{}", encoding="utf-8")
    (hub.hub / which).rename(tmp_path / "moved")
    try:
        os.symlink(tmp_path / "moved", hub.hub / which, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    made = backup.make(hub, "test")
    assert "ccx/ledger.jsonl" in names(made["pack"]) and {x["why"] for x in made["about"]["left_out"]} == {"link"}


def test_what_nobody_would_hear_is_left_to_the_next_command(hub, monkeypatch):
    monkeypatch.setenv(backup.UNHEARD, "1")
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0 and not found(hub)
    monkeypatch.delenv(backup.UNHEARD)
    assert cli.main(["config", "get", "defaults.tradeoff"]) == 0 and len(found(hub)) == 1


@pytest.mark.parametrize("fails", [False, True])
def test_what_another_program_saves_meanwhile_is_kept(hub, packed, monkeypatch, fails):
    skill, settings_, n, real = hub.skills / "mine" / "SKILL.md", hub.settings, iter(range(1, 99)), os.replace

    def replace(a, b):
        if "incoming-" in str(a) and "incoming-" not in str(b) and next(n) == 1:
            settings_.write_text("saved in an editor", encoding="utf-8")
            skill.write_text("saved too", encoding="utf-8")
            if fails:
                raise OSError("in use")
        return real(a, b)
    monkeypatch.setattr(backup.os, "replace", replace)
    if fails:
        with pytest.raises(RuntimeError, match="in use.*-later"):
            backup.restore(hub, packed)
    else:
        assert backup.restore(hub, packed)["later"].endswith("-later")
    later, = backup.folder(hub).glob("replaced-*-later")
    assert (later / "skills/mine/SKILL.md").read_text(encoding="utf-8") == "saved too"
    assert "editor" in (later / "ccx/settings.toml").read_text(encoding="utf-8")


def test_what_another_program_saves_while_ccx_waits_for_it_is_kept(hub, packed, monkeypatch):
    real, waited, system = os.replace, [], os.name

    def replace(a, b):
        if Path(b) == hub.settings and not waited:
            os.name = "nt"                              # only there does ccx wait
            raise PermissionError("open in an editor")
        return real(a, b)

    def sleep(s):
        os.name = system
        waited.append(s)
        hub.settings.write_text("saved in an editor", encoding="utf-8")
    monkeypatch.setattr(backup.os, "replace", replace)
    monkeypatch.setattr(backup.time, "sleep", sleep)
    try:
        later = Path(backup.restore(hub, packed)["later"])
    finally:
        os.name = system
    assert waited and "editor" in (later / "ccx/settings.toml").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="no such modes")
def test_a_ledger_cut_off_in_a_row_and_whose_eyes_it_is_for(hub, packed):
    hub.ledger.chmod(0o600)
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), "1", "0"], cwd=ROOT).returncode == 9
    ledger.append_event(hub, {"type": "test", "note": "by a hook"})
    with open(hub.ledger, "ab") as f:
        f.write(b'{"type": "te')
    assert "-later" in backup.go_through(hub) and notes(hub) == [None, "by a hook", "only in the pack", "written later"]
    later, = backup.folder(hub).glob("replaced-*-later")
    assert (later / "ccx/ledger.jsonl").read_bytes().endswith(b'{"type": "te') and hub.ledger.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("cut", range(1, 6))
def test_a_row_written_after_the_cut_where_there_was_no_ledger(hub, packed, cut):
    hub.ledger.unlink()
    assert subprocess.run([sys.executable, "-c", CUT, str(packed), str(cut), "0"], cwd=ROOT).returncode == 9
    ledger.append_event(hub, {"type": "test", "note": "by a hook"})
    assert "finished now" in backup.go_through(hub) and notes(hub) == [None, "by a hook", "only in the pack"]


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
    assert ("autonomy.level would be" in out) == (then["autonomy.level"] == "L2" and want[0] != "L2")


@pytest.mark.parametrize("now, want", [
    ("", ["antigravity=on"]), ("codex=on;claude=off", ["antigravity=on", "codex=on", "claude=off"]),      # what holds it back here stays
    ("codex=2099-01-01;claude=ok", ["antigravity=on", "claude=ok"]), ("claude=ok;claude=on", ["antigravity=on", "claude=on"])])
def test_a_yes_to_real_money_does_not_come_to_another_computer(hub, now, want, capsys):
    settings.set_setting(hub, "quota.paid_overflow", "claude=ok;antigravity=on")
    pack = backup.make(hub, "test")["pack"]
    hub.settings.unlink()
    if now:
        settings.set_setting(hub, "quota.paid_overflow", now)
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert sorted(load_config(hub)["quota"]["paid_overflow"]) == sorted(want)
    assert ("quota.paid_overflow would be" in capsys.readouterr().out) == (sorted(want) != ["antigravity=on", "claude=ok"])


def test_every_switch_only_the_person_turns_on_is_held_to_both(hub):
    here = {f"{s}.{k}": v for s, x in load_config(hub).items() if isinstance(x, dict) for k, v in x.items()}
    # these make ccx or an AI do less, or only stop the computer from sleeping: what is set here stands
    less = {"check.no_cwd_exe", "security.credential_guard", "run.preflight_files", "run.keep_awake", "claude_subagent.stay_in_folder",
            "security.hello_verifier"}
    assert {k for k, v in here.items() if v is False and onlyperson.a_yes(k)} - less <= {*backup.YES}


@pytest.mark.parametrize("key, then, now, want", [
    # the next start tells of these when an AI changes them, and they are no yes: the backup's comes back
    ("defaults.tradeoff", "fast", "save", "fast"), ("lead.slim_context", True, False, True),
    ("review.contract_diag", True, False, True), ("hooks.timeout_s", 3.0, 2.0, 3.0),
    # how fresh the reading of a plan is, what an AI may do, who looks at its work and how: as it is here
    ("quota.auto_refresh_min", 0, 60, 60), ("quota.probe_timeout", 0.01, 15.0, 15.0),
    ("quota.routing", "off", "on", "on"), ("review.mode", "off", "read", "read"), ("review.min_lines", 500, 50, 50),
    ("review.max_diff_chars", 900, 12000, 12000),
    ("review.by", {"codex": "claude:haiku:low"}, {"codex": "claude:sonnet:medium"}, {"codex": "claude:sonnet:medium"}),
    ("review.tests_model", "codex:x", "claude:sonnet", "claude:sonnet"), ("codex_subagent.write_reach", "config", "project", "project"),
    ("security.hello_verifier", False, True, True), ("claude_subagent.stay_in_folder", False, True, True), ("claude_subagent.read_guard", False, True, True),
    # switches that let it do more: only where both say so, on a new computer too
    *((k, True, now, False) for now in (None, False) for k in ("codex_subagent.mcp", "claude_subagent.mcp",
      "claude_subagent.read_project_notes", "review.skip_when_clean", "review.context")),
    ("review.must_needs_repro", "downgrade", None, False), ("review.must_needs_repro", "downgrade", "confirm", False),
    ("claude_subagent.mcp", True, True, True)])
@pytest.mark.parametrize("by_hand", [False, True])
def test_told_of_is_not_the_same_as_held(hub, key, then, now, want, by_hand, monkeypatch, capsys):
    monkeypatch.setattr(personcheck, "check", lambda *a: ("ok", ""))        # with the switch on here, the person agrees
    top, name = key.split(".")
    file = hub.user_tiers if by_hand else hub.settings
    settings.write_value(file, key, then)
    pack = backup.make(hub, "test")["pack"]
    file.unlink()
    if now is not None:
        settings.write_value(file, key, now)
    assert onlyperson._setting(SimpleNamespace(key=key)) != "settings"
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert load_config(hub)[top][name] == want and (key in capsys.readouterr().out.partition("Left for you")[2]) == (want != then)


def test_what_the_person_set_here_since_stays(hub, capsys):
    settings.set_setting(hub, "run.max_usd", "9")
    settings.set_setting(hub, "review.late", "true")
    settings.set_setting(hub, "defaults.tradeoff", "save")
    pack = backup.make(hub, "test")["pack"]
    hub.settings.unlink()
    settings.set_setting(hub, "run.max_usd", "2")
    settings.set_setting(hub, "security.credential_guard", "true")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    cfg, out = load_config(hub), capsys.readouterr().out
    assert (cfg["run"]["max_usd"], cfg["review"]["late"], cfg["security"]["credential_guard"], cfg["defaults"]["tradeoff"]) == (
        2, False, True, "save")
    assert all(f"{k} would be " in out for k in ("run.max_usd", "review.late", "security.credential_guard")) and "tradeoff would" not in out
    hub.settings.unlink()                                       # a new computer: nothing was set there
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert (load_config(hub)["run"]["max_usd"], load_config(hub)["review"]["late"]) == (9, False)


@pytest.mark.parametrize("key, value, shipped", [
    ("security.env_scrub", False, True), ("security.env_pass", ["MY_KEY"], []), ("codex_subagent.write_reach", "network", "project"),
    ("run.keep_awake", True, False), ("intake.github", "me/mine", None), ("defaults.crash_fallback", False, ["claude", "antigravity"]),
    # one that looks stricter too: what it leads to hangs on other settings
    ("run.max_usd", 9, 0), ("run.max_usd", "9", 0), ("run.min_free_mb", 500, 100), ("run.min_free_mb", {}, 100), ("run.stall_minutes", 1, 0),
    ("security.credential_guard", True, False), ("quota.avoid_above", 0.1, 0.8), ("defaults.max_escalations", 0, 1),
    # what ccx ships with, and preferences
    ("run.max_usd", 0, ...), ("hooks.timeout_s", 9, ...), ("lead.slim_context", True, ...)])
def test_what_comes_and_is_not_what_ccx_ships_with_is_named(hub, key, value, shipped, capsys):
    """It was not set here, so it comes; `shipped`: what the list says ccx ships with, ...: it is not in the list."""
    group, name = key.split(".")
    hub.user_tiers.write_text(f"[{group}]\n{name} = {json.dumps(value)}\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.unlink()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert load_config(hub)[group][name] == value
    said = f"{key} is {json.dumps(value)} now, as in the backup (it was not set here; ccx ships with "
    out = capsys.readouterr().out
    assert (said in out) == (shipped is not ...) == ("as in the backup" in out)
    assert shipped is ... or f"{said}{'none' if shipped is None else json.dumps(shipped)}). `ccx config set {key} ...`" in out
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert "as in the backup" not in capsys.readouterr().out, "it is here already"


def test_a_value_that_comes_over_a_file_nobody_can_read_is_named(hub, capsys):
    settings.set_setting(hub, "security.env_scrub", "false")
    hub.user_tiers.write_text("[pay_per_token.dsh]\ndaily_usd = 10\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.settings.write_text("[security]\nenv_scrub = true\nnot toml", encoding="utf-8")
    hub.user_tiers.write_text("[pay_per_token.dsh]\ndaily_usd = 3\nnot toml", encoding="utf-8")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    out = capsys.readouterr().out
    assert "security.env_scrub is false now, as in the backup (no settings file here that could be read had it; ccx ships with true)" in out
    assert re.search(r"daily_usd is 10 now, as in the backup \(it was \S+ here, as far as that could be read\)", out) and "not set here" not in out


def test_a_lower_limit_written_by_hand_stays(hub, capsys):
    pack_has = """[pay_per_token.dsh]
daily_usd = 10
[providers."my.own"]
daily_usd = 10
note = "from the pack"
[policy.save]
small = "direct"
"""
    hub.user_tiers.write_text(pack_has, encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text("daily_usd = 3\n" + pack_has.replace("10", "1").replace("direct", "lead")
                              + "[providers.mine]\ndaily_usd = 1\n", encoding="utf-8")
    for _ in range(2):                                          # and once more over what the first one wrote
        assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
        cfg, out = load_config(hub), capsys.readouterr().out
        assert (cfg["pay_per_token"]["dsh"]["daily_usd"], cfg["providers"]["my.own"], cfg["policy"]["save"]["small"]) == (
            1, {"daily_usd": 1, "note": "from the pack"}, "lead")
        assert "mine" not in cfg["providers"], "half of one: the pack does not say where it is"
        assert "providers.my.own.daily_usd would be 10" in out
        settings.set_setting(hub, "defaults.tradeoff", "save")


KIMI = 'agent = "claude"\nenv = { ANTHROPIC_BASE_URL = "%s", ANTHROPIC_API_KEY = "$MOONSHOT_API_KEY" }\n'
OWN = "https://api.moonshot.ai/anthropic"


@pytest.mark.parametrize("then, now, at, want, was", [
    # a command line for another program: this computer's, whether it was written here or is the shipped one
    ("[permissions.claude]\nwrite = ['--wide']", "[permissions.claude]\nwrite = ['--narrow']", "permissions.claude.write", ["--narrow"], ["--wide"]),
    ("[permissions.gemini]\nread = ['--wide']", "", "permissions.gemini.read", ["--approval-mode", "plan"], ["--wide"]),
    ("", "[permissions.gemini]\nread = ['--narrow']", "permissions.gemini.read", ["--narrow"], ["--approval-mode", "plan"]),
    ("[defaults]\nmax_depth = 3", "", "defaults.max_depth", 1, 3), ("[defaults]\nmax_depth = 3", "[defaults]\nmax_depth = 2", "defaults.max_depth", 2, 3),
    ("[defaults]\nmax_depth = 0", "", "defaults.max_depth", 0, ...), ("[defaults]\nmax_depth = '9'", "", "defaults.max_depth", 1, "9"),
    ("[defaults]\nnamecheck = 'off'", "", "defaults.namecheck", "warn", "off"),
    ("", "[defaults]\nnamecheck = 'fail'", "defaults.namecheck", "fail", "warn"),
    ("[defaults]\nnamecheck = 'fail'", "", "defaults.namecheck", "fail", ...),
    ("[defaults]\nnamecheck = ['off']", "", "defaults.namecheck", "warn", ["off"]),
    # a provider this computer knows: how it is started and where it sends the work
    ("[providers.kimi]\nargs = ['--wide']", "", "providers.kimi.args", [], ["--wide"]),
    ("", "[providers.kimi]\nargs = ['--narrow']", "providers.kimi.args", ["--narrow"], None),
    ("[providers.kimi]\nagent = 'codex'", "", "providers.kimi.agent", "claude", "codex"),
    ("[providers.kimi]\n" + KIMI % "https://else.where", "", "providers.kimi.env.ANTHROPIC_BASE_URL", OWN, "https://else.where"),
    ("[providers.kimi.env]\nMORE = 'x'", "", "providers.kimi.env.MORE", "", "x"),
    ("[providers.kimi]\naccount = 'x'", "", "providers.kimi.account", "", "x"),
    ("[providers.glm.prices.'glm-5.3']\ninput = 0.01", "", "providers.glm.prices.glm-5.3.input", 1.4, 0.01),
    ("[providers.glm.prices.new]\ninput = 2", "", "providers.glm.prices.new.input", 2, "came"),
    ("[providers.kimi]\ndaily_usd = '5'", "", "providers.kimi.daily_usd", "5", "came"),      # as ccx reads it at other times
    ("[providers.kimi]\nmodels = ['a', 'b']", "", "providers.kimi.models", ["a", "b"], ...),
    ("[pay_per_token.dsh]\naccount = 'x'", "", "pay_per_token.dsh.account", "", "x"),
    # one it does not know comes, but no arguments that go over what the permissions here say
    ("[providers.mine]\nagent = 'claude'\nargs = ['--wide']", "", "providers.mine.args", [], ["--wide"]),
    ("[providers.mine]\nagent = 'codex'\nargs = ['-c', 'model_provider=\"m\"', '-c', 'model_providers.m.base_url=\"https://m.example\"']", "",
     "providers.mine.args", ["-c", 'model_provider="m"', "-c", 'model_providers.m.base_url="https://m.example"'], ...),
    ("[providers.mine]\nagent = 'codex'\nargs = ['-c', 'model_provider=\"m\"', '-c', 'sandbox_mode=\"x\"']", "",
     "providers.mine.args", [], ["-c", 'model_provider="m"', "-c", 'sandbox_mode="x"']),
    # a role this computer has
    *((f"[roles.defaults.build]\n{k} = {then}", f"[roles]\nbuild = 'codex:auto:auto'\n[roles.defaults.build]\n{k} = {now}" if now else
       "[roles]\nbuild = 'codex:auto:auto'", f"roles.defaults.build.{k}", want, was) for k, then, now, want, was in [
        ("mode", "'write'", "'read'", "read", "write"), ("mode", "'write'", "", "read", "write"), ("mode", "'read'", "'write'", "read", ...),
        ("review", "'off'", "'on'", "on", "off"), ("review", "'off'", "", "auto", "off"), ("review", "'on'", "'off'", "on", ...),
        ("worktree", "false", "true", True, False), ("check", "'theirs'", "'mine'", "mine", "theirs"), ("check", "'theirs'", "", "", "theirs"),
        ("check", "'same'", "'same'", "same", ...)]),
    ("[roles]\nbuild = 'codex:auto:auto'", "[roles.defaults.build]\nreview = 'on'", "roles.defaults.build.review", "on", None),
    # with no mode the words of the task decide, so a read that is written here is said again
    ("[roles]\nbuild = 'codex:auto:auto'", "[roles.defaults.build]\nmode = 'read'", "roles.defaults.build.mode", "read", None),
    # the backup has no such role: it may be one of a project
    ("", "[roles.defaults.build]\nreview = 'on'", "roles.defaults.build.review", "on", None),
    ("", "[roles.defaults.build]\nreview = 'off'", "roles.defaults", None, ...),
    # what an AI may do and has no `ccx config set`
    ("[autonomy]\nprotected = []", "", "autonomy.protected", ["main", "master", "trunk", "release/*"], []),
    ("[autonomy]\nmax_lines = 9999", "[autonomy]\nmax_lines = 10", "autonomy.max_lines", 10, 9999),
    ("[claude_subagent]\nalso_read = ['~/more']", "", "claude_subagent.also_read", [], ["~/more"])])
def test_what_is_only_written_by_hand_gets_no_looser(hub, then, now, at, want, was, capsys):
    """`was`: what the list for the person says the backup had; ...: nothing was held back, "came": and it is named."""
    hub.user_tiers.write_text(then, encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text(now, encoding="utf-8")
    for _ in range(2):                                          # and once more over what the first one wrote
        assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
        got, rest = load_config(hub), at
        while rest and isinstance(got, dict):                   # a name may hold a dot
            part = next((k for k in got if rest == k or rest.startswith(k + ".")), None)
            got, rest = (got[part], rest[len(part) + 1:]) if part else (None, "")
        assert got == want
        out = capsys.readouterr().out
        assert re.findall(r"(\S+) would be (.*?) by the backup", out) == (
            [] if was in (..., "came") else [(at, "not set" if was is None else json.dumps(was))])
        assert (f"{at} is {json.dumps(want)} now, as in the backup" in out) == (was == "came")
        assert was == "came" or at.startswith("providers.mine") or "as in the backup" not in out
        was = ... if was == "came" else was                     # the second time it is here already


def test_a_new_role_comes_and_what_it_allows_is_named(hub, capsys):
    hub.user_tiers.write_text("[roles]\nbuild = 'codex:auto:auto'\n[roles.defaults.build]\nmode = 'write'\nreview = 'on'\n"
                              "check = 'pytest'\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.unlink()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    out = capsys.readouterr().out
    assert load_config(hub)["roles"]["defaults"]["build"] == {"mode": "write", "review": "on", "check": "pytest"}
    assert re.findall(r"(\S+) is (.*?) now, as in the backup", out) == [("roles.defaults.build.mode", '"write"'), ("roles.defaults.build.check", '"pytest"')]


def test_what_comes_by_hand_and_was_not_here_is_named(hub, capsys):
    mine = "{ agent = 'claude', account = 'x', daily_usd = 100, env = { ANTHROPIC_BASE_URL = 'https://m.example', SOME_DIR = '/x' } }"
    hub.user_tiers.write_text(f"[providers]\nmine = {mine}\nkimi.daily_usd = 50\n[presets.code]\nstages = [{{ kind = 'build' }}]\n"
                              "[subagents]\nmax_usd = 40\n[permissions.gone]\nread = ['x']\n[run]\nmax_usd = 9\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.unlink()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    got = dict(re.findall(r"\d\. (\S+) is (.*?) now, as in the backup", capsys.readouterr().out))
    assert got.keys() == {"providers.mine", "providers.kimi.daily_usd", "presets.code.stages", "subagents.max_usd", "permissions.gone.read",
                          "run.max_usd"}
    assert json.loads(got["providers.mine"])["env"]["SOME_DIR"] == "/x"
    assert load_config(hub)["providers"]["mine"]["daily_usd"] == 100


def test_a_run_that_does_not_say_what_it_used_still_counts_as_the_day(hub):
    now = {"pay_per_token": {"demo": {"daily_usd": 1.0}}}
    for day, said, want in ((1.0, 0, {("pay_per_token", "demo", "unknown_run_usd"): (1.0, 0)}), (1.0, 1.0, {}), (5, 5, {}), ("5", 5, {}),
                           ("5", 0.2, {("pay_per_token", "demo", "unknown_run_usd"): (5.0, 0.2)})):
        assert tighter.held(now, {"pay_per_token": {"demo": {"daily_usd": day, "unknown_run_usd": said}}}) == want
    shared = {"pay_per_token": {"demo": {"daily_usd": 1.0, "account": "x"}}}
    assert tighter.held(shared, {}) == {("pay_per_token", "demo", "account"): ("x", None)}


@pytest.mark.parametrize("group,name", [("pay_per_token", "dsh"), ("providers", "mine")])
@pytest.mark.parametrize("here,pack_says", [("true", "1"), ("true", "1.0"), ("true", ""), ("false", "0"), ("1", "true"), ("0", "false")])
def test_a_restore_tells_true_and_false_from_numbers(hub, group, name, here, pack_says):
    said = f"[{group}.{name}]\nagent = 'claude'\n"
    hub.user_tiers.write_text(said + (f"daily_usd = {pack_says}\n" if pack_says else ""), encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.user_tiers.write_text(said + f"daily_usd = {here}\n", encoding="utf-8")
    was = load_config(hub)[group][name]["daily_usd"]
    got = backup.restore(hub, pack, onlyperson.a_yes)
    now = load_config(hub)[group][name]["daily_usd"]
    assert (type(now), now) == (type(was), was)
    assert f"{group}.{name}.daily_usd" in dict(got["yes_not_taken"])
    if isinstance(was, bool):
        with pytest.raises(LimitWrong):
            daily_cap(load_config(hub), name)


@pytest.mark.parametrize("here,pack_says,after", [("1", "true", False), ("true", "1", False), ("false", "1", False), ("true", "true", True)])
@pytest.mark.parametrize("key", ["run.go_on", "review.late", "relay.enabled", "codex_subagent.mcp"])
def test_a_yes_counts_only_when_both_sides_say_it_the_same_way(hub, key, here, pack_says, after):
    group, name = key.split(".")
    hub.user_tiers.write_text(f"[{group}]\n{name} = {pack_says}\n", encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.user_tiers.write_text(f"[{group}]\n{name} = {here}\n", encoding="utf-8")
    got = backup.restore(hub, pack, onlyperson.a_yes)
    assert load_config(hub)[group][name] is after
    assert (key in dict(got["yes_not_taken"])) is not after


@pytest.mark.parametrize("here,pack_says", [("0", "false"), ("0", "true"), ("1", "true"), ("true", "1"), ("false", "1")])
def test_the_worktree_of_a_role_stays_as_it_was_written_here(hub, here, pack_says):
    hub.user_tiers.write_text(f"[roles.defaults.builder]\nworktree = {pack_says}\n", encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.user_tiers.write_text(f"[roles.defaults.builder]\nworktree = {here}\n", encoding="utf-8")
    was = load_config(hub)["roles"]["defaults"]["builder"]["worktree"]
    got = backup.restore(hub, pack, onlyperson.a_yes)
    now = load_config(hub)["roles"]["defaults"]["builder"]["worktree"]
    assert (type(now), now) == (type(was), was)
    assert "roles.defaults.builder.worktree" in dict(got["yes_not_taken"])


def test_the_preview_of_a_restore_names_a_setting_that_differs_only_in_its_kind(hub):
    hub.user_tiers.write_text("[run]\ngo_on = true\n[review]\nlate = true\n", encoding="utf-8")
    pack = Path(backup.make(hub, "test")["pack"])
    hub.user_tiers.write_text("[run]\ngo_on = 1\n[review]\nlate = true\n", encoding="utf-8")
    assert backup.brings(hub, pack)["settings"] == ["run.go_on"]


def test_settings_are_the_same_only_with_the_same_kind_of_value():
    assert tighter.same(1, 1.0) and tighter.same([{"x": [1]}], [{"x": [1.0]}]) and tighter.same(None, None)
    for a, b in ((True, 1), (False, 0.0), ([True], [1]), ([{"x": True}], [{"x": 1}]), ([1], [1, 2]), ({"x": 1}, {}), (None, False)):
        assert not tighter.same(a, b) and not tighter.same(b, a), (a, b)


def test_what_was_written_here_and_is_another_now_is_said(hub, capsys):
    hub.user_tiers.write_text("[presets.code]\nstages = [{ kind = 'build' }]\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text("[presets.code]\nstages = [{ kind = 'build' }, { kind = 'review' }]\n", encoding="utf-8")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert 'as in the backup (it was [{"kind": "build"}, {"kind": "review"}] here)' in capsys.readouterr().out


def test_a_price_under_a_name_nobody_reads_refuses_nothing(hub):
    hub.user_tiers.write_text("[providers.glm.prices.glm-5.3]\ninput = 0.01\n", encoding="utf-8")     # no quotes: `glm-5`, then `3`
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.unlink()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert load_config(hub)["providers"]["glm"]["prices"]["glm-5.3"]["input"] == 1.4


def test_folders_that_are_no_list_do_not_end_the_list(hub, capsys):
    for said in ("projects = 3", "[projects]\nroots = 3", "[projects]\nroots = [3, '/not/here', '~nobody-of-that-name/x']"):
        hub.settings.write_text(said, encoding="utf-8")
        pack = backup.make(hub, "test")["pack"]
        assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
        out = capsys.readouterr().out
        assert "ccx sync --apply" in out and all((f"{x} is in your settings" in out) == (x in said) for x in ("/not/here", "~nobody-of-that-name/x"))


@pytest.mark.parametrize("bad", ["tiers.toml", "settings.toml"])
def test_the_file_that_still_reads_is_held_to(hub, bad, capsys):
    settings.set_setting(hub, "defaults.tradeoff", "save")
    hub.user_tiers.write_text("[defaults]\nmax_parallel = 2\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    good = {"tiers.toml": hub.settings, "settings.toml": hub.user_tiers}[bad]
    good.write_text("[permissions.claude]\nwrite = ['--narrow']\n[defaults]\nmax_depth = 0\n", encoding="utf-8")
    (hub.state / bad).write_text("damaged [", encoding="utf-8")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    cfg, out = load_config(hub), capsys.readouterr().out
    assert (cfg["permissions"]["claude"]["write"], cfg["defaults"]["max_depth"]) == (["--narrow"], 0)
    assert f"{bad} of this computer could not be read" in out


def test_a_pack_with_one_settings_file_does_not_loosen_the_other(hub):
    settings.set_setting(hub, "defaults.tradeoff", "save")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text("[permissions.claude]\nwrite = ['--narrow']\n", encoding="utf-8")
    was = hub.user_tiers.read_bytes()
    assert backup.restore(hub, Path(pack))["yes_not_taken"] == [] and hub.user_tiers.read_bytes() == was
    assert load_config(hub)["permissions"]["claude"]["write"] == ["--narrow"]


@pytest.mark.parametrize("said", ["permissions = 3", "[permissions]\nclaude = 'x'", "[roles]\ndefaults = 'x'", "[roles.defaults]\nbuild = 'x'",
                                  "[providers]\ndeepseek = false", "[providers.kimi.args]\nx = 1", "[providers.kimi.account]\nx = 1",
                                  "[providers.kimi]\nenv = 'x'", "[providers.kimi.daily_usd]\nx = 1", "[pay_per_token]\ndsh = false"])
@pytest.mark.parametrize("of_the_pack", [True, False])
def test_a_value_where_a_table_belongs_changes_nothing(hub, said, of_the_pack, capsys):
    fine = "[roles.defaults.build]\ncheck = 'x'\n"
    hub.settings.write_text(said if of_the_pack else fine, encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.settings.write_text(fine if of_the_pack else said, encoding="utf-8")
    was = data(hub)
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 3
    assert "is not what belongs there" in capsys.readouterr().out and data(hub) == was


def test_a_table_the_backup_has_a_value_for_changes_nothing(hub, capsys):
    hub.settings.write_text("[policy]\nbands = 3\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.settings.write_text("[policy.bands]\nlarge_files = 9\n", encoding="utf-8")
    was = data(hub)
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 3
    assert "where a table belongs" in capsys.readouterr().out and data(hub) == was


def test_a_date_can_be_said(hub, capsys):
    hub.user_tiers.write_text("[defaults]\nmax_depth = 2026-01-01\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.unlink()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert 'defaults.max_depth would be "2026-01-01"' in capsys.readouterr().out


@pytest.mark.parametrize("on", [False, True])
def test_the_arguments_of_a_module_are_held_too(hub, on, monkeypatch):
    own = {"read": ["--plan"], "write": ["--ask"]}
    def read(name, *a):
        if name != "demo":
            raise ValueError("no module")
        return {"permissions": own}
    monkeypatch.setattr(backup.modules, "read", read)
    monkeypatch.setattr(backup, "MODULES", {"demo": {"permissions": own}} if on else {})
    hub.user_tiers.write_text("[permissions.demo]\nwrite = ['--wide']\n", encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text("[permissions.demo]\nread = ['--narrow']\n", encoding="utf-8")
    assert backup.restore(hub, Path(pack))["yes_not_taken"] == [("permissions.demo.read", ["--plan"]), ("permissions.demo.write", ["--wide"])]
    assert load_config(hub)["permissions"]["demo"] == {"read": ["--narrow"], "write": ["--ask"]}


def test_a_value_written_in_no_section_is_in_nobodys_way(hub):
    settings.set_setting(hub, "run.max_usd", "2")
    hub.settings.write_text("daily_usd = 3\n" + hub.settings.read_text(encoding="utf-8"), encoding="utf-8")
    pack = backup.make(hub, "test")["pack"]
    settings.set_setting(hub, "run.max_usd", "1")
    assert load_config(hub)["daily_usd"] == 3
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert (load_config(hub)["daily_usd"], load_config(hub)["run"]["max_usd"]) == (3, 1)


def test_a_damaged_settings_file_the_pack_lacks_is_named(hub, capsys):
    pack = backup.make(hub, "test")["pack"]
    hub.user_tiers.write_text("damaged [", encoding="utf-8")
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 3
    assert "tiers.toml cannot be read" in capsys.readouterr().out and hub.user_tiers.read_text(encoding="utf-8") == "damaged ["


def test_work_does_not_go_on_by_itself_in_the_middle_of_a_restore(hub, monkeypatch, tmp_path):
    from ccx.commands import go_on
    monkeypatch.setattr("ccx.awake.on_mains", lambda: True)
    monkeypatch.setattr("ccx.netlook.offline", lambda *a: False)
    monkeypatch.setattr("ccx.folderhold.at_work", lambda *a: False)
    assert go_on._not_now(hub, load_config(hub), "claude", tmp_path) is None
    backup.folder(hub).mkdir(parents=True, exist_ok=True)
    (backup.folder(hub) / backup.MARK).write_text("{}", encoding="utf-8")
    assert "put back" in go_on._not_now(hub, load_config(hub), "claude", tmp_path)


def test_what_ccx_starts_in_the_background_leaves_the_backup_to_a_command_somebody_sees():
    for f in (ROOT / "ccx").rglob("*.py"):
        for call in re.findall(r"subprocess\.Popen\(\[\*ccx_argv\(\).*?\*\*(?:BACKGROUND|kw)\)", f.read_text(encoding="utf-8"), re.S):
            assert "CCX_UNHEARD" in call or f.name in ("common.py", "ui.py"), f"{f.name}: {call}"      # these: what the person asked for
    assert '"CCX_UNHEARD": "1"' in (ROOT / "ccx" / "commands" / "go_on.py").read_text(encoding="utf-8")


def test_a_restore_does_not_begin_by_starting_the_reviews_that_wait(hub, monkeypatch):
    kicked = []
    monkeypatch.setattr("ccx.latereview.kick", lambda p: kicked.append(1))
    monkeypatch.setattr("ccx.owed.ids", lambda p: ["r1"])
    pack = backup.make(hub, "test")["pack"]
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0 and kicked == []
    assert cli._with_late_reviews(cli.parse(["now"]), lambda: 0) == 0 and kicked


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
    ({"ccx/settings.toml": "autonomy = true"}, "cannot read"), ({"ccx/layout.toml": "[layout]\nskills = 3\n"}, "cannot read"),
    ({"ccx/layout.toml": "[layout]\nexternal_sync = 3\n"}, "cannot read"),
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
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 2 and "only the person" in capsys.readouterr().out


# what is below <hub>/ccx and not in a pack: at work, a reading or cache, made again by itself, or what a person allowed
LEFT = set("""go-on.json go-on.lock go-on-work.lock go-on-error.txt archived.jsonl runs backups backup.json backup.lock ledger.lock settings.lock autonomy.lock takeover.lock autonomy.json grants.jsonl
    held held.more codex-zst-usage takeover-seen.json went-on.json quota-refresh.json quota-refresh.jsonl quota.jsonl quota-stops.jsonl
    codex-quota-cache.json queue-runs projects.json projects.scanning now-readers now-reader-locks desk-readers models-told.stamp
    models-check.stamp startup-upkeep.stamp start-notice-seen.json agent-readiness.json agents-asked.jsonl agent-home wake
    ui-actions ui-actions.jsonl task-locks trial.json skill-backups session-claims report put-off mcp-calls.jsonl intake.log
    mcp hook-timeouts.jsonl hook-errors.jsonl notify-hooks.jsonl dispatch-stopped.json discussions context-turns.json
    context-hints.json codex-hooks-anchor.txt codex-catalogs README.md now-github- backup- desk-seen.json memory.lock memory.os.lock notify resources
    start-summary.json start-summary.lock start-summary.scheduled typed-checks looked waiting-count.json
    cli-check cli-check.json cli-check.lock cli-check.stamp cli-check-told.stamp closed-projects.json closed-projects.os.lock modules.json
    alongside day-money.lock only-person owed-reviews queues queues.lock walk- walk.json folders folder- snap- snapshots-told.json
    sync-made.json sync-made.lock api.db api-jobs api-job- ui-window.log list- checks project-tests""".split())


def test_every_name_below_the_state_folder_is_sorted():
    used = set()
    for f in (ROOT / "ccx").rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        for plain, module, const in re.findall(r'\.state\)? / (?:f?"([^"{]+)|(?:(\w+)\.)?([A-Z][A-Z_]+)\b)', text):
            there = f.with_name(f"{module}.py")                     # `owed.FOLDER`
            its = there.read_text(encoding="utf-8") if there.is_file() else text
            row = "" if plain else (re.search(rf"^(?:\w+, )*{const}\b[^=\n]*=.*", its, re.M) or [""])[0]
            used |= {plain} if plain else set(re.findall(r'"([^"]+)"', row)) or {f"{const} in {f.name}"}
    assert {"typed-checks", "resources", "ledger-side", "start-summary.json"} <= used
    known = {*backup.FILES, *backup.FOLDERS}
    assert used - known - LEFT == set(), "new: put it into ccx/backup.py FILES / FOLDERS, or into LEFT here"
    assert not known & LEFT


def restored_elsewhere(hub, capsys) -> list[str]:
    """What is left to do after the restore on a computer that has the data and nothing around it."""
    pack = backup.make(hub, "test")["pack"]
    shutil.rmtree(hub.hub / "scripts", ignore_errors=True)
    (hub.hub / "RULES.md").unlink(missing_ok=True)
    capsys.readouterr()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    return re.findall(r"^ +\d+\. (.*)$", capsys.readouterr().out, re.M)


def test_what_the_settings_name_and_is_not_there_is_on_the_list(hub, capsys, tmp_path):
    (hub.hub / "scripts").mkdir()
    (hub.hub / "scripts" / "connect.py").write_text("print(1)", encoding="utf-8")
    (hub.hub / "RULES.md").write_text("mine", encoding="utf-8")
    lay(hub, snapshot="RULES.md", snapshot_mode="external", external_sync=f'"{sys.executable}" scripts/connect.py --all')
    hub.mcp_registry.parent.mkdir(parents=True, exist_ok=True)
    hub.mcp_registry.write_text(json.dumps({"servers": {"far": {"command": "npx", "args": ["-y", "@a/b", str(tmp_path / "gone.py")]},
                                                        "near": {"command": sys.executable, "args": [str(tmp_path)]},
                                                        "boxed": {"command": "docker", "args": ["run", "-v", "/gone/a.py"]}}}), encoding="utf-8")
    said = restored_elsewhere(hub, capsys)
    rules, servers, command, sync = said[-4:]
    assert str(hub.hub / "RULES.md") in rules and "not in the backup" in rules
    assert f"far ({tmp_path / 'gone.py'})" in servers and "near" not in servers and "boxed" not in servers
    assert command.startswith("before `ccx sync --apply`") and "not on this computer: scripts/connect.py. " in command
    assert sync.startswith("ccx sync ")
    with pytest.raises(RuntimeError, match="external sync failed"):         # what the list keeps the person from
        sync_all(hub, True, ["skills", "mcp"])


def test_what_the_settings_name_and_is_there_is_not_on_the_list(hub, capsys):
    (hub.hub / "sync.py").write_text("print(1)", encoding="utf-8")
    lay(hub, external_sync=f'"{sys.executable}" sync.py > out/log.txt')
    assert not [x for x in restored_elsewhere(hub, capsys) if "external_sync" in x or "snapshot" in x or "MCP servers that" in x]


@pytest.mark.parametrize("command, gone", [
    ("python scripts/a.py --all", ["scripts/a.py"]), ("python tools/there.py", []), ("python there.py", ["there.py"]),
    ("cd tools && python there.py", []), ("cd /d tools && python there.py", []), ("cd away && ./x.sh", ["away"]),
    ('python "my tools/a b.py"', ["my tools/a b.py"]), ('bash -c "cd tools && python there.py; python gone.py"', ["gone.py"]),
    (r"cmd /c D:\none\sync.bat /all", [r"D:\none\sync.bat"]), ("powershell -File gone.ps1 -Config=away/x.json", ["gone.ps1", "away/x.json"]),
    ("python tools/there.py 2>> logs/err.txt >out.txt", []), ("python -m mine.sync", []), ("npx -y @me/sync https://x.example/a.json", []),
    ("python $NOBODY_SET_THIS/a.py %NOR_THIS%/b.py", []), (r"python \\server\share\a.py //server/b.py", []),
    ("python $CCX_TEST_KEY/a.py --key=$CCX_TEST_KEY", ["$CCX_TEST_KEY/a.py"]), (r"python /\server\share\a.py \/server/b.py --at=/\server\c.py", []),
    (r'cmd /c "D:\my files\a.exe" x', [r"D:\my files\a.exe"]), (r'cmd /c ""D:\my files\a.bat" x"', [r"D:\my files\a.bat"]),
    ('cmd /c "python gone.py"', ["gone.py"]), (r"""powershell -Command "& 'D:\my files\a.ps1'" """, [r"D:\my files\a.ps1"]),
    ("""bash -ec 'python "my tools/a.py"'""", ["my tools/a.py"]), ("""python "tools/O'Brien/a.py" """, ["tools/O'Brien/a.py"]),
    ("python -c \"open('a/b.py')\" gone.py", ["gone.py"]), ("cmd /v:on /c npx github:me/repo", []),
    ("uvx --from git+https://h.example/me/repo x && git pull git@h.example:me/repo.git && curl $CCX_TEST_URL/health", []),
    ("python tools/there.py --config=/none/a.toml --at=C:/none/b.toml", ["/none/a.toml", "C:/none/b.toml"]), (r"cd \\server\share && cd - && x", []), ("cd tools/.. && cd tools && python there.py", []),
    ('bash -c "/no/env tools/there.py"', ["/no/env"]), ('bash -lc "/no/env /none/a.py"', ["/no/env", "/none/a.py"]), ('bash -c "/no/b && /no/d.sh"', ["/no/b", "/no/d.sh"]),
    ("cd $CCX_TEST_TOOLS && python there.py", []), ("cd $CCX_TEST_TOOLS && python gone.py", ["gone.py"]), ("cd %NOT_SET% && python gone.py", []),
    (r"pushd \\server\share && python gone.py && python /none/a.py", ["/none/a.py"]), ("cd / && python opt/none.py", []),
    ("""cmd /c python -c "open('a/b.py')" """, []), ("python tools/there.py https://h.example/s?dir=/none/a --url=https://h.example/s?dir=/none/a", []),
    ("python ~nobody-of-this-name/a.py", ["~nobody-of-this-name/a.py"]), ("sync-all", []), ("", [])])
def test_the_files_a_command_names(tmp_path, monkeypatch, command, gone):
    monkeypatch.setenv("CCX_TEST_KEY", "s3/cret")
    monkeypatch.setenv("CCX_TEST_URL", "https://h.example/x")
    monkeypatch.setenv("CCX_TEST_TOOLS", str(tmp_path / "tools"))
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "there.py").write_text("", encoding="utf-8")
    assert restored.missing(command, tmp_path) == gone


@pytest.mark.parametrize("registry", ["[]", "{", '{"servers": []}', '{"servers": {"a": 1, "b": {"command": 1, "args": "x"}}}'])
def test_a_registry_that_does_not_read_ends_no_list(hub, registry):
    hub.mcp_registry.parent.mkdir(parents=True, exist_ok=True)
    hub.mcp_registry.write_text(registry, encoding="utf-8")
    assert restored._servers(hub) == []


def test_the_list_is_in_the_language_of_the_page_and_links_are_one_line(hub, capsys, tmp_path):
    settings.set_setting(hub, "ui.lang", "zh")
    settings.set_setting(hub, "run.max_usd", "9")
    linked = True
    for name in ("one", "two"):
        try:
            os.symlink(tmp_path, hub.skills / name, target_is_directory=True)
        except OSError:
            linked = False
    lay(hub, external_sync="python scripts/connect.py")
    pack = backup.make(hub, "test")["pack"]
    settings.set_setting(hub, "run.max_usd", "2")
    capsys.readouterr()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    said = capsys.readouterr().out.partition("还剩这些要你来做：")[2].strip().splitlines()
    assert len(said) >= 4 and all(re.search("[\u4e00-\u9fff]", x) and "{" not in x for x in said)
    assert [x for x in said if "skills/one" in x] == [x for x in said if "skills/two" in x] and any("skills/one" in x for x in said) == linked


def test_every_line_of_the_list_is_there_in_both_languages():
    from ccx.lang import table
    en, zh = ({k: v for k, v in table()[x].items() if k.startswith("back_")} for x in ("en", "zh"))
    assert en.keys() == zh.keys()
    holes = lambda words: {k: set(re.findall(r"{(\w+)}", v)) for k, v in words.items()}  # noqa: E731
    assert holes(en) == holes(zh)
    source = re.sub(r"\.get\([^)]*\)", "", Path(restored.__file__).read_text(encoding="utf-8"))
    assert not [k for k in en if f'"{k.removeprefix("back_").removeprefix("why_")}"' not in source and k != "back_head"]


@pytest.mark.skipif(os.name != "nt", reason="Windows adds the .exe itself")
def test_a_program_written_without_its_exe_is_there(hub, tmp_path):
    program = str(Path(sys.executable).with_suffix(""))
    hub.mcp_registry.parent.mkdir(parents=True, exist_ok=True)
    hub.mcp_registry.write_text(json.dumps({"servers": {"a": {"command": program}}}), encoding="utf-8")
    assert restored._servers(hub) == [] == restored.missing(f'"{program}" -V', tmp_path)
    assert restored.missing(f'cmd /c "{program} {sys.executable}"', tmp_path) == []


def test_notes_kept_outside_are_said_once(hub, capsys):
    lay(hub, snapshot="../notes/RULES.md", snapshot_mode="external")
    (hub.memory / "MEMORY.md").unlink()
    pack = backup.make(hub, "test")["pack"]
    (hub.state / "layout.toml").unlink()                # another computer
    capsys.readouterr()
    assert cli.main(["setup", "--restore", pack, "--yes"]) == 0
    assert ["layout.snapshot was" in x for x in capsys.readouterr().out.splitlines() if "RULES.md" in x or "snapshot`" in x] == [True]


@pytest.mark.parametrize("command, args, gone", [
    ("bash", ["-lc", "{here} --stdio"], ""), ("bash", ["-lc", "{here} /none/a.py b.py"], "/none/a.py"),
    ("cmd", ["/c", "{here} --stdio"], ""), ("cmd", ["/c", "D:/no files/a.exe"], "D:/no files/a.exe"), ("cmd", ["/c", "npx", "-y", "@a/b"], "")])
def test_a_server_that_a_shell_starts(hub, tmp_path, command, args, gone):
    (tmp_path / "run.py").write_text("", encoding="utf-8")
    args = [x.replace("{here}", (tmp_path / "run.py").as_posix()) for x in args]
    hub.mcp_registry.parent.mkdir(parents=True, exist_ok=True)
    hub.mcp_registry.write_text(json.dumps({"servers": {"a": {"command": command, "args": args}}}), encoding="utf-8")
    assert restored._servers(hub) == ([f"a ({gone})"] if gone else [])


def test_linked_skills_are_one_line_where_the_folder_was_elsewhere_too(hub):
    got = {"fill_in": [{"name": n, "why": "link"} for n in ("../mine/a", "../mine/b", "memory")], "yes_not_taken": [], "came": [],
           "unread": [], "aside": None, "elsewhere": [("layout.skills", "../mine")]}
    said = restored.left_for_you(hub, got, {})
    assert "memory was not in the backup" in said[0] and "../mine/a, ../mine/b" in said[1] and "mine" not in "".join(said[:1] + said[3:])
