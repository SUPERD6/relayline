"""#1626: `ccx verify RUN` on the run a queue piece was accepted with reaches the queue too, whatever state the piece was
in when it was accepted."""
import json

from ccx import queue as wq
from test_grants_actions_1358 import GrantEnv


class TestVerdictFollows(GrantEnv):
    def item(self, i):
        return wq.load(self.work)["items"][i]

    def verify(self, run, ok, *more):
        return json.loads(self.ccx("verify", run, "--ok", ok, "--note", "looked again", *more).stdout)

    def accepted(self, status="done"):
        i = self.piece("one", {"one.txt": "a\n"}, status=status)
        wait = wq.add(self.work, "two", "goes on from one", deps=[i])["id"]
        self.ccx("q", "done", i, "--ok", "1", "--cwd", str(self.work))
        self.assertIs(self.item(i)["verdict"], True)
        return i, self.item(i)["run"], wait

    def test_an_accept_that_is_taken_back_and_given_again(self):
        i, run, wait = self.accepted()
        for ok in ("0", "1"):
            with self.subTest(ok=ok):
                self.verify(run, ok)
                it = self.item(i)
                self.assertEqual((it["status"], it["verdict"], it["verdict_run"]), ("done", ok == "1", run))
                q = wq.judged(self.p, wq.load(self.work))
                self.assertEqual(wait in [x["id"] for x in wq.ready(q)], ok == "1")

    def test_a_rejection_that_is_taken_back_only_by_naming_the_piece_again(self):
        """`q done --ok 0` closes the piece as failed: a verdict on its run alone does not open it again."""
        i = self.piece("one", {"one.txt": "a\n"})
        self.ccx("q", "done", i, "--ok", "0", "--note", "wrong", "--cwd", str(self.work))
        before = self.item(i)
        self.verify(before["run"], "1")
        self.assertEqual(self.item(i), before)

    def test_a_later_resume_that_was_accepted(self):
        """The piece keeps its first run; what was accepted is the resume, so a verdict on that one counts."""
        i, _, _ = self.accepted()
        wq.update(self.work, i, verdict_run="20261029-130000-resume")
        rec = {"run_id": "20261029-130000-resume", "label": f"q:{i}", "cwd": str(self.work), "verdict": {"ok": False}}
        self.assertIsNone(wq.record_run_verdict(rec))
        self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (False, rec["run_id"]))
        wq.update(self.work, i, verdict=True)
        wq.record_run_verdict({**rec, "run_id": self.item(i)["run"]})      # the run nobody counts any more
        self.assertIs(self.item(i)["verdict"], True)

    def test_what_the_accept_said_about_the_merge_stays(self):
        i, run, _ = self.accepted()
        before = self.item(i)
        self.verify(run, "0")
        self.verify(run, "1")
        after = self.item(i)
        self.assertEqual({k: v for k, v in after.items() if k != "updated" and before.get(k) != v}, {})
