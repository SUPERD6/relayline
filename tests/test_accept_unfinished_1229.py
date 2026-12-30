"""#1229: a `ccx q accept` killed in the middle of its joint check leaves its merge on the project's branch, unchecked
and unrecorded. The next accept into that project stops and says so, with the two ways on (take the merge back, or run
`ccx q accept` of that piece again to check it), and touches nothing; it never builds on the merge unseen. A record
that no longer matches (the merge was taken back by hand, or recorded since) is dropped with a note, and deleting the
record file always lets the next accept through.
#1234: `ccx undo --apply` of a run in the project folder meets the same merge lock: while an accept holds it, the undo
is refused (exit 2, `busy`) and changes nothing; the preview `ccx undo` still works.
Real processes (the accept is killed for real: only the one this test started), git in temp folders."""
import json
import subprocess
import sys
import time
from pathlib import Path

from test_accept_lock_1212 import BUSY, LockEnv, wait_for
from test_queue_accept import git

from ccx import ledger
from ccx import queue as wq
from ccx.config import Paths

PASS = f'"{sys.executable}" -c "pass"'
FAIL = f'"{sys.executable}" -c "raise SystemExit(1)"'


class KilledEnv(LockEnv):
    def killed(self, approved=False, hook=False, check_code=0, files=None):
        """q1 (a.txt, or `files`) killed in its joint check after its merge, q2 (b.txt) waiting -> (q1, q2, commit before q1).
        approved: q1 got `ccx q done q1 --ok 1` before its accept (the documented order, see accepted_unmerged).
        hook: a post-merge hook commits version.txt on top of the merge, once. check_code: what the check it was running
        exits with once let go (it is in the record; `ccx q accept q1` without --check runs it again)."""
        self.repo()
        q1 = self.piece("one", files or {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        if approved:
            self.q("done", q1, "--ok", "1")
            self.assertIs(wq.load(self.work)["items"][q1]["verdict"], True)
        prev = git(self.work, "rev-parse", "HEAD")
        if hook:
            flag = (self.work.parent / "played").as_posix()
            h = self.work / ".git" / "hooks" / "post-merge"
            h.parent.mkdir(exist_ok=True)
            h.write_text(f'#!/bin/sh\n[ -e "{flag}" ] && exit 0\ntouch "{flag}"\n'
                         "unset GIT_DIR GIT_INDEX_FILE GIT_PREFIX\n"
                         "echo v > version.txt; git add version.txt; git commit -qm version\nexit 0\n",
                         encoding="utf-8", newline="\n")
            h.chmod(0o755)
        a, gate = self.holding(q1, check_code)
        a.kill()                                          # the process this test started, by its handle
        a.communicate(timeout=60)
        gate.write_text("go")                             # its check, left running on its own, ends by itself
        self.gate = gate
        self.assertTrue((self.work / "a.txt").exists())   # the merge stayed on the branch
        self.assertNotEqual(git(self.work, "rev-parse", "HEAD"), prev)
        return q1, q2, prev

    def next_accept(self, *args, code):
        """An accept once the killed one's lock is gone (how soon the system lets go of it is up to the system)."""
        out = {}

        def free():
            nonlocal out
            r = self.ccx("q", "accept", *args)
            out = json.loads(r.stdout)
            if "busy" in out:
                return False
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
            return True
        self.assertTrue(wait_for(free), out)
        return out


class TestKilledInTheCheck(KilledEnv):
    def test_the_next_accept_stops_and_builds_nothing_on_it(self):
        q1, q2, prev = self.killed()
        head = git(self.work, "rev-parse", "HEAD")
        ledger_before = self.ledger_rows("q_accept")
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertEqual(out["accepted"], [], out)
        left = out["unfinished"]
        self.assertEqual(left["id"], q1, out)
        self.assertEqual(left["prev"], prev)
        self.assertEqual(left["head"], head)
        self.assertIn(f"ccx q accept {q1}", left["next"])                 # check it now
        self.assertIn(prev, left["next"])                                 # or take it back to where it was
        self.assertIn(left["record"], left["next"])                       # and how to drop the record
        self.assertEqual([x["id"] for x in out["refused"]], [q2])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)       # nothing landed on top
        self.assertFalse((self.work / "b.txt").exists())
        self.assertEqual(self.ledger_rows("q_accept"), ledger_before)
        self.assertFalse(wq.load(self.work)["items"][q2].get("merged"))
        dry = self.accept(q2, "--check", PASS, "--dry-run", code=2)       # a dry run says the same
        self.assertEqual(dry["unfinished"]["id"], q1)
        self.assertEqual(dry.get("plan", []), [])

    def test_accepting_it_again_checks_it_and_records_it(self):
        q1, q2, prev = self.killed()
        head = git(self.work, "rev-parse", "HEAD")
        out = self.next_accept(q1, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertNotIn("unfinished", out)
        self.assertEqual(wq.load(self.work)["items"][q1]["merged"], head)
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")], ["merged"])
        out = self.accept(q2, "--check", PASS)                            # settled: the next one is ordinary
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)
        self.assertNotIn("unfinished", out)

    def test_a_yes_to_a_repair_does_not_stand_in_for_the_check(self):
        """#1521, the piece was rejected and repaired before the accept that was cut off; said from another folder."""
        q1, _, _ = self.killed()
        p, run = Paths(self.hub), wq.load(self.work)["items"][q1]["run"]
        wait = wq.add(self.work, "after", "goes on from it", deps=[q1])["id"]
        wq.update(self.work, q1, verdict=False, verdict_run=run)
        new = "2099" + run[4:]
        rec = {**ledger.load_run(p, run), "run_id": new, "resumed_from": run, "ts": time.time()}
        (p.runs / run / "run.json").write_text(json.dumps({**ledger.load_run(p, run), "verdict": {"ok": False}}),
                                               encoding="utf-8")
        (p.runs / new).mkdir()
        (p.runs / new / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        other = self.work.parent / "elsewhere"
        other.mkdir()
        said = json.loads(subprocess.run(
            [sys.executable, str(self.ccx_entrypoint), "verify", new, "--ok", "1", "--note", "right"], cwd=other,
            env=self.env, capture_output=True, encoding="utf-8").stdout)
        self.assertIn(f'`ccx q accept {q1} --cwd "', said["not_merged"]["next"])
        q = wq.judged(p, wq.load(self.work))
        self.assertEqual((q["items"][q1]["verdict"], q["items"][q1].get("merged")), (True, None))
        self.assertNotIn(wait, [x["id"] for x in wq.ready(q)])

    def test_a_yes_meanwhile_does_not_stand_in_for_the_check(self):
        """#1521: the merge is in the branch, but nothing passed on it: a verdict records no merge, what waits on the
        piece does not start, and the accept still runs the check that was cut off."""
        for way in ("done", "verify"):
            for status in ("unverified", "done"):
                with self.subTest(way=way, status=status):
                    q1, _, _ = self.killed()
                    wq.update(self.work, q1, status=status)
                    wait = wq.add(self.work, "after", "goes on from it", deps=[q1])["id"]
                    run = wq.load(self.work)["items"][q1]["run"]
                    said = json.loads(self.ccx(*(("q", "done", q1) if way == "done" else ("verify", run)), "--ok", "1",
                                               "--note", "looks right").stdout)
                    q = wq.load(self.work)
                    self.assertFalse(q["items"][q1].get("merged"), said)
                    self.assertNotIn(wait, [x["id"] for x in wq.ready(q)])
                    self.assertIn(f"`ccx q accept {q1}`", said["not_merged"]["next"])
                    self.assertIn("cut off", said["not_merged"]["next"])
                    out = self.next_accept(q1, "--check", FAIL, code=2)
                    self.assertEqual([x["id"] for x in out.get("rolled_back", [])], [q1], out)
                self.tearDown()
                self.setUp()

    def test_a_check_that_fails_now_takes_the_merge_back(self):
        q1, _, prev = self.killed()
        out = self.next_accept(q1, "--check", FAIL, code=2)
        self.assertEqual([x["id"] for x in out.get("rolled_back", [])], [q1], out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), prev)
        self.assertFalse((self.work / "a.txt").exists())
        item = wq.load(self.work)["items"][q1]
        self.assertFalse(item.get("merged"))
        self.assertIsNot(item.get("verdict"), True)

    def test_taken_back_by_hand_the_record_is_dropped_with_a_note(self):
        q1, q2, prev = self.killed()
        git(self.work, "reset", "-q", "--hard", prev)                     # what the person may do by hand
        out = self.next_accept(q2, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)
        self.assertIn(q1, out["unfinished_cleared"])
        again = self.accept(q2, "--check", PASS, code=2)                  # said once only
        self.assertNotIn("unfinished_cleared", again)

    def test_deleting_the_record_named_lets_the_next_accept_through(self):
        q1, q2, prev = self.killed()
        out = self.next_accept(q2, "--check", PASS, code=2)
        Path(out["unfinished"]["record"]).unlink()
        out = self.accept(q2, "--check", PASS)
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)


