"""#1095: `item_runs` lists a piece's runs oldest first by their own start time, not by run-folder name (whole
seconds plus 4 random digits: a first run and its fix round begun in the same second came out in either order, and
`q resume` then took the first round for the last one). Fakes only; no luck involved."""
import json
import time

from ccx.commands.workqueue import item_runs
from ccx.config import Paths
from test_queue_cost_chain_1061 import ChainEnv


class TestItemRunsOrder(ChainEnv):
    def put(self, p, name, **rec):
        d = p.runs / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps({"label": "q:a", "cwd": str(self.work), "run_id": name, **rec}),
                                    encoding="utf-8", newline="")

    def ids(self, p, now):
        return [r["run_id"] for r in item_runs(p, self.work, {"id": "a", "updated": now - 10})]

    def test_same_second_runs_come_out_in_time_order_whatever_the_suffix(self):
        p = Paths(self.hub)
        now = time.time()
        sec = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        self.put(p, f"{sec}-ffff", ts=now + 0.10)                    # begun first, but its suffix sorts last
        self.put(p, f"{sec}-0000", ts=now + 0.90, review_of=f"{sec}-ffff")
        self.assertEqual(self.ids(p, now), [f"{sec}-ffff", f"{sec}-0000"])

    def test_without_a_usable_time_the_run_another_points_to_goes_first(self):
        p = Paths(self.hub)
        now = time.time()
        sec = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        self.put(p, f"{sec}-ffff")                                    # no ts at all
        self.put(p, f"{sec}-0000", review_of=f"{sec}-ffff")
        self.put(p, f"{sec}-0001", ts="not a time", resumed_from=f"{sec}-0000")
        self.assertEqual(self.ids(p, now), [f"{sec}-ffff", f"{sec}-0000", f"{sec}-0001"])


class TestResumeTakesTheLastRound(ChainEnv):
    def test_resume_sees_the_fix_round_when_both_runs_began_in_one_second(self):
        a, b = self.pair()
        self.q("run", "--max", "1", env=self.env_for("issues,pass"))
        first, fix = self.rec(self.items()[a]["run"])["cost_chain"]["runs"]
        runs = Paths(self.hub).runs
        sec = time.strftime("%Y%m%d-%H%M%S")
        # the same second for both, the suffixes the wrong way round (the folder name is all the old code looked at)
        (runs / first).rename(runs / f"{sec}-ffff")
        (runs / fix).rename(runs / f"{sec}-0000")
        with open(wq_file(self.work), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"ev": "update", "id": a, "status": "doing", "cost_usd": 0,
                                "ts": time.time() - 3600}) + "\n")
        out = self.q("resume", "--max", "1")
        self.assertEqual(out["results"][0]["restored"], "finished")
        self.assertEqual(out["results"][0]["run"], fix)


def wq_file(root):
    from ccx import queue as wq
    return wq._file(root)
