"""Offline exam 6: a writer's own report is not acceptance."""
import json
import time
from pathlib import Path

from ccx import queue, ui, workbench
from ccx.config import Paths
from ccx.commands.workqueue import _settle
from ccx.viewdata import check_view
from test_queue_accept import AcceptEnv, git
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

    def test_a_run_that_max_usd_stopped_is_settled_as_the_accept_has_it(self):
        """#1367: its check passed, but the step after it never ran: only the lead's word counts, here and there."""
        from ccx.accept import evidence
        rec = {"ok": True, "mode": "write", "kind": "ok", "result": {"status": "done"},
               "check": {"cmd": "x", "passed": True, "exit": 0}, "review": {"verdict": "pass"}}
        stopped = {**rec, "max_usd": {"usd": 0.1, "stopped_before": "review"}}
        for r, right in ((rec, True), (stopped, False), ({**stopped, "verdict": {"ok": True}}, True),
                         ({**stopped, "verdict": {"ok": True, "soft": True}}, False)):
            self.assertEqual(_settle(r)[0], "done" if right else "unverified", r)
            self.assertEqual(bool(evidence(r)), right, r)

    def test_the_queue_and_the_accept_judge_a_weak_check_alike(self):
        """#774: a check that may have run a program the run brought in is no evidence, for either of them."""
        from ccx.verdicts import check_not_counted, evidence
        ok = {"cmd": "x", "passed": True, "exit": 0}
        rec = {"ok": True, "mode": "write", "kind": "ok", "result": {"status": "done"}, "check": ok}
        ran = {**rec, "check": {**ok, "program_from_task_dir": "build.bat"}}
        for r, right, said in (
                (rec, True, False), (ran, False, True), ({**rec, "check": {**ok, "weak": "none", "none_ran": "build.bat only lists"}}, False, True),
                ({**rec, "check": {**ok, "programs_passed_over": ["ruff.exe"]}}, True, False),    # it did not run
                ({**rec, "check": {**ok, "weak": "tests nothing new"}}, True, False),
                ({**rec, "check": {**ok, "unchanged_tree": True}}, True, False),
                ({**rec, "edited_tests": ["pytest.ini"], "check": {**ok, "covers": {                 # shown, not failed
                    "files": ["tests/test_a.py"], "edited": ["pytest.ini"], "basis_changed": True}}}, True, False),
                ({**rec, "kind": "ok_self_checked"}, True, False),
                ({**rec, "check": {**ok, "covers": "?"}}, False, False),                          # it cannot be read
                ({**rec, "check": None}, False, False), ({**rec, "check": {}}, False, False),
                ({**ran, "review": {"verdict": "pass"}}, True, False),
                ({**ran, "review": {"verdict": "pass", "independent": False}}, False, True),
                ({**ran, "verdict": {"ok": True}}, True, False),
                ({**ran, "verdict": {"ok": True, "soft": True}}, False, True),
                ({**ran, "max_usd": {"usd": 0.1, "stopped_before": "review"}}, False, True)):
            with self.subTest(r):
                self.assertEqual(_settle(r)[0], "done" if right else "unverified")
                self.assertEqual(evidence(r) is not None, right)
                self.assertEqual("build.bat" in check_not_counted(r), said)
                self.assertEqual(_settle({**r, "mode": "read"})[0], "done")
        self.assertEqual(_settle({**ran, "check": {**ran["check"], "passed": False, "exit": 1}})[0], "failed")

    def test_a_piece_whose_check_is_not_counted_says_why_and_how_to_go_on(self):
        (self.work / "check.py").write_text("from a import x\nassert x == 2\n", encoding="utf-8")
        w = self.writer("--check", "python check.py")
        other = self.q("add", "other", "--brief", "read b.py", "--mode", "read")["id"]
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w, "--dep", other)["id"]
        self.q("run", "--once")
        self.assertEqual([self.items()[i]["status"] for i in (w, dep)], ["done", "todo"])
        rid = self.items()[w]["run"]
        path = self.hub / "ccx" / "runs" / rid / "run.json"                      # as a Windows check would have left it (#774)
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["check"]["program_from_task_dir"] = "build.bat"
        path.write_text(json.dumps(rec), encoding="utf-8")
        queue.update(self.work, w, status="doing", live=rid)
        out = self.q("resume")
        self.assertEqual((self.items()[w]["status"], self.items()[dep]["status"]), ("unverified", "todo"))
        self.assertEqual(out["unverified"], [w])
        accept, why, again = (out["next"].index(x) for x in (f"ccx q accept {w}", f"the check of {w} passed but",
                                                             "then `ccx q run` again"))
        self.assertTrue(accept < why < again, out["next"])
        self.assertNotIn("build.bat", out["next"])                       # the end-of-batch notice carries it
        rows = {r.split()[0]: r for r in self.ccx("q", "ls").stdout.splitlines()}
        self.assertIn("its check passed but is not counted: the check may have run build.bat", rows[w])
        self.assertIn(f"next: ccx q accept {w}", rows[w])
        self.assertIn(f"waits on {w} (unverified: see its line)", rows[dep])
        self.assertIn(f"after {other}", rows[dep])
        self.assertIn("build.bat", check_view(rec["check"])["weak"])
        self.q("accept", w)
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_what_waits_on_a_part_of_a_split_piece_says_which_part(self):
        big = queue.add(self.work, "big", "all of it", status="split")["id"]
        w = self.writer()
        queue.update(self.work, w, parent=big)
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", big)["id"]
        out = self.q("run")
        self.assertEqual((out["unverified"], out["open"]), ([w], [big, dep]))
        self.assertTrue(out["next"].endswith(f"`ccx q accept {w}`; then `ccx q run` again"), out["next"])
        row = next(r for r in self.ccx("q", "ls").stdout.splitlines() if r.startswith(dep + " "))
        self.assertIn(f"waits on {w} (unverified: see its line), after {big}", row)
        queue.update(self.work, big, parent=big)                         # a mistyped --parent: each piece is read once
        self.assertIn(row, self.ccx("q", "ls").stdout)

    def test_a_record_with_half_of_what_a_check_covers_is_still_read(self):
        from ccx.verdicts import evidence
        rec = {"mode": "write", "check": {"cmd": "x", "passed": True, "exit": 0, "covers": {"basis_changed": True}}}
        self.assertIn("basis changed: a test edited", evidence(rec))

    def test_a_part_judged_wrong_does_not_close_its_parent_as_done(self):
        """#1366: also a part that was `done` already, because its check had passed."""
        for before in ("unverified", "done"):
            with self.subTest(before):
                self.part_judged_wrong(before)
                self.tearDown()
                self.setUp()

    def part_judged_wrong(self, before):
        w = self.writer()
        rid = self.q("run")["results"][0]["run"]
        queue.update(self.work, w, status=before)
        big = queue.add(self.work, "big", "all of it", status="split")["id"]
        queue.update(self.work, w, parent=big)
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", big)["id"]
        self.assertNotIn("closed_parents", self.j("verify", rid, "--ok", "0"))
        queue.close_parents(self.work)                      # what the end of every `ccx q run` does
        self.assertEqual(self.items()[big]["status"], "split")
        self.assertEqual(self.q("ls", "--long")["ready"], [])
        self.j("verify", rid, "--ok", "1")                  # looked again: right after all
        self.assertEqual(self.items()[big]["status"], "done")
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_read_review_and_lead_verdict(self):
        rec = {"ok": True, "mode": "write", "result": {"status": "done"}}
        for evidence in ({"mode": "read"}, {"review": {"verdict": "pass"}}, {"verdict": {"ok": True}}):
            self.assertEqual(_settle({**rec, **evidence}), ("done", None))
        self.assertEqual(_settle({**rec, "verdict": {"ok": True, "soft": True}}), ("unverified", None))


