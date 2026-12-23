"""#1837: cmd.exe ends the command line of a batch file at the first line break, so a handoff of three lines given through
`bin/ccx.cmd` was saved as its first line, and ccx said that all was well."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import cli, cmdline

ROOT = Path(__file__).resolve().parent.parent
THREE = "one\ntwo\nthree"
C, S = r"C:\WINDOWS\system32\cmd.exe", r"C:\a b\bin\ccx.cmd"
CUT = "it cannot be seen whether the whole text arrived"


def got(line, *args, raw=""):
    try:
        return cmdline.whole(list(args), [line] if isinstance(line, str) else line, raw)
    except ValueError as e:
        return CUT if CUT in str(e) else str(e)


@pytest.mark.parametrize("line, args, want", [
    # as CreateProcess writes it for a batch file, and as `cmd /d /s /c` is given it
    (f'{C} /c ""{S}" handoff --to claude "{THREE}""', ["handoff", "--to", "claude", "one"], ["handoff", "--to", "claude", THREE]),
    (f'"{C}" /d /s /c ""{S}" handoff "one\r\ntwo" --to claude"', ["handoff", "one"], ["handoff", "one\r\ntwo", "--to", "claude"]),
    (f'{C} /c "{S}" handoff "{THREE}"', ["handoff", "one"], ["handoff", THREE]),
    ('cmd /c ccx handoff "one\n\ntwo"', ["handoff", "one"], ["handoff", "one\n\ntwo"]),
    (f'{C} /c ""{S}" handoff "one  \ntwo""', ["handoff", "one"], ["handoff", "one  \ntwo"]),
    (f'{C} /c ""{S}" handoff "\ntwo""', ["handoff", ""], ["handoff", "\ntwo"]),
    (f'{C} /c ""{S}" handoff "say \\"hi\\"\nC:\\x\\\\" b"', ["handoff", 'say "hi"'], ["handoff", 'say "hi"\nC:\\x\\', "b"]),
    (f'{C} /c ""{S}" handoff "100% & more!\n%PATH% ^ | > x""', ["handoff", "100% & more!"], ["handoff", "100% & more!\n%PATH% ^ | > x"]),
    # nothing is cut
    ([], ["now"], ["now"]), ("", ["now"], ["now"]), (C, ["now"], ["now"]), (f'{C} /c ""{S}" now"\r\n', ["now"], ["now"]),
    (f'{C} /c ""{S}" handoff "one two""', ["handoff", "one two"], ["handoff", "one two"]),
    ("cmd /c \"ccx now\n\"", ["now"], ["now"]), ('cmd /c "cd x && ccx now --x "a b"\n"', ["now", "--x", "a b"], ["now", "--x", "a b"]),
    # nothing is, perhaps, but that cannot be told from a text with quotes in it, or one that a batch file passed on
    (f'{C} /c ""C:\\w\\build.cmd" "{THREE}""', ["now"], CUT),
    (f'{C} /c ""C:\\ccx\\build.cmd" "{THREE}""', ["now"], CUT),
    (f'{C} /c "ccx mem add "one" && echo "x\ny""', ["mem", "add", "one"], CUT),
    (f'{C} /c "cd /d C:\\w && ccx mem add "one" 2>&1 && git commit -m "one\n\nmore""', ["mem", "add", "one"], CUT),
    (f'{C} /c "ccx mem add a^&b & echo "x\ny""', ["mem", "add", "a&b"], CUT),
    (f'{C} /c "ccx now|find "x\ny""', ["now"], CUT),
    (f'{C} /k "ccx handoff "one\ntwo""', ["now"], CUT), (f'{C} /k "ccx handoff "one\ntwo""', ["handoff"], CUT),
    (f'{C} /k "ccx handoff "one\ntwo""', ["handoff", "one"], CUT),
    # a part is lost and cannot be put back for certain
    (f'{C} /c "ccx handoff "one\ntwo" 2>&1"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" > log.txt"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" && ccx now"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" --cwd %USERPROFILE%"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff > log "one\ntwo""', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one" && ccx handoff "one\ntwo""', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "say \\"a & b\\"\ntwo""', ["handoff", 'say "a '], CUT),
    (f'{C} /c "cd /d C:\\w && ccx handoff "say \\"hi\\"\ntwo""', ["handoff", 'say "hi"'], CUT),
    (f'{C} /c "cd x && ccx handoff "at %CD%\ntwo""', ["handoff", "at C:\\w"], CUT),
    (f'{C} /v:on /c "ccx handoff "at !CD!\ntwo""', ["handoff", "at C:\\w"], CUT),
    (f'{C} /c "(ccx handoff "one\ntwo")"', ["handoff", "one"], CUT),
    # a batch file of the person's own that passes on what it was given
    (f'{C} /c ""C:\\w\\my.cmd" "{THREE}""', ["handoff", "one"], CUT), (f'{C} /c my.cmd "{THREE}"', ["handoff", "note: one --to x"], CUT),
    (f'{C} /c ""C:\\w\\ccx.bat" "{THREE}""', ["handoff", "one"], CUT), (f'{C} /c ""C:\\w\\ccx.cmd" "{THREE}""', ["handoff", "one"], CUT),
    (f'{C} /c my.cmd "\ntwo"', ["handoff", ""], CUT), (f'my.cmd "{THREE}"', ["handoff", "one"], CUT),
    (f'{C} /c "cd /d C:\\w && ccx.cmd handoff "{THREE}""', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "50%PATH%\ntwo""', ["handoff", "50C:\\bin"], CUT),
    (f'{C} /c ""{S}" handoff one\ntwo"', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "one\ntwo', ["handoff", "one"], CUT),
    # not in quotes: cmd.exe ends the arguments there
    *((f'{C} /c ""{S}" handoff A{x}B\nC"', ["handoff", y], CUT) for x, y in (("->", "A-"), ("&", "A"), ("|", "A"))),
    (f'{C} /c "cd x && ccx handoff A->B\nC"', ["handoff", "A-"], CUT),
    (f'{C} /c "cd x && ccx handoff "say \\"a & b\\"\ntwo""', ["handoff", 'say "a '], CUT),
    # cmd.exe takes a % or ! out of what a batch file passes on, and doubles a ^
    (f'{C} /c my.cmd "50%\ntwo"', ["handoff", "50"], CUT), (f'{C} /c my.cmd "a^b\ntwo"', ["handoff", "a^^b"], CUT),
    (f'{C} /v:on /c "cd x && ccx handoff "done!\ntwo""', ["handoff", "done"], CUT),
    (f'{C} /v:on /c "ccx handoff "one\ntwo" --cwd !HOME!"', ["handoff", "one"], CUT),
    # PowerShell writes a quote within a text as it is, and the arguments end earlier
    *((f'{C} /c ""{S}" handoff --to claude "{x}""', ["handoff", "--to", "claude", y], CUT) for x, y in (
        ('say "a & b"\ntwo', "say a"), ('run "x && y" now\ntwo', "run x"), ('"A -> B"\ntwo', "A -"), ('one\nrun "x && y"', "one"))),
    (f'{C} /c ""{S}" handoff --cwd D:\\R&D "one\ntwo""', ["handoff", "--cwd", "D:\\R"], CUT),
    (f'{C} /c my.cmd "say "a & b"\ntwo"', ["handoff", "say a"], CUT), (f'{C} /c my.cmd "say \\"a b\\"\ntwo"', ["handoff", 'say "a'], CUT),
    (f'{C} /c "ccx mem add see\nhttps://example.com"', ["mem", "add", "see"], CUT), (f'{C} /d/s/c "ccx handoff one\ntwo"', ["handoff", "one"], CUT),
])
def test_the_rest_is_put_back_or_it_is_refused(line, args, want):
    assert got(line, *args) == want


@pytest.mark.parametrize("line, raw, args, want", [
    # a window, or a batch file: the line that started it does not show what ccx was given
    (C, 'handoff "one', ["handoff", "one"], CUT), (f'{C} /c go.cmd', 'handoff "one', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "%TEXT%""', 'handoff "one', ["handoff", "one"], CUT),
    (f'{C} /c my.cmd "x\ny"', 'handoff "of its own', ["handoff", "of its own"], CUT),
    (C, 'handoff "he said \\"hi\\"', ["handoff", 'he said "hi"'], CUT),
    (C, 'handoff "one" two', ["handoff", "one", "two"], ["handoff", "one", "two"]), (C, "", [], []),
    (C, 'now --cwd "C:\\a b\\"', ["now", "--cwd", 'C:\\a b"'], ["now", "--cwd", 'C:\\a b"']),
    (f'{C} /c ""{S}" handoff "5" pipe""', 'handoff "5" pipe"', ["handoff", "5 pipe"], ["handoff", "5 pipe"])])
def test_what_python_was_given_ends_inside_a_quote(line, raw, args, want):
    assert got(line, *args, raw=raw) == want


@pytest.mark.parametrize("lines, raw, args, want", [
    # each side of a | , and what `for /f` runs, gets a cmd.exe of its own, whose line has the first line only
    ([f'{C}  /S /D /c" "{S}" handoff "run "a "', f'{C} /c ""{S}" handoff "run "a | b" now\ntwo""'], 'handoff "run "a ', ["handoff", "run a"], CUT),
    ([f'{C}  /S /D /c" "{S}" handoff "on " "', f'{C} /c ""{S}" handoff "on " | " it\ntwo""'], 'handoff "on " ', ["handoff", "on "], CUT),
    ([f'{C} /c ccx handoff "one"', f'{C} /c ""C:\\w\\my.cmd" "{THREE}""'], 'handoff "one"', ["handoff", "one"], CUT),
    ([f'{C} /c ccx now', f'{C} /c my.cmd', f'{C} /c "my.cmd "{THREE}""'], "now", ["now"], CUT),
    ([f'{C}  /S /D /c" ccx now "', C], "now ", ["now"], ["now"]),
    ([f'{C} /c ""{S}" handoff "one two" --to claude"', C], 'handoff "one two" --to claude', ["handoff", "one two", "--to", "claude"], ["handoff", "one two", "--to", "claude"]),
    *(([f'{C} /c {x}', C], "now", ["now"], ["now"]) for x in ('"ccx" now', '"ccx now" 2>nul', f'""{S}" now --x "a b"" 2>nul')),
    ([f'{C} /c "ccx handoff "one', C], "handoff one", ["handoff", "one"], CUT), ([f'{C} /c ""{S}" handoff "say "hi" now', C], "handoff say hi now", ["handoff", "say", "hi", "now"], CUT),
    ([f'{C} /c ccx handoff "5\\" pipe', C], 'handoff "5\\" pipe', ["handoff", '5" pipe'], CUT),
    ([f'{C} /c "{S}" handoff "one two"', C], 'handoff "one two"', ["handoff", "one two"], ["handoff", "one two"]), ([f'{C} /c "ccx now"', f'{C} /c "x"\r\n'], "now", ["now"], ["now"]),
    # nothing of what a variable held behind its first line is in the line
    ([f'{C} /c "ccx handoff --to claude "note %TEXT%""'], 'handoff --to claude "note ', ["handoff", "--to", "claude", "note "], CUT),
    # the inner line is what the outer cmd.exe left of it
    ([f'{C}  /S /D /c" ccx handoff "one"', f'{C} /c go.cmd'], 'handoff "one', ["handoff", "one"], CUT),
    ([f'{C} /c ""{S}" handoff "one', f'{C} /c go.cmd'], "handoff one", ["handoff", "one"], CUT),       # /c took the last quote for its own
    ([f'{C} /c ccx handoff "one', C], 'handoff "one', ["handoff", "one"], CUT), ([f'{C} /K ccx.cmd handoff "one'], 'handoff "one', ["handoff", "one"], CUT),
    ([C], 'handoff "say \\"', ["handoff", 'say "'], CUT)])
def test_the_cmd_that_started_this_one_is_looked_at(lines, raw, args, want):
    assert got(lines, *args, raw=raw) == want


@pytest.mark.parametrize("args", [
    ["a", "", "b c", 'q"q', "back\\", 'back\\"', "\\\\srv\\x", 'end\\\\ "x"', "tab\tx"], ["ü 你好", "a\\\\b", '"', '""']])
def test_split_reads_what_python_writes(args):
    assert cmdline.split(subprocess.list2cmdline(args))[:2] == (args, True)


@pytest.mark.parametrize("raw, args", [
    ("handoff 第一行\n第二行", ["handoff", "第一行\n第二行"]),            # Python writes no quotes where there is no blank
    ('handoff "the 5" pipe"', ["handoff", "the 5 pipe"]), ('handoff "ends with a \\"', ["handoff", 'ends with a "'])])
def test_without_cmd_nothing_is_refused(raw, args):
    assert got([], *args, raw=raw) == args


def test_a_whole_text_without_a_blank_is_not_an_open_quote():
    assert got([C], "handoff", "一\n二", raw="handoff 一\n二") == ["handoff", "一\n二"]


def test_a_line_break_behind_the_whole_command_cuts_nothing():
    assert got([f'{C}  /S /D /c" ccx now "', f'"{C}" /d /s /c "build.cmd\n"'], "now", raw="now ") == ["now"]


@pytest.mark.parametrize("line, want", [
    ('"C:\\a b\\python.exe" -X utf8 "C:\\a b\\ccx.py" handoff "see ccx.py now"', ' handoff "see ccx.py now"'),
    ('python -m ccx handoff "see ccx.py now"', ' handoff "see ccx.py now"'),
    ('python.exe "C:\\s\\ccx.exe" now', " now"), ("python C:\\s\\ccx.py", "")])
def test_what_stands_behind_the_script(line, want):
    assert cmdline._behind(line) == want


def test_a_windows_that_cannot_be_asked(monkeypatch):
    def fails(args):
        raise OSError("no such function")
    monkeypatch.setattr(cmdline, "_processes", fails)
    assert cmdline.given(["handoff", "one"]) == ["handoff", "one"]


def test_ccx_stops_before_it_does_anything(monkeypatch, capsys):
    monkeypatch.setattr(cmdline, "_processes", lambda args: ([f'{C} /c "cd x & ccx handoff "{THREE}""'], ""))
    monkeypatch.setattr(sys, "argv", ["ccx.py", "handoff", "one"])
    monkeypatch.setattr(cli, "parse", lambda argv: pytest.fail("went on"))
    assert cli.main() == 3
    said = json.loads(capsys.readouterr().out)
    assert said["ok"] is False and CUT in said["error"] and "--file" in said["error"]


def test_ccx_goes_on_with_the_whole_text(monkeypatch):
    monkeypatch.setattr(cmdline, "_processes", lambda args: ([f'{C} /c ""{S}" handoff "{THREE}""'], ""))
    monkeypatch.setattr(sys, "argv", ["ccx.py", "handoff", "one"])
    monkeypatch.setattr(cli, "parse", lambda argv: (_ for _ in ()).throw(KeyError(tuple(argv))))
    with pytest.raises(KeyError) as e:
        cli.main()
    assert e.value.args[0] == ("handoff", THREE) and sys.argv == ["ccx.py", "handoff", THREE]     # a run in the background is started from sys.argv


# ---- the real cmd.exe -------------------------------------------------------------------------------------------
win = pytest.mark.skipif(os.name != "nt", reason="cmd.exe is Windows-only")
SHOW = ("import json, sys\nfrom pathlib import Path\nsys.path.insert(0, {!r})\nfrom ccx import cmdline\n"
        "try: said = cmdline.given(sys.argv[1:])\nexcept ValueError as e: said = str(e)\n"
        "with open(Path(__file__).with_name('said'), 'a', encoding='utf-8') as f: f.write(json.dumps(said) + '\\n')\n"
        "print(json.dumps(said))\n")


def said(script):
    """What ccx had each time it was started; its output may be piped or written elsewhere."""
    f = script.parent.parent / "said"
    lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    f.unlink(missing_ok=True)
    return [json.loads(x) for x in lines]


@pytest.fixture
def script(tmp_path):
    home = tmp_path / "a b"
    (home / "bin").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "ccx.cmd", home / "bin" / "ccx.cmd")
    (home / "ccx.py").write_text(SHOW.format(str(ROOT)), encoding="utf-8")
    return home / "bin" / "ccx.cmd"


TEXTS = [THREE, "one", "one\r\ntwo", "wow!\nand 50% of ^ it & more | <x>!\n", "\nstarts empty", "你好！\n第二行", "a\n" + "long " * 1200,
         "x" * 6000 + "\nlast", "blanks at the end  \t \nlast"]


def through(shell, script, text, tmp_path):
    if shell == "CreateProcess":
        argv = [str(script), "handoff", "--to", "claude", text, "end"]
    else:
        if not (exe := shutil.which(shell)):
            pytest.skip(f"no {shell}")
        (tmp_path / "text.txt").write_text(text, encoding="utf-8", newline="")
        run_it = (f"$t = [IO.File]::ReadAllText('{tmp_path / 'text.txt'}'); [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                  f"& '{script}' handoff --to claude $t end")
        argv = [exe, "-NoProfile", "-NonInteractive", "-Command", run_it]
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=120)
    had = said(script)
    assert len(had) == 1 or not had and p.returncode and p.stderr, (had, p.returncode, p.stdout, p.stderr)
    return had[0] if had else None                      # None: ccx was not started, and cmd.exe says so


@win
@pytest.mark.parametrize("text", TEXTS, ids=range(len(TEXTS)))
@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_every_line_arrives(script, shell, text, tmp_path):
    assert through(shell, script, text + " .", tmp_path) == ["handoff", "--to", "claude", text + " .", "end"]


@win
@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_lines_without_a_blank(script, shell, tmp_path):
    """PowerShell puts quotes around them; Python does not, and then it cannot be told where the text ends."""
    got = through(shell, script, "第一行\n第二行", tmp_path)
    assert CUT in got if shell == "CreateProcess" else got == ["handoff", "--to", "claude", "第一行\n第二行", "end"], got


@win
@pytest.mark.parametrize("text", ['say "a & b"\ntwo', 'run "x && y" now\ntwo', 'rename "A -> B"\ntwo', 'one\nrun "x && y"', 'say "hi there"\ntwo',
                                  'run "a | b" now\ntwo', 'run "pytest -q | tail" first\nthen fix X', 'split on " | " first\ntwo', '"x | y"\ntwo'])
@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_quotes_in_the_text(script, shell, text, tmp_path, monkeypatch):
    """PowerShell drops the quotes, for every program, and so a text can be two arguments; no line is lost without a word."""
    monkeypatch.chdir(tmp_path)
    got = through(shell, script, text, tmp_path)
    assert got is None or CUT in got or " ".join(got).replace('"', "") == f"handoff --to claude {text} end".replace('"', ""), got


@win
@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_a_ccx_cmd_of_the_persons_own(script, shell, tmp_path):
    """Two lines, a fixed python.exe: it does not have to know about this. A venv's python.exe starts another one."""
    own = tmp_path / "own" / "ccx.cmd"
    own.parent.mkdir()
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "venv")], check=True)
    for exe in (sys.executable, tmp_path / "venv" / "Scripts" / "python.exe"):
        own.write_text(f'@echo off\r\n"{exe}" -X utf8 "{script.parent.parent / "ccx.py"}" %*\r\n', encoding="utf-8", newline="")
        shutil.copy(own, script)
        assert through(shell, script, THREE + " .", tmp_path) == ["handoff", "--to", "claude", THREE + " .", "end"], exe