class TestReviewOfPR1252(KilledEnv):
    """What the first review of #1252 found: three ways an unchecked merge still got through."""

    def test_a_piece_approved_before_its_accept_still_stops_the_next_one(self):
        q1, q2, prev = self.killed(approved=True)
        head = git(self.work, "rev-parse", "HEAD")
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)

    def test_an_approved_piece_can_be_checked_again(self):
        # its branch is in, with a verdict: elsewhere "already accepted"; here the merge was never checked
        q1, q2, prev = self.killed(approved=True)
        head = git(self.work, "rev-parse", "HEAD")
        out = self.next_accept(q1, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertEqual(wq.load(self.work)["items"][q1]["merged"], head)
        out = self.accept(q2, "--check", PASS)
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)

    def test_the_workbench_says_both_ways_and_where_the_record_is(self):
        q1, q2, prev = self.killed()
        out = self.next_accept(q2, "--check", PASS, code=2)
        from ccx.ui import merge_preview
        with self.assertRaises(LookupError) as e:
            merge_preview(Paths(self.hub), ["ccx", "q", "accept", q2, "--cwd", str(self.work)])
        self.assertIn("choose one", str(e.exception))
        self.assertIn(out["unfinished"]["record"], str(e.exception))

    def more_in_its_worktree(self, q1):
        wt = Path(wq.load(self.work)["items"][q1]["worktree"])
        (wt / "a2.txt").write_text("a2\n", encoding="utf-8")
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", "more")

    def refused_until_settled(self, q1):
        """New work in q1's worktree since its cut-off merge: nothing new is merged on top of that merge."""
        head = git(self.work, "rev-parse", "HEAD")
        records = sorted(Paths(self.hub).state.glob("land-*.open.json"))
        self.assertEqual(len(records), 1)
        ledger_before = self.ledger_rows("q_accept")
        out = self.next_accept(q1, "--check", PASS, code=2)
        self.assertEqual(out["accepted"], [], out)
        refused = [x for x in out["refused"] if x["id"] == q1]
        self.assertEqual(len(refused), 1, out)
        self.assertIn("settle that merge first", refused[0]["why"].lower())
        self.assertIn("revert --no-edit -m 1", refused[0]["why"])     # how to take the old merge out
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)      # not merged, not checked
        self.assertFalse((self.work / "a2.txt").exists())
        self.assertFalse(wq.load(self.work)["items"][q1].get("merged"))
        self.assertEqual([r.get("result") for r in self.ledger_rows("q_accept")],
                         [r.get("result") for r in ledger_before] + ["refused"])
        self.assertEqual(sorted(Paths(self.hub).state.glob("land-*.open.json")), records)   # the record stays

    def test_new_work_in_its_worktree_is_refused_until_the_merge_is_settled(self):
        q1, q2, prev = self.killed()
        self.more_in_its_worktree(q1)
        self.refused_until_settled(q1)

    def test_new_work_and_commits_after_the_merge_are_refused_too(self):
        q1, q2, prev = self.killed()
        (self.work / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.work, "add", "c.txt")
        git(self.work, "commit", "-qm", "mine")
        self.more_in_its_worktree(q1)
        self.refused_until_settled(q1)

    def test_a_hook_commit_after_the_merge_is_told_as_such(self):
        q1, q2, prev = self.killed(hook=True)
        self.assertEqual(git(self.work, "log", "-1", "--format=%s"), "version")
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertIn("cannot take it back", out["unfinished"]["next"])
        self.assertNotIn("when it fails the merge is taken back", out["unfinished"]["next"])
        merge = git(self.work, "rev-parse", "HEAD^")                     # the hook's commit is on top of the merge
        self.assertEqual(git(self.work, "rev-list", "--parents", "-n1", merge).split()[1], prev)
        self.assertEqual(out["unfinished"]["head"], merge)

    def test_a_renamed_branch_keeps_its_record(self):
        q1, q2, prev = self.killed()
        git(self.work, "branch", "-m", "work", "work2")
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertEqual(out["into"], "work2")
        self.assertIn("work2", out["unfinished"]["next"])
        self.assertFalse((self.work / "b.txt").exists())

    def test_commits_after_the_merge_keep_the_record_when_the_check_fails(self):
        q1, q2, prev = self.killed()
        (self.work / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.work, "add", "c.txt")
        git(self.work, "commit", "-qm", "mine")
        out = self.next_accept(q1, "--check", FAIL, code=2)
        self.assertNotIn(q1, [x["id"] for x in out.get("accepted", [])], out)
        self.assertTrue((self.work / "a.txt").exists())                  # nobody's commit is dropped
        out = self.accept(q2, "--check", PASS, code=2)                   # so the merge is still unsettled
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertIn("commits after", out["unfinished"]["next"])        # and it says a failure cannot take it back

    def test_a_part_taken_out_by_hand_is_not_all_of_it(self):
        """What is left of the merge is still there and nobody checked it; the record goes once all of it is out."""
        q1, q2, prev = self.killed(files={"a.txt": "a\n", "a2.txt": "a2\n"})
        records = sorted(Paths(self.hub).state.glob("land-*.open.json"))

        def commit(*names):
            git(self.work, "add", "-A", "--", *names)
            git(self.work, "commit", "-qm", "by hand")
        (self.work / "a.txt").unlink()
        commit("a.txt")
        head = git(self.work, "rev-parse", "HEAD")
        for i, *more in ((q2, "--dry-run"), (q2,), (q1,)):
            out = self.next_accept(i, "--check", PASS, *more, code=2)
            self.assertFalse(out.get("accepted") or out.get("plan"), out)
            self.assertNotIn("unfinished_cleared", out)
            self.assertEqual((git(self.work, "rev-parse", "HEAD"), sorted(Paths(self.hub).state.glob("land-*.open.json"))), (head, records))
        left = self.accept(q2, "--check", PASS, code=2)["unfinished"]
        self.assertIn("the rest is still there: look at a2.txt", left["why"])
        self.assertIn(left["record"], left["next"])
        (self.work / "a2.txt").write_text("mine\n", encoding="utf-8")        # somebody's own now: nobody can tell
        commit("a2.txt")
        self.assertIn("git cannot tell", self.accept(q2, "--check", PASS, code=2)["unfinished"]["why"])
        (self.work / "a2.txt").unlink()
        commit("a2.txt")
        out = self.accept(q2, "--check", PASS)
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)
        self.assertIn("unfinished_cleared", out)

    def test_given_another_name_by_hand_it_is_still_there(self):
        text = "".join(f"line {n} that nobody checked\n" for n in range(20))
        _, q2, _ = self.killed(files={"a.txt": text})
        git(self.work, "mv", "a.txt", "c.txt")
        for more in ("", "and one more\n"):                                     # edited there as well
            (self.work / "c.txt").write_text(text + more, encoding="utf-8", newline="")
            git(self.work, "add", "c.txt")
            git(self.work, "commit", "-qm", "by hand")
            out = self.accept(q2, "--check", PASS, code=2)
            self.assertIn("c.txt", out["unfinished"]["why"])
        git(self.work, "rm", "-q", "c.txt")
        git(self.work, "commit", "-qm", "by hand")
        self.assertIn("unfinished_cleared", self.accept(q2, "--check", PASS))

    def test_given_another_name_and_written_anew_it_may_still_be_there(self):
        """git no longer knows it by its text; the commits in between say where it went."""
        text = "".join(f"line {n} that nobody checked\n" for n in range(20))
        _, q2, _ = self.killed(files={"a.txt": "a\n", "b \u00fc.txt": text})
        (self.work / "a.txt").unlink()
        git(self.work, "mv", "b \u00fc.txt", "c.txt")
        git(self.work, "commit", "-qam", "by hand")
        git(self.work, "mv", "c.txt", "d.txt")
        git(self.work, "commit", "-qm", "by hand")
        (self.work / "d.txt").write_text(text[:60] + "".join(f"quite another {n}\n" for n in range(40)), encoding="utf-8", newline="")
        git(self.work, "commit", "-qam", "by hand")
        records = sorted(Paths(self.hub).state.glob("land-*.open.json"))
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertIn("d.txt", out["unfinished"]["why"])
        self.assertEqual((sorted(Paths(self.hub).state.glob("land-*.open.json")), out["accepted"]), (records, []))
        git(self.work, "rm", "-q", "d.txt")
        git(self.work, "commit", "-qm", "by hand")
        self.assertIn("unfinished_cleared", self.accept(q2, "--check", PASS))

    def test_a_part_taken_out_can_be_put_back_and_checked(self):
        q1, q2, prev = self.killed(files={"a.txt": "a\n", "a2.txt": "a2\n"})
        (self.work / "a.txt").unlink()
        git(self.work, "commit", "-qam", "by hand")
        self.next_accept(q1, "--check", PASS, code=2)
        git(self.work, "revert", "--no-edit", "HEAD")
        self.assertEqual([x["id"] for x in self.accept(q1, "--check", PASS)["accepted"]], [q1])
        self.assertEqual(list(Paths(self.hub).state.glob("land-*.open.json")), [])

    def test_nothing_taken_back_is_not_called_rolled_back(self):
        q1, q2, prev = self.killed()
        (self.work / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.work, "add", "c.txt")
        git(self.work, "commit", "-qm", "mine")
        out = self.next_accept(q1, "--check", FAIL, code=2)
        self.assertNotIn(q1, [x["id"] for x in out.get("rolled_back", [])], out)
        row = [x for x in out.get("rollback_failed", []) if x["id"] == q1]
        self.assertEqual(len(row), 1, out)
        self.assertIn("revert --no-edit -m 1", row[0]["warning"])
        self.assertEqual([r["result"] for r in self.ledger_rows("q_accept")][-1], "rollback_failed")

    def test_killed_before_the_merge_commit_was_noted(self):
        q1, q2, prev = self.killed()
        head = git(self.work, "rev-parse", "HEAD")
        [rec] = Paths(self.hub).state.glob("land-*.open.json")
        data = json.loads(rec.read_text(encoding="utf-8"))
        self.assertEqual(data["head"], head)
        rec.write_text(json.dumps({**data, "head": None}), encoding="utf-8")     # as if killed right before merged()
        out = self.next_accept(q2, "--check", PASS, code=2)
        self.assertEqual(out["unfinished"]["head"], head, out)
        self.assertEqual(out["unfinished"]["prev"], prev)

    def test_accepted_again_without_check_runs_the_check_it_was_running(self):
        q1, q2, prev = self.killed()
        held = Path(f"{self.gate}.held")
        held.unlink()
        dry = self.accept(q1, "--dry-run")
        self.assertIn("gated-a.py", dry["plan"][0]["check"])            # from the record, said as such
        self.assertIn("cut-off", dry["plan"][0]["check_from"])
        out = self.next_accept(q1, code=0)
        self.assertTrue(held.exists())                                    # it ran
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertIn("cut-off", out["accepted"][0]["check_from"])
        self.assertEqual(wq.load(self.work)["items"][q1]["merged"], git(self.work, "rev-parse", "HEAD"))

    def test_accepted_again_without_check_one_that_shows_no_test_takes_it_back(self):
        """#2314: naming an unverified piece is enough only where no --check was given, and that one may have been."""
        q1, q2, prev = self.killed()
        run = Paths(self.hub).runs / wq.load(self.work)["items"][q1]["run"] / "run.json"
        run.write_text(json.dumps({k: v for k, v in json.loads(run.read_text(encoding="utf-8")).items() if k != "check"}), encoding="utf-8")
        wq.update(self.work, q1, status="unverified")
        silent = self.work.parent / "test_silent.py"
        silent.write_text("pass\n", encoding="utf-8")
        left, = Paths(self.hub).state.glob("*.open.json")
        left.write_text(json.dumps({**json.loads(left.read_text(encoding="utf-8")), "check": f'"{sys.executable}" "{silent}"'}), encoding="utf-8")
        out = self.next_accept(q1, code=2)
        self.assertIn("does not count", out["rolled_back"][0]["why"])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), prev)

    def test_accepted_again_without_check_a_failing_one_takes_it_back(self):
        q1, q2, prev = self.killed(check_code=1)
        held = Path(f"{self.gate}.held")
        held.unlink()
        out = self.next_accept(q1, code=2)
        self.assertTrue(held.exists())
        self.assertEqual([x["id"] for x in out.get("rolled_back", [])], [q1], out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), prev)
        self.assertFalse(wq.load(self.work)["items"][q1].get("merged"))

    def test_taken_out_by_revert_then_the_revert_undone_old_and_new_land_together(self):
        q1, q2, prev = self.killed()
        head = git(self.work, "rev-parse", "HEAD")
        self.more_in_its_worktree(q1)
        out = self.next_accept(q1, "--check", PASS, code=2)
        why = [x for x in out["refused"] if x["id"] == q1][0]["why"]
        self.assertIn("revert that revert", why)                          # line 1 needs one more step, and says so
        git(self.work, "revert", "--no-edit", "-m", "1", head)            # line 1 of what it gave
        out = self.accept(q1, "--check", PASS, code=2)                     # refused: the old changes are not in
        self.assertNotIn(q1, [x["id"] for x in out["accepted"]], out)
        self.assertIn("revert", " ".join(x["why"] for x in out["refused"] if x["id"] == q1))
        git(self.work, "revert", "--no-edit", "HEAD")                      # undo that revert
        check = self.work.parent / "both.py"
        log = self.work.parent / "both.log"
        check.write_text("import os, sys\n"
                         f"open({str(log)!r}, 'a').write('ran\\n')\n"
                         "sys.exit(0 if os.path.exists('a.txt') and os.path.exists('a2.txt') else 1)\n",
                         encoding="utf-8")
        out = self.accept(q1, "--check", f'"{sys.executable}" "{check}"')
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertTrue(log.exists())                                       # checked, with both in
        self.assertTrue((self.work / "a.txt").exists() and (self.work / "a2.txt").exists())

    def test_a_record_of_another_branch_does_not_stop_this_one(self):
        q1, q2, prev = self.killed()
        git(self.work, "switch", "-q", "-c", "other", prev)
        out = self.next_accept(q2, "--check", PASS, code=0)
        self.assertEqual([x["id"] for x in out["accepted"]], [q2], out)
        self.assertIn("work", out["unfinished_elsewhere"])
        self.assertNotIn("unfinished", out)
        git(self.work, "switch", "-q", "work")
        out = self.accept(q2, "--check", PASS, code=2)                   # back on that branch: it stops there
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertIn("switch --no-guess work", out["unfinished"]["next"])


