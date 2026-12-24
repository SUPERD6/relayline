"""#1070: a piece that did not finish (failed, or blocked: partial included) but left changes on its worktree branch
shows in `q ls` and in the `q run` summary under `unfinished`, with its branch and a next step that is not "merge".
`unmerged` still lists done pieces only, and `q accept` still refuses an unfinished piece (git and fakes only)."""
import json
from pathlib import Path

from ccx import queue as wq
from ccx.workspace import undo_snapshot
from test_queue_accept import AcceptEnv, git


class UnfinishedEnv(AcceptEnv):
    def snap(self, i, same_as_start):
        """The undo snapshot of the piece's run: taken before its commit (changes) or at its end (none)."""
        it = wq.load(self.work)["items"][i]
        wt = it["worktree"]
        s = undo_snapshot(Path(wt))
        if not same_as_start:
            head = git(wt, "rev-parse", "HEAD~1")
            s = {**s, "base": head, "head": head}
        (self.hub / "ccx" / "runs" / it["run"] / "undo.json").write_text(json.dumps(s), encoding="utf-8")

    def line(self, i):
        return next(x for x in self.ccx("q", "ls").stdout.splitlines() if x.startswith(i + " "))

    def summary(self):
        return self.q("run")                                  # nothing is ready: only the summary


class TestUnfinishedBranch(UnfinishedEnv):
    def test_failed_piece_with_changes_is_listed_with_a_next_step(self):
        self.repo()
        a = self.piece("half", {"a.txt": "a\n"}, status="failed")
        self.snap(a, same_as_start=False)
        it = wq.load(self.work)["items"][a]
        line = self.line(a)
        self.assertTrue(line.startswith(f"{a} failed "), line)
        self.assertNotIn("unmerged", line)
        self.assertIn(f"branch {it['branch']}", line)
        self.assertIn(f'ccx resume {it["run"]} --brief-file FILE', line)
        self.assertNotIn("ccx q accept", line)
        self.assertEqual(line.count("\n"), 0)
        wt = it["worktree"]
        self.assertIn(f'git -C "{wt}" status` and `git -C "{wt}" show --stat HEAD`', line)       # quoted paths
        self.assertIn(f'if you do not need its changes: `git worktree remove "{wt}"` (the branch stays)', line)
        out = self.summary()
        self.assertEqual(out["unfinished"], [{"id": a, "status": "failed", "branch": it["branch"],
                                              "worktree": it["worktree"], "run": it["run"]}])
        self.assertNotIn("unmerged", out)
        self.assertIn("unfinished", out["next"])
        self.assertNotIn("ccx q accept", out["next"])

    def test_blocked_not_partial_is_listed_too(self):
        self.repo()
        a = self.piece("stuck", {"a.txt": "a\n"}, status="blocked")
        self.assertEqual([u["id"] for u in self.summary()["unfinished"]], [a])      # no snapshot: not known, listed

    def test_partial_piece_keeps_its_one_next_step_and_gains_the_branch(self):
        self.repo()
        a = self.piece("half", {"a.txt": "a\n"}, status="blocked")
        wq.update(self.work, a, why="partial")
        self.snap(a, same_as_start=False)
        it = wq.load(self.work)["items"][a]
        line = self.line(a)
        self.assertIn("partial: only part of it was done", line)
        self.assertEqual(line.count("ccx resume"), 1)                       # one set of next steps, not two
        self.assertIn(f"its work is on branch {it['branch']}", line)
        self.assertNotIn("unfinished:", line)
        out = self.summary()
        self.assertEqual([(u["id"], u["why"]) for u in out["unfinished"]], [(a, "partial")])
        self.assertNotIn("unmerged", out)

    def test_failed_piece_without_changes_is_not_listed(self):
        self.repo()
        a = self.piece("nothing", {}, status="failed")
        self.snap(a, same_as_start=True)
        self.assertEqual(self.line(a).split()[1], "failed")
        self.assertNotIn("branch", self.line(a))
        self.assertNotIn("unfinished", self.summary())

    def test_gone_worktree_rejected_and_merged_pieces_are_not_listed(self):
        self.repo()
        gone = self.piece("gone", {"a.txt": "a\n"}, status="failed")
        wq.update(self.work, gone, worktree=str(self.work / "no-such-dir"))
        no = self.piece("rejected", {"b.txt": "b\n"}, status="failed")
        wq.update(self.work, no, verdict=False)
        merged = self.piece("merged", {"c.txt": "c\n"}, status="failed")
        wq.update(self.work, merged, merged="abc123")
        self.assertNotIn("unfinished", self.summary())


class TestDoneStaysUnmerged(UnfinishedEnv):
    def test_a_done_piece_is_unmerged_as_before_and_not_unfinished(self):
        self.repo()
        a = self.piece("whole", {"a.txt": "a\n"})
        b = self.piece("half", {"b.txt": "b\n"}, status="failed")
        self.snap(b, same_as_start=False)
        self.assertEqual([u["id"] for u in wq.unmerged(wq.load(self.work))], [a])      # b is not in it
        line = self.line(a)
        self.assertIn("unmerged", line)
        self.assertRegex(line, f"next: read its changes, ccx verify \\S+ --ok 1, then ccx q accept {a}")
        out = self.summary()
        self.assertEqual([u["id"] for u in out["unmerged"]], [a])
        self.assertEqual([u["id"] for u in out["unfinished"]], [b])
        self.assertIn(f"land the branches with `ccx q accept {a}`", out["next"])
        self.assertIn("unfinished", out["next"])

    def test_accept_still_refuses_an_unfinished_piece(self):
        self.repo()
        b = self.piece("half", {"b.txt": "b\n"}, status="failed")
        r = self.ccx("q", "accept", b)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.work / "b.txt").exists())