@win
@pytest.mark.parametrize("text", ["第一行\n第二行", THREE + " .", 'the 5" pipe', "ends with \\", 'say "a | b"\ntwo'])
def test_without_cmd_all_is_as_given(script, text):
    """`python ccx.py`, and how ccx starts itself again in the background."""
    p = subprocess.run([sys.executable, str(script.parent.parent / "ccx.py"), "run", "--bg", text], capture_output=True, text=True, encoding="utf-8")
    assert said(script) == [["run", "--bg", text]], (p.stdout, p.stderr)


@win
def test_what_arrived_whole_can_be_passed_on(script, tmp_path):
    """ccx.cmd, then ccx again with the text, as `run --bg` does: that one has a cmd.exe further up, whose line is not its own."""
    again = script.parent.parent / "ccx.py"
    again.write_text(again.read_text(encoding="utf-8") + "if said[-1] != '--again': import subprocess; subprocess.run([sys.executable, __file__, *said, '--again'])\n",
                     encoding="utf-8")
    p = subprocess.run([str(script), "run", "第一行\n第二行 ."], capture_output=True, text=True, encoding="utf-8")
    assert said(script) == [["run", "第一行\n第二行 ."], ["run", "第一行\n第二行 .", "--again"]], (p.stdout, p.stderr)
    p = subprocess.run([sys.executable, str(again), "run", "第一行\n第二行"], capture_output=True, text=True, encoding="utf-8")
    assert said(script) == [["run", "第一行\n第二行"], ["run", "第一行\n第二行", "--again"]], (p.stdout, p.stderr)