class TestNothingLeft(LockEnv):
    def test_an_accept_that_finished_leaves_no_record(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        out = self.accept(q1, "--check", PASS)
        self.assertEqual(sorted(out), ["accepted", "into"])
        out = self.accept(q2, "--check", FAIL, code=2)
        self.assertEqual(sorted(out), ["accepted", "into", "rolled_back"])
        state = Paths(self.hub).state
        self.assertEqual([f.name for f in state.glob("*.json") if f.name.startswith("land-")], [])


class TestUndoMeetsTheLock(LockEnv):
    def test_undo_apply_waits_for_the_accept_preview_does_not(self):
        from ccx.workspace import undo_snapshot
        self.repo()
        rid = "20261029-110000-r0"                                        # an earlier write run in the project
        d = Path(self.hub) / "ccx" / "runs" / rid
        d.mkdir(parents=True)
        (d / "undo.json").write_text(json.dumps(undo_snapshot(self.work)), encoding="utf-8")
        (d / "run.json").write_text(json.dumps({"run_id": rid, "to": "codex", "state": "finished", "mode": "write",
                                                "attempts": [], "result": {"status": "done"}}), encoding="utf-8")
        (self.work / "shared.txt").write_text("by r0\n", encoding="utf-8")
        git(self.work, "commit", "-qam", "r0")
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        a, gate = self.holding(q1, 0)
        head = git(self.work, "rev-parse", "HEAD")
        r = self.ccx("undo", rid, "--apply")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertIn(BUSY, out["busy"])
        self.assertIn(f"ccx q accept {q1}", out["busy"])
        self.assertIn(BUSY, out["refused"])
        self.assertIs(out["applied"], False)
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "by r0\n")
        self.assertTrue((self.work / "a.txt").exists())
        self.assertFalse((self.work / ".ccx" / "undo").exists())
        self.assertFalse((d / "undone.json").exists())
        r = self.ccx("undo", rid)                                         # the preview only looks
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("busy", json.loads(r.stdout))
        gate.write_text("go")
        a.communicate(timeout=120)
        self.assertEqual(a.returncode, 0)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.work, "status", "--porcelain", "--untracked-files=no"), "")
        r = self.ccx("undo", rid, "--apply")                              # once it has finished: an ordinary undo
        self.assertNotIn("busy", json.loads(r.stdout), r.stdout)
