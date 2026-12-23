import json, os, sys, time
from ccx import cmdline
def test_time():
    t = time.perf_counter(); a = cmdline._processes(["x"]); b = time.perf_counter(); cmdline._processes(["x"]); c = time.perf_counter()
    print("TIMING", round((b-t)*1000, 2), round((c-b)*1000, 2), a)
    assert 0, ("TIMING", round((b-t)*1000, 2), round((c-b)*1000, 2), a)
