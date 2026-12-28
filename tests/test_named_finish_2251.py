"""#2251: a path can change hands while a command is in progress. Temporary Git repositories and fake CLIs."""
import errno
import json
import os
import shutil
from pathlib import Path
from unittest import mock

from ccx import delegate, git_pending, guardrails, workspace
from ccx.config import Paths
from test_queue_accept import AcceptEnv, git


class FinishEnv(AcceptEnv):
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


class TestPruneFinish(FinishEnv):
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


class TestDelegateFinish(FinishEnv):
    def setUp(self):
        super().setUp()
        self.env["FAKE_WRITE"] = "shared.txt=agent"
        plan = workspace.worktree_plan(self.work, "parser", "feature/parser", None, None)
        self.wt = Path(plan["worktree"])
        self.moved = self.wt.with_name("moved")
        self.req = delegate.Request(to="codex", tier="T1", cwd=self.work, caller="user", brief="edit shared.txt",
                                    review="off", escalate=False, worktree=True, destination=plan,
                                    check='python -c "from pathlib import Path; Path(\'checked\').touch()"')

    def replace(self, same_registration=False):
        if same_registration:  # even the .git file and branch still match; the directory has changed
            self.wt.rename(self.moved)
            shutil.copytree(self.moved, self.wt, ignore=shutil.ignore_patterns("checked"))
        else:
            git(self.work, "worktree", "move", str(self.wt), str(self.moved))
            git(self.work, "worktree", "add", "-b", "feature/other", str(self.wt))
        (self.wt / "shared.txt").write_bytes(b"replacement")

    def switched_after(self, module, name, *, full=False):
        real = getattr(module, name)

        def switch(*args, **kwargs):
            out = real(*args, **kwargs)
            self.replace(same_registration=name == "execute" or full)
            if full:
                raise OSError(errno.ENOSPC, "full")
            return out

        with (mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module, name, switch),
              mock.patch.object(delegate.learn, "record_outcomes") as learning):
            record = delegate.run(self.req, self.paths)
        learning.assert_not_called()
        assert (self.moved / "shared.txt").read_text().strip() == "agent"
        assert (self.wt / "shared.txt").read_bytes() == b"replacement"
        assert not (self.wt / "checked").exists()
        assert (self.work / "shared.txt").read_text() == "base\n"
        assert len(self.calls()) == 1
        run = self.paths.runs / record["run_id"]
        if name != "finish":
            assert "after" not in json.loads((run / "undo.json").read_text(encoding="utf-8"))
        rows = [json.loads(row) for row in self.paths.ledger.read_text(encoding="utf-8").splitlines()]
        rows = [row for row in rows if row.get("run_id") == record["run_id"]]
        assert len(rows) == 1 and not rows[0]["ok"] and rows[0]["status"] != "done"
        for saved in (record, self.rec(record["run_id"])):
            assert not saved["ok"] and saved["state"] != "running"
            assert "worktree" in saved["error"] and not saved.get("checked_tree")
            assert not (saved.get("check") or {}).get("passed")
            assert len(saved["attempts"]) == 1
            if full:
                assert saved["disk_full"]
        assert not delegate.compact(record)["ok"]

    def test_swap_after_agent_skips_the_check_and_finish(self):
        self.switched_after(delegate, "execute")

    def test_swap_before_check_does_not_write_in_the_replacement(self):
        self.switched_after(delegate, "_namecheck")

    def test_swap_as_the_check_returns_invalidates_the_pass(self):
        self.req.escalate = True
        self.switched_after(delegate, "run_check")
        assert (self.moved / "checked").is_file()

    def test_swap_while_collecting_changes_stops_the_end_snapshot(self):
        self.req.check = None
        self.switched_after(delegate, "_what_changed")

    def test_swap_at_finalization_prevents_a_successful_receipt(self):
        self.switched_after(git_pending, "finish")

    def test_full_disk_exit_does_not_record_the_replacement_as_the_end_tree(self):
        self.switched_after(delegate.Checks, "__call__", full=True)

    def test_exit_does_not_tidy_steps_in_a_replacement(self):
        self.req.walk_setup = {"start": "not used", "url": "not used"}
        with mock.patch.object(delegate.walk, "go") as walk:
            self.switched_after(delegate, "execute")
        walk.assert_not_called()
        assert (self.wt / ".ccx/walk/.gitignore").read_bytes() == b"*\n"

    def test_automatic_checkout_is_bound_until_the_command_returns(self):
        self.req.destination = None
        self.req.run_id = "20261227-174501-abcd"
        self.wt = workspace.worktree_path(self.work, self.req.run_id)
        self.switched_after(delegate, "execute")

    def test_swap_after_conflict_inspection_does_not_stage_the_other_copy(self):
        self.j("config", "set", "git.auto_stage_resolved", "true")
        wt, inspect = self.named(), git_pending.inspect
        self.req.cwd, self.req.destination, self.req.worktree = wt, None, False
        blob = git(wt, "rev-parse", "HEAD:shared.txt")
        lines = [f"0 {blob}\tshared.txt\n", *(f"100644 {blob} {i}\tshared.txt\n" for i in (1, 2, 3))]
        git_pending._git(wt, "update-index", "--index-info", input_data="".join(lines).encode())
        assert git_pending.inspect(wt)["conflict_types"] == {"shared.txt": "UU"}

        def switch(*args, **kwargs):
            out = inspect(*args, **kwargs)
            if kwargs.get("only") == "shared.txt":
                assert out["resolved_unstaged"] == ["shared.txt"]
                self.replace()
            return out

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(git_pending, "inspect", switch):
            record = delegate.run(self.req, self.paths)
        assert self.moved.is_dir() and (wt / "shared.txt").read_bytes() == b"replacement"
        assert not git(wt, "diff", "--cached", "--name-only")
        assert not record["ok"] and "worktree" in record["error"]
