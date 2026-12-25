"""#1997: with only a hand-made ccx.cmd on PATH, `ccx sync --apply` puts a `ccx` for Git Bash beside it."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import bashname, check_shell
from ccx.config import Paths
from ccx.sync import Plan

ROOT = Path(__file__).resolve().parent.parent
HUB = Paths(Path.home() / "a-hub-1997")                              # only named: outside the temporary folder
BASH = check_shell.find_bash(dict(os.environ)) if os.name == "nt" else None
ARGS = ["run", "two words", 'say "hi"', "a & b | c", "100%PATH%", "$HOME `id` it's", "line one\nline two", "中文", ""]
# ccx.cmd goes through cmd.exe, which has its own rules for quotes, % and line breaks: not what is tested here
PLAIN = ["run", "two words", "中文"]


@pytest.fixture
def spot(tmp_path, monkeypatch):
    """A clone (its ccx.py prints what it was given), a folder on PATH with a hand-made ccx.cmd, and nothing else."""
    clone, tools = tmp_path / "it's my 克隆", tmp_path / "my tools"
    for d in (clone / "ccx", clone / "bin", tools):
        d.mkdir(parents=True)
    (clone / "ccx" / "cli.py").write_text("", encoding="utf-8")
    (clone / "ccx.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    shutil.copy(ROOT / "bin" / "ccx", clone / "bin" / "ccx")
    monkeypatch.setattr(bashname, "_windows", lambda: True)
    monkeypatch.setattr(bashname, "trial_hub", lambda p: False)       # as a hub outside the temporary folder
    monkeypatch.setenv("PATH", str(tools))
    launcher(tools, f'"{clone / "ccx.py"}"')
    return clone, tools


def launcher(tools, what, name="ccx.cmd"):
    text = f'@echo off\nchcp 65001 >nul\n"{sys.executable}" -X utf8 {what} %*\n'
    (tools / name).write_bytes(text.replace("\n", "\r\n").encode("utf-8"))


def apply(what=bashname.add, really=True):
    plan = Plan(apply=really)
    what(HUB, plan)
    return plan


def said(argv, **kw):
    r = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=60, **kw)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_missing_name_is_written_beside_the_cmd_and_runs_the_same_ccx(spot):
    _clone, tools = spot
    dry = apply(really=False)
    assert len(dry.actions) == 1 and str(tools / "ccx") in dry.actions[0] and not (tools / "ccx").exists()
    assert bashname.row(HUB)[0] == "missing"
    apply()
    assert b"\r" not in (tools / "ccx").read_bytes()
    assert bashname.look(HUB) is None and bashname.row(HUB) is None and apply().actions == []
    if os.name != "nt":
        assert said(["/bin/sh", str(tools / "ccx"), *ARGS]) == ARGS


@pytest.mark.skipif(os.name != "nt", reason="the three shells of Windows")
def test_powershell_cmd_and_git_bash_all_find_it(spot, monkeypatch):
    _clone, tools = spot
    assert BASH, "the Windows runner has Git Bash"
    system = Path(os.environ["SystemRoot"], "System32")
    shell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = {**os.environ, "PATH": os.pathsep.join([str(tools), str(system)])}
    before = subprocess.run([BASH, "-c", "ccx --version"], capture_output=True, env=env, timeout=60)
    assert before.returncode == 127                                 # what the four leads met
    apply()
    assert said([BASH, "-c", 'ccx "$@"', "bash", *ARGS], env=env) == ARGS
    assert said(["cmd", "/d", "/c", "ccx", *PLAIN], env=env) == PLAIN
    assert said([shell, "-NoProfile", "-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8; ccx run 'two words'"], env=env) == PLAIN[:2]
    assert apply(bashname.remove).warnings == [] and not (tools / "ccx").exists()
    assert (tools / "ccx.cmd").exists()


@pytest.mark.skipif(os.name != "nt", reason="Git Bash")
def test_uninstall_started_through_the_file_takes_it_away(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    launcher(tools, f'"{ROOT / "ccx.py"}"')
    system = Path(os.environ["SystemRoot"], "System32")
    (tmp_path / "temp").mkdir()
    env = {**os.environ, "PATH": os.pathsep.join([str(tools), str(system)]), "CCX_HUB": str(tmp_path / "hub"),
           "TEMP": str(tmp_path / "temp"), "TMP": str(tmp_path / "temp")}
    monkeypatch.setattr(bashname, "trial_hub", lambda p: False)
    monkeypatch.setenv("PATH", str(tools))
    apply()
    r = subprocess.run([BASH, "-c", "ccx uninstall --apply"], capture_output=True, encoding="utf-8", env=env, timeout=120)
    assert r.returncode == 0 and "WARN" not in r.stdout, r.stdout + r.stderr
    assert not (tools / "ccx").exists() and (tools / "ccx.cmd").exists()


def test_a_python_that_is_gone_is_replaced_by_the_clone_s_own_search(spot, monkeypatch):
    _clone, tools = spot
    monkeypatch.setattr(bashname.sys, "executable", str(tools / "gone" / "python.exe"))
    apply()
    if os.name != "nt":
        assert said(["/bin/sh", str(tools / "ccx"), *ARGS], env={**os.environ, "PATH": "/usr/bin:/bin:" + str(Path(sys.executable).parent)}) == ARGS


@pytest.mark.parametrize("theirs", [b"#!/bin/sh\necho mine\n", b"notes\n", b"", None])
def test_a_name_that_is_taken_is_left_alone(spot, theirs):
    _clone, tools = spot
    taken = tools / "ccx"
    taken.mkdir() if theirs is None else taken.write_bytes(theirs)
    plan = apply()
    assert plan.actions == []
    assert bool(plan.warnings) is not (theirs or b"").startswith(b"#!")          # a script of their own: Bash finds that one
    apply(bashname.remove)
    assert taken.is_dir() if theirs is None else taken.read_bytes() == theirs


def test_a_file_that_comes_up_meanwhile_is_not_overwritten(spot):
    _clone, tools = spot
    plan = Plan(apply=True)
    (tools / "ccx").write_text("theirs", encoding="utf-8")
    bashname._put(plan, tools / "ccx", "ours")
    assert (tools / "ccx").read_text(encoding="utf-8") == "theirs" and plan.warnings


@pytest.mark.parametrize("where, name", [("before", "ccx.exe"), ("after", "ccx.exe"), ("after", "ccx"), ("same", "ccx.exe")])
def test_nothing_is_written_where_bash_finds_one_already(spot, tmp_path, monkeypatch, where, name):
    _clone, tools = spot
    other = tools if where == "same" else tmp_path / "other"
    other.mkdir(exist_ok=True)
    (other / name).write_bytes(b"#!/bin/sh\n" if name == "ccx" else b"MZ")
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (other, tools) if where == "before" else (tools, other))))
    assert bashname.look(HUB) is None


def test_the_file_follows_a_clone_that_moved(spot, tmp_path):
    clone, tools = spot
    apply()
    new = tmp_path / "moved"
    clone.rename(new)
    launcher(tools, f'"{new / "ccx.py"}"')
    assert bashname.row(HUB)[0] == "missing"
    apply()
    assert new.as_posix() in (tools / "ccx").read_text(encoding="utf-8") and bashname.look(HUB) is None


def test_what_a_ccx_cmd_starts(spot, monkeypatch):
    clone, tools = spot
    here = tools / "ccx.cmd"
    launcher(tools, f'"{clone / "bin" / "ccx.cmd"}"')
    assert bashname._starts(here) == clone / "ccx.py"
    monkeypatch.setenv("CCX_CLONE_1997", str(clone))
    launcher(tools, '"%CCX_CLONE_1997%' + os.sep + 'ccx.py"' if os.name == "nt" else f'"$CCX_CLONE_1997{os.sep}ccx.py"')
    assert bashname._starts(here) == clone / "ccx.py"
    exe = tools.parent / "venv" / "ccx.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    launcher(tools, f'"{exe}"')
    assert bashname._starts(here) == exe and bashname.script(exe).endswith(f"exec '{exe.as_posix()}' \"$@\"\n")
    apply()
    assert bashname.ours(tools / "ccx")


@pytest.mark.parametrize("what", ['-m ccx', '"{gone}"', '"{one}" "{two}"', '\nrem "{one}"\necho'])
def test_a_ccx_cmd_ccx_cannot_read_is_said_not_guessed(spot, tmp_path, what):
    clone, tools = spot
    two = tmp_path / "two"
    shutil.copytree(clone, two)
    launcher(tools, what.format(gone=tmp_path / "gone" / "ccx.py", one=clone / "ccx.py", two=two / "ccx.py"))
    plan = apply()
    assert plan.actions == [] and "type `ccx.cmd`" in plan.warnings[0] and not (tools / "ccx").exists()
    assert bashname.row(HUB)[0] == "info"


def test_uninstall_leaves_a_file_that_was_changed(spot, monkeypatch, capsys):
    _clone, tools = spot
    apply()
    file = tools / "ccx"
    file.write_text(file.read_text(encoding="utf-8") + "echo mine\n", encoding="utf-8", newline="")
    plan = apply(bashname.remove)
    assert plan.actions == [] and "left alone" in plan.warnings[0] and file.exists()


def test_the_current_folder_does_not_count_as_path(spot, monkeypatch):
    _clone, tools = spot
    monkeypatch.chdir(tools)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "tools"]))
    assert bashname.look(HUB) is None and apply(bashname.remove).actions == []


def test_a_hub_in_the_temporary_folder_changes_nothing(spot, tmp_path, monkeypatch):
    apply()
    monkeypatch.undo()
    monkeypatch.setattr(bashname, "_windows", lambda: True)
    monkeypatch.setenv("PATH", str(spot[1]))
    trial = Paths(tmp_path / "hub")
    plan = Plan(apply=True)
    bashname.remove(trial, plan)
    assert plan.actions == [] and (spot[1] / "ccx").exists()
    (spot[1] / "ccx").unlink()
    assert bashname.look(trial) is None and bashname.look(HUB)[0] == "write"


def test_only_on_windows(spot, monkeypatch):
    monkeypatch.setattr(bashname, "_windows", lambda: False)
    apply()
    assert bashname.look(HUB) is None and not (spot[1] / "ccx").exists()


def test_the_commands_do_it(spot, tmp_path, monkeypatch, capsys):
    _clone, tools = spot
    from ccx import cli
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    assert cli.main(["sync", "--only", "command"]) == 0 and not (tools / "ccx").exists()
    assert cli.main(["sync", "--only", "command", "--apply"]) == 0 and (tools / "ccx").exists()
    assert cli.main(["uninstall"]) == 0 and (tools / "ccx").exists()
    assert str(tools / "ccx") in capsys.readouterr().out
    assert cli.main(["uninstall", "--apply"]) == 0 and not (tools / "ccx").exists()