class TestUnverifiedBranch(AcceptEnv):
    def check_uncommitted(self, verdict):
        self.repo()
        w = self.piece("writer", {}, check=None, status="unverified")
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        item = self.items()[w]
        wt = Path(item["worktree"])
        (wt / "a.py").write_text("x = 2\n", encoding="utf-8")
        git(wt, "add", "a.py")  # commit_block staged the change, but the commit failed
        if verdict == "verify":
            self.j("verify", item["run"], "--ok", "1")
        else:
            self.q("done", w, "--ok", "1")
        self.assertFalse(self.items()[w].get("merged"))
        self.assertEqual(self.q("ls", "--long")["ready"], [])
        self.assertEqual(self.accept(w)["accepted"][0]["id"], w)
        self.assertEqual(git(self.work, "show", "HEAD:a.py"), "x = 2")
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_uncommitted_verify_waits_for_accept(self):
        self.check_uncommitted("verify")

    def test_uncommitted_done_waits_for_accept(self):
        self.check_uncommitted("done")

    def test_clean_branch_at_fork_is_not_a_hand_merge(self):
        self.repo()
        w = self.piece("writer", {}, check=None, status="unverified")
        self.j("verify", self.items()[w]["run"], "--ok", "1")
        self.assertFalse(self.items()[w].get("merged"))

    def test_hand_merge_with_untracked_work_still_waits(self):
        item, dep, _ = self.hand_merge()
        (Path(item["worktree"]) / "extra.txt").write_text("pending", encoding="utf-8")
        self.j("verify", item["run"], "--ok", "1")
        self.assertFalse(self.items()[item["id"]].get("merged"))
        self.assertNotIn(dep, self.q("ls", "--long")["ready"])

    def test_squash_merge_then_verify(self):
        self.repo()
        w = self.piece("writer", {"a.py": "x = 2\n"}, check=None, status="unverified")
        item = self.items()[w]
        git(self.work, "merge", "--squash", item["branch"])
        git(self.work, "commit", "-qm", "squash by hand")
        self.j("verify", item["run"], "--ok", "1")
        self.assertEqual(self.items()[w]["merged"], git(self.work, "rev-parse", "HEAD"))

    def test_hand_merge_removed_before_verify(self):
        item, dep, head = self.hand_merge()
        git(self.work, "worktree", "remove", item["worktree"])
        self.j("verify", item["run"], "--ok", "1")
        self.assertEqual(self.items()[item["id"]]["merged"], head)
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def hand_merge(self):
        self.repo()
        w = self.piece("writer", {"a.py": "x = 2\n"}, check=None, status="unverified")
        dep = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", w)["id"]
        item = self.items()[w]
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", item["branch"])
        self.assertEqual(self.q("ls", "--long")["ready"], [])
        return item, dep, git(self.work, "rev-parse", "HEAD")

    def test_hand_merge_then_done_survives_worktree_removal(self):
        item, dep, head = self.hand_merge()
        out = self.q("done", item["id"], "--ok", "1")
        self.assertNotIn("not_merged", out)
        git(self.work, "worktree", "remove", item["worktree"])
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [dep])
        self.assertEqual(self.items()[item["id"]]["merged"], head)

    def test_hand_merge_then_verify_survives_worktree_removal(self):
        item, dep, head = self.hand_merge()
        self.j("verify", item["run"], "--ok", "1")
        git(self.work, "worktree", "remove", item["worktree"])
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [dep])
        self.assertEqual(self.items()[item["id"]]["merged"], head)

    def test_hand_merge_then_verify_with_worktree_present(self):
        item, dep, head = self.hand_merge()
        self.j("verify", item["run"], "--ok", "1")
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])
        self.assertIn("already accepted", self.accept(item["id"], code=2)["refused"][0]["why"])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)

    def test_hand_merge_then_named_accept_is_a_noop_for_git(self):
        item, dep, head = self.hand_merge()
        out = self.accept(item["id"])
        self.assertEqual(out["accepted"][0]["head"], head)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertEqual(self.q("ls", "--long")["ready"], [dep])

    def test_mixed_accept_dirty_project_only_stops_branch(self):
        self.repo()
        self.j("config", "set", "review.mode", "off")
        # before the other piece: one that starts alone after it gets a copy of its own
        local = self.q("add", "local", "--brief", "edit shared.txt", "--mode", "write", "--to", "codex")["id"]
        self.q("run", env={"FAKE_WRITE": "shared.txt=local"})
        branch = self.piece("branch", {"a.py": "x = 2\n"}, check=None, status="unverified")
        self.assertEqual(self.items()[local]["status"], "unverified")
        out = self.accept(branch, local, code=2)
        self.assertEqual([r["id"] for r in out["accepted"]], [local])
        self.assertEqual([r["id"] for r in out["refused"]], [branch])
        self.assertIn("uncommitted changes", out["refused"][0]["why"])
        self.assertEqual(self.items()[branch]["status"], "unverified")
        self.assertEqual(self.items()[local]["status"], "done")
        self.assertFalse((self.work / "a.py").exists())
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "local")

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
