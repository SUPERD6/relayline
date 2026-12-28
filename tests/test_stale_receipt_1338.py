"""#1338: a delayed completion belongs to one dispatch, even on a reused session."""
import json
from unittest.mock import patch

from ccx import delegate, ledger, queue
from ccx.commands import workqueue
from ccx.config import RESULT_SCHEMA, Paths
from ccx.runners import bind_receipt
from ccx.cliparts import Invocation
from ccx.verdicts import receipt_matches
from ccx.workspace import canonical
from test_queue_pipeline import QEnv


class TestReceipts(QEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.item = queue.add(self.work, "inspect", "look at x", to="codex", mode="read", minutes=5)
        self.qid = self.item["id"]

    def stale(self):
        return [r for r in ledger.rows(self.p) if r.get("type") == "stale_receipt"]

    def test_codex_schema_requires_nullable_ids(self):
        out = self.q("run", env={"FAKE_RECEIPT": json.dumps({"task_id": None, "dispatch_id": None})})
        call = next(c for c in self.calls() if "exec" in c["argv"])
        path = canonical(call["argv"][call["argv"].index("--output-schema") + 1])
        schema = json.loads(path.read_text(encoding="utf-8"))
        for key in ("task_id", "dispatch_id"):
            self.assertIn(key, schema["required"])
            self.assertEqual(schema["properties"][key]["type"], ["string", "null"])
        self.assertIn("use null if you do not know them", call["prompt"])
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertEqual(self.rec(out["results"][0]["run"])["receipt"], "missing")
        self.assertEqual(self.stale(), [])

    def test_no_schema_directory_keeps_the_prompt_note(self):
        inv = Invocation(["worker", "--output-schema", str(RESULT_SCHEMA)], "task", self.work)
        bind_receipt(inv, {"task_id": self.qid, "dispatch_id": "d1"})
        self.assertEqual(canonical(inv.argv[-1]), canonical(RESULT_SCHEMA))
        self.assertIn(self.qid, inv.stdin)
        self.assertIn("d1", inv.stdin)

    def test_plain_queue_run_resumes_after_stale_report(self):
        other = queue.add(self.work, "next", "look at y", deps=[self.qid], to="codex", mode="read", minutes=5)
        replay = {"task_id": self.qid, "dispatch_id": "old"}
        first = self.q("run", env={"FAKE_RECEIPT": json.dumps(replay)})
        self.assertEqual(len(first["results"]), 1)
        item = self.items()[self.qid]
        self.assertEqual(item["status"], "todo")
        self.assertTrue(item["resume"])
        self.assertIsNone(item["live"])
        self.assertEqual(item["why"], "stale_receipt")
        self.assertEqual(self.rec(item["run"])["kind"], "stale_receipt")
        rows = self.q("run")["results"]
        self.assertEqual([(r["id"], r["status"]) for r in rows], [(self.qid, "done"), (other["id"], "done")])
        self.assertEqual(self.rec(rows[0]["run"])["resumed_from"], item["run"])
        self.assertIsNone(self.items()[self.qid].get("why"))
        self.assertEqual(len(self.stale()), 1)

    def test_recover_the_spend_and_session_after_a_stale_report_could_not_be_written_back(self):
        replay = {"task_id": self.qid, "dispatch_id": "old"}
        with patch.dict("os.environ", {**self.env, "FAKE_RECEIPT": json.dumps(replay)}, clear=True), \
                patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})), \
                patch.object(workqueue, "_write_back", side_effect=PermissionError("queue held")), \
                patch.object(workqueue, "REACH_WAIT_S", -1):
            row = workqueue._one(self.item, self.work, "claude", self.p, {})
        self.assertEqual(row["status"], "doing")
        stale = self.rec(row["run"])
        self.assertEqual(stale["kind"], "stale_receipt")
        self.assertIsNone(stale["result"])
        first = sum(a["ae_usd"] for a in stale["attempts"])
        self.assertGreater(first, 0)
        resumed = self.q("resume")["results"][0]
        self.assertEqual(resumed.get("status"), "done", resumed)
        current = self.rec(resumed["run"])
        self.assertEqual(current["resumed_from"], stale["run_id"])
        total = round(first + sum(a["ae_usd"] for a in current["attempts"]), 6)
        self.assertEqual(self.q("resume")["spent_usd"], total)
        self.assertEqual(len([c for c in self.calls() if "exec" in c["argv"]]), 2)
        self.assertEqual(len(self.stale()), 1)

    def test_a_stopped_stale_run_keeps_its_copy_and_never_commits_a_replayed_result(self):
        from ccx import named_worktree, workspace
        from test_queue_accept import git

        self.git_init()
        rid = ledger.new_run_id(self.p)
        wt = workspace.make_worktree(self.work, rid)
        before = git(wt, "rev-parse", "HEAD")
        (wt / "draft.txt").write_bytes(b"unfinished")
        queue.update(self.work, self.qid, status="doing", live=rid, mode="write", cost_usd=0.04)
        rec = dict(run_id=rid, task_id=self.qid, dispatch_id=rid, queue_dispatch_id=rid, label=f"q:{self.qid}",
                   cwd=str(wt), branch=f"ccx/{rid}", automatic_copy=named_worktree.Running(wt).identity(),
                   kind="stale_receipt", state="finished", stop_requested=True, mode="write", to="codex",
                   attempts=[{"ae_usd": 0.23}], ok=True, result={"status": "done", "dispatch_id": "old"})
        for wrong in ({"task_id": "q2"}, {"queue_dispatch_id": "old"}, {"run_id": "other"}):
            ledger.write_record(self.p.runs / rid, {**rec, **wrong})
            self.q("resume")
            item = queue.load(self.work)["items"][self.qid]
            self.assertEqual((item["status"], item["live"], item["cost_usd"]), ("doing", rid, 0.04))
            self.assertTrue(item["cost_unknown"])
        ledger.write_record(self.p.runs / rid, rec)
        for _ in range(2):
            self.q("resume")
            item = queue.load(self.work)["items"][self.qid]
            self.assertEqual((item["status"], item.get("why"), item.get("run")), ("blocked", queue.STOPPED, rid))
            self.assertEqual((item["worktree"], item["branch"]), (str(wt), f"ccx/{rid}"))
            self.assertEqual(item["cost_usd"], 0.27)
            self.assertFalse(item.get("cost_unknown"))
        self.assertFalse(self.calls())
        self.assertEqual(git(wt, "rev-parse", "HEAD"), before)
        self.assertEqual(git(wt, "status", "--porcelain"), "?? draft.txt")
        self.assertEqual((wt / "draft.txt").read_bytes(), b"unfinished")

    def test_warm_lane_echoes_new_task_and_dispatch(self):
        other = queue.add(self.work, "next", "look at y", to="codex", mode="read", minutes=5)
        first, second = self.q("run", "--lanes", "1")["results"]
        a, b = self.rec(first["run"]), self.rec(second["run"])
        self.assertTrue(b["continued"])
        self.assertEqual(a["session_id"], b["session_id"])
        self.assertEqual((a["task_id"], b["task_id"]), (self.qid, other["id"]))
        self.assertNotEqual(a["dispatch_id"], b["dispatch_id"])
        for key in ("task_id", "dispatch_id"):
            self.assertEqual(b["result"][key], b[key])
        self.assertEqual(second["status"], "done")
        self.assertEqual(self.stale(), [])

    def test_fix_round_keeps_the_pre_dispatch_run_as_queue_owner(self):
        old = ledger.new_run_id(self.p)
        ledger.write_record(self.p.runs / old, {
            "run_id": old, "label": f"q:{self.qid}", "to": "codex", "tier": "T2", "mode": "read",
            "cwd": str(self.work), "session_id": "old-session", "attempts": [], "state": "finished", "ok": True})
        req = delegate.Request(to="codex", brief="fix this", resume_run=old, review_round=1, caller="claude")
        with patch.dict("os.environ", self.env, clear=True):
            rec = delegate.run(req, self.p)
        self.assertEqual(rec["queue_dispatch_id"], old)
        self.assertTrue(workqueue._current_receipt(self.p, {"id": self.qid, "live": old}, rec))

    def test_failure_to_mark_doing_is_not_a_stale_receipt(self):
        update = queue.update

        def fail_start(root, item_id, **fields):
            if fields["status"] == "doing":
                raise RuntimeError("queue lock timeout")
            update(root, item_id, **fields)

        with patch.object(queue, "update", side_effect=fail_start), \
                patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})):
            row = workqueue._one(self.item, self.work, "claude", self.p, {})
        self.assertEqual(row["status"], "failed")
        self.assertIn("queue lock timeout", row["error"])
        item = queue.load(self.work)["items"][self.qid]
        # #1337: one failure is not final any more; the piece goes back to todo for the next q run
        self.assertEqual((item["status"], item["failures"]), ("todo", 1))
        self.assertEqual(item["summary"], row["error"])
        self.assertNotIn("run", item)
        self.assertEqual(self.stale(), [])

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

    def first_worker_with(self, meanwhile):
        """The first worker does the piece; `meanwhile()` happens after its run, before the queue hears of it. Both use
        the real CLI and fake Codex, with no sleeps or timing-dependent thread race."""
        def delayed(req, p):
            args = ("run", "--to", "codex", "--mode", "read", "--tier", "T1", "--new",
                    "--label", req.label, "--review", "off", req.brief)
            old = self.j(*args, env={"CCX_RUN_ID": req.run_id, "FAKE_SUMMARY": "old"})
            self.assertEqual(old["run_id"], req.run_id)
            meanwhile(req.run_id)
            return self.rec(req.run_id)

        with patch.object(workqueue, "run", side_effect=delayed), \
                patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})):
            return workqueue._one(self.item, self.work, "claude", self.p, {})

    def test_first_worker_returns_after_redispatch(self):
        def meanwhile(first):
            # In other words, so it is not the task the first worker still holds (the next test).
            queue.update(self.work, self.qid, status="todo", brief="look at x once more")
            self.q("run", env={"FAKE_SUMMARY": "current"})
            self.current = self.items()[self.qid]

        row = self.first_worker_with(meanwhile)
        self.assertEqual(self.current["status"], "done")
        self.assertEqual(self.items()[self.qid]["summary"], "current")
        self.assertEqual(self.items()[self.qid], self.current)
        self.assertEqual(row["why"], "stale_receipt")
        self.assertEqual(len(self.stale()), 1)

    def test_the_same_piece_waits_for_its_first_worker_and_is_not_stuck_after_it(self):
        def meanwhile(first):
            queue.update(self.work, self.qid, status="todo")
            out = self.q("run", env={"FAKE_SUMMARY": "current"})
            self.assertEqual([(r["id"], r["status"], r.get("same_task")) for r in out["results"]],
                             [(self.qid, "todo", first)])
            self.assertIn(f"wait for that one (`ccx show {first} --wait`), then give the same `ccx q` command again",
                          out["results"][0]["skipped"])
            self.assertIn(self.qid, out["open"])

        self.assertEqual(self.first_worker_with(meanwhile)["why"], "stale_receipt")
        self.assertEqual(self.items()[self.qid]["status"], "todo")          # what the first said is not taken over
        self.q("run", env={"FAKE_SUMMARY": "current"})
        item = self.items()[self.qid]
        self.assertEqual((item["status"], item["summary"]), ("done", "current"))
        self.assertEqual(len(self.stale()), 1)

    def test_resume_ignores_a_later_dated_old_receipt(self):
        old = self.rec(self.q("run")["results"][0]["run"])
        queue.update(self.work, self.qid, status="todo", resume=True)
        current = self.rec(self.q("run")["results"][0]["run"])
        since = old["ts"]
        old["ts"] = current["ts"] + 1  # a stale record wins any newest-by-time lookup
        ledger.write_record(self.p.runs / old["run_id"], old)
        # Put both folders in the recovery scan even on a slow machine.
        with queue.journal(self.work).open("a", encoding="utf-8", newline="") as events:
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
