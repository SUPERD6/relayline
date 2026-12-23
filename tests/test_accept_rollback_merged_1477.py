"""A merge that `ccx q accept` takes back must not stay recorded as landed. While the joint check runs, the merge is
already in the branch, so a verdict given then (`ccx q done --ok 1`, `ccx verify --ok 1`) saw it as landed (#1477)."""
import json
from unittest import mock

from ccx import accept, cli, grant_actions, landing, queue as wq, ui_grants
from ccx.config import Paths, load_config
from test_grants_actions_1358 import Verifier
from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv


class TestVerdictDuringTheJointCheck(RejectEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.p = Paths(self.hub)
        self.one = self.piece("one", {"a.txt": "a\n"}, status="unverified")
        self.next = wq.add(self.work, "next", "next", deps=[self.one])["id"]
        self.base = git(self.work, "rev-parse", "HEAD")

    def item(self):
        return wq.load(self.work)["items"][self.one]

    def ready(self):
        return [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))]

    def land(self, act, *, passed):
        """Accept the piece; `act` runs while its joint check does."""
        seen = []

        def check(*args, **kw):
            self.assertTrue((self.work / "a.txt").exists())        # the merge is in the branch at this point
            seen.append(act())
            return {"cmd": "joint", "passed": passed, "exit": 0 if passed else 1, "seconds": 0.1, "tail": ""}

        with mock.patch.object(accept, "run_check", check):
            out, code = accept.accept(self.p, load_config(self.p), self.work, [self.one], check="joint")
        self.assertEqual(len(seen), 1)
        self.assertEqual(code, 0 if passed else 2, out)
        return out, seen[0]

    def done(self):
        out = self.q("done", self.one, "--ok", "1", "--note", "read the diff")
        return out, self.ready()

    def verify(self):
        r = self.ccx("verify", self.item()["run"], "--ok", "1", "--note", "read the diff")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout), self.ready()

    def taken_back_then_lands(self, act):
        out, (said, ready) = self.land(act, passed=False)
        self.assertEqual([x["id"] for x in out["rolled_back"]], [self.one])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), self.base)
        self.assertFalse(self.item().get("merged"))
        self.assertIs(self.item()["verdict"], True)                 # the person's own answer is kept
        self.assertEqual(ready, [])                                 # not released while the check ran
        self.assertEqual(self.ready(), [])                          # nor after the merge was taken back
        again = self.accept(self.one)
        self.assertEqual([x["id"] for x in again["accepted"]], [self.one])
        self.assertTrue((self.work / "a.txt").exists())
        self.assertEqual(self.item()["merged"], git(self.work, "rev-parse", "HEAD"))
        self.assertEqual(self.ready(), [self.next])
        return said

    def test_q_done_does_not_record_a_merge_that_is_taken_back(self):
        said = self.taken_back_then_lands(self.done)
        self.assertEqual(said["not_merged"]["ids"], [self.one])
        self.assertIn("may still be taken back", said["not_merged"]["next"])

    def test_verify_does_not_record_a_merge_that_is_taken_back(self):
        said = self.taken_back_then_lands(self.verify)
        self.assertEqual(said["not_merged"]["ids"], [self.one])
        self.assertIn("may still be taken back", said["not_merged"]["next"])

    def test_a_piece_that_passed_its_own_check_is_said_to_be_unmerged(self):
        """Its verdict alone releases what waits on it (as without an accept running), so the answer must say that the
        code may not be there."""
        wq.update(self.work, self.one, status="done")
        _, (said, _) = self.land(self.done, passed=False)
        self.assertEqual(said["not_merged"]["ids"], [self.one])
        self.assertIn("may still be taken back", said["not_merged"]["next"])
        self.assertFalse(self.item().get("merged"))
        self.assertEqual([x["id"] for x in self.accept(self.one)["accepted"]], [self.one])
        self.assertTrue((self.work / "a.txt").exists())

    def test_a_hand_merge_during_another_accept_is_recorded_when_asked_again(self):
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", self.item()["branch"])
        for act in (self.done, self.verify):
            with self.subTest(act.__name__), landing.landing(self.p, accept._top(self.work), "accept q9"):
                said, ready = act()
                self.assertIn(f"run `ccx q done {self.one} --ok 1` again", said["not_merged"]["next"])
                self.assertEqual((self.item().get("merged"), ready), (None, []))
        self.assertNotIn("not_merged", self.done()[0])
        self.assertEqual(self.item()["merged"], git(self.work, "rev-parse", "HEAD"))
        self.assertEqual(self.ready(), [self.next])

    def test_verify_with_a_grant_and_from_another_folder_says_it_too(self):
        run = self.item()["run"]
        argv = ["verify", run, "--ok", "1", "--note", "read the diff"]
        g = grant_actions.guard(self.p)
        gid = g.draft(**ui_grants.op_for(self.p, ["ccx", *argv], cli.parse), strength="verified")["id"]
        g.approve(gid, Verifier())
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", self.item()["branch"])
        self.work, project = self.hub, self.work                    # where `ccx` is typed
        try:
            with landing.landing(self.p, accept._top(project), "accept q9"):
                r = self.ccx(*argv, "--grant", gid)
        finally:
            self.work = project
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(json.loads(r.stdout)["not_merged"]["next"],
                         rf'`ccx q done {self.one} --cwd ".*{project.name}" --ok 1` again')
        self.assertIs(self.item()["verdict"], True)
        self.assertFalse(self.item().get("merged"))

    def test_a_merge_that_came_and_went_while_looking_is_not_recorded(self):
        """The whole accept fits between two git calls: HEAD reads the same before and after."""
        real = accept.branch_landed

        def landed(root, it, **kw):
            git(self.work, "merge", "-q", "--no-ff", "-m", "accept", it["branch"])
            try:
                return real(root, it, **kw)
            finally:
                git(self.work, "reset", "-q", "--hard", self.base)

        with mock.patch.object(accept, "branch_landed", landed):
            self.assertIsNone(accept.landed_head(self.work, self.item()))

    def kept_when_the_check_passes(self, act):
        self.land(act, passed=True)
        self.assertEqual(self.item()["merged"], git(self.work, "rev-parse", "HEAD"))
        self.assertEqual(self.rec(self.item()["run"])["verdict"]["note"], "read the diff")
        self.assertEqual(self.ready(), [self.next])

    def test_q_done_still_ends_up_merged_when_the_check_passes(self):
        self.kept_when_the_check_passes(self.done)

    def test_verify_still_ends_up_merged_when_the_check_passes(self):
        self.kept_when_the_check_passes(self.verify)

    def test_a_merge_recorded_without_the_lock_is_dropped_with_the_rollback(self):
        """A hub that cannot be locked: the other process cannot tell that an accept is running."""
        self.land(lambda: wq.update(self.work, self.one, status="done", verdict=True,
                                    merged=git(self.work, "rev-parse", "HEAD")), passed=False)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), self.base)
        self.assertFalse(self.item().get("merged"))

    def test_a_failed_queue_write_after_the_rollback_is_said(self):
        with mock.patch.object(accept, "_forget_merged", side_effect=RuntimeError("queue busy")):
            out, _ = self.land(lambda: None, passed=False)
        self.assertIn("queue busy", out["rolled_back"][0]["warning"])
        self.assertIn("by hand", out["rolled_back"][0]["warning"])

    def test_a_hand_merge_is_still_recorded_when_no_accept_runs(self):
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", self.item()["branch"])
        self.q("done", self.one, "--ok", "1")
        self.assertEqual(self.item()["merged"], git(self.work, "rev-parse", "HEAD"))
        self.assertEqual(self.ready(), [self.next])
