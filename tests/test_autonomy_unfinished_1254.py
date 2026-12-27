"""#1254: `ccx autonomy merge --apply` (L2 auto-merge too) meets the record a killed `ccx q accept` left (#1229).

The accept's merge is in the project's branch, not checked, not recorded; the merge lock went with the killed process,
so autonomy's merge used to take the lock and stack another run on that merge. Now, holding the lock, it looks at the
same records (ccx/unfinished.py look): one for the branch the project is on stops it (nothing committed, nothing
merged, the `unfinished` of `q accept` in the answer); a dry run only says so; one that no longer matches is dropped
with a note, once; one of another branch goes in a line; without a record the answer has no new key.
Real processes (the accept is killed for real: only the one this test started), git in temp folders."""
import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_accept_lock_1212 import wait_for
from test_accept_unfinished_1229 import PASS, KilledEnv
from test_queue_accept import git

from ccx import automerge, autonomy, queue as wq, unfinished
from ccx.accept import _top, merge_not_recorded
from ccx.commands import autonomy as cmd
from ccx.config import Paths
from ccx.workspace import full_tree

L2 = {"level": "L2", "auto_merge": True, "source": "hub project", "project": "proj"}
NEW_KEYS = ("unfinished", "unfinished_cleared", "unfinished_elsewhere")


class AutoEnv(KilledEnv):
    def auto_run(self, q):
        """q's run made ready for an L2 merge (check and review passed, the tree they saw) -> its run id."""
        item = wq.load(self.work)["items"][q]
        run_id, wt = item["run"], Path(item["worktree"])
        f = Paths(self.hub).runs / run_id / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec.update(review={"verdict": "pass"}, checked_tree=full_tree(wt), check={"cmd": "x", "passed": True, "exit": 0})
        f.write_text(json.dumps(rec), encoding="utf-8")
        return run_id

    def merge(self, run_id, apply=True):
        """automerge.merge once the killed accept's lock is gone (how soon the system lets go is up to the system)."""
        out = {}

        def free():
            nonlocal out
            out = automerge.merge(Paths(self.hub), run_id, L2, apply=apply)
            return "busy" not in out
        self.assertTrue(wait_for(free), out)
        return out

    def records(self):
        return sorted(Paths(self.hub).state.glob("land-*.open.json"))

    def ledger_text(self):
        p = Paths(self.hub)
        return p.ledger.read_text(encoding="utf-8") if p.ledger.exists() else ""


