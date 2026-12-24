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
KEPT = HERE / "exam" / "量总结-结果"
env["TRIAL"] = str(HERE / "trial.py")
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
srv = subprocess.Popen([sys.executable, HERE / "srv4.py"])
# a shell around it, as in life: what is typed too early or too late lands at its prompt, in sight
t = PtyProcess.spawn(["cmd.exe", "/q", "/k", "prompt READY$G"], env={**{k: v for k, v in env.items() if k != "PYTHONUTF8"}, "DEEPSEEK_API_KEY": KEY}, dimensions=(50, 200))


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
def done(n):              # the last of the three folders it looks through
    end = time.monotonic() + 1000
    while time.monotonic() < end:
        if "".join(screen)[n:].count("个文件：") >= 3:
            return True
        time.sleep(0.5)
    return False


def go(args, stop=None):
    n = len("".join(screen))
    t.write(f'"{sys.executable}" "{HERE / "exam" / "量总结.py"}" {args}\r')
    if stop:
        print("started:", until("第 1 遍", 60, n))
        time.sleep(stop)
        at = time.monotonic()
        t.write("\x03")
        print("answered Ctrl+C:", until("正在停下", 60, n), f"after {time.monotonic() - at:.1f} s")
    print(args or "all", "back at the prompt:", done(n) and until("READY>", 60, "".join(screen).rindex("个文件：")))
    time.sleep(2)


try:
    until("READY>", 20)
    t.write("chcp 936\r")
    time.sleep(1)
    go("--small")
    go("--small")          # nothing left to do: must not say a key was left
    go("", 15)
finally:
    srv.kill()
    ps.kill()
shown = "".join(screen)
print(shown)
print("== screen:", any(b in shown for b in BITS), "| command lines:", hits or False, seen[0], "looked at")
for top in (Path.home() / ".claude", Path(env["TEMP"]), KEPT):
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
                       "-match 'claude|ccx.py|exam' -and $_.ProcessId -ne $PID } | ForEach-Object { $_.Name + ' ' + $_.CommandLine }"],
                      capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
print("== still running:", left.strip() or "nothing")
t.terminate(force=True)

import json
d = json.loads((KEPT / "results.json").read_text(encoding="utf-8"))
print("== results", len(d["results"]), "paid", d["paid"], "held", d["held"], {v: sum(r["verdict"] == v for r in d["results"]) for v in ("pass", "issues", "unclear", "not-run")})
print("== errors", {str(r.get("error"))[:200] for r in d["results"] if r.get("error")}, [p.name for p in KEPT.iterdir()])
