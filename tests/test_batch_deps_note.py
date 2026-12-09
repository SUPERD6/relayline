"""`ccx batch` does not read `deps` / `depends_on` (#928): it says so, under "deps_ignored", and still runs every
task as before. A plan without dependencies prints exactly what it printed before (fakes only)."""
import json

from test_adapters import AdapterEnv


class TestBatchDepsNote(AdapterEnv):
    def task(self, id_, **extra):
        return {"id": id_, "to": "codex", "tier": "T1", "mode": "read", "brief": f"read {id_}",
                "cwd": str(self.work), **extra}

    def batch(self, tasks, *flags):
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", *flags)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_deps_are_named_and_the_queue_is_pointed_to(self):
        out = self.batch([self.task("a"), self.task("b", deps=["a"]), self.task("c", depends_on=["a", "b"])])
        self.assertEqual(out["deps_ignored"]["ids"], ["b", "c"])
        self.assertIn("ccx q add --plan", out["deps_ignored"]["why"])
        for f in ("cwd", "tier", "model", "effort", "review"):    # #941: the queue does not keep these either
            self.assertIn(f"`{f}`", out["deps_ignored"]["why"])
        self.assertIn("(auto)", out["deps_ignored"]["why"])       # review is left at its default, not "always reviewed"
        self.assertEqual(len(out["results"]), 3)                  # nothing refused, nothing dropped
        self.assertTrue(all(r["ok"] for r in out["results"]), out)

    def test_task_without_an_id_is_named_by_its_place(self):
        t = self.task("x", deps=["y"])
        del t["id"]
        out = self.batch([self.task("y"), t])
        self.assertEqual(out["deps_ignored"]["ids"], ["#1"])

    def test_empty_dependency_lists_say_nothing(self):
        out = self.batch([self.task("a", deps=[]), self.task("b", depends_on=[])])
        self.assertNotIn("deps_ignored", out)

    def test_plan_without_dependencies_prints_the_same_keys_as_before(self):
        out = self.batch([self.task("a"), self.task("b")])
        self.assertEqual(sorted(out), ["do_yourself", "results"])  # no new key when there is nothing to say

    def test_lanes_and_merge_paths_say_it_too(self):
        tasks = [self.task("a"), self.task("b", deps=["a"])]
        self.assertEqual(self.batch(tasks, "--lanes", "1")["deps_ignored"]["ids"], ["b"])
        self.assertEqual(self.batch(tasks, "--merge")["deps_ignored"]["ids"], ["b"])