class TestStopsOnTheKilledAcceptsMerge(AutoEnv):
    def test_apply_stops_and_merges_nothing(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        head = git(self.work, "rev-parse", "HEAD")
        wt = Path(wq.load(self.work)["items"][q2]["worktree"])
        wt_before = git(wt, "rev-parse", "HEAD")
        ledger_before = self.ledger_text()
        out = self.merge(run_id)
        self.assertFalse(out["merged"], out)
        self.assertFalse(out["can_merge"], out)
        left = out["unfinished"]
        self.assertEqual((left["id"], left["prev"], left["head"]), (q1, prev, head), out)
        self.assertEqual(left["into"], "work")
        self.assertIn(f"ccx q accept {q1}", left["next"])                 # check it now
        self.assertIn(prev, left["next"])                                 # or take it back to where it was
        self.assertIn(left["record"], left["next"])                       # and how to drop the record
        self.assertEqual(out["why_not"], [left["why"]])
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), head)       # nothing landed on top
        self.assertFalse((self.work / "b.txt").exists())
        self.assertEqual(git(wt, "rev-parse", "HEAD"), wt_before)     # nothing was even committed in its worktree
        self.assertEqual(self.ledger_text(), ledger_before)               # no auto_merge row
        self.assertFalse((Paths(self.hub).runs / run_id / "merge.json").exists())
        self.assertEqual([str(r) for r in self.records()], [left["record"]])       # the record stays

    def test_a_part_taken_out_by_hand_still_stops_it(self):
        q1, q2, prev = self.killed(files={"a.txt": "a\n", "a2.txt": "a2\n"})
        run_id, records = self.auto_run(q2), self.records()
        (self.work / "a.txt").unlink()
        git(self.work, "commit", "-qam", "by hand")
        out = self.merge(run_id)
        self.assertFalse(out["merged"], out)
        self.assertEqual((out["unfinished"]["id"], self.records()), (q1, records))
        self.assertFalse((self.work / "b.txt").exists())

    def test_the_command_prints_it_and_exits_2(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        self.merge(run_id, apply=False)                    # the killed accept's lock is gone by now
        args = SimpleNamespace(autonomy_cmd="merge", run_id=run_id, project=None, apply=True)
        buf = io.StringIO()
        with mock.patch.object(cmd, "paths", return_value=Paths(self.hub)), \
                mock.patch.object(autonomy, "level_for", return_value=L2), contextlib.redirect_stdout(buf):
            code = cmd.cmd_autonomy(args)
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2, buf.getvalue())
        self.assertEqual(out["unfinished"]["id"], q1)
        self.assertFalse(out["merged"])

    def test_a_dry_run_says_so_and_keeps_the_record(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        out = self.merge(run_id, apply=False)
        self.assertFalse(out["can_merge"], out)
        self.assertNotIn("next", out)                                     # not `--apply` as the next step
        self.assertEqual(out["unfinished"]["id"], q1)
        self.assertIn(out["unfinished"]["why"], out["why_not"])
        self.assertEqual(len(self.records()), 1)
        self.assertNotIn("unfinished_cleared", out)

    def test_a_record_that_cannot_be_read_stops_it_too_and_stays(self):
        q1, q2, prev = self.killed()
        run_id, head = self.auto_run(q2), git(self.work, "rev-parse", "HEAD")
        (f,) = self.records()
        for bad in ("", '{"id": "', '{"id": "q1"}'):
            f.write_text(bad, encoding="utf-8")
            out = self.next_accept(q2, "--check", PASS, code=2)
            self.assertIn("cannot be read", out["unfinished"]["why"], out)
            self.assertIn(str(f), out["unfinished"]["next"])
            self.assertFalse(self.merge(run_id)["merged"])
            self.assertEqual((f.read_text(encoding="utf-8"), git(self.work, "rev-parse", "HEAD")), (bad, head))
            items = wq.load(self.work)["items"]
            self.assertTrue(unfinished.of_piece(Paths(self.hub), self.work, _top(self.work), items[q1]))
            with mock.patch("ccx.accept.paths", return_value=Paths(self.hub)):
                self.assertIn(f"delete {f}", merge_not_recorded(self.work, [q2])[0])     # names the file, not that piece
        f.unlink()                                                        # the person looked: it goes on
        self.assertEqual([x["id"] for x in self.next_accept(q2, "--check", PASS, code=0)["accepted"]], [q2])

    def test_one_that_cannot_be_read_stops_a_renamed_branch_too(self):
        q1, q2, prev = self.killed()
        (f,) = self.records()
        f.write_text("{", encoding="utf-8")
        git(self.work, "branch", "-m", "work", "work2")
        self.assertIn("cannot be read", self.next_accept(q2, "--check", PASS, code=2)["unfinished"]["why"])
        git(self.work, "switch", "-qc", "other", prev)                    # not the one it was about: it is not named as that one
        said = self.next_accept(q2, "--check", PASS, code=2)
        self.assertNotIn("into other", str(said))
        self.assertIn("--branches --source --merges", str(said))
        self.assertIn("on each", str(said))

    def test_one_into_another_branch_that_cannot_be_read_is_only_said(self):
        q1, q2, prev = self.killed()
        (f,) = self.records()
        f.write_text("{", encoding="utf-8")
        git(self.work, "switch", "-qc", "other", prev)
        out = self.next_accept(q2, "--check", PASS, code=0)
        self.assertIn("cannot be read", out["unfinished_elsewhere"])
        self.assertEqual(self.records(), [f])

    def test_an_old_record_without_root_is_judged_against_the_projects_queue(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        for f in self.records():
            rec = json.loads(f.read_text(encoding="utf-8"))
            rec.pop("root", None)
            f.write_text(json.dumps(rec), encoding="utf-8")
        out = self.merge(run_id)
        self.assertEqual(out["unfinished"]["id"], q1, out)
        self.assertEqual(len(self.records()), 1)

    def test_once_settled_the_next_merge_goes_through(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        out = self.next_accept(q1, "--check", PASS, code=0)               # the person checks it (path 1)
        self.assertEqual([x["id"] for x in out["accepted"]], [q1], out)
        self.assertEqual(self.records(), [])
        done = self.merge(run_id)
        self.assertTrue(done["merged"], done)
        self.assertTrue((self.work / "b.txt").exists())
        for k in NEW_KEYS:
            self.assertNotIn(k, done)


class TestRecordsThatDoNotHold(AutoEnv):
    def test_taken_back_by_hand_the_record_is_dropped_once_and_the_merge_goes_on(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        git(self.work, "reset", "-q", "--hard", prev)                     # what the person may do by hand
        out = self.merge(run_id)
        self.assertTrue(out["merged"], out)
        self.assertIn(q1, out["unfinished_cleared"])
        self.assertEqual(self.records(), [])
        self.assertNotIn("unfinished", out)

    def test_a_dry_run_does_not_drop_it(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        git(self.work, "reset", "-q", "--hard", prev)
        out = self.merge(run_id, apply=False)
        self.assertTrue(out["can_merge"], out)
        self.assertEqual(len(self.records()), 1)                          # only a real merge deletes
        self.assertNotIn("unfinished_cleared", out)

    def test_a_record_of_another_branch_goes_in_a_line_and_does_not_stop(self):
        q1, q2, prev = self.killed()
        run_id = self.auto_run(q2)
        git(self.work, "checkout", "-q", "-b", "other", prev)             # the project is on another branch now
        out = self.merge(run_id)
        self.assertTrue(out["merged"], out)
        self.assertEqual(out["into"], "other")
        self.assertIn(q1, out["unfinished_elsewhere"])
        self.assertNotIn("unfinished", out)
        self.assertEqual(len(self.records()), 1)


class TestWithoutARecord(AutoEnv):
    def test_the_answer_has_no_new_key(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        run_id = self.auto_run(q1)
        dry = self.merge(run_id, apply=False)
        self.assertTrue(dry["can_merge"], dry)
        done = self.merge(run_id)
        self.assertTrue(done["merged"], done)
        for out in (dry, done):
            for k in NEW_KEYS:
                self.assertNotIn(k, out)


class TestReviewOfPR1287(AutoEnv):
    """What the first review of the PR found."""

    def test_a_preview_beside_a_running_accept_does_not_call_it_cut_off(self):
        self.repo()
        q1 = self.piece("one", {"a.txt": "a\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        q2 = self.piece("two", {"b.txt": "b\n"}, check=None, record={"check": {"cmd": "x", "passed": True}})
        run_id = self.auto_run(q2)
        self.holding(q1, 0)                                # q1 is merged and in its check; its record is there
        self.assertEqual(len(self.records()), 1)
        out = automerge.merge(Paths(self.hub), run_id, L2)  # the preview holds no lock and must not say "cut off"
        for k in NEW_KEYS:
            self.assertNotIn(k, out)
        self.assertEqual(len(self.records()), 1)

    def test_the_record_names_its_queue_by_an_absolute_path(self):
        self.killed()
        rec = json.loads(self.records()[0].read_text(encoding="utf-8"))
        self.assertTrue(Path(rec["root"]).is_absolute(), rec)
        self.assertEqual(Path(rec["root"]).resolve(), self.work.resolve())
