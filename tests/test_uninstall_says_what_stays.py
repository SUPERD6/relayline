"""`ccx uninstall` deletes no records, and says so: what is still there, where, and how to be rid of it (ccx/leftover.py)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

from ccx import archive, cli, firstchange, howinstalled, leftover, selfcheck, stop, sync, synced
from ccx.config import Paths


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name, folder in {"HOME": "", "USERPROFILE": "", "CLAUDE_CONFIG_DIR": ".claude", "CODEX_HOME": ".codex",
                         "CODEX_SQLITE_HOME": ".codex", "DSH_HOME": ".dsh", "CCX_AGY_HOME": ".gemini", "CCX_HUB": ".ccx-hub"}.items():
        (home / folder).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(home / folder))
    monkeypatch.setenv("CCX_CONFIG", str(home / ".ccx" / "config.toml"))
    fakes = Path(__file__).parent / "fakes"
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(fakes / "fake_claude.py"))
    monkeypatch.setenv("CCX_CODEX_BIN", str(fakes / "fake_codex.py"))
    assert cli.main(["init"]) == 0
    return home


def hub(home: Path) -> Paths:
    return Paths(home / ".ccx-hub")


def job(p: Paths, cwd: Path, rid: str = "20261227-010101-aaaa") -> None:
    (p.runs / rid).mkdir(parents=True)
    with open(p.ledger, "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps({"run_id": rid, "cwd": str(cwd), "agent": "codex", "mode": "write"}) + "\n")


def said(home: Path, word: str) -> str:
    found = [x for x in leftover.left(hub(home)) if word in x]
    assert len(found) == 1, (word, leftover.left(hub(home)))
    return found[0]


def tree(top: Path) -> set[Path]:
    return {x for x in top.rglob("*") if x.suffix != ".lock"}


def test_uninstall_names_the_records_and_leaves_them(machine, capsys):
    p = hub(machine)
    job(p, machine)
    (machine / ".claude" / "settings.json").write_text('{"language": "en"}', encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    before = tree(p.hub)
    capsys.readouterr()
    assert cli.main(["uninstall"]) == 0
    out = capsys.readouterr().out
    assert "would stay" in out and str(p.hub) in out and "--apply" in out
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "is still there" in out and f"- {p.hub}: the record of 1 job " in out and "Delete the folder" in out
    assert before <= tree(p.hub)


def files(home: Path) -> dict[str, bytes]:
    """What is in the homes of the AI tools."""
    return {str(x.relative_to(home)): x.read_bytes() for d in (".claude", ".codex") for x in (home / d).rglob("*") if x.is_file()}


@pytest.mark.parametrize("later", (False, True))
def test_nothing_ccx_made_stays_beside_the_settings(machine, capsys, later):
    (machine / ".claude" / "settings.json").write_text('{"language": "en"}', encoding="utf-8")
    before = files(machine)
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    for x in (machine / ".claude").glob("*.ccx-backup-*") if later else ():                    # the uninstall then makes one of its own
        x.rename(x.with_name(x.name[:-8] + "20260101"))
    capsys.readouterr()
    assert cli.main(["uninstall"]) == 0
    assert "[dry-run] then remove the copies" in capsys.readouterr().out and len(files(machine)) > len(before)
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert files(machine) == before
    assert f"remove {machine / '.claude' / 'CLAUDE.md'}: nothing is in it now" in out and ".ccx-backup-" not in out.partition("is still there")[2]


def test_a_copy_that_says_more_stays_and_is_named(machine, capsys):
    """An older one with a setting that is gone since, one with the person's words in ccx's block, one that is not ccx's."""
    claude = machine / ".claude"
    (claude / "settings.json").write_text('{"language": "en"}', encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    rules = (claude / "CLAUDE.md").read_text(encoding="utf-8")
    kept = {"settings.json.ccx-backup-20260101": '{"language": "en", "model": "x"}', "settings.json.ccx-backup-mine": '{"language": "en"}',
            "CLAUDE.md.ccx-backup-20260101": rules.replace("<!-- ccx:end", "my own words\n<!-- ccx:end")}
    for name, text in kept.items():
        (claude / name).write_text(text, encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert {n: (claude / n).read_text(encoding="utf-8") for n in kept} == kept
    assert sorted(x.name for x in claude.glob("*.ccx-backup-*")) == sorted(kept)
    assert f"3 in {claude}" in said(machine, ".ccx-backup-")
    assert str(claude / "CLAUDE.md") in said(machine, "nothing is in these files")             # not sure whose it was: left


MINE = "echo my own"
PLACES = {"toml command": (".codex/config.toml", lambda t: t.replace("# <<<", f'[[hooks.UserPromptSubmit.hooks]]\ntype = "command"\ncommand = "{MINE}"\n# <<<')),
          "json command": (".claude/settings.json", lambda t: t.replace('"hooks": [\n', '"hooks": [\n{"type": "command", "command": "%s"},\n' % MINE, 1)),
          "json timeout": (".claude/settings.json", lambda t: t.replace('"timeout": 15', '"timeout": 99', 1)),
          "json twice": (".claude/settings.json", lambda t: '{"language": "fr", ' + t.lstrip()[1:]),
          "rules": (".claude/CLAUDE.md", lambda t: t.replace("<!-- ccx:end", "my own words\n<!-- ccx:end")),
          "antigravity": (".gemini/config/hooks.json", lambda t: t.replace('"timeout": 10', '"timeout": 99'))}


@pytest.mark.parametrize("same_day", (True, False))
@pytest.mark.parametrize("place", PLACES)
def test_what_the_person_wrote_in_ccx_s_part_is_in_a_copy(machine, place, same_day):
    """The uninstall takes the whole part out of the file, so a copy is the only place that has it. ccx makes one copy a day."""
    name, edit = PLACES[place]
    with_antigravity(machine)
    f = machine / name
    f.parent.mkdir(exist_ok=True)
    f.write_text({".json": '{"language": "en"}', ".toml": "x = 1\n", ".md": "# mine\n"}[f.suffix], encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    text = f.read_text(encoding="utf-8")
    old = f.with_name(f"{f.name}.ccx-backup-20260101")
    old.write_text(text, encoding="utf-8")
    if not same_day:
        [x.unlink() for x in f.parent.glob(f.name + ".ccx-backup-*") if x != old]
    f.write_text(edit(text), encoding="utf-8")
    assert edit(text) != text
    assert cli.main(["uninstall", "--apply"]) == 0
    assert [x.read_text(encoding="utf-8") for x in f.parent.glob(f.name + ".ccx-backup-*")] == [edit(text)]
    assert str(f.parent) in said(machine, ".ccx-backup-")
    assert cli.main(["uninstall", "--apply"]) == 0                                             # once more: it stays
    assert [x.read_text(encoding="utf-8") for x in f.parent.glob(f.name + ".ccx-backup-*")] == [edit(text)]


def test_a_comment_between_ccx_s_hooks_stays_in_the_file(machine):
    f = machine / ".codex" / "config.toml"
    assert cli.main(["sync", "--apply", "--only", "hooks"]) == 0
    f.write_text(f.read_text(encoding="utf-8").replace("# <<<", "# my own words\n# <<<"), encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert f.read_text(encoding="utf-8").strip() == "# my own words" and not list(f.parent.glob("*.ccx-backup-*"))


@pytest.mark.parametrize("edit", ("none", "comment", "setting", "strange", "env", "args"))
def test_what_was_added_to_a_server_of_ccx_s_is_in_a_copy(machine, edit, tmp_path, capsys):
    """Its own command takes the whole table away, before anything else is changed."""
    (tmp_path / "code").mkdir()
    f = machine / ".codex" / "config.toml"
    f.write_text("x = 1\n", encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "hooks"]) == 0
    assert cli.main(["mcp", "add", "--project", str(tmp_path / "code"), "--only", "codex", "--apply"]) == 0
    text = f.read_text(encoding="utf-8")
    more = {"comment": " # my own words", "setting": "\nstartup_timeout_sec = 77"}.get(edit, "")
    text = re.sub(r"(\[mcp_servers\.ccx[^\]]*\]\ncommand = .*)", lambda m: m[0] + more, text)
    if edit == "strange":                                                                      # a line end for some, not for others
        text = text.replace("timeout = 15", "timeout = 15 # my own\u2028# words")
    if edit == "env":
        text = re.sub(r"(\[mcp_servers\.ccx[^\]]*\]\n(?:.+\n)*)", lambda m: m[0] + 'env = { HTTPS_PROXY = "http://mine" }\n', text)
    if edit == "args":
        text = re.sub(r"(\nargs = \[.*)\]", lambda m: m[1] + ', "--rules-ok"]', text)
    assert (text == f.read_text(encoding="utf-8")) is (edit == "none")
    f.write_text(text, encoding="utf-8", newline="")
    capsys.readouterr()
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert {"env": "goes with it: HTTPS_PROXY", "args": "goes with it: --rules-ok", "setting": "goes with it: startup_timeout_sec"}.get(edit, "") in out
    assert "mcp_servers" not in f.read_text(encoding="utf-8") and "x = 1" in f.read_text(encoding="utf-8")
    kept = [x.read_text(encoding="utf-8") for x in f.parent.glob("*.ccx-backup-*")]
    assert kept == ([] if edit == "none" else [text])


def test_conversations_ccx_put_aside_are_named(machine, capsys):
    at, kept = machine / ".claude" / "ccx-archive" / "-code", machine / ".claude" / "projects" / "-code" / "a.jsonl.x1_abcde.bak"
    assert archive.shelf() == at.parent and not [x for x in leftover.left(hub(machine)) if "ccx-archive" in x]
    at.mkdir(parents=True)
    (at / "a.jsonl").write_text("{}", encoding="utf-8")
    kept.parent.mkdir(parents=True)
    kept.write_text("{}", encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out.partition("is still there")[2]
    assert (at / "a.jsonl").is_file() and kept.is_file() and str(kept) in out
    assert f"- {at.parent}: 1 conversation of jobs" in out and str(machine / ".claude" / "projects") in out
    assert out.index(str(at.parent)) < out.index("the record of ")                             # its way back needs the hub
    (at / "a.jsonl").unlink()
    kept.unlink()
    for when in ("old", "20261231"):
        (kept.parent / f"mine.jsonl.{when}.bak").write_text("", encoding="utf-8")
    assert cli.main(["uninstall"]) == 0
    out = capsys.readouterr().out
    assert at.is_dir() and f"remove {at.parent}: " in out and "onversations of jobs" not in out and "mine.jsonl" not in out
    (at / "x").write_text("", encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert str(at / "x") in said(machine, "no conversations any more") and f"remove {at.parent}: " not in capsys.readouterr().out
    (at / "x").rename(at / "a.jsonl.x1_abcde.bak")
    assert "may say more" in said(machine, "a.jsonl.x1_abcde.bak")
    (at / "a.jsonl.x1_abcde.bak").unlink()
    assert cli.main(["uninstall", "--apply"]) == 0
    assert not at.parent.exists() and "conversations of jobs" not in capsys.readouterr().out


def test_a_shelf_that_cannot_be_looked_at_is_not_called_empty(machine, monkeypatch, capsys):
    (archive.shelf() / "-code").mkdir(parents=True)
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda at=".": (_ for _ in ()).throw(PermissionError(13, "no")) if str(at).endswith("-code") else real(at))
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert f"{archive.shelf()}: conversations" in out and f"remove {archive.shelf()}" not in out


def test_what_ccx_keeps_beside_the_deepseek_app_is_named(machine, monkeypatch):
    f = machine / ".dsh" / "storages" / "workspace.json"
    f.parent.mkdir()
    f.write_text('{"global": {"archivedSessionIds": []}}', encoding="utf-8")
    for app, name in (("closed", "workspace.json.ccx-backup"), ("open", "workspace.json.ccx-pending.json")):
        monkeypatch.setenv("CCX_DSH_DESKTOP", app)
        assert not [x for x in leftover.left(hub(machine)) if name in x]
        assert archive.dsh_mark(app, True)[0]
        assert said(machine, name).startswith(f"{f.with_name(name)}: ")
    now = f.read_bytes()
    monkeypatch.setenv("CCX_DSH_DESKTOP", "closed")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert f.read_bytes() == now


def test_no_copies_stay_when_one_could_not_be_made(machine, monkeypatch):
    (machine / ".claude" / "settings.json").write_text('{"language": "en"}', encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    [x.unlink() for d in (".claude", ".codex") for x in (machine / d).glob("*.ccx-backup-*")]
    before, real = files(machine), synced.shutil.copy2

    def full(a, b):
        real(a, b)
        if Path(a).name == "config.toml":
            raise OSError(28, "no space left")
    monkeypatch.setattr(synced.shutil, "copy2", full)
    with pytest.raises(OSError):
        sync.uninstall(hub(machine), True)
    assert files(machine) == before


def test_settings_ccx_cannot_read_are_left_with_nothing_beside_them(machine):
    f = machine / ".claude" / "settings.json"
    f.write_text('{"language": "en"} // mine', encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert files(machine) == {str(Path(".claude", "settings.json")): b'{"language": "en"} // mine'}


def test_a_copy_that_cannot_be_read_stops_nothing(machine, monkeypatch, capsys):
    f = machine / ".claude" / "CLAUDE.md"
    f.write_bytes(b"# mine\n")
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    bad, real = next(f.parent.glob("CLAUDE.md.ccx-backup-*")), Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError(13, "no")) if self == bad else real(self))
    assert cli.main(["uninstall"]) == 0 and cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert f.read_bytes() == b"# mine\n" and bad.exists() and "is still there" in out
    assert list(f.parent.glob("*.ccx-backup-*")) == [bad] and str(f.parent) in said(machine, ".ccx-backup-")


def test_rules_written_where_ccx_s_block_lost_its_end_are_in_a_copy(machine):
    f = machine / ".claude" / "CLAUDE.md"
    f.write_text("# mine\n", encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory"]) == 0
    f.write_text(f.read_text(encoding="utf-8").replace("<!-- ccx:end memory -->", "my own rule"), encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "memory"]) == 0
    assert cli.main(["uninstall", "--apply"]) == 0
    assert any("my own rule" in x.read_text(encoding="utf-8") for x in f.parent.glob("CLAUDE.md*"))


def test_servers_ccx_added_keep_no_copy(machine):
    f = machine / ".codex" / "config.toml"
    f.write_text("x = 1\n", encoding="utf-8")
    assert cli.main(["sync", "--apply", "--only", "hooks"]) == 0
    server = {"command": "node", "args": ["a"]}
    synced.note(hub(machine), "mcp", "codex", "rea", value=synced.mark(server))
    copies = [f.with_name(f"{f.name}.ccx-backup-2026010{n}") for n in (1, 2)]
    for copy, word in zip(copies, ("node", "mine")):
        copy.write_text(f'x = 1\n[mcp_servers.rea]\ncommand = "{word}"\nargs = ["a"]\n', encoding="utf-8")
    assert cli.main(["uninstall", "--apply"]) == 0
    assert list(f.parent.glob("*.ccx-backup-*")) == copies[1:]


def with_antigravity(home: Path) -> None:
    (hub(home).state / "settings.toml").write_text("[hooks]\nantigravity_start = true\n", encoding="utf-8")


def test_settings_that_grew_since_leave_no_copies(machine):
    """Codex notes the folders it trusts, the person adds a setting, the shared memory changes: the old copies say less, not more."""
    with_antigravity(machine)
    settings, toml = machine / ".claude" / "settings.json", machine / ".codex" / "config.toml"
    settings.write_text('{"permissions": {"allow": ["Read"]}}', encoding="utf-8")
    toml.write_bytes(b'# mine\r\nmodel = "x"\r\n')
    for day in ("20260101", "20260102", "20260103"):
        hub(machine).memory_index.write_text(f"# Shared memory\n- a fact of {day}\n", encoding="utf-8")
        assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["permissions"]["allow"].append(day)
        settings.write_text(json.dumps({"new": 1, **data, day: True}), encoding="utf-8")
        new, end = f'\r\n[projects."/{day}"]\r\ntrust_level = "trusted"\r\n', sync.TOML_END.encode()      # where Codex puts it
        toml.write_bytes(toml.read_bytes().replace(end, new.encode() + end))
        for x in [x for d in (".claude", ".codex", ".gemini") for x in (machine / d).rglob("*.ccx-backup-*") if x.name[-8:] > "20260103"]:
            x.rename(x.with_name(x.name[:-8] + day))
    assert len(list((machine / ".codex").glob("*.ccx-backup-*"))) >= 3
    assert cli.main(["uninstall", "--apply"]) == 0
    assert set(files(machine)) == {str(Path(".claude", "settings.json")), str(Path(".codex", "config.toml"))}
    assert not [x for x in leftover.left(hub(machine)) if ".ccx-backup-" in x]
    assert "a fact" not in toml.read_text(encoding="utf-8") and "20260103" in toml.read_text(encoding="utf-8")


@pytest.mark.parametrize("name, was, now, held", [
    ("a.md", "one\n\ntwo \n", "zero\r\none\r\nmid\r\ntwo\r\n", True), ("a.md", "two\none\n", "one\ntwo\n", False),
    ("a.toml", "[a]\nx = 1\n", "[a]\n[b]\nx = 1\n", False), ("a.toml", "x = 1 # why\n", "x = 1\n", False),
    ("a.toml", "x = 1\n", "y = 2\nx = 1\n", True), ("a.toml", "x = [1\n", "x = [1\n", False),
    ("a.json", '{"a": 1}', '{"a": true}', False), ("a.json", '{"a": [1, 3]}', '{"a": [1, 2, 3]}', True),
    ("a.json", '{"a": [{"b": 1}]}', '{"a": [{"b": 1, "c": 2}]}', False), ("a.json", '{"a": 1, "a": 2}', '{"a": 2}', False),
    ("a.json", "", "{}", True), ("a.json", '{"hooks": {}}', "{}", True)])
def test_what_a_copy_says_is_in_the_file_still(name, was, now, held):
    assert synced._holds(Path(name), now.encode(), was.encode(), {"mcp": {}, "parts": {}}) is held


def test_links_are_not_followed_and_their_folder_goes(machine, tmp_path):
    """The settings a link, as with dotfiles: what it leads to keeps its copies where they are. ccx's skill links, then their folder."""
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text("{}", encoding="utf-8")
    try:
        (machine / ".claude" / "settings.json").symlink_to(real)
    except OSError:
        pytest.skip("no links here")
    assert cli.main(["sync", "--apply", "--only", "hooks"]) == 0
    copy = machine / ".claude" / "settings.json.ccx-backup-20260101"
    copy.symlink_to(real)
    (machine / ".gemini" / "skills").mkdir()                                                   # empty, and not made by ccx
    (hub(machine).skills / "x").mkdir(parents=True)
    for folder in (".claude", ".codex", ".gemini"):
        sync.link_noted(hub(machine), hub(machine).skills / "x", machine / folder / "skills" / "x")
    (machine / ".codex" / "skills" / "mine").mkdir()
    assert cli.main(["uninstall", "--apply"]) == 0
    assert copy.is_symlink() and (machine / ".claude" / "settings.json").is_symlink() and real.read_text(encoding="utf-8").strip() == "{}"
    assert not (machine / ".claude" / "skills").exists()
    assert [x.name for x in (machine / ".codex" / "skills").iterdir()] == ["mine"] and not list((machine / ".gemini" / "skills").iterdir())


def test_an_empty_file_from_before_ccx_stays(machine):
    (machine / ".claude" / "CLAUDE.md").write_bytes(b"")
    assert cli.main(["sync", "--apply", "--only", "memory"]) == 0
    assert cli.main(["uninstall", "--apply"]) == 0
    assert files(machine) == {str(Path(".claude", "CLAUDE.md")): b""}


def test_a_copy_that_cannot_be_deleted_fails_nothing(machine, monkeypatch, capsys):
    assert cli.main(["sync", "--apply", "--only", "memory,hooks"]) == 0
    real = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(PermissionError(13, "in use", str(self)))
                        if ".ccx-backup-" in self.name else real(self, missing_ok=missing_ok))
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "WARN what ccx left beside" in out and "copies ccx made of your settings" in out and "To put it back" in out


def typed(home: Path) -> str:
    return said(home, "in one command").partition("with the AI tools first): ")[2]


def test_the_one_command_takes_the_records_and_nothing_a_link_leads_to(machine, tmp_path):
    p, mine = hub(machine), tmp_path / "my skill"
    job(p, machine)
    f = config(machine, f"hub = {json.dumps(str(p.hub))}\n")
    mine.mkdir()
    (mine / "SKILL.md").write_text("mine", encoding="utf-8")
    p.skills.mkdir(exist_ok=True)
    sync._link(mine, p.skills / "mine")
    shell = ["powershell", "-NoProfile", "-Command"] if sys.platform == "win32" else ["sh", "-c"]
    r = subprocess.run([*shell, typed(machine)], capture_output=True, text=True)
    assert not p.hub.exists() and not f.exists() and (mine / "SKILL.md").read_text(encoding="utf-8") == "mine", r.stdout + r.stderr


def test_the_file_that_names_the_hub_stays_when_the_hub_could_not_go(machine):
    p = hub(machine)
    f = config(machine, f"hub = {json.dumps(str(p.hub))}\n")
    line = typed(machine).replace("rm -rf", "false").replace("rmdir", "rem rmdir")
    shell = ["powershell", "-NoProfile", "-Command"] if sys.platform == "win32" else ["sh", "-c"]
    subprocess.run([*shell, line], capture_output=True)
    assert p.hub.is_dir() and f.exists()


def test_no_one_command_where_it_would_take_more(machine, monkeypatch):
    p = hub(machine)
    assert ".ccx-hub" in typed(machine) and "config.toml" not in typed(machine)                # no such file here
    config(machine, f"hub = {json.dumps(str(machine / 'other'))}\n")
    assert "config.toml" not in typed(machine)                                                 # it names another hub
    (p.skills / "mine").mkdir(parents=True)
    assert not [x for x in leftover.left(p) if "in one command" in x]
    (p.skills / "mine").rmdir()
    real = Path.iterdir
    with monkeypatch.context() as m:
        m.setattr(Path, "iterdir", lambda self: (_ for _ in ()).throw(PermissionError(13, "no")) if self.name == "skills" else real(self))
        assert str(p.skills) in said(machine, "take out what you want to keep") and not [x for x in leftover.left(p) if "in one command" in x]
    (p.hub / "mcp" / "my-server.py").write_text("", encoding="utf-8")
    assert "my-server.py" in said(machine, "take out what you want to keep") and not [x for x in leftover.left(p) if "in one command" in x]
    (p.hub / "mcp" / "my-server.py").unlink()
    (p.memory / "my-notes.md").write_text("", encoding="utf-8")
    assert "my-notes.md" in said(machine, "take out what you want to keep") and not [x for x in leftover.left(p) if "in one command" in x]
    (p.memory / "my-notes.md").unlink()
    (p.hub / ".DS_Store").write_text("", encoding="utf-8")
    assert typed(machine)
    (p.hub / "my-notes").mkdir()
    assert not [x for x in leftover.left(p) if "in one command" in x]
    monkeypatch.setattr(sys, "platform", "win32")
    for name in ("a%PATH%", "a$b", "a;b", "a'b", "a\u2019b", "a&b", "a`b"):
        assert not list(leftover._in_one_command(PureWindowsPath("C:/Users") / name, None)), name
    assert 'if (Test-Path "H") { cmd /c rmdir /s /q "H"; if (-not (Test-Path "H")) { del "C:\\x" } }'.replace("H", "C:\\Users\\王 a\\.ccx-hub") in next(
        leftover._in_one_command(PureWindowsPath("C:/Users/王 a/.ccx-hub"), PureWindowsPath("C:/x")))
    monkeypatch.setattr(sys, "platform", "linux")
    assert "'/x/a b'" in next(leftover._in_one_command(Path("/x/a b"), None)).replace("\\", "/")


def test_a_hub_with_more_in_it_is_not_to_be_deleted_whole(machine):
    p = hub(machine)
    (p.hub / "my-notes").mkdir()
    line = said(machine, "the record of")
    assert line.startswith(f"{p.state}: ") and "my-notes" in line and "do not delete that one whole" in line


def test_a_hub_other_tools_use_is_not_to_be_deleted_whole(machine):
    p = hub(machine)
    (p.state / "layout.toml").write_text('[layout]\nexternal_sync = "my-sync"\n', encoding="utf-8")
    assert "do not delete that one whole" in said(machine, "the record of")
    (p.state / "layout.toml").write_text("[layout\n", encoding="utf-8")                    # nobody knows: the careful words
    assert "do not delete that one whole" in said(machine, "the record of")


def test_skills_of_the_person_s_own_are_taken_out_first(machine):
    assert "take out" not in said(machine, "the record of")
    aside = hub(machine).state / "skill-backups"
    (aside / "mine-20260101000000").mkdir(parents=True)
    assert f"are in {aside}: take out what you want to keep" in said(machine, "the record of")


def test_a_skill_the_person_wrote_in_the_hub_is_theirs(machine):
    p = hub(machine)
    (p.skills / "mine").mkdir(parents=True)
    (p.hub / "modules" / "m").mkdir(parents=True)
    line = said(machine, "the record of")
    assert str(p.skills / "mine") in line and str(p.hub / "modules") in line and "take out what you want to keep" in line


def test_a_hub_that_cannot_be_listed_is_not_to_be_deleted_whole(machine, monkeypatch):
    p, real = hub(machine), Path.iterdir

    def iterdir(self):
        if self in (p.hub, p.runs):
            raise PermissionError(13, "no", str(self))
        return real(self)
    monkeypatch.setattr(Path, "iterdir", iterdir)
    line = said(machine, "the record of")
    assert "the record of every job" in line and "do not delete that one whole" in line


def config(home: Path, text: str) -> Path:
    f = home / ".ccx" / "config.toml"
    f.parent.mkdir(exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


@pytest.mark.parametrize("old", (True, False))
def test_a_hub_on_a_drive_that_is_not_there(machine, monkeypatch, capsys, old):
    """ccx then goes on with the default folder: that one is not the person's hub, whatever is in it."""
    monkeypatch.delenv("CCX_HUB")
    away = machine / "usb" / "hub"
    f = config(machine, f"hub = {json.dumps(str(away))}\n")
    if not old:
        (machine / ".ccx-hub").rename(machine / "elsewhere")
    capsys.readouterr()
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out.partition("is still there")[2]
    assert f"- {away}: your hub" in out and f"Keep {f} until you have looked" in out and "Delete it when" not in out
    assert (f"- {machine / '.ccx-hub'}: another folder of this kind" in out) == old and "Delete the folder" not in out


@pytest.mark.parametrize("text", ('hub = "C:\\Users"\n', "hub = 5\n"))
def test_a_file_that_does_not_say_which_hub(machine, monkeypatch, capsys, text):
    monkeypatch.delenv("CCX_HUB")
    f = config(machine, text)
    capsys.readouterr()
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out.partition("is still there")[2]
    assert "not the one meant" not in out and "- 5" not in out and str(machine / ".ccx-hub") in out
    assert "5" in text or f"{f} says where it is, and ccx cannot read that file" in out and "it may be that hub" in out


def test_the_hub_of_the_variable_is_away(machine, monkeypatch, capsys):
    monkeypatch.setenv("CCX_HUB", str(machine / "usb"))
    capsys.readouterr()
    assert cli.main(["uninstall", "--apply"]) == 0
    assert f"- {machine / 'usb'}: the hub that CCX_HUB names" in capsys.readouterr().out
    f = config(machine, f"hub = {json.dumps(str(machine / 'usb'))}\n")
    assert [x for x in leftover.left(Paths(machine / "usb")) if x.startswith(f"{f}: keep it until you have looked")]
    config(machine, "hub = [\n")
    assert "look in it before you delete it" in said(machine, "config.toml")


def test_one_hub_by_two_names_is_one(machine, tmp_path):
    try:
        (tmp_path / "link").symlink_to(machine / ".ccx-hub", target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    config(machine, f"hub = {json.dumps(str(tmp_path / 'link'))}\n")
    assert said(machine, "says where your hub is").startswith(str(machine / ".ccx" / "config.toml"))


def test_projects_that_cannot_be_read_are_said_to_be_missing(machine):
    p = hub(machine)
    assert not [x for x in leftover.left(p) if "cannot name now" in x]
    p.ledger.unlink(missing_ok=True)
    p.ledger.mkdir(parents=True)
    assert said(machine, "cannot name now")


def test_a_damaged_record_hides_nothing_else(machine, tmp_path):
    p = hub(machine)
    (tmp_path / "code" / ".ccx").mkdir(parents=True)
    job(p, tmp_path / "code")
    with open(p.ledger, "a", encoding="utf-8", newline="") as f:
        f.write('{"run_id": "x", "cwd": ["x"]}\n')
    firstchange.agree(tmp_path / "code", hub=p.hub)
    (p.state / "may-change" / "bad.json").write_text('{"folder": ["x"]}', encoding="utf-8")
    (p.state / "may-change" / "deep.json").write_text("[" * 200_000, encoding="utf-8")
    assert str(tmp_path / "code" / ".ccx") in said(machine, "in the projects ccx knows of")


def test_branches_are_named_also_when_the_working_copy_is_gone(machine, tmp_path):
    p, code = hub(machine), tmp_path / "code"
    git = ["git", "-C", str(code), "-c", "user.name=x", "-c", "user.email=x@example.com"]
    code.mkdir()
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    job(p, code)
    assert not [x for x in leftover.left(p) if "ccx/*" in x]
    subprocess.run([*git, "branch", "ccx/r1"], check=True)
    assert said(machine, "ccx/*").endswith(f": {code}")
    subprocess.run([*git, "pack-refs", "--all"], check=True)
    assert said(machine, "ccx/*").endswith(f": {code}") and "Look first" in said(machine, "ccx/*")
    subprocess.run([*git, "worktree", "add", "-q", str(tmp_path / "linked")], check=True)
    p.ledger.unlink()
    job(p, tmp_path / "linked", "20261227-010102-bbbb")
    assert str(tmp_path / "linked") in said(machine, "ccx/*")                             # its `.git` is a file


def test_the_file_that_names_another_hub_says_so(machine):
    other = machine / "other"
    other.mkdir()
    config(machine, f"hub = {json.dumps(str(other))}\n")
    assert f"names another hub, {other}" in said(machine, "config.toml")
    config(machine, f"hub = {json.dumps(str(machine / '.ccx-hub'))}\n")
    assert said(machine, "says where your hub is").startswith(str(machine / ".ccx" / "config.toml"))


def test_what_cannot_be_looked_at_fails_nothing(machine, monkeypatch, capsys):
    monkeypatch.setattr(leftover, "tool_files", lambda: (_ for _ in ()).throw(TypeError("x")))
    assert cli.main(["uninstall", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "- there may be more" in out and "- the program" in out and "To put it back" in out


def test_a_name_no_terminal_can_print(machine, monkeypatch):
    monkeypatch.setattr(leftover, "_projects", lambda p: ["at caf\udce9\x1b[2J"])
    line = said(machine, "at caf")
    assert line.isprintable() and line.encode("utf-8")


def test_projects_are_named_with_their_working_copies(machine, tmp_path):
    p, code = hub(machine), tmp_path / "code"
    for name in ("one", "two", "three"):
        (code / name / "src").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(code / name)], check=True)
    (code / "one" / ".ccx").mkdir()
    (code / "two" / ".ccx" / "worktrees" / "r1").mkdir(parents=True)
    (code / ".ccx-worktrees" / "one" / "r2").mkdir(parents=True)
    (machine / ".ccx").mkdir(exist_ok=True)
    (code / "four" / ".ccx").mkdir(parents=True)
    firstchange.agree(code / "four", hub=p.hub)
    job(p, code / "one" / "src")
    job(p, code / "two", "20261227-010102-bbbb")
    job(p, code / "three", "20261227-010103-cccc")
    job(p, code / "gone", "20261227-010104-dddd")
    job(p, machine, "20261227-010105-eeee")
    notes, copies = said(machine, "in the projects ccx knows of"), said(machine, "separate working copies")
    assert notes.endswith(f": {code / 'four' / '.ccx'}, {code / 'one' / '.ccx'}, {code / 'two' / '.ccx'}")
    assert "working copies are in some of them" in notes
    assert leftover.left(p).index(copies) < leftover.left(p).index(notes)                  # look there before the folder around it goes
    assert copies.endswith(f": {code / '.ccx-worktrees' / 'one'}, {code / 'two' / '.ccx' / 'worktrees'}")


@pytest.mark.parametrize("note, how", [("pipx_metadata.json", "pipx uninstall relayline"), ("uv-receipt.toml", "uv tool uninstall relayline"),
                                       (None, "python -m pip uninstall relayline")])
def test_the_program_last_by_what_installed_it(machine, monkeypatch, tmp_path, note, how):
    env = tmp_path / "relayline"
    env.mkdir()
    if note:
        (env / note).write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: tmp_path / "site-packages" / "ccx" / f"_{name}")
    last = leftover.left(hub(machine))[-1]
    assert last.startswith(f"the program: {how}") and "which stays" not in last


def test_what_starts_a_program_in_an_environment_of_its_own(machine, monkeypatch, tmp_path):
    """docs/install.md, "No pipx?": a link the person made themselves would lead nowhere once the environment is gone."""
    env, hers, other = tmp_path / "relayline", tmp_path / "hers", tmp_path / "other"
    inside, usual = env / ("Scripts" if sys.platform == "win32" else "bin"), machine / ".local" / "bin"
    name, line = ("ccx.cmd", '"{}" %*') if sys.platform == "win32" else ("ccx", '#!/bin/sh\nexec "{}" "$@"\n')
    for folder, starts in ((inside, sys.executable), (hers, inside / name), (other, tmp_path / "relayline2" / name)):
        folder.mkdir(parents=True)
        (folder / name).write_text(line.format(starts), encoding="utf-8")
        (folder / name).chmod(0o755)
    usual.mkdir(parents=True)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (inside, other, hers))))
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: env / "site-packages" / "ccx" / f"_{name}")
    last = leftover.left(hub(machine))[-1]
    assert "pip uninstall relayline" in last                                    # on Windows the ending is found as .CMD
    assert os.path.normcase(last).endswith(os.path.normcase(f"what starts it, which works no longer then: {hers / name}"))
    home = "%USERPROFILE%" if sys.platform == "win32" else "$HOME"
    (other / name).write_text(line.format(Path(home) / "env" / name), encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(machine / "env"))
    assert os.path.normcase(leftover.left(hub(machine))[-1]).endswith(os.path.normcase(f"then: {other / name}"))
    monkeypatch.setattr(sys, "prefix", str(env))
    if sys.platform != "win32":
        (usual / name).symlink_to(inside / name)                        # also when this terminal does not look there
        assert leftover.left(hub(machine))[-1].endswith(f"then: {hers / name}, {usual / name}")
        (env / "pipx_metadata.json").write_text("", encoding="utf-8")
        assert "what starts it" not in leftover.left(hub(machine))[-1]                     # pipx takes its own link away


