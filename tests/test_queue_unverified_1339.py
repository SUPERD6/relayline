"""Offline exam 6: a writer's own report is not acceptance."""
import time

from ccx import queue, ui, workbench
from ccx.config import Paths
from ccx.commands.workqueue import _settle
from test_queue_accept import AcceptEnv
from test_queue_pipeline import QEnv


class TestUnverified(QEnv):
    def writer(self, *args):
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.env["FAKE_WRITE"] = "a.py=x = 2"
        return self.q("add", "w", "--brief", "change x to 2 in a.py", "--mode", "write",
                      "--to", "codex", *args)["id"]

    def test_unverified_until_accepted(self):
        w = self.writer()
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        self.j("ui", "--changes", "--project", str(self.work), "--seen")
        out = self.q("run")
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8").strip(), "x = 2")
        items = self.items()
        self.assertEqual(items[w]["status"], "unverified")
        self.assertEqual(items[dep]["status"], "todo")
        self.assertEqual(out["waiting"][0]["on"], [w])
        self.assertEqual(out["open"], [dep])
        self.assertEqual(out["unverified"], [w])
        self.assertIn(f"ccx q accept {w}", queue.unfinished_line(self.work))
        rid = items[w]["run"]
        index, _ = workbench.collect(ui.Reader(Paths(self.hub)), self.work, 7)
        self.assertIn("unverified", index["attention"])
        self.assertEqual(index["projects"][0]["counts"]["unverified"], 1)
        self.assertEqual(index["projects"][0]["progress"]["accepted"], 0)
        for records in ({rid: self.rec(rid)}, {}):
            piece = ui._queue_pieces(ui.Reader(Paths(self.hub)), self.work, queue.load(self.work),
                                     records, {}, time.time())[0]
            self.assertEqual(piece["status"], "review")
            if records:
                self.assertEqual(piece["act"]["buttons"][0]["argv"][:4], ["ccx", "q", "done", w])
            else:
                self.assertEqual(piece["act"]["buttons"][0]["cmd"], "ccx q tree")
        for rows in (index["tasks"], self.j("ui", "--changes", "--project", str(self.work))["changes"]):
            self.assertIn((rid, "unverified"), [(r.get("run_id"), r["status"]) for r in rows])
        self.q("accept", w, "--dry-run")
        self.q("accept", w, "--check", "python missing_check.py", code=2)
        self.assertEqual(self.items()[w]["status"], "unverified")
        self.q("accept", w)
        self.assertEqual(self.items()[w]["status"], "done")
        self.assertTrue(self.rec(rid)["verdict"]["ok"])
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_resume_keeps_finished_write_pending_without_charging_twice(self):
        w = self.writer()
        queue.update(self.work, w, status="doing")
        run = self.j("run", "--from", "claude", "--to", "codex", "--mode", "write", "--label", f"q:{w}",
                     "--new", "--no-ab", "--force", "change x to 2 in a.py")
        before = self.calls()
        restored = self.q("resume")
        self.assertEqual(restored["restored"], {w: "finished"})
        self.assertEqual(restored["open"], [])
        self.assertEqual(restored["unverified"], [w])
        self.assertGreater(restored["spent_usd"], 0)
        again = self.q("resume")
        self.assertEqual(again["results"], [])
        self.assertEqual(again["unverified"], [w])
        self.assertEqual(again["spent_usd"], restored["spent_usd"])
        self.assertEqual(self.calls(), before)
        self.assertEqual(self.rec(run["run_id"])["state"], "finished")
        self.assertIn(f"ccx q accept {w}", queue.unfinished_line(self.work))

    def test_verify_reject_then_approve_settles_the_project_piece(self):
        w = self.writer()
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        rid = self.q("run")["results"][0]["run"]
        for ok, status in (("0", "rejected"), ("1", "accepted")):
            self.j("verify", rid, "--ok", ok)
            ls = self.q("ls", "--long", "--gate")
            self.assertEqual(ls["ready"], [dep] if ok == "1" else [])
            self.assertEqual(ls["items"][0]["status"], "done")
            self.assertEqual(bool(ls["items"][0].get("rejected")), ok == "0")
            self.assertEqual(self.q("ls", "--long")["ready"], [dep] if ok == "1" else [])
            rd = ui.Reader(Paths(self.hub))
            rows = workbench.collect(rd, self.work, 7)[0]["tasks"]
            self.assertEqual(next(r["status"] for r in rows if r["queue_id"] == w), status)
            pc = ui._queue_pieces(rd, self.work, queue.load(self.work), {rid: self.rec(rid)}, {}, time.time())[0]
            self.assertEqual(pc["status"], "done" if ok == "1" else "fail")

    def test_passed_check(self):
        (self.work / "check.py").write_text("from a import x\nassert x == 2\n", encoding="utf-8")
        w = self.writer("--check", "python check.py")
        self.q("run")
        self.assertEqual(self.items()[w]["status"], "done")

    def test_read_review_and_lead_verdict(self):
        rec = {"ok": True, "mode": "write", "result": {"status": "done"}}
        for evidence in ({"mode": "read"}, {"review": {"verdict": "pass"}}, {"verdict": {"ok": True}}):
            self.assertEqual(_settle({**rec, **evidence}), ("done", None))
        self.assertEqual(_settle({**rec, "verdict": {"ok": True, "soft": True}}), ("unverified", None))


