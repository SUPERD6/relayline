"""Trial, never merged: what the later of two same commands answers on Windows (#2365)."""
import json
import os
import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import test_grants_dispatch_1358 as t


@pytest.mark.parametrize("n", range(16))
def test_answers(n):
    t.DispatchEnv.test_it = lambda self: once(self, n)
    import unittest
    r = unittest.TextTestRunner(verbosity=0).run(t.DispatchEnv("test_it"))
    assert r.wasSuccessful()


def once(self, n):
    c, end, i = Counter(), time.monotonic() + 420, 0
    log = Path(self.tmp.name) / "trial.log"
    self.env["TRIAL_LOG"] = str(log)
    while time.monotonic() < end:
        i += 1
        argv = ["run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read", *self.here, f"inspect n{i}"]
        gid = self.issue(argv)
        w = 1.0 if n % 2 else random.uniform(.2, 2.0)
        self.env["TMPW"] = str(w)
        log.write_text("")
        t0 = time.monotonic()
        with ThreadPoolExecutor(2) as pool:
            rs = list(pool.map(lambda _: self.run_it(argv, gid), range(2)))
        took = time.monotonic() - t0
        late = [r for r in rs if r.get("delegated") is False]
        said = log.read_text(encoding="utf-8")
        c["log: note" if "note(" in said else "log: end" if "end " in said else "log: none"] += 1
        for r in late:
            k = ("ended" if r["state"] == "finished" else "same") if r.get("same_task") else (r.get("grant") or {}).get("refused") or "THIRD"
            c[k] += 1
            if k == "ended":
                ids = [x["run_id"] for x in rs]
                c["right id" if ids[0] == ids[1] else "WRONG"] += 1
        if len(late) != 1 or "THIRD" in k or "note(" in said:
            print(f"TRIAL-ODD n{n} i{i} w={w:.3f} took={took:.2f}", json.dumps([{x: r.get(x) for x in ("run_id", "delegated", "why", "error", "grant", "same_task", "advice", "next", "duration_s")} for r in rs]), said.replace("\n", " | "), flush=True)
    print(f"TRIAL-SUM n{n} {i} times {dict(c)}", flush=True)
