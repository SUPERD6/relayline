"""#1626: `ccx verify RUN` on the run a queue piece was accepted with reaches the queue too, whatever state the piece was
in when it was accepted."""
import json
import time
from unittest import mock

from ccx import ledger, queuerules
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
        self.assertIsNone(queuerules.record_run_verdict(rec))
        self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (False, rec["run_id"]))
        wq.update(self.work, i, verdict=True, verdict_run=rec["run_id"])
        queuerules.record_run_verdict({**rec, "run_id": self.item(i)["run"]})      # the run nobody counts any more
        self.assertIs(self.item(i)["verdict"], True)

    def redone_after_the_merge(self, run, year="2099"):
        """The record `ccx resume run` leaves when its check passed."""
        new = year + run[4:]
        rec = {**ledger.load_run(self.p, run), "run_id": new, "resumed_from": run, "ts": time.time()}
        rec.pop("verdict", None)
        (self.p.runs / new).mkdir()
        (self.p.runs / new / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return new

    def test_a_merged_piece_sent_back_and_redone(self):
        """Every place that holds back what waits says the way out, and either way out works."""
        for n, way in enumerate(("verify", "done")):
            with self.subTest(way):
                i = self.piece(f"one {n}", {f"one{n}.txt": "a\n"})
                wait = self.piece(f"two {n}", {f"two{n}.txt": "a\n"}, deps=[i])
                other = self.piece(f"three {n}", {f"three{n}.txt": "a\n"})
                self.assertEqual(self.ccx("q", "accept", i, "--cwd", str(self.work)).returncode, 0)
                run = self.item(i)["run"]
                self.verify(run, "0")
                self.assertEqual(self.ccx("q", "accept", other, "--cwd", str(self.work)).returncode, 0)
                self.assertNotIn(i, [x["id"] for x in wq.unmerged(wq.judged(self.p, wq.load(self.work)))])
                new = self.redone_after_the_merge(run)
                say = (f"check the repair {new}, merge what is new on its branch {self.item(i)['branch']} and confirm "
                       f"it with `ccx q done {i} --ok 1`")
                self.assertNotIn("(unmerged", next(ln for ln in self.ccx("q", "tree", "--cwd", str(self.work)
                                                                         ).stdout.splitlines() if ln.startswith(i)))
                for piece in (i, wait):
                    out = json.loads(self.ccx("q", "accept", piece, "--cwd", str(self.work)).stdout)
                    self.assertIn(say, out["refused"][0]["why"])
                self.assertIn(say, self.ccx("q", "ls", "--cwd", str(self.work)).stdout)
                if way == "verify":
                    self.verify(new, "1")
                else:
                    self.ccx("q", "done", i, "--ok", "1", "--cwd", str(self.work))
                self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (True, new))
                self.assertEqual(self.ccx("q", "accept", wait, "--cwd", str(self.work)).returncode, 0)

    def test_a_repair_of_a_repair(self):
        """As the automatic fix round after a review leaves it."""
        i, run, _ = self.accepted()
        self.verify(run, "0")
        last = self.redone_after_the_merge(self.redone_after_the_merge(run), "2100")
        self.verify(last, "1")
        self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (True, last))

    def test_a_yes_to_an_older_repair_releases_nothing(self):
        """#1652: a newer repair nobody judged is what the piece is now, as `ccx q accept` has it."""
        i, run, wait = self.accepted()
        self.verify(run, "0")
        middle = self.redone_after_the_merge(run)
        last = self.redone_after_the_merge(middle, "2100")
        said = self.verify(middle, "1")["not_updated"]
        self.assertIn(last, said["why"])
        self.assertIn(f"ccx verify {last} --ok 1", said["next"])
        self.assertIs(self.item(i)["verdict"], False)
        self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])
        self.assertNotIn("not_updated", self.verify(last, "1"))
        self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (True, last))
        self.assertIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])

    def test_a_repair_started_again_from_the_first_run(self):
        """#1652: after the second run was rejected as well, the third one goes on from the first."""
        i, run, _ = self.accepted()
        self.verify(run, "0")
        self.verify(self.redone_after_the_merge(run), "0")
        last = self.redone_after_the_merge(run, "2100")
        self.verify(last, "1")
        self.assertEqual((self.item(i)["verdict"], self.item(i)["verdict_run"]), (True, last))

    def test_a_repair_whose_middle_run_cannot_be_read_says_so(self):
        i, run, _ = self.accepted()
        self.verify(run, "0")
        middle = self.redone_after_the_merge(run)
        last = self.redone_after_the_merge(middle, "2100")
        f = self.p.runs / middle / "run.json"
        whole = f.read_text(encoding="utf-8")
        for text, why in (("{", ledger.cannot_read(middle)), (None, f"no record of run {middle}")):
            f.write_text(text, encoding="utf-8") if text else f.unlink()
            said = self.verify(last, "1")["not_updated"]
            self.assertIn(why, said["why"])
            again = said["next"].rsplit(": ccx ", 1)[1].split()
            self.assertIs(self.item(i)["verdict"], False)
            self.assertNotIn("not_updated", self.verify(last, "0"))       # nothing to bring up to date
        f.write_text(whole, encoding="utf-8")
        self.assertNotIn("not_updated", json.loads(self.ccx(*again).stdout))     # what it told the person to do works
        self.assertIs(self.item(i)["verdict"], True)

    def test_a_verdict_reaches_its_own_queue_past_one_that_cannot_tell(self):
        """The repository and a folder in it have a queue each, both with this id."""
        i, run, _ = self.accepted()
        self.verify(run, "0")
        middle = self.redone_after_the_merge(run)
        (self.p.runs / middle / "run.json").write_text("{", encoding="utf-8")
        last = self.redone_after_the_merge(run, "2100")
        sub = self.work / "sub"
        sub.mkdir()
        self.assertEqual(wq.add(sub, "one", "its own piece")["id"], i)
        with wq._lock(sub):
            wq._append(sub, {"ev": "update", "id": i, "status": "done", "run": last, "verdict": False})
        record = {**ledger.load_run(self.p, last), "resumed_from": middle, "cwd": str(sub), "verdict": {"ok": True}}
        with mock.patch("ccx.gitpaths.worktree_repo", return_value=self.work):
            self.assertIsNone(queuerules.record_run_verdict(record, p=self.p))
        self.assertIs(wq.load(sub)["items"][i]["verdict"], True)
        self.assertIs(self.item(i)["verdict"], False)

    def test_a_run_that_only_went_on_in_the_session_is_no_repair(self):
        i, run, _ = self.accepted()
        self.verify(run, "0")
        new = self.redone_after_the_merge(run)
        f = self.p.runs / new / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "continued": True}), encoding="utf-8")
        self.verify(new, "1")
        self.assertIs(self.item(i)["verdict"], False)

    def test_q_run_says_what_holds_a_piece_back_after_a_repair(self):
        i = self.piece("one", {"one.txt": "a\n"})
        wq.add(self.work, "two", "goes on from one", deps=[i])
        self.ccx("q", "accept", i, "--cwd", str(self.work))
        run = self.item(i)["run"]
        self.verify(run, "0")
        new = self.redone_after_the_merge(run)
        out = json.loads(self.ccx("q", "run", "--cwd", str(self.work)).stdout)
        self.assertIn(f"{i}: check the repair {new}, merge what is new on", out["next"])
        self.assertNotIn("they wait for your verdict", out["next"])

    def test_a_repair_that_was_never_merged_is_landed_before_what_waits_goes_on(self):
        i = self.piece("one", {"one.txt": "a\n"})
        wq.add(self.work, "two", "goes on from one", deps=[i])
        self.ccx("q", "done", i, "--ok", "1", "--cwd", str(self.work))
        run = self.item(i)["run"]
        self.verify(run, "0")
        self.redone_after_the_merge(run)
        said = json.loads(self.ccx("q", "run", "--cwd", str(self.work)).stdout)["next"]
        self.assertIn(f"`ccx q done {i} --ok 1` if it is right, then land it with `ccx q accept {i}`", said)
        self.ccx("q", "done", i, "--ok", "1", "--cwd", str(self.work))
        self.assertEqual(self.ccx("q", "accept", i, "--cwd", str(self.work)).returncode, 0)
        self.assertTrue((self.work / "one.txt").is_file())

    def test_an_item_that_does_not_name_the_run_its_verdict_is_about(self):
        """As an older ccx wrote it."""
        i, run, _ = self.accepted()
        wq.update(self.work, i, verdict=True)
        self.assertNotIn("verdict_run", self.item(i))
        self.verify(run, "0")
        self.assertIs(self.item(i)["verdict"], False)

    def test_what_the_accept_said_about_the_merge_stays(self):
        i, run, _ = self.accepted()
        before = self.item(i)
        self.verify(run, "0")
        self.verify(run, "1")
        after = self.item(i)
        self.assertEqual({k: v for k, v in after.items() if k != "updated" and before.get(k) != v}, {})
