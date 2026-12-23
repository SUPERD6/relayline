"""What a transient failure looks like on Windows: not for main."""
import os, subprocess, sys, tempfile, threading, time, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccx import gitconfig
top = Path(tempfile.mkdtemp())
print(sys.version, os.devnull)
for name in ("nul", os.devnull, "no-such"):
    for base in (top, top / "none"):
        try:
            os.scandir(base / name).close(); print(name, base == top, "opened")
        except OSError as e:
            print(name, base == top, type(e).__name__, getattr(e, "winerror", None), e.errno)
        try:
            print("  _hook_files", gitconfig._hook_files(base / name))
        except Exception as e:
            print("  raised", type(e).__name__, e)
repo = top / "r"; subprocess.run(["git", "init", "-q", str(repo)], check=True)
cfg, why = repo / ".git" / "config", collections.Counter()
stop = time.time() + 60
def write():
    n = 0
    while time.time() < stop:
        n += 1; r = subprocess.run(["git", "config", "x.y", str(n)], cwd=repo, capture_output=True, text=True); why["writes"] += 1
        if r.returncode: why["write failed: " + r.stderr.strip()[-120:].replace(str(top), "")] += 1
def read():
    while time.time() < stop:
        r = subprocess.run(["git", "config", "--file", str(cfg), "--includes", "--list", "-z"], capture_output=True, text=True); why["reads"] += 1
        if r.returncode: why["git read failed %s: %s" % (r.returncode, r.stderr.strip()[-160:].replace(str(top), ""))] += 1
def raw():
    while time.time() < stop:
        why["raw"] += 1
        try: cfg.read_bytes()
        except OSError as e: why["raw %s %s" % (type(e).__name__, getattr(e, "winerror", None))] += 1
        if not cfg.exists(): why["raw: exists() said no"] += 1
ts = [threading.Thread(target=f) for f in (write, read, read, raw)]
[t.start() for t in ts]; [t.join() for t in ts]
for k, v in sorted(why.items()): print(v, k)
