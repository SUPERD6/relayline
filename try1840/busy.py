"""How often a comparison ends in a stop while another process keeps writing the config: not for main."""
import os, subprocess, sys, tempfile, threading, time, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
top = Path(tempfile.mkdtemp()); os.environ["CCX_HUB"] = str(top / "hub")
from ccx import gitconfig
git = lambda at, *a: subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b.c", *a], cwd=at, capture_output=True)
repo = top / "r"; repo.mkdir(); git(repo, "init", "-q"); git(repo, "commit", "-q", "--allow-empty", "-m", "x")
for name in ("once", "again"):
    waits, n, stop = gitconfig.WAITS, collections.Counter(), time.time() + float(sys.argv[1])
    if name == "once": gitconfig.WAITS = ()
    def write():
        i = 0
        while time.time() < stop: i += 1; git(repo, "config", "branch.main.description", str(i)); n["writes"] += 1
    def look():
        while time.time() < stop:
            before = gitconfig.state(repo); n["comparisons"] += 1
            n["unreadable before"] += None in (*before.values(), *before.hooks.values())
            names, risky, _ = gitconfig._settled(before, repo); n["stops"] += bool(risky); n[str(sorted(risky | names))] += 1
    ts = [threading.Thread(target=f) for f in (write, write, look, look)]; [t.start() for t in ts]; [t.join() for t in ts]
    print(name, dict(n), flush=True); gitconfig.WAITS = waits
