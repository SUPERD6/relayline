"""The test of #1840 over and over, several at once: not for main."""
import os, subprocess, sys, threading, time, collections
log = os.environ["CCX_DBG_1840"]; until = time.time() + float(sys.argv[1]); n = collections.Counter(); lock = threading.Lock()
T = "tests/test_mcp_practice.py::TestPractice::test_a_first_start_that_was_cut_short_is_made_good"
def one():
    while time.time() < until:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", T], capture_output=True, text=True, encoding="utf-8", errors="replace")
        with lock:
            n["runs"] += 1
            if r.returncode:
                n["red"] += 1
                if n["red"] < 4: print([x[:600] for x in r.stdout.splitlines() if x.startswith("E  ")][:6], flush=True)
ts = [threading.Thread(target=one) for _ in range(int(sys.argv[2]))]
[t.start() for t in ts]; [t.join() for t in ts]
print(dict(n))
if os.path.exists(log):
    rows = open(log, encoding="utf-8", errors="replace").read().splitlines()
    print(len(rows), "rows"); print("\n".join(x[:1500] for x in rows[:60]))
