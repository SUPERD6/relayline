"""#2303: a manual resume of a rejected queue piece needs its own evidence."""
from pathlib import Path
from unittest import mock

from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv

from ccx import queue, wake
from ccx.config import Paths
from ccx.lang import say


class TestRedoEvidence(RejectEnv):
    def assert_old_approval_holds(self, a, first, new, indirect, direct):
        stale = self.verdict(first, True)["not_updated"]
        self.assertIn(new, stale["why"])
        self.assertIs(self.rec(first)["verdict"]["ok"], True)
        self.assertIs(queue.load(self.work)["items"][a]["verdict"], False)
        self.assertFalse(self.rec(new).get("verdict"))
        calls = len(self.calls())
        out = self.q("run", "--once", "--gate")
        self.assertEqual((out["results"], len(self.calls())), ([], calls))
        self.assertEqual({w["id"]: w["on"] for w in out["waiting"]}, {indirect: [a], direct: [a]})
        for flags in ((), ("--gate",)):
            self.assertEqual(self.q("ls", "--long", *flags)["ready"], [])
        self.assertEqual(self.items()[a]["latest_run"], new)
        self.assertIn(say("hint_queue", n=2, r=0), queue.unfinished_line(self.work))
        return stale["next"]

    def test_a_rejected_worktree_holds_even_indirect_readers_until_the_joint_check(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "a\n"})
        b = queue.add(self.work, "middle", "read a.txt", deps=[a], mode="read")["id"]
        for _ in range(2):  # confirm the work, then its presence in the project (#1219)
            self.q("done", a, "--ok", "1")
        self.assertEqual([r["id"] for r in self.q("run", "--once", "--gate")["results"]], [b])
        self.q("done", b, "--ok", "1")
        c = queue.add(self.work, "indirect", "follow up on the reader", deps=[b], mode="read")["id"]
        direct = queue.add(self.work, "direct", "read a.txt again", deps=[a], mode="read")["id"]
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [c, direct])
        first = self.items()[a]["run"]
        self.verdict(first, False)
        self.assertEqual(self.ready(), [])
        new = self.redo(first, "20990101-000000-redo", check=None)
        calls = len(self.calls())
        for flags in ((), ("--gate",)):
            with self.subTest(flags=flags):
                self.assertEqual(self.q("ls", "--long", *flags)["ready"], [])
        out = self.q("run", "--once", "--gate")
        self.assertEqual((out["results"], len(self.calls())), ([], calls))
        self.assertEqual({w["id"]: w["on"] for w in out["waiting"]}, {c: [a], direct: [a]})
        self.assertIn("--check", self.row(a))
        self.assertIn("--check", out["next"])
        self.assertNotIn("ccx q done", out["next"])
        self.assertIn("not verified", self.accept(a, code=2)["refused"][0]["why"])
        self.assert_old_approval_holds(a, first, new, c, direct)
        fail, _ = self.joint(fail_if="a.txt")
        self.assertEqual([r["id"] for r in self.accept(a, "--check", fail, code=2)["rolled_back"]], [a])
        self.assertEqual(self.ready(), [])
        cmd, _ = self.joint()
        self.assertEqual([r["id"] for r in self.accept(a, "--check", cmd)["accepted"]], [a])
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [c, direct])

    def repair_after_reader(self, original):
        self.repo()
        a, pad = [self.q("add", name, "--brief", f"write {name}.txt WRITE[{name}.txt=old]",
                         "--mode", "write", "--to", "codex")["id"] for name in ("a", "pad")]
        b = queue.add(self.work, "middle", "read a.txt", deps=[a], mode="read")["id"]
        batch = {r["id"]: r for r in self.q("run", "--once", "--max", "2")["results"]}
        first, tree = batch[a]["run"], Path(batch[a]["worktree"])
        self.accept(pad)
        if original == "accepted":
            self.accept(a)
        else:
            for _ in range(2):  # confirm the original by hand before B runs
                self.q("done", a, "--ok", "1")
            if original == "merged by hand":
                git(self.work, "merge", "--no-edit", batch[a]["branch"])
        self.assertEqual([r["id"] for r in self.q("run", "--once", "--gate")["results"]], [b])
        self.q("done", b, "--ok", "1")
        c = queue.add(self.work, "indirect", "follow up", deps=[b], mode="read")["id"]
        d = queue.add(self.work, "direct", "read a.txt again", deps=[a], mode="read")["id"]
        self.assertEqual(self.ready(), [c, d])
        self.verdict(first, False)
        new = self.j("resume", first, "repair a.txt WRITE[a.txt=repair]", "--review", "off")["run_id"]
        self.assertEqual((tree / "a.txt").read_text(encoding="utf-8"), "repair")
        self.assertEqual(self.ready(), [])
        hint = self.assert_old_approval_holds(a, first, new, c, d)
        return batch[a], c, d, new, hint

    def test_reapproving_the_merged_run_does_not_approve_the_repair(self):
        writer, c, d, new, hint = self.repair_after_reader("accepted")
        a, tree = writer["id"], Path(writer["worktree"])
        self.assertIn("uncommitted", hint)
        self.assertIn("verify the project files", hint)
        self.assertIn(f"ccx verify {new} --ok 1", hint)
        self.assertLess(hint.index("verify the project files"), hint.index("ccx verify"))

        # A merge alone misses uncommitted work in the old checkout.
        git(self.work, "merge", "--no-edit", writer["branch"])
        self.assertEqual((self.work / "a.txt").read_text(encoding="utf-8"), "old")
        git(tree, "commit", "-qm", "repair", "--", "a.txt")
        git(self.work, "merge", "--no-edit", writer["branch"])
        self.assertEqual((self.work / "a.txt").read_text(encoding="utf-8"), "repair")
        self.assertEqual(self.ready(), [])
        self.q("done", a, "--ok", "1")
        self.assertEqual(self.items()[a]["verdict_run"], new)
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [c, d])
        self.assertCountEqual([r["id"] for r in self.q("run", "--once", "--gate", "--max", "2")["results"]], [c, d])

    def assert_readers_wait_for_repair(self, original, *flags):
        writer, c, d, new, _ = self.repair_after_reader(original)
        a, tree = writer["id"], Path(writer["worktree"])
        self.verdict(new, True)
        self.assertEqual(self.items()[a]["verdict_run"], new)
        self.assertIs(self.rec(new)["verdict"]["ok"], True)
        self.assertEqual(git(tree, "show", "HEAD:a.txt"), "old")
        self.assertEqual((tree / "a.txt").read_text(encoding="utf-8"), "repair")
        path = self.work / "a.txt"
        if original == "missing":
            self.assertFalse(path.exists())
            self.assertEqual(git(self.work, "ls-files", "--", "a.txt"), "")
        else:
            self.assertEqual(path.read_text(encoding="utf-8"), "old")
            self.assertEqual(git(self.work, "show", "HEAD:a.txt"), "old")

        calls = len(self.calls())
        out = self.q("run", "--once", "--max", "2", *flags)
        self.assertEqual(([r["id"] for r in out["results"]], len(self.calls()) - calls), ([], 0))
        self.assertEqual({w["id"]: w["on"] for w in out["waiting"]}, {c: [a], d: [a]})
        self.assertNotIn("rejected", out)
        self.assertEqual(self.ready(), [])
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [])
        self.assertIn(say("hint_queue", n=2, r=0), queue.unfinished_line(self.work))

        check = "python -c \"from pathlib import Path; assert Path('a.txt').read_text() == 'repair'\""
        self.assertEqual([r["id"] for r in self.accept(a, "--check", check)["accepted"]], [a])
        self.assertEqual(path.read_text(encoding="utf-8"), "repair")
        self.assertEqual(git(self.work, "show", "HEAD:a.txt"), "repair")
        out = self.q("run", "--once", "--max", "2", *flags)
        self.assertCountEqual([r["id"] for r in out["results"]], [c, d])
        self.assertEqual(len(self.calls()) - calls, 2)

    def test_approved_repair_holds_readers_while_the_file_is_missing(self):
        self.assert_readers_wait_for_repair("missing")

    def test_approved_repair_holds_readers_while_the_old_file_is_in_the_project(self):
        self.assert_readers_wait_for_repair("merged by hand", "--gate")

    def test_an_original_approval_still_only_holds_direct_readers_for_the_merge(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "old"})
        self.verdict(self.items()[a]["run"], True)
        b = queue.add(self.work, "middle", "read a.txt", deps=[a], mode="read")["id"]
        self.q("done", b, "--ok", "1")
        c = queue.add(self.work, "indirect", "follow up", deps=[b], mode="read")["id"]
        d = queue.add(self.work, "direct", "read a.txt again", deps=[a], mode="read")["id"]
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [c])
        self.q("done", a, "--ok", "1")
        self.assertEqual(self.ready(), [c, d])

    def test_an_unverified_repair_after_merge_says_to_merge_the_new_work_first(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "old\n"})
        queue.add(self.work, "reader", "read a.txt", deps=[a], mode="read")
        self.accept(a)
        original = self.items()[a]
        self.verdict(original["run"], False)
        (Path(original["worktree"]) / "a.txt").write_text("repair\n", encoding="utf-8")
        new = self.redo(original["run"], "20990101-000000-redo", check=None)
        out = self.q("run", "--once")
        self.assertEqual(out["results"], [])
        self.assertEqual((self.work / "a.txt").read_text(encoding="utf-8"), "old\n")
        for hint in (out["next"], self.row(a), self.accept(a, code=2)["refused"][0]["why"]):
            self.assertIn(f"check the repair {new}, merge what is new on", hint)
            self.assertIn("commit any uncommitted fixes", hint)
            self.assertIn("verify the project files contain the repair", hint)
            self.assertIn(f"ccx q done {a} --ok 1", hint)
            self.assertLess(hint.index("uncommitted"), hint.index("merge what is new"))
            self.assertLess(hint.index("verify the project files"), hint.index("ccx q done"))

        check = {"cmd": "test", "passed": True, "program_from_task_dir": "outside.bat"}
        self.redo(new, "20990101-000001-redo", check=check)
        hint = self.q("run", "--once")["next"]
        self.assertIn("merge", hint)
        self.assertIn("uncommitted", hint)
        self.assertIn("verify the project files", hint)
        self.assertIn("not counted", hint)
        self.assertNotIn("outside", hint)
        self.assertEqual(self.ccx("config", "set", "ui.lang", "zh").returncode, 0)
        for hint in (self.q("run", "--once")["next"], self.row(a)):
            self.assertIn("未提交", hint)
            self.assertIn("核对项目文件", hint)

    def test_the_batch_notice_omits_the_weak_checks_own_words(self):
        a, _, first = self.first_done_second_waiting()
        self.verdict(first, False)
        for n, extra in enumerate(({"program_from_task_dir": "outside.bat"},
                                   {"weak": "none", "none_ran": "outside explanation"}), 1):
            with self.subTest(extra=extra):
                check = {"cmd": "outside command", "passed": True, "exit": 0, **extra}
                self.redo(first, f"20990101-00000{n}-redo", later=n, check=check, review=None)
                out = self.q("run", "--once")
                self.assertEqual(out["results"], [])
                self.assertIn("outside", self.items()[a]["rejected"])  # available on inspection
                with mock.patch.object(wake, "notify") as notify:
                    wake.queue_ended(Paths(self.hub), {}, out, "claude")
                for text in (notify.call_args.kwargs["line"], out["next"]):
                    self.assertIn(a, text)
                    self.assertIn("not counted", text)
                    self.assertNotIn("outside", text)
                    self.assertNotIn("ccx verify", text)
                    self.assertNotIn("ccx resume", text)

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