@win
def test_in_a_pipe(script, tmp_path):
    def run(command, *want):
        p = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
        assert [x if isinstance(x, list) else CUT in x and CUT for x in said(script)] == list(want), (command, p.stdout, p.stderr)
    run(f'cmd.exe /c ""{script}" handoff "a b" | more"', ["handoff", "a b"])
    run(f'cmd.exe /c "echo x | "{script}" now"', ["now"])
    run(f'cmd.exe /c ""{script}" handoff "one\ntwo" | more"', CUT)
    other = tmp_path / "other.cmd"
    for body in (f'call "{script}" handoff "%~1" | findstr o', f'for /f "delims=" %%i in (\'""{script}" handoff "%~1""\') do echo %%i'):
        other.write_text(f'@echo off\r\n{body}\r\n', encoding="utf-8")
        run([str(other), "one two"], ["handoff", "one two"])
        run([str(other), "one x\ntwo"], CUT)


@win
def test_a_text_too_long_for_cmd_is_an_error_not_a_part(script):
    p = subprocess.run([str(script), "handoff", "one\n" + "long " * 3000, "end"], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode or isinstance(json.loads(p.stdout), str), p.stdout[:300]


@win
def test_within_a_longer_command_it_is_refused(script, tmp_path):
    other = tmp_path / "other.cmd"
    other.write_text(f'@echo off\r\ncall "{script}" now\r\n', encoding="utf-8")
    p = subprocess.run([str(other), THREE + " ."], capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, p.stdout + p.stderr           # nothing was lost, which cannot be told
    other.write_text(f'@echo off\r\ncall "{script}" handoff %*\r\n', encoding="utf-8")
    p = subprocess.run([str(other), THREE + " ."], capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, (p.stdout, p.stderr)
    for body, text in (("%*", "50% done\ntwo ."), ("%*", "50%\ntwo ."), ("%*", "a^b\ntwo ."), ("%~1", THREE + " ."), ('"%~1"', "all of it\ntwo ."), ("--to claude %1", 'say "a & b"\ntwo')):
        other.write_text(f'@echo off\r\ncall "{script}" handoff {body}\r\n', encoding="utf-8")
        p = subprocess.run([str(other), text], capture_output=True, text=True, encoding="utf-8")
        assert CUT in p.stdout, (body, text, p.stdout, p.stderr)
    other.write_text(f'@echo off\r\ncall "{script}" handoff "%TEXT%" --to "a b"\r\n', encoding="utf-8")
    other2 = tmp_path / "piped.cmd"
    for body in (f'echo x | "{script}" handoff "%TEXT%"', f'cmd /c ""{script}" handoff "%TEXT%""'):
        other2.write_text(f'@echo off\r\n{body}\r\n', encoding="utf-8")
        for text, want in (("one\ntwo", CUT), ("one two", ["handoff", "one two"])):
            said(script)
            p = subprocess.run([str(other2)], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "TEXT": text})
            had = said(script)
            assert len(had) == 1 and (CUT in had[0] if want == CUT else had[0] == want), (body, text, had, p.stdout, p.stderr)
    for text, want in (("one\ntwo", None), ("one two", ["handoff", "one two", "--to", "a b"])):
        p = subprocess.run([str(other)], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "TEXT": text})
        assert CUT in p.stdout if want is None else json.loads(p.stdout) == want, (p.stdout, p.stderr)
    for command, why in ((f'"{script}" handoff A->B\nC', CUT), (f'cd /d "{tmp_path}" && "{script}" handoff "say \\"a & b\\"\ntwo"', CUT),
                         (f'cd /d "{tmp_path}" && "{script}" handoff "50%\ntwo"', CUT)):
        p = subprocess.run(f'cmd.exe /c "{command}"', capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
        assert why in said(script)[-1], (command, p.stdout, p.stderr)
    p = subprocess.run(["cmd.exe", "/q"], input=f'"{script}" handoff "one\ntwo"\n"{script}" now\n', capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout and '["now"]' in p.stdout, (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c ""{script}" mem add "one" 2>&1 && echo "x\ny""', capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c ""{script}" now --x "a b"\n"', capture_output=True, text=True, encoding="utf-8")
    assert json.loads(p.stdout) == ["now", "--x", "a b"], (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c ""{script}" handoff "one\ntwo" 2>&1"', capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c "cd /d "{tmp_path}" && "{script}" handoff "one\ntwo""', capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, (p.stdout, p.stderr)
