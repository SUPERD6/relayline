"""#1053: a piece whose sub-agent reports status=partial is not done: what waits on it does not start, `q run` and
`q resume` say so in the same way, and `q ls` / `q run` name the reason (fakes only)."""
import json
import time

from ccx import queue as wq
from test_queue_pipeline import QEnv

PARTIAL = {"FAKE_STATUS_CODEX": "partial"}


class PartialEnv(QEnv):
    def pair(self):
        a = self.q("add", "a", "--brief", "look at a", "--minutes", "5", "--to", "codex")
        b = self.q("add", "b", "--brief", "look at b", "--minutes", "5", "--to", "codex", "--dep", a["id"])
        return a["id"], b["id"]

    def agent_runs(self):
        return [c for c in self.calls() if "exec" in c["argv"]]

    def assert_partly_done(self, out, a, b):
        row = out["results"][0]
        self.assertEqual((row["id"], row["status"], row["why"]), (a, "blocked", "partial"))
        self.assertIn(f"ccx q done {a} --ok 1", row["next"])
        self.assertIn(row["run"], row["next"])                      # `ccx resume <run>` is the other way on
        self.assertEqual(out["dep_blocked"], {b: [a]})
        self.assertIn(a, out["open"])
        items = self.items()
        self.assertEqual((items[a]["status"], items[a]["why"], items[b]["status"]), ("blocked", "partial",
                                                                                   "dep_blocked"))
        line = next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(a + " "))
        self.assertIn("partial", line)


class TestPartialRun(PartialEnv):
    def test_a_partial_piece_does_not_release_what_waits_on_it(self):
        a, b = self.pair()
        out = self.q("run", env=PARTIAL)
        self.assertEqual(len(self.agent_runs()), 1)                           # b never started
        self.assert_partly_done(out, a, b)

    def test_a_done_piece_still_releases_it(self):
        a, b = self.pair()
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(a, "done"), (b, "done")])
        self.assertEqual(len(self.agent_runs()), 2)
        self.assertNotIn("why", out["results"][0])

    def test_your_verdict_settles_it(self):
        a, b = self.pair()
        self.q("run", env=PARTIAL)
        self.q("done", a, "--ok", "1", "--note", "finished it by hand")
        self.assertIsNone(self.items()[a].get("why"))
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(b, "done")])


class TestPartialResume(PartialEnv):
    def test_resume_reaches_the_same_conclusion_without_running_it_again(self):
        a, b = self.pair()
        wq.update(self.work, a, status="doing")                     # `q run` was killed before it wrote the item back
        rid = time.strftime("%Y%m%d-%H%M%S") + "-part"
        d = self.hub / "ccx" / "runs" / rid
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({
            "run_id": rid, "label": f"q:{a}", "cwd": str(self.work), "ok": True, "state": "finished", "kind": "ok",
            "mode": "read", "to": "codex", "attempts": [], "result": {"status": "partial", "summary": "half"}}),
            encoding="utf-8")
        out = self.q("resume")
        self.assertEqual(len(self.agent_runs()), 0)                           # neither a again, nor b
        self.assertEqual(out["results"][0]["restored"], "decide")
        self.assert_partly_done(out, a, b)