def test_the_program_from_a_clone(machine, monkeypatch, tmp_path):
    def missing(name):
        raise howinstalled.PackageNotFoundError(name)
    (tmp_path / "clone").mkdir()
    (tmp_path / "clone" / "ccx.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: tmp_path / "clone" / name)
    monkeypatch.setattr(howinstalled, "version", missing)
    start = tmp_path / "ccx"
    monkeypatch.setattr(leftover, "which", lambda name, **_: str(start))
    start.write_text("a program of somebody else with that name", encoding="utf-8")
    last = leftover.left(hub(machine))[-1]
    assert str(tmp_path / "clone") in last and "nothing is installed" in last and str(start) not in last
    start.write_text(f'exec python "{tmp_path / "clone2" / "ccx.py"}"', encoding="utf-8")
    assert str(start) not in leftover.left(hub(machine))[-1]
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "env"))                       # an environment ccx is not installed in
    start.write_text(f'exec "{tmp_path / "env" / "python"}" "{tmp_path / "clone2" / "ccx.py"}"', encoding="utf-8")
    assert str(start) not in leftover.left(hub(machine))[-1]
    start.write_text(f'exec python "{tmp_path / "clone" / "ccx.py"}"', encoding="utf-8")
    assert leftover.left(hub(machine))[-1].endswith(f"what starts it: {start}")
    monkeypatch.setattr(howinstalled, "version", lambda name: "1")
    last = leftover.left(hub(machine))[-1]
    assert "pip uninstall relayline" in last and f"{tmp_path / 'clone'}, which stays" in last


