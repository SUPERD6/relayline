"""#1997: with only a hand-made ccx.cmd on PATH, `ccx sync --apply` puts a `ccx` for Git Bash beside it."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from ccx import bashname, check_shell, setup
from ccx.config import Paths
from ccx.sync import Plan
from test_ccx import Env

ROOT = Path(__file__).resolve().parent.parent
SEARCH = str(Path(sys.executable).parent)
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
    assert bashname.look(HUB) == [] and bashname.row(HUB) is None and apply().actions == []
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
    assert bashname.look(HUB) == []


def test_the_file_follows_a_clone_that_moved(spot, tmp_path):
    clone, tools = spot
    apply()
    new = tmp_path / "moved"
    clone.rename(new)
    launcher(tools, f'"{new / "ccx.py"}"')
    assert bashname.row(HUB)[0] == "missing"
    apply()
    assert new.as_posix() in (tools / "ccx").read_text(encoding="utf-8") and bashname.look(HUB) == []


def raw(tools, text, name="ccx.cmd"):
    (tools / name).write_bytes(text.encode("utf-8"))


def test_the_plain_forms_are_read(spot, monkeypatch):
    clone, tools = spot
    here, py, own = tools / "ccx.cmd", Path(sys.executable).as_posix(), (clone / "bin" / "ccx").as_posix().replace("'", "'\\''")
    target = (clone / "ccx.py").as_posix().replace("'", "'\\''")
    raw(tools, f'@echo off\n"{sys.executable}" -X utf8 "{clone / "ccx.py"}" %*\n')            # as on the computer it was met on
    assert bashname.script(here) == bashname.HEAD + f"exec '{py}' -X utf8 '{target}' \"$@\"\n"
    raw(tools, f'@"{sys.executable}" "{clone / "ccx.py"}" %*')
    assert bashname.script(here) == bashname.HEAD + f"exec '{py}' '{target}' \"$@\"\n"
    (clone / "bin" / "ccx.cmd").write_text("", encoding="utf-8")
    for line in (f'@python "{clone / "ccx.py"}" %*', f'py -3 "{clone / "ccx.py"}" %*',
                 f'call "{clone / "bin" / "ccx.cmd"}" %*'):
        raw(tools, f"@echo off\nrem mine\nsetlocal\n{line}\nexit /b %errorlevel%\n")
        assert bashname.script(here) == bashname.HEAD + f"exec /bin/sh '{own}' \"$@\"\n", line
        apply()
        assert bashname.ours(tools / "ccx") and bashname.look(HUB) == []
        if os.name != "nt":
            assert said(["/bin/sh", str(tools / "ccx"), *ARGS], env={**os.environ, "PATH": os.pathsep.join([SEARCH, "/usr/bin", "/bin"])}) == ARGS
    exe = tools.parent / "venv" / "ccx.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    raw(tools, f'@"{exe}" %*')
    assert bashname.script(here) == bashname.HEAD + f"exec '{exe.as_posix()}' \"$@\"\n"
    monkeypatch.setenv("CLONE_1997", str(exe.parent))
    raw(tools, '@"' + ("%CLONE_1997%" if os.name == "nt" else "$CLONE_1997") + os.sep + 'ccx.exe" %*')
    assert exe.as_posix() in bashname.script(here)


@pytest.mark.parametrize("text", [
    '"{py}" -m ccx %*', '"{py}" "{gone}" %*', '"{py}" "{one}"', '"{py}" "{one}" run %*', '"{py}" "{one}" %* > log.txt',
    '"{py}" "{one}" %*\n"{py}" "{two}" %*', 'rem "{py}" "{one}" %*', 'set CCX_HUB=x\n"{py}" "{one}" %*',
    'echo "{one}" %*', '"{gone}" "{one}" %*', 'call "{near}" %*', '"{py}" "{near}" %*', 'if exist x "{py}" "{one}" %*', ''])
def test_any_other_form_is_said_not_guessed(spot, tmp_path, text):
    clone, tools = spot
    two = tmp_path / "two"
    shutil.copytree(clone, two)
    (clone / "ccx.cmd").write_text("", encoding="utf-8")                 # beside ccx.py, not in bin/: somebody's own
    raw(tools, "@echo off\n" + text.format(py=sys.executable, gone=tmp_path / "gone" / "ccx.py", one=clone / "ccx.py",
                                           two=two / "ccx.py", near=clone / "ccx.cmd"))
    plan = apply()
    assert plan.actions == [] and "type `ccx.cmd`" in plan.warnings[0] and not (tools / "ccx").exists()
    assert bashname.row(HUB)[0] == "info"


@pytest.mark.parametrize("case", ["exe later", "exe beside", "another cmd later", "cannot be read"])
def test_a_file_of_ours_that_no_longer_fits_goes(spot, tmp_path, monkeypatch, case):
    clone, tools = spot
    apply()
    new = tmp_path / "new"
    new.mkdir()
    path = [tools, new]
    if case == "exe later":
        (tools / "ccx.cmd").unlink()
        (new / "ccx.exe").write_bytes(b"MZ")
    elif case == "exe beside":
        (tools / "ccx.exe").write_bytes(b"MZ")
    elif case == "another cmd later":
        (tools / "ccx.cmd").unlink()
        launcher(new, f'"{clone / "ccx.py"}"')
    else:
        raw(tools, "@python -m ccx %*")
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, path)))
    assert bashname.row(HUB)[0] == ("info" if case == "cannot be read" else "missing")
    apply()
    assert not (tools / "ccx").exists()
    assert (new / "ccx").exists() is (case == "another cmd later")
    assert [x[0] for x in bashname.look(HUB)] == (["leave"] if case == "cannot be read" else [])


@pytest.mark.parametrize("name", ["ccx.exe", "ccx.cmd", "bin of a clone"])
def test_another_ccx_first_on_path_for_a_while_costs_nothing(spot, tmp_path, monkeypatch, name):
    clone, tools = spot
    apply()
    kept, venv = (tools / "ccx").read_bytes(), tmp_path / "venv"
    venv.mkdir()
    if name == "ccx.exe":
        (venv / name).write_bytes(b"MZ")
    elif name != "ccx.cmd":
        for x in ("ccx", "ccx.cmd"):
            shutil.copy(ROOT / "bin" / x, venv / x)
    else:
        shutil.copytree(clone, tmp_path / "B")
        launcher(venv, f'"{tmp_path / "B" / "ccx.py"}"')
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (venv, tools))))
    assert [x[0] for x in bashname.look(HUB)] == (["write"] if name == "ccx.cmd" else [])
    apply()
    assert (tools / "ccx").read_bytes() == kept and bashname.look(HUB) == []
    monkeypatch.setenv("PATH", str(tools))
    assert bashname.look(HUB) == []


def test_a_folder_nobody_may_read_or_write_stops_nothing(spot, tmp_path, monkeypatch):
    _clone, tools = spot
    real = os.stat

    def stat(path, *a, **kw):
        if "closed" in str(path):
            raise PermissionError(13, "Permission denied")
        return real(path, *a, **kw)
    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "closed"), str(tools)]))
    assert [x[0] for x in bashname.look(HUB)] == ["write"] and apply(bashname.remove).actions == []

    def refuse(*a, **kw):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr("builtins.open", refuse)
    plan = Plan(apply=True)
    bashname._put(plan, tools / "ccx", "x")
    monkeypatch.undo()
    assert "could not be written" in plan.warnings[0] and not (tools / "ccx").exists()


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
    assert bashname.look(HUB) == [] and apply(bashname.remove).actions == []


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
    assert bashname.look(trial) == [] and bashname.look(HUB)[0][0] == "write"


def test_only_on_windows(spot, monkeypatch):
    monkeypatch.setattr(bashname, "_windows", lambda: False)
    apply()
    assert bashname.look(HUB) == [] and not (spot[1] / "ccx").exists()


def test_the_commands_do_it(spot, tmp_path, monkeypatch, capsys):
    _clone, tools = spot
    from ccx import cli
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    cli.main(["init"])
    cli.main(["doctor"])
    assert f"Git Bash needs {tools / 'ccx'}" in capsys.readouterr().out
    assert cli.main(["sync", "--only", "command"]) == 0 and not (tools / "ccx").exists()
    assert cli.main(["sync", "--only", "command", "--apply"]) == 0 and (tools / "ccx").exists()
    assert cli.main(["uninstall"]) == 0 and (tools / "ccx").exists()
    assert str(tools / "ccx") in capsys.readouterr().out
    assert cli.main(["uninstall", "--apply"]) == 0 and not (tools / "ccx").exists()


class Setup(Env):
    """`ccx setup` does it too, and says when it could not."""

    def test_it_writes_the_file_and_shows_a_failure(self):
        os.environ["FAKE_LOG"] = str(self.log)
        with tempfile.TemporaryDirectory() as d:
            clone, tools = Path(d, "clone"), Path(d, "tools")
            for x in (clone / "ccx", tools):
                x.mkdir(parents=True)
            for x in (clone / "ccx" / "cli.py", clone / "ccx.py"):
                x.write_text("", encoding="utf-8")
            launcher(tools, f'"{clone / "ccx.py"}"')
            for refused in (True, False):
                out = io.StringIO()
                with mock.patch.object(bashname, "_windows", lambda: True), mock.patch.object(bashname, "trial_hub", lambda p: False), \
                        mock.patch.dict(os.environ, PATH=str(tools)), contextlib.redirect_stdout(out), \
                        mock.patch.object(bashname, "open", mock.Mock(side_effect=PermissionError(13, "no")) if refused else open, create=True):
                    self.assertEqual(setup.run(yes=True), 0, out.getvalue())
                self.assertEqual("could not be written" in out.getvalue(), refused)
                self.assertEqual((tools / "ccx").exists(), not refused)
