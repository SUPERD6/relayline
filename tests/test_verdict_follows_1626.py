"""#1626: `ccx verify RUN` on the run a queue piece was accepted with reaches the queue too, whatever state the piece was
in when it was accepted."""
import itertools
import json
import time
from pathlib import Path
from unittest import mock

from ccx import ledger, queuerules, workbench
from ccx import queue as wq
from test_grants_actions_1358 import GrantEnv
from test_queue_accept import git


class TestVerdictFollows(GrantEnv):
    def item(self, i):
        return wq.load(self.work)["items"][i]

    def verify(self, run, ok, *more):
        return json.loads(self.ccx("verify", run, "--ok", ok, "--note", "looked again", *more).stdout)

    def accepted(self, status="done"):
        i = self.piece("one", {"one.txt": "a\n"}, status=status)
        wait = wq.add(self.work, "two", "goes on from one", deps=[i])["id"]
        for _ in range(2):              # the second: "it is in the project", which git cannot show here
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
        """The record `ccx resume run` leaves when its check passed and it found nothing left to change."""
        new = year + run[4:]
        rec = {**ledger.load_run(self.p, run), "run_id": new, "resumed_from": run, "ts": time.time()}
        rec.pop("verdict", None)
        (self.p.runs / new).mkdir()
        (self.p.runs / new / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (self.p.runs / new / "undo.json").write_text(json.dumps({"began": "commit tree", "ended": "commit tree"}), encoding="utf-8")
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
                say = (f"check the repair {new}, merge what is new on its branch {self.item(i)['branch']} and "
                       f"verify the project files contain the repair. Only then confirm it with `ccx q done {i} --ok 1`")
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
        self.assertNotIn(wait, self.ready())                # the repair is not in the project yet
        self.assertEqual(self.ccx("q", "accept", i, "--cwd", str(self.work)).returncode, 0)
        self.assertIn(wait, self.ready())

    def test_a_yes_while_a_newer_repair_cannot_be_read_releases_nothing(self):
        """#1652: which run is the last one is not known then, and `ccx q accept` refuses it as well."""
        i, run, wait = self.accepted()
        self.verify(run, "0")
        middle = self.redone_after_the_merge(run)
        last = self.redone_after_the_merge(middle, "2100")
        wq.note_resume(self.p, middle, last)
        (self.p.runs / last / "run.json").write_text("{", encoding="utf-8")
        said = self.verify(middle, "1")["not_updated"]
        self.assertIn(last, said["why"])
        self.assertIn(f"ccx verify {middle} --ok 1", said["next"])
        self.assertIs(self.item(i)["verdict"], False)
        self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])

    def test_the_word_on_the_piece_itself_settles_one_that_waits_for_its_merge(self):
        """Merged by hand and cleaned up, or done by the lead after a rejection: git cannot show the merge, and there is
        nothing left to accept. `ccx q done` is the way out."""
        for n, (status, ok) in enumerate((("done", "1"), ("unverified", "1"), ("done", "0"), ("unverified", ""),
                                          ("done", "parked"))):
            with self.subTest(status=status, ok=ok):
                i = self.piece(f"p{n}", {f"p{n}.txt": "a\n"}, status=status)
                wait = wq.add(self.work, "next", "goes on from it", deps=[i])["id"]
                it = self.item(i)
                if ok:
                    self.verify(it["run"], "0" if ok == "0" else "1")
                if ok == "parked":
                    self.ccx("q", "done", i, "--ok", "0", "--note", "I take it over", "--cwd", str(self.work))
                if ok == "1":
                    git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", it["branch"])
                git(self.work, "worktree", "remove", "--force", it["worktree"])
                git(self.work, "branch", "-q", "-D", it["branch"])
                self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])
                out = self.ccx("q", "done", i, "--ok", "1", "--note", "done by the lead", "--cwd", str(self.work)).stdout
                self.assertIn(f"What waits on {i} no longer waits for it", out)
                self.assertNotIn("ccx q accept", out)
                self.assertIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])
                self.assertFalse(wq.awaiting_merge(self.item(i)))

    def test_the_yes_to_a_repair_waits_for_the_merge(self):
        """`ccx q ls` says to confirm the repair with `ccx q done`, then to land it: nothing starts in between."""
        for status in ("done", "unverified"):
            with self.subTest(status):
                i = self.piece(status, {f"{status}.txt": "a\n"}, status=status)
                wait = wq.add(self.work, "next", "goes on from it", deps=[i])["id"]
                run = self.item(i)["run"]
                self.verify(run, "0")
                self.redone_after_the_merge(run)
                self.assertIn(f"confirm it with `ccx q done {i} --ok 1`", self.ccx("q", "ls").stdout)
                out = self.ccx("q", "done", i, "--ok", "1", "--cwd", str(self.work)).stdout
                self.assertIn(f"land it with `ccx q accept {i}`", out)
                self.assertNotIn("no longer waits", out)
                self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])

    def ready(self):
        return [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))]

    def test_whatever_state_a_piece_was_in_a_yes_waits_for_the_merge(self):
        """#1219: one rule for each way to a yes; `ccx q accept` or a second word on the piece ends the wait."""
        for n, (state, how, end) in enumerate(itertools.product(
                ("passed", "partial", "failed", "parked", "repaired"), ("done", "verify"), ("accept", "again"))):
            if how == "verify" and state in ("partial", "failed", "parked"):
                continue                                    # a yes to the run alone does not open those
            with self.subTest(state=state, how=how, end=end):
                i = self.piece(f"p{n}", {f"p{n}.txt": "a\n"}, status={"partial": "blocked", "failed": "failed"}.get(state, "done"))
                if state == "partial":
                    wq.update(self.work, i, why="partial")
                wait, run = wq.add(self.work, "next", "goes on from it", deps=[i])["id"], self.item(i)["run"]
                done = ("q", "done", i, "--cwd", str(self.work), "--note", "read", "--ok")
                if state == "parked":
                    self.ccx(*done, "0")
                if state == "repaired":                     # accepted once, taken back, repaired
                    self.ccx(*done, "1")
                    self.verify(run, "0")
                    run = self.redone_after_the_merge(run)
                said = self.ccx(*done, "1").stdout if how == "done" else json.dumps(self.verify(run, "1"))
                self.assertIs(self.item(i)["verdict"], True)
                self.assertNotIn(wait, self.ready())
                self.assertNotIn("no longer waits", said)
                if how == "verify":
                    self.verify(run, "1")                   # said twice about the run: still nothing merged
                    self.assertNotIn(wait, self.ready())
                if end == "accept":
                    out = self.ccx("q", "accept", i, "--cwd", str(self.work))
                    self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                    self.assertTrue((self.work / f"p{n}.txt").is_file())
                else:
                    self.assertIn("no longer waits for it", self.ccx(*done, "1").stdout)
                self.assertIn(wait, self.ready())

    def test_work_that_is_not_committed_yet_is_not_merged(self):
        """A resume commits nothing: git shows the branch in the project, and the repair is only in the worktree. Or the
        piece's own commit failed: its branch is where it started."""
        for state, how in itertools.product(("repaired", "never committed"), ("done", "verify")):
            with self.subTest(state=state, how=how):
                name = f"{state[:3]}{how}.txt"
                i = self.piece(name, {name: "a\n"})
                wait, it = wq.add(self.work, "next", "goes on from it", deps=[i])["id"], self.item(i)
                run, tree = it["run"], Path(it["worktree"])
                done = ("q", "done", i, "--cwd", str(self.work), "--note", "read", "--ok", "1")
                if state == "repaired":
                    git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", it["branch"])
                    self.ccx(*done)
                    self.assertIn(wait, self.ready())
                    self.verify(run, "0")
                    run = self.redone_after_the_merge(run)
                else:
                    git(tree, "reset", "-q", "--soft", "HEAD~1")
                (tree / name).write_text("better\n", encoding="utf-8")
                said = self.ccx(*done).stdout if how == "done" else self.verify(run, "1")
                self.assertIs(self.item(i)["verdict"], True)
                self.assertNotIn(wait, self.ready())
                if how == "done":                           # said twice by mistake: the accept still takes the work
                    self.assertIn("only leftovers are in its worktree", said)
                    self.ccx(*done)
                    self.assertNotIn("already accepted", self.ccx("q", "accept", i, "--dry-run").stdout)
                if state == "repaired":
                    continue                                # the accept wants the records of a real resume
                out = self.ccx("q", "accept", i, "--cwd", str(self.work))
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertEqual((self.work / name).read_text(encoding="utf-8"), "better\n")
                self.assertIn(wait, self.ready())

    def test_a_yes_and_then_a_merge_by_hand(self):
        """`ccx q done` once more records it; when the worktree is gone too, the list and the accept say so."""
        for cleaned in (False, True):
            with self.subTest(cleaned=cleaned):
                i = self.piece(f"h{cleaned}", {f"h{cleaned}.txt": "a\n"})
                wait, it = wq.add(self.work, "next", "goes on from it", deps=[i])["id"], self.item(i)
                done = ("q", "done", i, "--cwd", str(self.work), "--note", "read", "--ok", "1")
                self.assertIn(f"`ccx q done {i} --ok 1` once more, after the merge", self.ccx(*done).stdout)
                git(self.work, "merge", "-q", "--squash", it["branch"])
                (self.work / f"h{cleaned}.txt").write_text("edited\n", encoding="utf-8")
                git(self.work, "commit", "-q", "-am", "by hand")
                if cleaned:
                    git(self.work, "worktree", "remove", "--force", it["worktree"])
                    self.assertIn(f"ccx q accept {i} says how to go on", self.ccx("q", "ls").stdout)
                    self.assertIn(f"`ccx q done {i} --ok 1`", self.ccx("q", "accept", i).stdout)
                self.assertNotIn(wait, self.ready())
                self.ccx(*done)
                self.assertIn(wait, self.ready())

    def test_what_is_said_about_several_pieces_at_once(self):
        """One an accept left unchecked, one without a worktree, one that waits: each with its own way on."""
        ids = [self.piece(f"s{n}", {f"s{n}.txt": "a\n"}) for n in range(3)]
        git(self.work, "worktree", "remove", "--force", self.item(ids[1])["worktree"])
        cut = {ids[0]: {"id": ids[0]}}
        with mock.patch("ccx.unfinished.of_piece", side_effect=lambda p, root, top, it: cut.get(it["id"])):
            loose = []
            for i in ids:
                wq.update(self.work, i, **queuerules.settlement(self.work, self.item(i), True, loose))
            said = queuerules.finish_done(self.work, ids, loose)["not_merged"]["next"]
        self.assertIn(f"an accept of {ids[0]} was cut off", said)
        self.assertIn(f"land it with `ccx q accept {ids[2]}`", said)
        self.assertIn(f"the worktree of {ids[1]} is gone", said)
        self.assertIn(f"What waits on {ids[1]} no longer waits", said)
        self.assertIn(f"What waits on {ids[2]} starts after that", said)

    def test_a_clock_that_was_set_back_between_two_repairs(self):
        """The records' times say the first repair is the newer one; whose repair it is says otherwise (#1652)."""
        i, run, _ = self.accepted()
        self.verify(run, "0")
        one = self.redone_after_the_merge(run)
        two = self.redone_after_the_merge(one, "2100")
        f = self.p.runs / two / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "ts": 5}), encoding="utf-8")
        self.assertIn(two, self.verify(one, "1")["not_updated"]["why"])
        self.assertNotIn("not_updated", self.verify(two, "1"))
        self.assertIs(self.item(i)["verdict"], True)

    def test_a_repair_that_never_began_is_no_newer_run(self):
        """Held before its first attempt (#1681): there is nothing of it to say yes to."""
        i, run, wait = self.accepted()
        self.verify(run, "0")
        f = self.p.runs / self.redone_after_the_merge(run) / "run.json"
        rec = {**json.loads(f.read_text(encoding="utf-8")), "attempts": []}
        f.write_text(json.dumps({**rec, "state": "running"}), encoding="utf-8")         # one that is just starting is
        self.assertIn("is a newer run", self.verify(run, "1")["not_updated"]["why"])
        self.assertNotIn(wait, self.ready())
        f.write_text(json.dumps({**rec, "ok": False, "git_held": ["core.hookspath"]}), encoding="utf-8")
        self.assertNotIn("not_updated", self.verify(run, "1"))
        self.assertIs(self.item(i)["verdict"], True)
        self.assertIn(wait, self.ready())

    def test_back_to_the_first_repair_after_a_worse_one(self):
        i, run, _ = self.accepted()
        self.verify(run, "0")
        one = self.redone_after_the_merge(run)
        two = self.redone_after_the_merge(one, "2100")
        self.verify(two, "0")
        said = self.verify(one, "1")["not_updated"]
        self.assertIn(f"ccx resume {one}", said["next"])
        self.assertNotIn(f"ccx verify {two}", said["next"])
        self.assertIs(self.item(i)["verdict"], False)

    def test_a_yes_to_the_first_run_while_a_repair_waits_for_a_word(self):
        """#1652"""
        i, run, wait = self.accepted()
        self.verify(run, "0")
        new = self.redone_after_the_merge(run)
        self.assertIn(new, self.verify(run, "1")["not_updated"]["why"])
        self.assertIs(self.item(i)["verdict"], False)
        last = self.redone_after_the_merge(new, "2100")
        self.assertIn(last, self.verify(new, "1")["not_updated"]["why"])
        self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])
        self.assertNotIn("not_updated", self.verify(last, "1"))
        self.assertIs(self.item(i)["verdict"], True)

    def test_the_first_word_on_a_piece_that_passed_its_check(self):
        """#1219: `ccx q ls` says to judge the run and then to merge. The queue knows the verdict, the page asks for the
        merge, and what waits on the piece waits for that merge."""
        for ok in ("1", "0"):
            with self.subTest(ok):
                i = self.piece(f"p{ok}", {f"p{ok}.txt": "a\n"})
                wait = wq.add(self.work, "next", "goes on from it", deps=[i])["id"]
                run = self.item(i)["run"]
                self.assertEqual((self.item(i)["status"], self.item(i).get("verdict")), ("done", None))
                self.assertIn(f"ccx verify {run} --ok 1, then ccx q accept {i}", self.ccx("q", "ls").stdout)
                self.verify(run, ok)
                self.assertIs(self.item(i)["verdict"], ok == "1")
                row = next(r for r in workbench.Desk(self.p, self.work, 99999).snapshot()["tasks"] if r["queue_id"] == i)
                self.assertNotEqual(row["status"], "conflict")
                self.assertNotIn(wait, [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))])
                if ok == "1":
                    self.assertIn(f"next: ccx q accept {i}", self.ccx("q", "ls").stdout)
                self.assertEqual(self.ccx("q", "accept", i).returncode, 0 if ok == "1" else 2)
                self.assertEqual(wait in [x["id"] for x in wq.ready(wq.judged(self.p, wq.load(self.work)))], ok == "1")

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
        self.assertIn(f"{i}: First inspect the worktree and commit any uncommitted fixes. "
                      f"Then check the repair {new}, merge what is new on", out["next"])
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
