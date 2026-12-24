"""Runs the trial in a real Windows console with a made-up key pasted into it, and looks for the key on the screen, in
every command line and in what is left on disk. PASTE goes before the key; STOP_AFTER seconds, Ctrl+C is pressed, TWICE
or once."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from winpty import PtyProcess

HERE = Path(__file__).resolve().parent
KEY = "-".join(["sk", "FAKE7391kqzvbn20586mwxrtyplj44"])
BITS = {KEY[i:i + 10] for i in range(3, len(KEY) - 9)}
env = os.environ
subprocess.run([sys.executable, HERE / "mk.py", HERE / "trial.py", HERE / "smoke.py"], check=True)
s = (HERE / "smoke.py").read_text(encoding="utf-8").replace('.parent / "src" / "ccx.py"', '.parent.parent / "ccx.py"')
if env.get("LIMIT"):
    assert "+ 3600" in s
    s = s.replace("+ 3600", "+ " + env["LIMIT"])
if env.get("STUCK"):                 # a `ccx stop` that never answers
    n = s.count('run(*CCX, "stop", "--all")')
    assert n == 2 and s.count("timeout=60, **own") == 1
    s = s.replace('run(*CCX, "stop", "--all")', 'run(sys.executable, "-c", "import time; time.sleep(99)")').replace("timeout=60, **own", "timeout=5, **own")
(HERE / "smoke.py").write_text(s, encoding="utf-8")
(Path(env["TEMP"]) / "claude-1234-cwd").write_text("x", encoding="utf-8")       # Claude Code leaves such files there
ps = subprocess.Popen(["powershell", "-NoProfile", "-Command",
                       "while (1) { (Get-CimInstance Win32_Process).CommandLine; Start-Sleep -Milliseconds 50 }"],
                      stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
hits, seen, screen = set(), [0], []


def watch():
    for line in ps.stdout:
        seen[0] += 1
        if any(b in line for b in BITS):
            hits.add(line.strip()[:300])


threading.Thread(target=watch, daemon=True).start()
srv = subprocess.Popen([sys.executable, HERE / "srv2.py"])
# a shell around it, as in life: what is typed too early or too late lands at its prompt, in sight
t = PtyProcess.spawn(["cmd.exe", "/q", "/k", "prompt READY$G"], dimensions=(50, 200))


def read():
    while True:
        try:
            screen.append(t.read(4096))
        except EOFError:
            return


def until(what, limit, since=0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if what in "".join(screen)[since:]:
            return True
        time.sleep(0.1)
    return False


threading.Thread(target=read, daemon=True).start()
try:
    until("READY>", 20)
    n = len("".join(screen))
    t.write(f'"{sys.executable}" "{HERE / "smoke.py"}" {env.get("ARGS", "")}\r')
    print("asked:", until("密钥（不会显示）", 60))
    time.sleep(1)
    t.write(env.get("PASTE", "").replace("n", "\r") + KEY + "\r")
    if env.get("STOP_AFTER"):
        print("job started:", until(env.get("STOP_IN") or "第 1 件", 200))
        time.sleep(float(env["STOP_AFTER"]))
        at = time.monotonic()
        t.write("\x03")
        print("answered Ctrl+C:", until("正在停下", 60), f"after {time.monotonic() - at:.1f} s")
        if env.get("TWICE"):
            time.sleep(1)
            t.write("\x03")
        print("back at the prompt:", until("READY>", 240, len("".join(screen)) - 5), f"after {time.monotonic() - at:.1f} s")
    else:
        print("back at the prompt:", until("READY>", 900, n + 200))
    time.sleep(3)
finally:
    srv.kill()
    ps.kill()
shown = "".join(screen)
print(shown)
print("== screen:", any(b in shown for b in BITS), "| command lines:", hits or False, seen[0], "looked at")
for top in (Path.home() / ".claude", Path(env["TEMP"])):
    files = [f for f in top.rglob("*") if f.is_file()]
    bad = []
    for f in files:
        try:
            data = f.read_bytes()
        except OSError:
            continue
        if any(b.encode() in data for b in BITS):
            bad.append(str(f))
    print("==", top, len(files), "files, with the key:", bad)
left = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
                       "-match 'claude|ccx.py|smoke.py' -and $_.ProcessId -ne $PID } | ForEach-Object { $_.Name + ' ' + $_.CommandLine }"],
                      capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
print("== still running:", left.strip() or "nothing")
t.terminate(force=True)
