"""Runs the trial with a made-up key and looks for it on the screen, in every command line and in what is left on disk."""
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY = "sk-FAKE7391kqzvbn20586mwxrtyplj44"
BITS = {KEY[i:i + 10] for i in range(3, len(KEY) - 9)}
subprocess.run([sys.executable, HERE / "mk.py", HERE / "trial.py", HERE / "smoke.py"], check=True)
s = (HERE / "smoke.py").read_text(encoding="utf-8")
s = s.replace("KEY = ask_key()", f"KEY = '-'.join(['sk', '{KEY[3:]}'])").replace('.parent / "src" / "ccx.py"', '.parent.parent / "ccx.py"')
if os.environ.get("MODE") == "slow":
    s = s.replace("timeout=3600", "timeout=20")
(HERE / "smoke.py").write_text(s, encoding="utf-8")
ps = subprocess.Popen(["powershell", "-NoProfile", "-Command",
                       "while (1) { (Get-CimInstance Win32_Process).CommandLine; Start-Sleep -Milliseconds 50 }"],
                      stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
hits, seen = set(), [0]


def watch():
    for line in ps.stdout:
        seen[0] += 1
        if any(b in line for b in BITS):
            hits.add(line.strip()[:300])


threading.Thread(target=watch, daemon=True).start()
srv = subprocess.Popen([sys.executable, HERE / "srv2.py"])
try:
    p = subprocess.run([sys.executable, HERE / "smoke.py"], capture_output=True, text=True, encoding="utf-8", timeout=900)
finally:
    srv.kill()
    ps.kill()
print(p.stdout, p.stderr)
print("== screen:", any(b in p.stdout + p.stderr for b in BITS), "| command lines:", hits or False, seen[0], "looked at")
for top in (Path.home() / ".claude", Path(os.environ["TEMP"])):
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
