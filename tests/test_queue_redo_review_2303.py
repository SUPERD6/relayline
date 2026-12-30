"""#2303, found in review: where a repair of an approved piece was lost sight of."""
import json
import os
from pathlib import Path
from unittest import mock

import test_queue_redo_evidence_2303 as evidence
from test_queue_accept import git
from test_queue_rejected_1224 import RejectEnv

from ccx import closing, queue, queuerules, verdicts
from ccx.config import Paths

CHECKED = {"cmd": "test", "passed": True, "exit": 0}


class TestLostRepair(RejectEnv):
    unmerged_repair = evidence.TestRedoEvidence.unmerged_repair

    def approved_in_place(self, check=CHECKED, reach=True):
        """q1 approved, a resume of it rejected after a newer one existed. -> (q1, what waits for it, the newest run)"""
        a, b, original = self.first_done_second_waiting()
        self.verdict(original, True)
        prior = self.redo(original, "20980101-000000-more")
        new = self.redo(prior, "20990101-000000-redo", check=check)
        if reach:
            self.verdict(prior, False)
        else:                                   # as an older ccx left it: on the run only, no queue update
            verdicts.verify(Paths(self.hub), prior, False)
        return a, b, new

    def began_here(self, run, tree, **more):
        """What every write run in Git writes down as it begins: the commit it goes on from."""
        head = git(tree, "rev-parse", "HEAD")
        (self.hub / "ccx" / "runs" / run / "undo.json").write_text(
            json.dumps({"repo": tree, "head": head, "base": head, "untracked": [], **more}), encoding="utf-8")

    def gate_waits_for_a_yes_to_the_checked_repair(self, reach):
        a, b, new = self.approved_in_place(reach=reach)
        self.assertEqual(self.ready(), [b])                 # its check passed: enough where nobody asked for --gate
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [])
        out = self.q("run", "--once", "--gate")
        self.assertEqual((out["results"], out["waiting"]), ([], [{"id": b, "on": [a]}]))
        self.assertIn(f"check the repair {new} and confirm it with `ccx q done {a} --ok 1`", out["next"])
        self.verdict(new, True)
        self.assertEqual(self.items()[a]["verdict_run"], new)
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [b])

    def test_1_gate_waits_after_a_late_no_to_the_run_in_between(self):
        self.gate_waits_for_a_yes_to_the_checked_repair(True)

    def test_1_gate_waits_after_a_no_the_queue_never_got(self):
        self.gate_waits_for_a_yes_to_the_checked_repair(False)

    def test_1_a_yes_to_the_unchecked_repair_reaches_the_piece(self):
        a, b, new = self.approved_in_place(check=None)
        self.assertEqual(self.ready(), [])
        self.verdict(new, True)
        self.assertEqual(self.items()[a]["verdict_run"], new)
        self.assertEqual(self.q("ls", "--long", "--gate")["ready"], [b])

    def test_2_a_no_to_a_resume_in_place_is_not_written_by_half(self):
        a, _, original = self.first_done_second_waiting()
        self.verdict(original, True)
        new = self.redo(original, "20990101-000000-redo")
        with mock.patch.object(queue, "writable", side_effect=queue.QueueUnreadable("in the way")), \
                mock.patch.dict(os.environ, {"CCX_HUB": str(self.hub)}):
            with self.assertRaises(queue.QueueUnreadable):
                queuerules.check_run_verdict(self.rec(new), Paths(self.hub))

    def test_3_closing_names_an_approved_repair_that_is_not_merged(self):
        first, _, new = self.unmerged_repair()
        self.verdict(new, True)
        self.assertTrue(queue.awaiting_merge(queue.load(self.work)["items"][first["id"]]))
        pieces, needs, runs = closing._pieces(self.work, Paths(self.hub))
        self.assertIn(first["id"], [x.item for x in pieces if "the repair is not merged" in str(x)])
        self.assertTrue(needs and runs)

    def test_4_a_clean_old_tree_is_no_merge_of_the_repair(self):
        first, readers, new = self.unmerged_repair()
        self.began_here(new, first["worktree"])
        git(first["worktree"], "checkout", "--", "a.txt")     # the repair is put aside, the tree is clean again
        self.verdict(new, True)
        self.assertEqual(self.ready(), [])

    def test_4_the_merge_of_the_first_repair_is_no_merge_of_a_second(self):
        first, readers, new = self.unmerged_repair()
        a, tree = first["id"], first["worktree"]
        self.verdict(new, True)
        git(tree, "commit", "-qm", "repair", "--", "a.txt")
        git(self.work, "merge", "--no-edit", first["branch"])
        self.verdict(new, True)
        self.assertEqual(self.ready(), readers)
        self.verdict(new, False)
        (Path(tree) / "a.txt").write_text("second\n", encoding="utf-8")
        second = self.redo(new, "20990201-000000-second", check=None)
        self.began_here(second, tree)
        git(self.work, "worktree", "remove", "--force", tree)          # lost before anything was committed
        self.verdict(second, True)
        self.assertEqual(self.ready(), [])

    def test_5_who_waits_behind_a_piece_rejected_by_q_done_is_named(self):
        self.repo()
        a = self.piece("writer", {"a.txt": "old\n"})
        self.accept(a)
        b = queue.add(self.work, "middle", "read a.txt", deps=[a], mode="read")["id"]
        self.q("done", b, "--ok", "1")
        c = queue.add(self.work, "follow up", "read indirectly", deps=[b], mode="read")["id"]
        self.q("done", a, "--ok", "0")
        out = self.q("run", "--once", "--gate")
        self.assertEqual((out["results"], out["waiting"]), ([], [{"id": c, "on": [a], "worktrees": {a: self.items()[a]["worktree"]}}]))
        self.assertIn(f"resolve {a} manually, then `ccx q done <id> --ok 1`", out["next"])
        self.assertNotIn("ccx q accept", out["next"])
        self.q("done", a, "--ok", "1")
        self.assertEqual(self.ready(), [c])

    def test_a_resume_that_changed_nothing_has_nothing_left_to_merge(self):
        first, readers, new = self.unmerged_repair()
        git(first["worktree"], "checkout", "--", "a.txt")
        self.began_here(new, first["worktree"], began="t", ended="t")
        self.verdict(new, True)
        self.assertEqual(self.ready(), readers)

    def test_a_repair_committed_since_it_began_and_merged_counts(self):
        first, readers, new = self.unmerged_repair()
        self.began_here(new, first["worktree"])
        self.verdict(new, True)
        self.assertEqual(self.ready(), [])
        git(first["worktree"], "commit", "-qm", "repair", "--", "a.txt")
        git(self.work, "merge", "--no-edit", first["branch"])
        self.verdict(new, True)
        self.assertEqual(self.ready(), readers)
