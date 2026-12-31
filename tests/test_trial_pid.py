"""Trial, never merged: whose is the number after `ccx stop --all` said stopped?"""
import json
import os
import subprocess
import time

import pytest
import test_stop_all_1353 as whole

from ccx import ledger, runners

OUT = os.environ["TRIAL_OUT"]


def say(**row):
    with open(os.path.join(OUT, f"{os.getpid()}.jsonl"), "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps(row) + "\n")


class One(whole.TestStopAll):
    __test__ = False

    def runTest(self):
        rid, pid = self.agent()
        start = self.record(rid)["pid_start"]
        remote = "20261218-000001-1353"
        folder = self.run_dir(remote)
        folder.mkdir()
        ledger.write_record(folder, dict(run_id=remote, state="running", host="other-machine", pid=12345))
        result = self.ccx("stop", "--all", "--wait", "1")
        out = json.loads(result.stdout)
        row = dict(rid=rid, pid=pid, start=start, code=result.returncode, stopped=[r["run_id"] for r in out["stopped"]] == [rid],
                   now=runners.pid_alive(pid), same=0, other=0)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if runners.pid_alive(pid):
                at = runners.proc_start(pid)
                row["same" if at == start else "other"] += 1
                if at != start and "holder" not in row:
                    row["holder"] = at
                    row["holder_is"] = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                                      text=True).stdout.strip()[:120]
            time.sleep(0.02)
        say(**row)


@pytest.mark.parametrize("n", range(int(os.environ.get("TRIAL_N", "2"))))
def test_whose(n):
    if time.time() > float(os.environ.get("TRIAL_UNTIL", "1e12")):
        pytest.skip("time is up")
    case = One()
    r = case.run()
    for _, text in r.failures + r.errors:
        say(broke=text[-600:])
