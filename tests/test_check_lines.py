"""A check of several lines: every line runs, and the first that fails is the check's failure. Where that cannot be had,
the check is refused before anything is paid."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ccx import check_shell, workspace
from ccx.check_shell import every_line, posix_shell, refuse_unless_every_line_runs
from ccx.workspace import run_check
from test_ccx import Env

WINDOWS = os.name == "nt"
PY = f'"{sys.executable}"' if " " in sys.executable else sys.executable
posix = pytest.mark.skipif(WINDOWS, reason="what sh does with several lines")
windows = pytest.mark.skipif(not WINDOWS, reason="what cmd.exe does with several lines")


@pytest.fixture
def folder(tmp_path):
    """Each line of a check leaves its letter in `ran`."""
    (tmp_path / "ran").write_text("", encoding="utf-8")
    (tmp_path / "say.py").write_text(
        "import sys\nopen(sys.argv[3] if len(sys.argv) > 3 else 'ran', 'a').write(sys.argv[1])\n"
        "sys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    return tmp_path


def ran(folder: Path) -> str:
    return (folder / "ran").read_text(encoding="utf-8")


def lines(*said: str) -> str:
    return "\n".join(f"{PY} say.py {x}" for x in said)


@pytest.mark.parametrize("said,exit_code,went", [
    (("a", "b", "c"), 0, "abc"),
    (("a 3", "b", "c"), 3, "a"),
    (("a", "b 4", "c"), 4, "ab"),
    (("a", "b", "c 5"), 5, "abc"),
])
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\n\n"])
def test_every_line_runs_until_one_fails(folder, said, exit_code, went, newline):
    out = run_check(lines(*said).replace("\n", newline) + newline, folder)
    assert (out["exit"], out["passed"], ran(folder)) == (exit_code, exit_code == 0, went)
    assert out["cmd"].count("say.py") == 3 and out["ran"].count("say.py") == 3


def test_the_first_line_may_be_empty(folder):
    out = run_check("\n" + lines("a 3"), folder)
    assert (out["exit"], ran(folder)) == (3, "a")


def test_the_folder_and_the_variables_of_one_line_hold_for_the_next(folder):
    see = f'{PY} -c "import os,sys; sys.exit(0 if (os.environ[\'WORD\'], os.path.basename(os.getcwd())) == (\'x\', \'sub\') else 7)"'
    out = run_check(f"{'set' if WINDOWS else 'export'} WORD=x\ncd sub\n{see}", folder)
    assert out["passed"], out
    assert not run_check(f"cd nowhere\n{lines('a')}", folder)["passed"]
    assert ran(folder) == ""


def test_an_or_in_a_line_is_that_lines_own(folder):
    out = run_check(f"{lines('a 3')} || echo fallback\n{lines('b')}", folder)
    assert out["passed"] and ran(folder) == "ab"


def test_one_line_is_run_as_it_stands(folder):
    for cmd in ("echo (a)", f"{lines('a')} && echo b", f"{lines('a')}\n"):
        assert every_line(cmd, None) == cmd and every_line(cmd, ["/bin/sh"]) == cmd
    assert "ran" not in run_check(lines("a"), folder)


# --- sh, and bash wherever there is one ---

SHELLS = [["/bin/sh"], ["/bin/bash", "--noprofile", "--norc"]] if not WINDOWS else []


@posix
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("cmd,exit_code,said", [
    ("for x in 1 2\ndo\n  echo $x\ndone\necho end", 0, "1\n2\nend\n"),
    ("for x in 1 2\ndo\n  echo $x\ndone\nfalse\necho end", 1, "1\n2\n"),
    ("if false\nthen echo no\nfi\necho end", 0, "end\n"),
    ("f() {\n  return 6\n}\nf\necho end", 6, ""),
    ("echo 'a\nb'\necho end", 0, "a\nb\nend\n"),
    ("echo a \\\n  b\necho end", 0, "a b\nend\n"),
    ("echo a \\\\\necho end", 0, "a \\\nend\n"),
    ("true &&\nfalse\necho end", 1, ""),
    ("false && \\\necho no\necho end", 1, ""),
    ("true && \\\nfalse\necho end", 1, ""),
    ("false || \\\n  echo b\necho end", 0, "b\nend\n"),
    ("echo a | \\\n  cat\necho end", 0, "a\nend\n"),
    ("echo 'a \\\nb'\nfalse\necho end", 1, "a \\\nb\n"),
    ("echo \"a \\\nb\"\nfalse\necho end", 1, "a b\n"),
    ("for x in 1 2\ndo\n  echo $x\n  false\n  echo no\ndone", 1, "1\n"),
    ("for x in 1 2; do\n  test $x = 2\ndone\necho end", 1, ""),
    ("for x in 1 2\ndo\n  if test $x = 1; then exit 1; fi\ndone\necho end", 1, ""),
    ("x=$(false)\necho end", 1, ""),
    ("for x in 1 2\ndo\n  (test $x = 2)\ndone\necho end", 1, ""),
    ("for x in 1 2\ndo\n  echo $x | grep -q 2\ndone\necho end", 1, ""),
    ("(\ncd /\nfalse\necho no\n)\necho end", 1, ""),
    ("for x in 1 2\ndo\n  test $x = 2 && echo $x\ndone\necho end", 0, "2\nend\n"),
    ("cat <<EOF\nstd::cout << x; it's 1 << n\nEOF\nfalse\necho end", 1, "std::cout << x; it's 1 << n\n"),
    ("cat <<A - <<B\n1 << a\nA\n2\nB\nfalse\necho end", 1, "2\n"),
    ("echo \"1 << 3\" $(( (1+2) << 3 ))  # << x\nfalse\necho end", 1, "1 << 3 24\n"),
    ("x=\"$(cat <<EOF\na\nEOF\n)\"\necho $x\nfalse\necho end", 1, "a\n"),
    ("echo a |\ncat\necho end", 0, "a\nend\n"),
    ("cat <<EOF\nfalse\n\n# x\nEOF\necho end", 0, "false\n\n# x\nend\n"),
    ("cat <<-'E O'\n\tb\n\tE O\nfalse\necho end", 1, "b\n"),
    ("cat <<\\!; cat << 'B'\n$x\n!\n$y\nB\nfalse\necho end", 1, "$x\n$y\n"),
    ("n=2; echo $((1<<n)) '<<<<<<< HEAD'\nfalse\necho end", 1, "4 <<<<<<< HEAD\n"),
    ("cat <<-\"END\"\n\tb\n\tEND\nfalse\necho end", 1, "b\n"),
    ("# a note \\\necho a\n\n  # another\nfalse\necho end", 1, "a\n"),
    ("echo a  # a note \\\nfalse\necho end", 1, "a\n"),
    ("set -e\nfalse || true\necho end", 0, "end\n"),
    ("! true\necho end", 1, ""),
    ("exit 0\nfalse", 0, ""),
    ("x=$(\necho a\n)\necho $x", 0, "a\n"),
])
def test_a_posix_command_over_several_lines_stays_whole(tmp_path, shell, cmd, exit_code, said):
    r = subprocess.run([*shell, "-c", every_line(cmd, shell)], cwd=tmp_path, capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (exit_code, said), r.stderr


@posix
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("cmd", [
    "(\nfalse\ntrue\n) || exit 1\necho end", "for x in 1 2\ndo\n  test $x = 2 && echo $x\ndone\necho end",
    "false | cat\necho end", "for x in 1 2\ndo\n  ! test $x = 1\ndone\necho end", "echo \"$(false)\"\necho end",
    "for x in 1 2\ndo\n  test $x = 2\ndone || exit 1\necho end", "false && echo no; echo done\necho end",
    "until (\nfalse\ntrue\n)\ndo\n  exit 1\ndone\necho end",
])
def test_what_the_page_says_a_posix_shell_does_not_tell(tmp_path, shell, cmd):
    """docs/check-shell.md names these as not judged; when one of them is, that page is to be put right."""
    assert subprocess.run([*shell, "-c", every_line(cmd, shell)], cwd=tmp_path, capture_output=True).returncode == 0


@posix
def test_a_file_name_that_is_no_utf_8():
    assert every_line("echo \udcff\necho end", ["/bin/sh"]).count("echo") == 2


@posix
@pytest.mark.parametrize("cmd,why", [
    ("echo 'a\necho b", "cannot read it to the end"), ("if true\nthen echo a", "cannot read it to the end"),
    ("cat <<EOF\necho b", "no line `EOF`"), ("# a\n# b", "no command"), ("true\necho )\nfalse", "to the end"),
])
def test_what_sh_cannot_read_is_refused(folder, cmd, why):
    with pytest.raises(ValueError, match=why):
        refuse_unless_every_line_runs(cmd)
    out = run_check(f"{lines('a')}\n{cmd}" if "no command" not in why else cmd, folder)
    assert out["status"] == "check_broken" and not out["passed"] and why in out["broken"] and ran(folder) == ""


# --- cmd.exe: the text it is given, on every system; what it does with it, on Windows ---

@pytest.mark.parametrize("cmd,given", [
    ("a\nb\nc", "(a)&& (b)&& (c)"),
    ("a\r\nb\rc\r\n", "(a)&& (b)&& (c)"),
    ("rem a note\na\n:: another\n@REM\n\nb", "(a)&& (b)"),
    ("remove x\n# a note\na", "(remove x)&& (a)"),
    ("dir C:\\\na", "(dir C:\\)&& (a)"),
    ("a ^\n  --flag\nb", "(a   --flag)&& (b)"),
    ("a\nb ^", "(a)&& (b)"),
    ("echo hi)\necho (x) ^( \"(\"", '(echo hi^))&& (echo ^(x^) ^( "(")'),
    ("if exist x (echo y)\n(a & b)\nfor %i in (1 2) do echo %i", "(if exist x (echo y))&& ((a & b))&& (for %i in (1 2) do echo %i)"),
    ("set X=1\nprogram %TEMP%", "(set X=1)&& (program %TEMP%)"),
])
def test_what_cmd_exe_is_given(cmd, given):
    assert every_line(cmd, None) == given


@pytest.mark.parametrize("cmd,why", [
    ('python -c "print(1)\nprint(2)"', "quotation on the next line .line 1"),
    ("set X=1\necho %X%", "fills in %X%"), ('a\nset "Path=x;%PATH%"\nb "%path:~0,3%"', "fills in %path:~0,3%|fills in %path%"),
    ("cd sub\necho %CD%", "fills in %CD%"), ("a\nif %errorlevel% neq 0 exit 1", "fills in %errorlevel%"),
    ("a \\\n  --flag", r"after `\\` .line 1"), ("a &&\nb", "after `&&`"), ("a |\nb", "after `.` .line 1"),
    ("if exist x (\n  a\n)", "brackets around commands .* .line 1"), ("a & rem b\nc", "`rem` in line 1"), ("set/a N=1\necho %N%", "fills in %N%"), ("rem a\n:: b", "no command"), ("set /a N+=1, M = 2\na\nb %m%", "fills in %m%"), ("set MY-X=1\na %MY-X%", "fills in %MY-X%"),
    ("python -c 'import sys\nprint(1)'", "quotation on the next line .line 1"), ("python -c 'a\nprint(\"b\")'", "next line .line 1"), ("\n \n", "no command"),
])
def test_what_cmd_exe_cannot_do_is_refused(cmd, why):
    with pytest.raises(ValueError, match=why):
        every_line(cmd, None)


@windows
@pytest.mark.parametrize("line,goes_on", [
    ("echo hi)", True), ("echo (hi)", True), ('echo "("', True), ("if exist nowhere echo yes", True), ("if exist sub (echo yes)", True),
    ("for %i in (1 2) do echo %i", True), ("echo a | findstr a", True), ("echo a | findstr b", False), ("ver>nul", True),
    ("type nowhere", False), ("no-such-program", False), ("ends3.cmd", False), ("ends0.cmd", True), ("call ends3.cmd", False),
    ("npm.cmd", False), ("@echo off", True), ("rem x", True), (":: x", True), ("echo a ^\n b", True), ("(ends3.cmd)", False),
    ("ends3.cmd || ver>nul", True), ("ends3.cmd & ver>nul", True), ("exit 3", False), ("exit /b 3", False),
    (f"{PY} -c \"import sys; sys.exit(-1073741819)\"", False),
])
def test_cmd_exe_goes_on_after_a_line_that_went_well_only(folder, line, goes_on):
    (folder / "ends3.cmd").write_text("@exit /b 3\n", encoding="ascii")
    (folder / "ends0.cmd").write_text("@exit /b 0\n", encoding="ascii")
    (folder / "npm.cmd").write_text("@ECHO off\r\nSETLOCAL\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "
                                    f"{PY} -c \"import sys;sys.exit(4)\"\r\n", encoding="ascii")
    out = run_check(f"{lines('a')}\n{line}\n{lines('b')}", folder)
    assert (out["passed"], ran(folder)) == (goes_on, "ab" if goes_on else "a"), out
    out = run_check(f"{lines('c')}\n{line}", folder)             # and as the last line
    assert out["passed"] is goes_on, out


@windows
def test_git_bash_runs_every_line(folder):
    bash = check_shell.find_bash(dict(os.environ))
    if not bash:
        pytest.skip("no Git Bash here")
    slashed = PY.replace("\\", "/")
    said = [f"{slashed} say.py {x}" for x in ("a", "b 3", "c")]
    out = run_check("export X=1\n" + "\n".join(said), folder)
    assert (out["exit"], out["passed"], ran(folder)) == (3, False, "ab"), out
    out = run_check(f"export X=1\nfor x in d e\ndo\n  {slashed} say.py $x\ndone\n{said[0]}", folder)
    assert out["passed"] and ran(folder) == "abdea", out


def test_a_check_that_cannot_be_run_is_broken_and_starts_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "os", SimpleNamespace(name="nt", environ=dict(os.environ)))
    monkeypatch.setattr(check_shell, "os", SimpleNamespace(name="nt", environ=dict(os.environ)))
    monkeypatch.setattr(workspace, "run_tree", start := Mock())
    out = run_check('python -c "print(1)\nprint(2)"', tmp_path)
    assert out["status"] == "check_broken" and out["passed"] is False and "script file" in out["broken"]
    start.assert_not_called()
    assert posix_shell(None, True) is None and posix_shell("bash.exe", True)[0] == "bash.exe"


# --- refused before anything is paid ---

def test_a_check_for_a_bash_that_is_not_there(monkeypatch):
    monkeypatch.setattr(check_shell, "os", SimpleNamespace(name="nt", environ={}))
    monkeypatch.setattr(check_shell, "find_bash", lambda env: None)
    for cmd in ("export X=1\na", "a\n\nexport X=1", "a &&\n X=1 b"):
        with pytest.raises(ValueError, match="Git Bash/bash was not found"):
            refuse_unless_every_line_runs(cmd)
    refuse_unless_every_line_runs("export X=1; a")          # a check of one line: `run_check` says it, as before
    with pytest.raises(ValueError, match="no command"):
        refuse_unless_every_line_runs("  ")


BAD = 'python -c "print(1)\nprint(2)"' if WINDOWS else "echo 'a\necho b"


class TestRefusedFirst(Env):
    def refused(self, *args):
        r = self.ccx(*args)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot run every line of this --check", r.stdout + r.stderr)
        return r

    def test_a_run_and_its_background_form(self):
        self.refused("run", "--to", "codex", "--mode", "write", "--no-worktree", "--check", BAD, "do it")
        self.refused("run", "--to", "codex", "--mode", "write", "--bg", "--check", BAD, "do it")
        self.assertEqual(self.calls(), [])

    def test_a_queue_item(self):
        self.refused("q", "add", "a piece", "--brief", "do it", "--check", BAD)
        self.assertNotIn("a piece", self.ccx("q", "list").stdout)

    def test_one_task_of_a_batch_is_left_out_and_the_others_run(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": n, "to": "codex", "mode": "write", "tier": "T1", "minutes": 5, "review": "off",
                                               "brief": f"look at {n}", **more}
                                    for n, more in (("t1", {"check": BAD}), ("t2", {}))]}), encoding="utf-8")
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "settings.toml").write_text(f"[check]\nplan_commands = [{json.dumps(BAD)}]\n", encoding="utf-8")
        for more in ([], ["--merge"]):
            out = self.ccx("batch", str(plan), *more)
            self.assertIn("cannot run every line of this --check", out.stdout, out.stderr)
            self.assertIn('"refused": "check"', out.stdout)
            self.assertEqual(out.returncode, 2)
        self.assertTrue(self.calls() and "look at t1" not in json.dumps(self.calls()))

    def test_one_whose_reviewer_cannot_be_asked_is_told_the_same_way(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": "t1", "to": "codex", "mode": "write", "tier": "T1", "minutes": 5, "brief": "look at t1",
                                               "reviewer": "nobody"}]}), encoding="utf-8")
        out = self.ccx("batch", str(plan))
        self.assertIn('"refused": "reviewer"', out.stdout, out.stderr)
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_a_check_that_came_another_way(self):
        from ccx.config import Paths
        from ccx.delegate import Request, run
        from unittest.mock import patch
        with patch.dict(os.environ, self.env, clear=True), self.assertRaisesRegex(ValueError, "cannot run every line"):
            run(Request(to="codex", brief="do it", mode="write", cwd=Path(self.work), check=BAD), Paths(self.hub))
        self.assertEqual(self.calls(), [])


def test_a_pipeline_and_a_handed_over_check(tmp_path):
    from ccx import pipeline, relay, ways
    with pytest.raises(ValueError, match="cannot run every line"):
        relay.make_check(BAD, "capture-flag")
    with pytest.raises(ValueError, match="cannot run every line"):
        pipeline.run(None, {}, None, "do it", check=BAD)
    with pytest.raises(ValueError, match="cannot run every line"):
        ways.run(None, "do it", {}, cwd=tmp_path, check=BAD)
