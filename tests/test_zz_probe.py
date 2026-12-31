"""Scratch, never merged: the case that was red once on Windows, over and over, with how long each start took."""
import os, time
from pathlib import Path
import pytest
from test_list_next_1226 import TestOneTaskAtATime as T, KEEP
LOG = Path(os.environ["PROBE_LOG"])
END = float(os.environ["PROBE_END"])

class TestProbe(T):
    def working(self, n=1):
        t = time.monotonic()
        try:
            super().working(n)
        finally:
            with open(LOG / f"{os.getpid()}.txt", "a") as f:
                print(n, round(time.monotonic() - t, 1), sorted(x.name for x in self.top.glob("seen-*")), file=f)
for name in dir(T):
    if name.startswith("test_"):
        setattr(TestProbe, name, None)
del T
def make(i):
    def test(self):
        if time.time() > END: self.skipTest("time is up")
        from test_list_next_1226 import TestOneTaskAtATime
        TestOneTaskAtATime.test_a_run_beside_a_batch_and_a_list(self)
    return test
for i in range(1500):
    setattr(TestProbe, f"test_{i:04}", make(i))
