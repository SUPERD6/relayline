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
