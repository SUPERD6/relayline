"""#2303: a manual resume of a rejected queue piece needs its own evidence."""
from test_queue_rejected_1224 import RejectEnv

from ccx import queue
from ccx.config import Paths


class TestRedoEvidence(RejectEnv):
    def test_a_finished_write_waits_for_approval_of_the_resume(self):
        a = self.q("add", "writer", "--brief", "set x in a.py", "--mode", "write", "--to", "codex")["id"]
        b = self.q("add", "reader", "--brief", "read a.py", "--mode", "read", "--dep", a)["id"]
        first = self.q("run", "--once", env={"FAKE_WRITE": "a.py=x = 2"})["results"][0]["run"]
        self.verdict(first, True)
        self.assertEqual(self.ready(), [b])
        self.verdict(first, False)
        self.assertEqual(self.ready(), [])

        new = self.j("resume", first, "fix x in a.py", "--review", "off", env={"FAKE_WRITE": "a.py=x = 3"})["run_id"]
        self.assertEqual(self.rec(new)["result"]["status"], "done")
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8").strip(), "x = 3")
        calls = len(self.calls())
        out = self.q("run", "--once")
        self.assertEqual((out["results"], len(self.calls())), ([], calls))
        self.assertIn(f"ccx verify {new} --ok 1", out["next"])
        self.assertEqual(self.ready(), [])
        self.assertEqual(self.items()[b]["status"], "todo")

        self.verdict(new, True)
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertEqual(self.items()[a]["verdict_run"], new)
        self.assertEqual([r["id"] for r in self.q("run", "--once", "--gate")["results"]], [b])

    def test_only_evidence_for_this_write_releases_the_next_piece(self):
        a, b, first = self.first_done_second_waiting()
        self.verdict(first, False)
        passed = {"cmd": "test", "passed": True, "exit": 0}
        cases = [
            ({"check": {**passed, "weak": "none", "none_ran": "no tests ran"}}, False),
            ({"check": {**passed, "program_from_task_dir": "test.bat"}}, False),
            ({"check": passed, "max_usd": {"stopped_before": "review"}}, False),
            ({"verdict": {"ok": True, "soft": True}}, False),
            ({"review": {"verdict": "pass", "independent": False}}, False),
            ({"review": {"verdict": "pass", "independent": True}}, True),
            ({"check": passed}, True),
        ]
        for n, (fields, ready) in enumerate(cases, 1):
            with self.subTest(fields=fields):
                new = self.redo(first, f"20990101-0000{n:02d}-redo", later=n, **{"check": None, "review": None, **fields})
                q = queue.judged(Paths(self.hub), queue.load(self.work))
                self.assertEqual(q["items"][a]["latest_run"], new)
                self.assertEqual([it["id"] for it in queue.ready(q)], [b] if ready else [])
                self.assertEqual(queue.ready(q, gate=True), [])

    def test_weak_redo_explains_what_did_not_count(self):
        from ccx.verdicts import check_not_counted, unverified_write

        a, b, first = self.first_done_second_waiting()
        self.verdict(first, False)
        for n, (extra, reason) in enumerate((
                ({"weak": "none", "none_ran": "no tests ran"}, "no tests ran"),
                ({"program_from_task_dir": "test.bat"}, "may have run test.bat"),
                ({"programs_passed_over": ["test.bat"]}, "")), 1):
            with self.subTest(extra=extra):
                check = {"cmd": "test", "passed": True, "exit": 0, **extra}
                new = self.redo(first, f"20990101-0000{n:02d}-redo", later=n, check=check, review=None)
                rec = self.rec(new)
                self.assertEqual(unverified_write(rec), bool(reason))
                if reason:
                    self.assertIn(reason, check_not_counted(rec))
                    self.assertIn(reason, self.items()[a]["rejected"])
                    self.assertEqual(self.ready(), [])
                else:
                    self.assertEqual(check_not_counted(rec), "")
                    self.assertEqual(self.ready(), [b])

    def test_a_read_redo_needs_no_check(self):
        a, b, first = self.first_done_second_waiting("--mode", "read")
        self.verdict(first, False)
        new = self.redo(first, "20990101-000000-read", check=None, review=None)
        self.assertEqual(self.items()[a]["latest_run"], new)
        self.assertEqual(self.ready(), [b])
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [])

    def test_explicit_joint_check_can_still_verify_a_worktree_redo(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "a\n"})
        b = queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")["id"]
        first = self.items()[a]["run"]
        self.verdict(first, False)
        new = self.redo(first, "20990101-000000-redo", check=None)
        self.assertEqual(self.ready(), [])
        cmd, log = self.joint()
        self.assertEqual([r["id"] for r in self.accept(a, "--check", cmd)["accepted"]], [a])
        self.assertIn("a.txt", log.read_text(encoding="utf-8"))
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertIs(self.rec(first)["verdict"]["ok"], False)
        self.assertEqual(self.ready(), [b])
