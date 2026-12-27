"""`ccx uninstall` deletes no records, and says so: what is still there, where, and how to be rid of it (ccx/leftover.py)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import cli, howinstalled, leftover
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
    assert f"2 in {machine / '.claude'}" in said(machine, ".ccx-backup-")
    empty = said(machine, "nothing is in these files")
    assert str(machine / ".claude" / "CLAUDE.md") in empty and "settings.json" not in empty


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
    assert f"are in {aside}: take out what you want first" in said(machine, "the record of")


def test_a_hub_that_is_not_there_now(machine, monkeypatch):
    away = machine / "usb" / "hub"
    f = machine / ".ccx" / "config.toml"
    f.parent.mkdir()
    f.write_text(f"hub = {json.dumps(str(away))}\n", encoding="utf-8")
    lines = leftover.left(Paths(away))
    assert lines[0].startswith(f"{away}: ") and "not there now" in lines[0] and lines[1].startswith(f"{f}: ")


def test_projects_are_named_with_their_working_copies(machine, tmp_path):
    p, code = hub(machine), tmp_path / "code"
    for name in ("one", "two", "three"):
        (code / name / "src").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(code / name)], check=True)
    (code / "one" / ".ccx").mkdir()
    (code / "two" / ".ccx" / "worktrees" / "r1").mkdir(parents=True)
    (code / ".ccx-worktrees" / "one" / "r2").mkdir(parents=True)
    (machine / ".ccx").mkdir(exist_ok=True)
    job(p, code / "one" / "src")
    job(p, code / "two", "20261227-010102-bbbb")
    job(p, code / "three", "20261227-010103-cccc")
    job(p, code / "gone", "20261227-010104-dddd")
    job(p, machine, "20261227-010105-eeee")
    notes, copies = said(machine, "in your projects"), said(machine, "separate working copies")
    assert notes.endswith(f": {code / 'one' / '.ccx'}, {code / 'two' / '.ccx'}")
    assert copies.endswith(f": {code / '.ccx-worktrees' / 'one'}, {code / 'two' / '.ccx' / 'worktrees'}")


@pytest.mark.parametrize("note, how", [("pipx_metadata.json", "pipx uninstall relayline"), ("uv-receipt.toml", "uv tool uninstall relayline"),
                                       (None, "python -m pip uninstall relayline")])
def test_the_program_last_by_what_installed_it(machine, monkeypatch, tmp_path, note, how):
    env = tmp_path / "env"
    env.mkdir()
    if note:
        (env / note).write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: tmp_path / "site-packages" / "ccx" / f"_{name}")
    last = leftover.left(hub(machine))[-1]
    assert last.startswith(f"the program: {how}") and "which stays" not in last


def test_the_program_from_a_clone(machine, monkeypatch, tmp_path):
    def missing(name):
        raise howinstalled.PackageNotFoundError(name)
    (tmp_path / "clone").mkdir()
    (tmp_path / "clone" / "ccx.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(howinstalled, "data_dir", lambda name: tmp_path / "clone" / name)
    monkeypatch.setattr(howinstalled, "version", missing)
    monkeypatch.setattr(leftover.shutil, "which", lambda name, **_: "/somewhere/ccx")
    last = leftover.left(hub(machine))[-1]
    assert str(tmp_path / "clone") in last and "nothing is installed" in last and last.endswith("/somewhere/ccx")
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
