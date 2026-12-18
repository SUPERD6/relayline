"""#1338: a delayed completion belongs to one dispatch, even on a reused session."""
import json
from unittest.mock import patch

from ccx import ledger, queue
from ccx.commands import workqueue
from ccx.config import Paths
from ccx.verdicts import receipt_matches
from test_queue_pipeline import QEnv


class TestReceipts(QEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.item = queue.add(self.work, "inspect", "look at x", to="codex", mode="read", minutes=5)
        self.qid = self.item["id"]

    def stale(self):
        return [r for r in ledger.rows(self.p) if r.get("type") == "stale_receipt"]

    def test_replayed_agent_json_does_not_settle_a_resumed_run(self):
        first = self.j("run", "--to", "codex", "--mode", "read", "--tier", "T1", "--new",
                       "--no-escalate", "--review", "off", "inspect x")
        old = self.rec(first["run_id"])
        replay = {k: old[k] for k in ("task_id", "dispatch_id")}
        stale = self.ccx("resume", old["run_id"], "continue", env={"FAKE_RECEIPT": json.dumps(replay)})
        self.assertNotEqual(stale.returncode, 0)
        rec = self.rec(json.loads(stale.stdout)["run_id"])
        self.assertEqual(rec["task_id"], old["task_id"])
        self.assertNotEqual(rec["dispatch_id"], old["dispatch_id"])
        self.assertEqual(rec["kind"], "stale_receipt")
        self.assertIsNone(rec["result"])
        self.assertFalse(rec["ok"])
        self.assertIsNone(rec["learned"])
        self.assertEqual([row["received"] for row in self.stale()], [replay])
        good = self.j("resume", rec["run_id"], "continue")
        self.assertEqual(good["status"], "done")

    def test_missing_ids_settle_and_are_noted_on_the_attempt_and_run(self):
        out = self.q("run", env={"FAKE_RECEIPT": "{}"})
        self.assertEqual(out["results"][0]["status"], "done")
        rec = self.rec(out["results"][0]["run"])
        self.assertEqual(rec["receipt"], "missing")
        self.assertEqual(rec["attempts"][-1]["receipt"], "missing")
        self.assertNotIn("dispatch_id", rec["result"])
        self.assertEqual(self.stale(), [])
        # On recovery the run record must still belong to the queue's current dispatch.
        self.assertTrue(workqueue._current_receipt(self.p, {"id": self.qid, "live": rec["run_id"]}, rec))
        self.assertEqual(self.stale(), [])
        self.assertFalse(workqueue._current_receipt(self.p, {"id": self.qid, "live": "new"}, rec))
        self.assertEqual(len(self.stale()), 1)

    def test_mismatched_ids_do_not_complete_a_queue_item(self):
        replay = {"task_id": self.qid, "dispatch_id": "earlier"}
        out = self.q("run", env={"FAKE_RECEIPT": json.dumps(replay)})
        self.assertIn(self.qid, out["open"])
        self.assertEqual(out["results"][0]["why"], "stale_receipt")
        self.assertEqual([r["received"] for r in self.stale()], [replay])
        self.assertEqual(self.q("resume")["results"][0]["status"], "done")

    def test_one_missing_id_with_the_other_matching(self):
        out = self.q("run", env={"FAKE_RECEIPT": json.dumps({"task_id": self.qid})})
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertEqual(self.rec(out["results"][0]["run"])["receipt"], "missing")
        self.assertEqual(self.stale(), [])

    def test_missing_task_id_does_not_hide_a_conflicting_dispatch(self):
        out = self.q("run", env={"FAKE_RECEIPT": json.dumps({"dispatch_id": "earlier"})})
        self.assertEqual(out["results"][0]["why"], "stale_receipt")
        self.assertIn(self.qid, out["open"])
        self.assertEqual(len(self.stale()), 1)

    def test_wrong_task_and_legacy_record(self):
        ids = {"task_id": "q1", "dispatch_id": "d1"}
        self.assertFalse(receipt_matches(self.p, ids, dict(ids, task_id="q2"), "r"))
        self.assertTrue(receipt_matches(self.p, {"task_id": "q1"}, {"status": "done"}, "older"))
        self.assertEqual(len(self.stale()), 1)

    def test_redispatch_between_read_and_write_back(self):
        queue.update(self.work, self.qid, status="doing", live="new")
        self.assertFalse(workqueue._write_back(self.p, self.work, self.qid, "old", status="done", live=None))
        item = queue.load(self.work)["items"][self.qid]
        self.assertEqual((item["status"], item["live"]), ("doing", "new"))
        self.assertEqual([r["expected"]["dispatch_id"] for r in self.stale()], ["new"])
        self.assertTrue(workqueue._write_back(self.p, self.work, self.qid, "new", status="done", live=None))
        self.assertEqual(queue.load(self.work)["items"][self.qid]["status"], "done")

    def test_retry_in_one_run_uses_a_new_dispatch(self):
        out = self.j("run", "--to", "codex", "--mode", "read", "--tier", "T1", "--new",
                     "--review", "off", "inspect x", env={"FAKE_STATUS": "blocked_then_done"})
        rec = self.rec(out["run_id"])
        a, b = rec["attempts"]
        self.assertNotEqual(a["dispatch_id"], b["dispatch_id"])
        self.assertEqual(rec["result"]["dispatch_id"], b["dispatch_id"])
        self.assertEqual(out["status"], "done")

    def test_first_worker_returns_after_redispatch(self):
        # Hold the first worker's return until a second dispatch has finished. Both use
        # the real CLI and fake Codex, with no sleeps or timing-dependent thread race.
        def delayed(req, p):
            args = ("run", "--to", "codex", "--mode", "read", "--tier", "T1", "--new",
                    "--label", req.label, "--review", "off", req.brief)
            old = self.j(*args, env={"CCX_RUN_ID": req.run_id, "FAKE_SUMMARY": "old"})
            self.assertEqual(old["run_id"], req.run_id)
            queue.update(self.work, self.qid, status="todo")
            self.q("run", env={"FAKE_SUMMARY": "current"})
            self.current = self.items()[self.qid]
            return self.rec(req.run_id)

        with patch.object(workqueue, "run", side_effect=delayed), \
                patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})):
            row = workqueue._one(self.item, self.work, "claude", self.p, {})
        self.assertEqual(self.current["status"], "done")
        self.assertEqual(self.items()[self.qid]["summary"], "current")
        self.assertEqual(self.items()[self.qid], self.current)
        self.assertEqual(row["why"], "stale_receipt")
        self.assertEqual(len(self.stale()), 1)

    def test_resume_ignores_a_later_dated_old_receipt(self):
        old = self.rec(self.q("run")["results"][0]["run"])
        queue.update(self.work, self.qid, status="todo", resume=True)
        current = self.rec(self.q("run")["results"][0]["run"])
        since = old["ts"]
        old["ts"] = current["ts"] + 1  # a stale record wins any newest-by-time lookup
        ledger.write_record(self.p.runs / old["run_id"], old)
        # Put both folders in the recovery scan even on a slow machine.
        with queue._file(self.work).open("a", encoding="utf-8", newline="") as events:
            events.write(json.dumps({"ev": "update", "id": self.qid, "status": "doing", "cost_usd": 0,
                                     "live": current["run_id"], "ts": since}) + "\n")
        self.q("resume")
        self.assertEqual(self.items()[self.qid]["run"], current["run_id"])
        self.assertEqual(len(self.stale()), 1)
        self.assertEqual(old["task_id"], current["task_id"])
        self.assertNotEqual(old["dispatch_id"], current["dispatch_id"])
        calls = [c for c in self.calls() if "exec" in c["argv"]]
        self.assertEqual(len(calls), 2)
        for rec, call in zip((old, current), calls):
            for key in ("task_id", "dispatch_id"):
                self.assertTrue(rec[key])
                self.assertIn(key, call["prompt"])
                self.assertIn(rec[key], call["prompt"])
                self.assertEqual(rec["result"][key], rec[key])
