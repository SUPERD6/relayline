"""An ordinary q accept must respect a later no, including while Git or a check runs (#1414)."""
from unittest import mock

from ccx import accept, ledger, queue as wq, verdicts
from ccx.config import Paths, load_config
from test_queue_accept import AcceptEnv, git


class TestConcurrentDecision(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.p = Paths(self.hub)

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def reject(self, i, *, queue=False):
        rid = self.item(i)["run"]
        args = ("q", "done", i) if queue else ("verify", rid)
        r = self.ccx(*args, "--ok", "0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def still_rejected(self, i):
        it = self.item(i)
        self.assertIs(ledger.load_run(self.p, it["run"])["verdict"]["ok"], False)
        self.assertIsNot(it.get("verdict"), True)
        self.assertFalse(it.get("merged"))

    def during(self, ids, turn, act):
        calls = []

        def check(*args, **kw):
            calls.append(git(self.work, "rev-parse", "HEAD"))
            if len(calls) == turn:
                act()
            return {"cmd": "joint", "passed": True, "exit": 0, "seconds": 0.1, "tail": ""}

        with mock.patch.object(accept, "run_check", check):
            out, code = accept.accept(self.p, load_config(self.p), self.work, ids, check="joint")
        self.assertGreaterEqual(len(calls), turn)
        self.assertEqual(code, 2, out)
        return out, calls

    def test_a_later_rejection_skips_the_piece_but_not_unrelated_work(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        c = self.piece("third", {"c": "c"})
        out, calls = self.during([a, b, c], 1, lambda: self.reject(b))
        self.assertEqual([row["id"] for row in out["accepted"]], [a, c])
        self.assertEqual([row["id"] for row in out["refused"]], [b])
        self.assertEqual(len(calls), 2)
        self.assertFalse((self.work / "b").exists())
        self.still_rejected(b)

    def test_queue_rejection_during_own_check_takes_back_just_this_merge(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        out, calls = self.during([a, b], 2, lambda: self.reject(b, queue=True))
        self.assertEqual([row["id"] for row in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertEqual(self.item(b)["status"], "failed")
        self.still_rejected(b)

    def test_project_folder_accept_keeps_a_concurrent_no(self):
        i = self.piece("local", {}, status="unverified")
        wq.update(self.work, i, worktree=None, branch=None)
        out, _ = self.during([i], 1, lambda: self.reject(i))
        self.assertEqual([row["id"] for row in out["refused"]], [i])
        self.still_rejected(i)

    def test_dependency_rejected_after_landing_holds_the_next_piece(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"})
        c = self.piece("third", {"c": "c"}, deps=[a])
        out, calls = self.during([a, b, c], 2, lambda: self.reject(a, queue=True))
        self.assertEqual([row["id"] for row in out["skipped"]], [c])
        self.assertEqual(len(calls), 2)
        self.assertTrue((self.work / "a").exists())
        self.assertFalse((self.work / "c").exists())
        self.assertIs(self.item(a)["verdict"], False)
        self.assertIs(ledger.load_run(self.p, self.item(a)["run"])["verdict"]["ok"], False)

    def test_rejected_dependency_during_check_is_not_silently_accepted(self):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"}, deps=[a])
        out, calls = self.during([a, b], 2, lambda: self.reject(a))
        self.assertEqual([row["id"] for row in out["rolled_back"]], [b])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), calls[0])
        self.assertIs(ledger.load_run(self.p, self.item(a)["run"])["verdict"]["ok"], False)
        self.assertFalse(self.item(b).get("merged"))

    def test_a_verdict_while_finishing_the_worktree_stops_before_merge(self):
        i = self.piece("one", {"a": "a"})
        commit = accept.autonomy.commit_sha

        def finish(*args, **kwargs):
            sha, err = commit(*args, **kwargs)
            verdicts.verify(self.p, self.item(i)["run"], False)
            return sha, err

        with mock.patch.object(accept.autonomy, "commit_sha", finish), \
                mock.patch.object(accept.autonomy, "merge_branch") as merge:
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        merge.assert_not_called()
        self.assertEqual(code, 2, out)
        self.still_rejected(i)

    def at_commit(self, dependency):
        a = self.piece("first", {"a": "a"})
        b = self.piece("second", {"b": "b"}, deps=[a])
        c = self.piece("third", {"c": "c"}, deps=[b])
        rid, target = self.item(c)["run"], self.item(a if dependency else c)["run"]
        original, attempts = verdicts.verify_locked, []

        def pause(p, run_id, *args, **kwargs):
            if run_id == rid:
                # A separate process waits out the normal timeout while the writer holds its final locks.
                attempts.append(self.ccx("verify", target, "--ok", "0"))
            return original(p, run_id, *args, **kwargs)

        with mock.patch.object(verdicts, "verify_locked", pause):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [a, b, c])
        self.assertEqual(code, 0, out)
        attempt, = attempts
        self.assertEqual(attempt.returncode, 3, attempt.stdout + attempt.stderr)
        self.assertIn("retry", attempt.stdout.lower())
        self.assertIs(ledger.load_run(self.p, target)["verdict"]["ok"], True)
        self.assertIs(self.item(c)["verdict"], True)
        # After the commit, a new decision can actually be saved.
        self.reject(a if dependency else c)
        self.assertIs(ledger.load_run(self.p, target)["verdict"]["ok"], False)

    def test_no_unlocked_rejection_during_final_write(self):
        self.at_commit(False)

    def test_final_write_also_locks_transitive_dependencies(self):
        self.at_commit(True)

    def test_unavailable_verdict_lock_never_allows_an_unlocked_write(self):
        from ccx import oslock
        i = self.piece("one", {"a": "a"})
        rid = self.item(i)["run"]
        old = ledger.load_run(self.p, rid)
        with mock.patch.object(oslock, "take", side_effect=oslock.Unlockable("busy")):
            with self.assertRaisesRegex((ValueError, RuntimeError), "retry"):
                verdicts.verify(self.p, rid, False)
            with self.assertRaisesRegex((ValueError, RuntimeError), "retry"):
                verdicts.dismiss(self.p, rid)
            self.assertFalse(verdicts._soft_verdict(self.p, old.copy(), True, "", "soft"))
        self.assertEqual(ledger.load_run(self.p, rid), old)

    def test_record_write_failed_before_the_verdict_rolls_back_and_can_retry(self):
        i = self.piece("one", {"a": "a"})
        rid, tip = self.item(i)["run"], git(self.work, "rev-parse", "HEAD")
        old = ledger.load_run(self.p, rid)
        with mock.patch.object(verdicts, "_write_record", side_effect=OSError("disk full")):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 2, out)
        self.assertEqual([row["id"] for row in out["rolled_back"]], [i])
        self.assertIn("disk full", str(out))
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), tip)
        self.assertEqual(ledger.load_run(self.p, rid), old)
        self.assertFalse(self.item(i).get("merged"))
        out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 0, out)
        self.assertEqual([row["id"] for row in out["accepted"]], [i])

    def test_error_after_verdict_keeps_the_merge_for_recovery(self):
        i = self.piece("one", {"a": "a"})
        rid = self.item(i)["run"]
        write = ledger.append_event

        def fail(p, event, *args, **kwargs):
            if event.get("type") == "verify" and event.get("run_id") == rid:
                raise OSError("ledger unavailable")
            return write(p, event, *args, **kwargs)

        with mock.patch.object(ledger, "append_event", fail):
            with self.assertRaisesRegex(RuntimeError, "before retrying"):
                accept.accept(self.p, load_config(self.p), self.work, [i])
        head = git(self.work, "rev-parse", "HEAD")
        self.assertTrue((self.work / "a").exists())
        self.assertIs(ledger.load_run(self.p, rid)["verdict"]["ok"], True)
        self.assertFalse(self.item(i).get("merged"))
        out, code = accept.accept(self.p, load_config(self.p), self.work, [i])
        self.assertEqual(code, 0, out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertEqual(self.item(i)["merged"], head)
