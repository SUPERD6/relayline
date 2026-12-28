"""#2251: a path can change hands while a command is in progress. Temporary Git repositories and fake CLIs."""
import json
from pathlib import Path
from unittest import mock

from ccx import guardrails, workspace
from ccx.config import Paths
from test_queue_accept import AcceptEnv, git


class TestPruneFinish(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.work = workspace.canonical(self.work)
        self.paths = Paths(self.hub)

    def named(self):
        rid, info = "20261227-174500-abcd", {}
        plan = workspace.worktree_plan(self.work, "parser", "feature/parser", None, None)
        wt = workspace.make_worktree(self.work, rid, destination=plan, base_info=info)
        run = self.paths.runs / rid
        run.mkdir(parents=True)
        record = {"run_id": rid, "state": "finished", "mode": "write", "cwd": str(wt),
                  "branch": plan["branch"], **info}
        (run / "run.json").write_text(json.dumps(record), encoding="utf-8")
        return wt

    def prune(self):
        return guardrails.prune_project(self.work, self.paths, apply=True)["worktrees"]

    def test_automatic_candidate_replaced_with_a_finished_named_copy(self):
        wt, other = workspace.make_worktree(self.work, "automatic"), self.named()
        backup = Path(".ccx/undo/saved.txt")
        (other / backup).parent.mkdir(parents=True)
        (other / backup).write_bytes(b"only copy")
        lost = guardrails._lost_with_it

        def move_after_scan(path):
            result = lost(path)
            if path == wt and other.exists():
                git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
                git(self.work, "worktree", "move", str(other), str(wt))
            return result

        with mock.patch.object(guardrails, "_lost_with_it", move_after_scan):
            trees = self.prune()
        assert not trees["removed"] and not trees["candidates"], trees
        assert (wt / backup).read_bytes() == b"only copy"
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/feature/parser"

    def test_named_commit_after_the_merge_and_push_checks_is_kept(self):
        wt, pushed = self.named(), guardrails._pushed

        def commit_after_check(*args):
            result = pushed(*args)
            git(wt, "commit", "--allow-empty", "-qm", "later")
            return result

        with mock.patch.object(guardrails, "_pushed", commit_after_check):
            trees = self.prune()
        assert not trees["removed"] and not trees["candidates"], trees
        assert git(wt, "log", "-1", "--format=%s") == "later"
        assert git(self.work, "log", "-1", "--format=%s") == "base"

    def test_automatic_branch_changed_at_the_same_commit(self):
        wt, lost = workspace.make_worktree(self.work, "automatic"), guardrails._lost_with_it

        def switch(path):
            result = lost(path)
            git(wt, "switch", "-qc", "user")
            return result

        with mock.patch.object(guardrails, "_lost_with_it", switch):
            trees = self.prune()
        assert not trees["removed"] and not trees["candidates"], trees
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/user"

    def test_another_detached_copy_at_the_same_commit_is_kept(self):
        wt, lost = workspace.worktree_path(self.work, "detached"), guardrails._lost_with_it
        git(self.work, "worktree", "add", "--detach", str(wt))

        def replace(path):
            result = lost(path)
            git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
            git(self.work, "worktree", "add", "--detach", str(wt))
            return result

        with mock.patch.object(guardrails, "_lost_with_it", replace):
            trees = self.prune()
        assert not trees["removed"] and not trees["candidates"], trees
        assert (wt / "shared.txt").read_text() == "base\n"
        # Both unchanged, detached checkouts still qualify on a fresh scan.
        assert len(self.prune()["removed"]) == 2
