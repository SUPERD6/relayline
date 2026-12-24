import sys, tempfile, threading
from pathlib import Path
from ccx import queuecopy
def once(top, n):
    root = top / f"r{n}"; root.mkdir(); bad = []; go = threading.Barrier(9)
    def look():
        go.wait()
        for _ in range(40):
            try: queuecopy.own_folder(root)
            except ValueError as e: bad.append(str(e)[:20])
    def make():
        go.wait(); (root / ".ccx").mkdir(); (root / ".ccx" / "queue").mkdir()
    ts = [threading.Thread(target=look) for _ in range(8)] + [threading.Thread(target=make)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return len(bad)
with tempfile.TemporaryDirectory() as d:
    got = [once(Path(d).resolve(), n) for n in range(600)]
print(sys.argv[1], sys.version.split()[0], "wrong refusals:", sum(got), "in", sum(map(bool, got)), "of", len(got), "projects", flush=True)
sys.exit(sys.argv[1] == "new" and any(got))
