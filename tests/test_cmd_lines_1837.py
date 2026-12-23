"""#1837: cmd.exe ends the command line of a batch file at the first line break, so a handoff of three lines given through
`bin/ccx.cmd` was saved as its first line, and ccx said that all was well."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import cmdline

ROOT = Path(__file__).resolve().parent.parent
THREE = "one\ntwo\nthree"
C, S = r"C:\WINDOWS\system32\cmd.exe", r"C:\a b\bin\ccx.cmd"
CUT = "only the first line of the text arrived"
MAYBE = "it cannot be seen whether the whole text arrived"


def got(line, *args, raw=""):
    try:
        return cmdline.whole(list(args), line, raw)
    except ValueError as e:
        return CUT if str(e).startswith(CUT) else MAYBE if MAYBE in str(e) else str(e)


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
    (None, ["now"], ["now"]), ("", ["now"], ["now"]), (C, ["now"], ["now"]), (f'{C} /c ""{S}" now"\r\n', ["now"], ["now"]),
    (f'{C} /c ""{S}" handoff "one two""', ["handoff", "one two"], ["handoff", "one two"]),
    # the break is in what another batch file was given, which then called ccx.cmd
    (f'{C} /c ""C:\\w\\build.cmd" "{THREE}""', ["now"], ["now"]), (f'{C} /c ""C:\\w\\build.cmd" "{THREE}""', [], []),
    (f'{C} /c ""C:\\ccx\\build.cmd" "{THREE}""', ["now"], ["now"]),
    # ccx's own part of the line ended before the break
    (f'{C} /c "ccx mem add "one" && echo "x\ny""', ["mem", "add", "one"], ["mem", "add", "one"]),
    (f'{C} /c "cd /d C:\\w && ccx mem add "one" 2>&1 && git commit -m "one\n\nmore""', ["mem", "add", "one"], ["mem", "add", "one"]),
    (f'{C} /c "ccx mem add a^&b & echo "x\ny""', ["mem", "add", "a&b"], ["mem", "add", "a&b"]),
    (f'{C} /c "ccx now|find "x\ny""', ["now"], ["now"]),
    # a window that stays open: its later commands see the line it was opened with
    (f'{C} /k "ccx handoff "one\ntwo""', ["now"], ["now"]), (f'{C} /k "ccx handoff "one\ntwo""', ["handoff"], ["handoff"]),
    (f'{C} /k "ccx handoff "one\ntwo""', ["handoff", "one"], MAYBE),
    # a part is lost and cannot be put back for certain
    (f'{C} /c "ccx handoff "one\ntwo" 2>&1"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" > log.txt"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" && ccx now"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one\ntwo" --cwd %USERPROFILE%"', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff > log "one\ntwo""', ["handoff", "one"], CUT),
    (f'{C} /c "ccx handoff "one" && ccx handoff "one\ntwo""', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "say \\"a & b\\"\ntwo""', ["handoff", 'say "a '], CUT),
    (f'{C} /c "cd /d C:\\w && ccx handoff "say \\"hi\\"\ntwo""', ["handoff", 'say "hi"'], MAYBE),
    (f'{C} /c "cd x && ccx handoff "at %CD%\ntwo""', ["handoff", "at C:\\w"], MAYBE),
    (f'{C} /v:on /c "ccx handoff "at !CD!\ntwo""', ["handoff", "at C:\\w"], CUT),
    (f'{C} /c "(ccx handoff "one\ntwo")"', ["handoff", "one"], MAYBE),
    # a batch file of the person's own that passes on what it was given
    (f'{C} /c ""C:\\w\\my.cmd" "{THREE}""', ["handoff", "one"], MAYBE), (f'{C} /c my.cmd "{THREE}"', ["handoff", "note: one --to x"], MAYBE),
    (f'{C} /c ""C:\\w\\ccx.bat" "{THREE}""', ["handoff", "one"], MAYBE), (f'{C} /c ""C:\\w\\ccx.cmd" "{THREE}""', ["handoff", "one"], CUT),
    (f'{C} /c my.cmd "\ntwo"', ["handoff", ""], MAYBE), (f'my.cmd "{THREE}"', ["handoff", "one"], MAYBE),
    (f'{C} /c "cd /d C:\\w && ccx.cmd handoff "{THREE}""', ["handoff", "one"], MAYBE),
    (f'{C} /c ""{S}" handoff "50%PATH%\ntwo""', ["handoff", "50C:\\bin"], CUT),
    (f'{C} /c ""{S}" handoff one\ntwo"', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "one\ntwo', ["handoff", "one"], CUT),
    (f'{C} /c ""{S}" handoff "one\ntwo""', [], CUT),
    # not in quotes: cmd.exe takes the text itself for commands
    *((f'{C} /c ""{S}" handoff A{x}B\nC"', ["handoff", y], CUT) for x, y in (("->", "A-"), ("&", "A"), ("|", "A"))),
    (f'{C} /c "cd x && ccx handoff A->B\nC"', ["handoff", "A-"], MAYBE),
    (f'{C} /c "cd x && ccx handoff "say \\"a & b\\"\ntwo""', ["handoff", 'say "a '], MAYBE),
    # cmd.exe takes a % or ! out of what a batch file passes on, and doubles a ^
    (f'{C} /c my.cmd "50%\ntwo"', ["handoff", "50"], MAYBE), (f'{C} /c my.cmd "a^b\ntwo"', ["handoff", "a^^b"], MAYBE),
    (f'{C} /v:on /c "cd x && ccx handoff "done!\ntwo""', ["handoff", "done"], MAYBE),
    (f'{C} /v:on /c "ccx handoff "one\ntwo" --cwd !HOME!"', ["handoff", "one"], CUT),
    (f'{C} /k "ccx handoff "a\ntwo""', ["handoff"], ["handoff"]),
])
def test_the_rest_is_put_back_or_it_is_refused(line, args, want):
    assert got(line, *args) == want


@pytest.mark.parametrize("line, raw, args, want", [
    # a window, or a batch file: the line that started it does not show what ccx was given
    (C, 'handoff "one', ["handoff", "one"], MAYBE), (f'{C} /c go.cmd', 'handoff "one', ["handoff", "one"], MAYBE),
    (f'{C} /c "ccx handoff "%TEXT%""', 'handoff "one', ["handoff", "one"], MAYBE),
    (f'{C} /c my.cmd "x\ny"', 'handoff "of its own', ["handoff", "of its own"], MAYBE),
    (C, 'handoff "one" two', ["handoff", "one", "two"], ["handoff", "one", "two"]), (C, "", [], []),
    (C, 'now --cwd "C:\\a b\\"', ["now", "--cwd", 'C:\\a b"'], ["now", "--cwd", 'C:\\a b"']),
    (f'{C} /c ""{S}" handoff "5" pipe""', 'handoff "5" pipe"', ["handoff", "5 pipe"], ["handoff", "5 pipe"])])
def test_what_python_was_given_ends_inside_a_quote(line, raw, args, want):
    assert got(line, *args, raw=raw) == want


def test_a_line_that_could_not_be_read_is_refused():
    with pytest.raises(ValueError, match="cannot be seen whether"):
        cmdline.whole(["now"], "?")


@pytest.mark.parametrize("args", [
    ["a", "", "b c", 'q"q', "back\\", 'back\\"', "\\\\srv\\x", 'end\\\\ "x"', "tab\tx"], ["ü 你好", "a\\\\b", '"', '""']])
def test_split_reads_what_python_writes(args):
    assert cmdline.split(subprocess.list2cmdline(args))[:2] == (args, True)


def run(*args, **env):
    return subprocess.run([sys.executable, str(ROOT / "ccx.py"), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, **env})


def test_ccx_stops_before_it_does_anything():
    p = run("handoff", "one", CCX_CMDLINE=f'{C} /c "cd x & ccx handoff "{THREE}""')
    assert p.returncode == 3 and json.loads(p.stdout)["ok"] is False
    assert MAYBE in json.loads(p.stdout)["error"] and "--file" in p.stdout


# ---- the real cmd.exe -------------------------------------------------------------------------------------------
win = pytest.mark.skipif(os.name != "nt", reason="cmd.exe is Windows-only")
SHOW = ("import json, os, sys\nsys.path.insert(0, {!r})\nfrom ccx import cmdline\n"
        "try: print(json.dumps(cmdline.given(sys.argv[1:])))\n"
        "except ValueError as e: print(json.dumps(str(e)))\nassert 'CCX_CMDLINE' not in os.environ\n")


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
    assert p.stdout.strip(), (p.returncode, p.stderr)
    return json.loads(p.stdout)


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
@pytest.mark.parametrize("n", [7000, 7800, 7900, 7950, 8000, 8020, 8040, 8060, 8080, 8100])
def test_a_long_single_line_arrives_as_before(script, n):
    """The line is read once more (CMDCMDLINE); that must not make the limit lower than it was."""
    text = "x" * (n - len(str(script)))
    before = script.with_name("before.cmd")               # the same file without what this was fixed with
    kept = [x for x in script.read_text(encoding="utf-8").splitlines() if "CMDLINE" not in x and "EnableDelayed" not in x]
    before.write_text("\r\n".join(kept).replace("setlocal DisableDelayedExpansion", "setlocal") + "\r\n", encoding="utf-8", newline="")
    old, now = (subprocess.run([str(x), "handoff", text], capture_output=True, text=True, encoding="utf-8") for x in (before, script))
    if old.stdout.strip():
        assert now.stdout.strip() and json.loads(now.stdout) == ["handoff", text], (n, now.returncode, now.stdout[:200], now.stderr[:300])


@win
def test_a_text_too_long_for_cmd_is_an_error_not_a_part(script):
    p = subprocess.run([str(script), "handoff", "one\n" + "long " * 3000, "end"], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode or isinstance(json.loads(p.stdout), str), p.stdout[:300]


@win
def test_within_a_longer_command_it_is_refused(script, tmp_path):
    other = tmp_path / "other.cmd"
    other.write_text(f'@echo off\r\ncall "{script}" now\r\n', encoding="utf-8")
    p = subprocess.run([str(other), THREE + " ."], capture_output=True, text=True, encoding="utf-8")
    assert json.loads(p.stdout) == ["now"], p.stdout + p.stderr
    other.write_text(f'@echo off\r\ncall "{script}" handoff %*\r\n', encoding="utf-8")
    p = subprocess.run([str(other), THREE + " ."], capture_output=True, text=True, encoding="utf-8")
    assert MAYBE in p.stdout, (p.stdout, p.stderr)
    for body, text in (("%*", "50% done\ntwo ."), ("%*", "50%\ntwo ."), ("%*", "a^b\ntwo ."), ("%~1", THREE + " ."), ('"%~1"', "all of it\ntwo ."), ("--to claude %1", 'say "a & b"\ntwo')):
        other.write_text(f'@echo off\r\ncall "{script}" handoff {body}\r\n', encoding="utf-8")
        p = subprocess.run([str(other), text], capture_output=True, text=True, encoding="utf-8")
        assert MAYBE in p.stdout, (body, text, p.stdout, p.stderr)
    other.write_text(f'@echo off\r\ncall "{script}" handoff "%TEXT%" --to "a b"\r\n', encoding="utf-8")
    for text, want in (("one\ntwo", None), ("one two", ["handoff", "one two", "--to", "a b"])):
        p = subprocess.run([str(other)], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "TEXT": text})
        assert MAYBE in p.stdout if want is None else json.loads(p.stdout) == want, (p.stdout, p.stderr)
    for command, why in ((f'"{script}" handoff A->B\nC', CUT), (f'cd /d "{tmp_path}" && "{script}" handoff "say \\"a & b\\"\ntwo"', MAYBE),
                         (f'cd /d "{tmp_path}" && "{script}" handoff "50%\ntwo"', MAYBE)):
        p = subprocess.run(f'cmd.exe /c "{command}"', capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
        shown = p.stdout + "".join(x.read_text(encoding="utf-8") for x in tmp_path.glob("B"))
        assert why in shown, (command, p.stdout, p.stderr)
    p = subprocess.run(["cmd.exe", "/q"], input=f'"{script}" handoff "one\ntwo"\n"{script}" now\n', capture_output=True, text=True, encoding="utf-8")
    assert MAYBE in p.stdout and '["now"]' in p.stdout, (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c ""{script}" mem add "one" 2>&1 && echo "x\ny""', capture_output=True, text=True, encoding="utf-8")
    assert json.loads(p.stdout.splitlines()[0]) == ["mem", "add", "one"], (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c ""{script}" handoff "one\ntwo" 2>&1"', capture_output=True, text=True, encoding="utf-8")
    assert CUT in p.stdout, (p.stdout, p.stderr)
    p = subprocess.run(f'cmd.exe /c "cd /d "{tmp_path}" && "{script}" handoff "one\ntwo""', capture_output=True, text=True, encoding="utf-8")
    assert MAYBE in p.stdout, (p.stdout, p.stderr)