def test_run_from_the_plugin_s_copy(machine, monkeypatch):
    copy = machine / ".claude" / "plugins" / "cache" / "relayline" / "relayline" / "1"
    copy.mkdir(parents=True)
    (copy / "ccx.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: copy / name)
    last = leftover.left(hub(machine))[-1]
    assert "the plugin's" in last and str(copy) not in last


def test_the_plugin_brings_a_ccx_of_its_own(machine):
    (machine / ".claude" / "settings.json").write_text('{"enabledPlugins": {"relayline@relayline": true}}', encoding="utf-8")
    (machine / ".codex" / "config.toml").write_text('[plugins."relayline@relayline"]\nenabled = true\n', encoding="utf-8")
    assert "claude plugin remove relayline@relayline" in said(machine, "the plugin in claude")
    assert "codex plugin remove relayline@relayline" in said(machine, "the plugin in codex")
    (machine / ".claude" / "settings.json").write_text('{"enabledPlugins": {"relayline@relayline": false}}', encoding="utf-8")
    assert said(machine, "the plugin in claude")                                           # switched off, it is still there


def test_what_is_still_at_work_comes_first(machine, capsys, monkeypatch):
    p = hub(machine)
    job(p, machine)
    job(p, machine, "20261227-010101-bbbb")
    for rid, pid in {"20261227-010101-aaaa": os.getpid(), "20261227-010101-bbbb": None}.items():          # the second one's ccx is gone
        (p.runs / rid / "run.json").write_text(json.dumps({"run_id": rid, "state": "running", "ccx_pid": pid}), encoding="utf-8")
    first = leftover.left(p)[0]
    assert first.startswith("at work now: 20261227-010101-aaaa. ") and "ccx stop" in first
    monkeypatch.setattr(stop, "queue_runners", lambda p: {"q-1": machine})
    assert f"q-1 in {machine}" in leftover.left(p)[1]
    monkeypatch.setattr(selfcheck, "ended", lambda p, wait, tell: False)
    assert cli.main(["uninstall", "--apply"]) == 0
    assert "- ccx still looks whether" in capsys.readouterr().out


def test_waits_for_the_look_at_the_tools(machine, monkeypatch):
    """It writes in the hub and runs this ccx: the command that deletes the records failed half way while it was at work."""
    p = hub(machine)
    assert selfcheck.ended(p, 0)                                                               # never ran
    monkeypatch.setattr(selfcheck, "AT_LOCK_S", 600)                                           # a slow machine
    lock, stamp, out = (p.state / f"cli-check.{x}" for x in ("lock", "stamp", "json"))
    stamp.write_text("1", encoding="utf-8")
    holder = subprocess.Popen([sys.executable, "-c", "import sys, time; from pathlib import Path; from ccx import oslock\n"
                               "time.sleep(0.5)\nwith oslock.hold(Path(sys.argv[1]), 5, 'x'):\n    print('held', flush=True); sys.stdin.read()\n"
                               "    Path(sys.argv[2]).write_text('{}')", str(lock), str(out)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, cwd=Path(__file__).parent.parent)
    try:
        assert not selfcheck.ended(p, 4)                                                       # also before it is at its lock
        assert holder.stdout.readline().strip() == "held"
        holder.stdin.close()
        assert selfcheck.ended(p, 60) and out.exists()
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
