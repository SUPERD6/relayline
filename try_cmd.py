import os, subprocess, sys, tempfile
os.chdir(tempfile.mkdtemp())
open("bad3.cmd", "w").write("@exit /b 3\n")
open("good.cmd", "w").write("@exit /b 0\n")
open("setx.cmd", "w").write("@set X=7\n")
open("npmlike.cmd", "w").write('@ECHO off\r\nSETLOCAL\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "python" -c "import sys;sys.exit(4)"\r\n')
os.mkdir("sub"); open("sub/here.txt", "w").write("x")
PY = "python -c \"import sys;sys.exit(%d)\""
def run(name, cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    print(f"{name:34} exit={r.returncode} out={r.stdout!r} err={r.stderr[:160]!r}", flush=True)
STOP = "(if not errorlevel 0 (echo ccx: line %d failed>&2& exit))& (if errorlevel 1 (echo ccx: line %d failed>&2& exit))"
def chain(lines):
    out = []
    for i, x in enumerate(lines):
        out.append(x)
        if i < len(lines) - 1:
            out.append(STOP % (i + 1, i + 1))
    return "& ".join(out)
run("two lines as is", "echo one\necho two")
run("two lines, second fails", "echo one\n" + PY % 5)
run("crlf", "echo one\r\necho two")
run("cr", "echo one\recho two")
run("tail newline", "echo one\n")
run("tail newline crlf fail", PY % 5 + "\r\n")
for n in ("bad3.cmd", "good.cmd", "npmlike.cmd", PY % 3, PY % -1073741819, "cd nope", "nosuchprog", "del nope", "type nope", "dir nope"):
    run("alone: " + n[:26], n)
    run("&&: " + n[:26], n + "&& echo went on")
    run("call &&: " + n[:26], "call " + n + "&& echo went on")
    run("chain: " + n[:26], chain([n, "echo went on"]))
    run("(x)&&: " + n[:26], f"({n})&& echo went on")
for n in ("nosuchprog || echo fallback", PY % 3 + " || echo fallback", PY % 3 + " & echo later", "echo a | findstr a", "echo a | findstr b",
          "if exist nope echo yes", "if exist sub echo yes", "for %i in (1 2) do echo %i", "rem note", ":: note", "echo hi)", "set X=1",
          "cd sub", "python -c \"print('(')\"", "echo a & rem b", "setx.cmd", "@echo off", "pushd sub", "ver>nul", PY % 3 + " || ver>nul"):
    run("alone: " + n[:26], n)
    run("chain: " + n[:26], chain([n, "echo went on [%X%]& cd", PY % 6]))
    run("(chain): " + n[:26], chain([f"({n})", "echo went on", PY % 6]))
    run("(x)&&: " + n[:26], f"({n})&& (echo went on)&& (" + PY % 6 + ")")
run("set then read", chain(["set X=1", "echo [%X%]"]))
run("set then read in program", chain(["set X=1", "python -c \"import os;print(repr(os.environ['X']))\""]))
run("caret", "echo a ^\necho b")
run("quote over lines", "python -c \"print(1)\nprint(2)\"")
run("exit 0 line", chain(["exit 0", PY % 5]))
run("exit /b 2 line", chain(["exit /b 2", "echo no"]))
run("three ok", chain(["echo 1", "echo 2", "echo 3"]))
import shutil
bash = shutil.which("bash"); print(bash)
gb = r"C:\Program Files\Git\bin\bash.exe"
for c in ("a &&", "if true", "echo 'a\nb'", "true"):
    print("bash -n", repr(c), subprocess.run([gb, "--noprofile", "--norc", "-n", "-c", c], capture_output=True).returncode)
print(subprocess.run([gb, "--noprofile", "--norc", "-c", "false\ntrue"]).returncode)
