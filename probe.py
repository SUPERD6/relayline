import ctypes, os, subprocess, sys, time, struct
lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
def args(pid):
    mib = (ctypes.c_int * 3)(1, 49, pid)          # CTL_KERN, KERN_PROCARGS2
    n = ctypes.c_size_t(0)
    if lib.sysctl(mib, 3, None, ctypes.byref(n), None, 0): return "size errno %d" % ctypes.get_errno()
    buf = ctypes.create_string_buffer(n.value)
    if lib.sysctl(mib, 3, buf, ctypes.byref(n), None, 0): return "read errno %d" % ctypes.get_errno()
    return buf.raw[:n.value]
env = {**os.environ, "CCX_PARENT_RUN": "probe-123"}
ps = {
 "python": [sys.executable, "-c", "import time; time.sleep(30)"],
 "bash loop": ["/bin/bash", "-c", "while :; do sleep 0.5; done"],
 "sleep": ["/bin/sleep", "30"],
 "zsh": ["/bin/zsh", "-c", "sleep 30; true"],
 "sh": ["/bin/sh", "-c", "sleep 30; true"],
 "node": ["node", "-e", "setTimeout(()=>{},30000)"],
}
run = {}
for k, a in ps.items():
    try: run[k] = subprocess.Popen(a, env=env, start_new_session=True)
    except OSError as e: print(k, e)
time.sleep(2)
for k, p in run.items():
    r = args(p.pid)
    print(k, r if isinstance(r, str) else (len(r), struct.unpack_from("=i", r)[0], b"CCX_PARENT_RUN=probe-123" in r.split(b"\0")))
t = time.perf_counter()
pids = [int(x) for x in subprocess.run(["ps", "-axo", "pid="], capture_output=True, text=True).stdout.split()]
t1 = time.perf_counter(); hits = [p for p in pids if isinstance(r := args(p), bytes) and b"CCX_PARENT_RUN=probe-123" in r.split(b"\0")]
print("all", len(pids), "hits", len(hits), "ms", round((time.perf_counter() - t1) * 1000, 1))
print(subprocess.run("sw_vers; csrutil status; ps -axo pid,ppid,pgid,comm | tail -12", shell=True, capture_output=True, text=True).stdout)
for p in run.values(): p.kill()