class TestUnverifiedBranch(AcceptEnv):
    def test_q_done_on_unverified_worktree_still_waits_for_the_merge(self):
        self.repo()
        w = self.piece("writer", {"a.py": "x = 2\n"}, check=None, status="unverified")
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        self.q("done", w, "--ok", "1")
        self.assertEqual(self.items()[w]["status"], "done")
        self.assertEqual(self.q("ls", "--long")["ready"], [])
        self.assertEqual(self.accept(w)["accepted"][0]["id"], w)
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_verify_before_merge_does_not_release_a_dependent(self):
        self.repo()
        w = self.piece("writer", {"a.py": "x = 2\n"}, check=None, status="unverified")
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        rid = self.items()[w]["run"]
        rd = ui.Reader(Paths(self.hub))
        pc = ui._queue_pieces(rd, self.work, queue.load(self.work), {rid: self.rec(rid)}, {}, time.time())[0]
        yes, no = pc["act"]["buttons"][:2]
        self.assertEqual(yes["argv"][:4], ["ccx", "q", "accept", w])
        self.assertEqual(no["argv"][:6], ["ccx", "q", "done", w, "--ok", "0"])
        self.j("verify", rid, "--ok", "1", "--note", "read the diff")
        self.assertEqual(self.items()[w]["status"], "done")
        self.assertEqual(self.q("ls", "--long")["ready"], [])
        rows = workbench.collect(ui.Reader(Paths(self.hub)), self.work, 7)[0]["tasks"]
        self.assertEqual(next(r["status"] for r in rows if r["queue_id"] == w), "blocked")
        pc = ui._queue_pieces(rd, self.work, queue.load(self.work), {rid: self.rec(rid)}, {}, time.time())[0]
        self.assertEqual(pc["act"]["buttons"][0]["argv"][:4], ["ccx", "q", "accept", w])
        self.assertEqual(self.accept(w)["accepted"][0]["id"], w)
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_only_explicit_accept_lands_unverified_work(self):
        self.repo()
        w = self.piece("writer", {"a.py": "x = 2\n"}, check=None, status="unverified")
        self.assertEqual(self.accept("--all-ready")["accepted"], [])
        self.assertEqual(self.items()[w]["status"], "unverified")
        self.assertEqual(self.accept(w)["accepted"][0]["id"], w)
        self.assertEqual(self.items()[w]["status"], "done")
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 2\n")
