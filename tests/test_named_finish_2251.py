"""#2251: a path can change hands while a command is in progress. Temporary Git repositories and fake CLIs."""
import errno
import json
import os
import shutil
import time
from pathlib import Path
from unittest import mock

from ccx import autonomy, delegate, fixrounds, git_pending, guardrails, lanes, named_worktree, snapshots, workspace
from ccx import queue as wq
from ccx.commands import workqueue
from ccx.config import Paths, load_config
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


class TestRecoveryCopy(FinishEnv):
    def left_in_queue(self):
        piece = wq.add(self.work, "part", "edit shared.txt", mode="write", to="codex", minutes=5)["id"]
        rid = time.strftime("%Y%m%d-%H%M%S") + "-cccc"
        wq.update(self.work, piece, status="doing", live=rid)
        wt = workspace.make_worktree(self.work, rid)
        run = self.paths.runs / rid
        run.mkdir(parents=True)
        rec = {"run_id": rid, "label": f"q:{piece}", "cwd": str(wt), "ok": True, "state": "finished",
               "mode": "write", "kind": "ok", "to": "codex", "branch": "ccx/" + rid,
               "automatic_copy": named_worktree.Running(wt).identity(), "attempts": [{"ae_usd": 0.23}],
               "result": {"status": "done", "summary": "made it"}}
        (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return wt, piece

    def redirect(self, wt):
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("original")))
        folder = self.work.parent / "different-project"
        folder.mkdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(folder), str(wt))
        else:
            wt.symlink_to(folder, target_is_directory=True)
        return folder

    def restore(self, wt):
        if os.name == "nt":
            wt.rmdir()
        else:
            wt.unlink()
        git(self.work, "worktree", "move", str(wt.with_name("original")), str(wt))

    def test_redirected_live_copy_is_not_treated_as_an_unstarted_job(self):
        wt, piece = self.left_in_queue()
        folder = self.redirect(wt)
        out = self.q("resume")
        assert not self.calls() and not list(folder.iterdir()), out
        current = self.items()[piece]
        assert current["status"] in ("doing", "blocked") and (current.get("live") or current.get("run")) == wt.name
        assert current["cost_unknown"] and out["spent_usd"] is None and out["spent_unknown_pieces"] == 1, out
        assert self.q("resume")["spent_usd"] is None
        self.restore(wt)
        for _ in range(2):
            recovered = self.q("resume")
            assert recovered["spent_usd"] == 0.23 and not recovered.get("spent_unknown_pieces"), recovered
        assert not self.calls() and self.items()[piece]["run"] == wt.name

    def test_an_earlier_unknown_charge_does_not_hide_the_wait_for_a_live_receipt(self):
        wt, piece = self.left_in_queue()
        wq.update(self.work, piece, cost_unknown=True, cost_usd=0.04)
        self.redirect(wt)
        assert self.q("resume")["spent_usd"] == 0.04
        record = self.paths.runs / wt.name / "run.json"
        saved = record.rename(record.with_suffix(".saved"))
        out = self.q("resume")
        assert not self.calls() and self.items()[piece]["live"] == wt.name, out
        saved.rename(record)
        self.restore(wt)
        for _ in range(2):
            out = self.q("resume")
            assert out["spent_usd"] == 0.27 and out["spent_unknown_pieces"] == 1, out
        assert not self.calls() and not self.items()[piece].get("pending_cost")

    def test_a_capped_piece_with_no_session_can_restart_after_deletion(self):
        wt, piece = self.left_in_queue()
        shutil.rmtree(wt)
        self.retry_without_session(wt, piece)

    def retry_without_session(self, wt, piece):
        record = self.paths.runs / wt.name / "run.json"
        rec = {**self.rec(wt.name), "max_usd": {"cap": 0.2, "spent": 0.23}, "session_id": None,
               "ok": False, "kind": "max_usd", "result": None}
        record.write_text(json.dumps(rec), encoding="utf-8")
        wq.update(self.work, piece, max_usd=0.2)
        self.q("resume")
        assert self.items()[piece]["why"] == wq.STOPPED and not self.calls()
        out = self.q("run", "--retry", piece, "--max-usd", "2", "--from", "claude")
        assert self.calls() and "resume" not in self.calls()[0]["argv"], out
        assert self.items()[piece]["cost_usd"] > 0.23

    def test_a_capped_piece_without_a_session_still_owns_its_copy(self):
        wt, piece = self.left_in_queue()
        self.env["FAKE_WRITE"] = "marker.txt=new"
        self.retry_without_session(wt, piece)
        assert not (self.work / "marker.txt").exists()
        assert (wt / "marker.txt").exists() and self.items()[piece]["worktree"] == str(wt)

    def test_an_interrupted_piece_without_a_session_stays_in_its_copy(self):
        wt, piece = self.left_in_queue()
        self.env["FAKE_WRITE"] = "marker.txt=new"
        record = self.paths.runs / wt.name / "run.json"
        rec = {**self.rec(wt.name), "state": "interrupted", "kind": "interrupted", "ok": False, "result": None}
        record.write_text(json.dumps(rec), encoding="utf-8")
        out = self.q("resume", "--from", "claude")
        assert not (self.work / "marker.txt").exists(), out
        assert (wt / "marker.txt").exists() and self.items()[piece]["worktree"] == str(wt), out

    def test_a_manual_rename_in_the_worktree_folder_is_not_a_deletion(self):
        wt, piece = self.left_in_queue()
        moved = wt.rename(wt.with_name("renamed"))
        (moved / "shared.txt").write_bytes(b"mine")
        out = self.q("resume")
        assert not self.calls() and self.items()[piece]["status"] == "blocked", out
        assert (moved / "shared.txt").read_bytes() == b"mine"

    def test_a_missing_folder_with_a_different_registered_branch_does_not_restart(self):
        wt, piece = self.left_in_queue()
        git(wt, "switch", "-qc", "user")
        wt.rename(self.work.parent / "elsewhere")
        out = self.q("resume")
        assert not self.calls() and self.items()[piece]["status"] == "blocked", out

    def test_moved_automatic_copy_is_not_a_deletion(self):
        wt, piece = self.left_in_queue()
        moved = wt.with_name("elsewhere")
        git(self.work, "worktree", "move", str(wt), str(moved))
        (moved / "shared.txt").write_bytes(b"mine")
        out = self.q("resume")
        assert not self.calls() and self.items()[piece]["status"] == "blocked", out
        assert out["spent_usd"] == 0.23 and (moved / "shared.txt").read_bytes() == b"mine"

    def test_named_copy_changed_or_missing_is_not_a_new_task(self):
        wt = self.named()
        rid = "20261227-174500-abcd"
        piece = wq.add(self.work, "part", "edit shared.txt", mode="write", to="codex", minutes=5)["id"]
        wq.update(self.work, piece, status="todo", resume=True, run=rid, branch="feature/parser", worktree=str(wt))
        git(wt, "switch", "-qc", "user")
        (wt / "shared.txt").write_bytes(b"mine")
        assert "worktree" in self.q("run")["results"][0]["skipped"]
        assert git(wt, "log", "-1", "--format=%s") == "base" and not git(wt, "diff", "--cached", "--name-only")
        moved = wt.with_name("original")
        git(self.work, "worktree", "move", str(wt), str(moved))
        assert "worktree" in self.q("run")["results"][0]["skipped"]
        assert not self.calls() and self.items()[piece]["run"] == rid
        assert (moved / "shared.txt").read_bytes() == b"mine"

    def test_switch_while_reading_the_new_branch_does_not_rebind_the_queue(self):
        wt, piece = self.left_in_queue()
        record = self.paths.runs / wt.name / "run.json"
        record.write_text(json.dumps({**self.rec(wt.name), "session_id": "existing"}), encoding="utf-8")
        wq.update(self.work, piece, status="todo", resume=True, run=wt.name, live=None, branch="ccx/" + wt.name,
                  worktree=str(wt))
        item = wq.load(self.work)["items"][piece]
        read = delegate._branch

        def switch(cwd):
            git(cwd, "switch", "-qc", "user")
            (cwd / "shared.txt").write_bytes(b"mine")
            return read(cwd)

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "_branch", switch):
            row = workqueue._one(item, self.work, "claude", self.paths, load_config(self.paths),
                                 worktree=True, got={"queue_run": "q-test"})
        assert "worktree" in row["skipped"] and not self.calls(), row
        assert (wt / "shared.txt").read_bytes() == b"mine"
        assert not git(wt, "diff", "--cached", "--name-only")
        current = self.items()[piece]
        assert current["run"] == wt.name and current["resume"] and not current.get("failures")

    def test_redirect_after_start_selection_is_refused_before_dispatch(self):
        wt, piece = self.left_in_queue()
        record = self.paths.runs / wt.name / "run.json"
        record.write_text(json.dumps({**self.rec(wt.name), "session_id": "existing"}), encoding="utf-8")
        wq.update(self.work, piece, status="todo", resume=True, run=wt.name, live=None,
                  branch="ccx/" + wt.name, worktree=str(wt))
        item, start = wq.load(self.work)["items"][piece], delegate._worktree_start

        def redirected(*args):
            result = start(*args)
            folder = self.redirect(wt)
            git(folder, "init", "-q")
            git(folder, "commit", "-qm", "base", "--allow-empty")
            return result

        self.env["FAKE_WRITE"] = "mark.txt=wrong"
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "_worktree_start", redirected):
            row = workqueue._one(item, self.work, "claude", self.paths, load_config(self.paths),
                                 worktree=True, got={"queue_run": "q-test"})
        assert not (wt / "mark.txt").exists() and not self.calls(), row
        assert "worktree" in row["skipped"] and self.items()[piece]["run"] == wt.name

    def test_a_new_receipt_cannot_authorize_a_different_branch(self):
        wt, piece = self.left_in_queue()
        wq.update(self.work, piece, status="todo", resume=True, run=wt.name, live=None,
                  branch="ccx/" + wt.name, worktree=str(wt), cost_usd=0.04)
        item = wq.load(self.work)["items"][piece]

        def switched(req, paths):
            git(wt, "switch", "-qc", "user")
            (wt / "shared.txt").write_bytes(b"mine")
            return {**self.rec(wt.name), "run_id": req.run_id, "branch": "user", "tier": "T1"}

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(workqueue, "run", switched):
            row = workqueue._one(item, self.work, "claude", self.paths, load_config(self.paths), worktree=True)
        assert row["status"] == "blocked" and self.items()[piece]["cost_usd"] == 0.27, row
        assert git(wt, "log", "-1", "--format=%s") == "base" and not git(wt, "diff", "--cached", "--name-only")

    def test_resuming_piece_does_not_commit_edits_to_a_user_branch(self):
        wt, piece = self.left_in_queue()
        git(wt, "switch", "-qc", "user")
        (wt / "shared.txt").write_bytes(b"user")
        out = self.q("resume")
        assert git(wt, "log", "-1", "--format=%s") == "base", out
        assert not git(wt, "diff", "--cached", "--name-only")
        assert self.items()[piece]["status"] == "blocked"
        assert not self.calls()

    def test_recovering_a_continuation_checks_its_original_branch(self):
        self.recover_new_branch(fix=False)

    def test_recovering_a_fix_round_checks_the_initial_dispatch_branch(self):
        self.recover_new_branch(fix=True)

    def test_an_orphan_fix_cannot_commit_a_user_branch(self):
        self.recover_new_branch(fix=True, hide_first=True)

    def recover_new_branch(self, *, fix, hide_first=False):
        wt, piece = self.left_in_queue()
        old = self.rec(wt.name)
        new = wt.name[:-4] + "dddd"
        run = self.paths.runs / new
        run.mkdir()
        git(wt, "switch", "-qc", "user")
        (wt / "shared.txt").write_bytes(b"mine")
        rec = {**old, "run_id": new, "branch": "user", "resumed_from": wt.name}
        if fix:
            old.update(ok=False, kind="review_issues")
            (self.paths.runs / wt.name / "run.json").write_text(json.dumps(old), encoding="utf-8")
            rec.update(review_of=wt.name, queue_dispatch_id=wt.name)
        else:
            wq.update(self.work, piece, live=new, run=wt.name, resume=True, branch=old["branch"], worktree=str(wt))
        (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        if hide_first:
            first = self.paths.runs / wt.name / "run.json"
            saved = first.rename(first.with_suffix(".saved"))
            out = self.q("resume")
            assert git(wt, "log", "-1", "--format=%s") == "base", out
            assert not git(wt, "diff", "--cached", "--name-only") and not self.calls()
            assert self.items()[piece]["live"] == wt.name and out["spent_usd"] is None
            saved.rename(first)
        out = self.q("resume")
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/user"
        assert git(wt, "log", "-1", "--format=%s") == "base", out
        assert not git(wt, "diff", "--cached", "--name-only") and not self.calls()
        assert self.items()[piece]["status"] == "blocked" and (wt / "shared.txt").read_bytes() == b"mine"

    def test_redirected_pair_waits_for_both_receipts(self):
        wt, piece = self.left_in_queue()
        old = self.rec(wt.name)
        first = self.paths.runs / wt.name / "run.json"
        first.write_text(json.dumps({**old, "ok": False, "kind": "review_issues"}), encoding="utf-8")
        new = wt.name[:-4] + "dddd"
        fix = self.paths.runs / new / "run.json"
        fix.parent.mkdir()
        rec = {**old, "run_id": new, "queue_dispatch_id": wt.name, "review_of": wt.name,
               "attempts": [{"ae_usd": 0.11}], "cost_chain": {"runs": [wt.name, new], "ae_usd": 0.34}}
        fix.write_text(json.dumps(rec), encoding="utf-8")
        folder = self.redirect(wt)
        assert self.q("resume")["spent_usd"] is None and not list(folder.iterdir())
        self.restore(wt)
        saved = fix.rename(fix.with_suffix(".saved"))
        out = self.q("resume")
        assert out["spent_usd"] is None and self.items()[piece]["live"] == wt.name, out
        saved.rename(fix)
        for _ in range(2):
            out = self.q("resume")
            assert out["spent_usd"] == 0.34 and not out.get("spent_unknown_pieces"), out
            assert self.items()[piece]["run"] == new and not self.calls()

    def test_branch_switch_as_a_fix_starts_keeps_the_parent_copy(self):
        self.refused_fix()

    def test_refused_fix_survives_a_failed_parent_rewrite(self):
        write = delegate._write_record

        def deny_rewrite(folder, record):
            if record.get("fix_round_not_started"):
                git(record["cwd"], "switch", "-q", record["branch"])  # a fresh check alone would pass
                raise PermissionError("parent receipt busy")
            write(folder, record)

        with mock.patch.object(delegate, "_write_record", deny_rewrite):
            row = self.refused_fix()
        assert "parent receipt busy" in row["needs_lead"]

    def refused_fix(self):
        item = wq.add(self.work, "part", "edit shared.txt", mode="write", to="codex", minutes=5)
        self.env.update(FAKE_WRITE="shared.txt=agent", FAKE_REVIEW="issues,pass")
        real = delegate.fix_request
        parents = []

        def switched(req, record, *args):
            fix = real(req, record, *args)
            parents.append(record)
            git(record["cwd"], "switch", "-qc", "user")
            return fix

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "fix_request", switched):
            row = workqueue._one(item, self.work, "claude", self.paths, load_config(self.paths),
                                 worktree=True, got={"queue_run": "q-test"})
        assert len(parents) == 1, row
        parent = parents[0]
        wt = Path(parent["cwd"])
        calls = self.calls()
        self.q("run", "--from", "claude")
        assert (self.work / "shared.txt").read_text() == "base\n" and self.calls() == calls, row
        assert git(wt, "log", "-1", "--format=%s") == "base" and not git(wt, "diff", "--cached", "--name-only")
        current = self.items()[item["id"]]
        assert current["status"] == "blocked" and current["run"] == parent["run_id"], row
        assert current["worktree"] == str(wt) and current["cost_usd"] > 0
        return row

    def test_live_recovery_does_not_charge_an_earlier_legacy_attempt_twice(self):
        wt, piece = self.left_in_queue()
        old = wt.name[:-4] + "aaaa"
        run = self.paths.runs / old
        run.mkdir()
        rec = {**self.rec(wt.name), "run_id": old, "attempts": [{"ae_usd": 0.04}]}
        (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        wq.update(self.work, piece, cost_usd=0.04, run=old, resume=True, branch=rec["branch"], worktree=str(wt))
        out = self.q("resume")
        assert not self.calls() and self.items()[piece]["cost_usd"] == 0.27, out

    def swapped(self, *, finished=True):
        piece = self.q("add", "part", "--brief", "write a", "--minutes", "5", "--mode", "write",
                       "--to", "codex", "--check", 'python -c "open(\'checked\', \'w\').close()"')
        wq.update(self.work, piece["id"], status="doing")
        rid = time.strftime("%Y%m%d-%H%M%S") + "-aaaa"
        target = workspace.make_worktree(self.work, rid)
        run = self.paths.runs / rid
        run.mkdir(parents=True)
        rec = {"run_id": rid, "label": f"q:{piece['id']}", "cwd": str(target), "ok": finished,
               "state": "finished" if finished else "interrupted", "kind": "ok" if finished else "interrupted",
               "mode": "write", "to": "codex", "attempts": [{"agent": "codex", "kind": "ok"}],
               "result": {"status": "done", "summary": "made it"} if finished else None}
        (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        other = self.named()
        git(self.work, "worktree", "move", str(target), str(target.with_name("was-automatic")))
        git(self.work, "worktree", "move", str(other), str(target))
        (target / "shared.txt").write_bytes(b"someone else's edit")
        return target, piece["id"], rec

    def test_resume_cannot_commit_another_copy(self):
        target, piece, _ = self.swapped()
        out = self.q("resume")
        assert git(target, "log", "-1", "--format=%s") == "base", out
        assert not git(target, "diff", "--cached", "--name-only")
        assert self.items()[piece]["status"] == "blocked"
        assert not self.calls()

    def test_resume_does_not_run_the_typed_check_elsewhere(self):
        target, piece, _ = self.swapped(finished=False)
        out = self.q("resume")
        assert not (target / "checked").exists(), out
        assert self.items()[piece]["status"] == "blocked", out
        assert not self.calls()

    def test_lane_honors_the_receipt_even_if_the_path_still_looks_automatic(self):
        wt = workspace.make_worktree(self.work, "automatic")
        (wt / "shared.txt").write_bytes(b"not the agent")
        rec = {"cwd": str(wt), "mode": "write", "run_id": "automatic", "worktree_changed": True}
        assert lanes.commit_block(rec) is None
        assert "worktree" in rec["not_committed"]
        assert git(wt, "log", "-1", "--format=%s") == "base"
        assert not git(wt, "diff", "--cached", "--name-only")

    def test_late_snapshot_cannot_capture_another_copy(self):
        wt = self.named()
        rid = "20261227-174500-abcd"
        run = self.paths.runs / rid
        first = snapshots.start(run, wt, undo=False)
        assert first and first.get("tree"), first
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("was-named")))
        git(self.work, "worktree", "add", "-b", "other", str(wt))
        (wt / "shared.txt").write_bytes(b"not part of this job")
        with mock.patch.object(snapshots, "load_config", return_value={"snapshots": {"end": True}}):
            snapshots.late(self.paths, rid)
        assert not (snapshots.copies(run)[1] or {}).get("tree")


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
        return record

    def test_swap_after_agent_skips_the_check_and_finish(self):
        self.switched_after(delegate, "execute")

    def test_swap_before_check_does_not_write_in_the_replacement(self):
        record = self.switched_after(delegate, "_namecheck")
        assert record["kind"] not in fixrounds.NOTHING_RAN
        assert record["worktree_changed"]
        git(self.work, "worktree", "move", str(self.wt), str(self.wt.with_name("other")))
        git(self.work, "worktree", "move", str(self.moved), str(self.wt))
        from argparse import Namespace
        from ccx.commands import after
        prev = after.begin(self.paths, Namespace(after=record["run_id"], cwd=None, mode=None))
        assert prev["run_id"] == record["run_id"]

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
        record = self.switched_after(delegate, "execute")
        assert not lanes.commit_block(record)
        assert git(self.wt, "log", "-1", "--format=%s") == "base"

    def test_automatic_replacement_after_exit_is_not_same_job(self):
        self.req.destination = self.req.check = None
        with mock.patch.dict(os.environ, self.env, clear=True):
            record = delegate.run(self.req, self.paths)
        rid, wt = record["run_id"], Path(record["cwd"])
        run = self.paths.runs / rid
        saved = self.rec(rid)
        assert record["ok"] and saved["automatic_copy"]
        assert not named_worktree.unavailable(saved)
        snap = json.loads((run / "undo.json").read_text(encoding="utf-8"))
        named_worktree.require_undo(saved, snap)
        assert autonomy.run_branch(self.paths, saved, wt)[0] == "ccx/" + rid
        # Even the Git registration, branch, HEAD and file contents are the same.
        wt.rename(self.moved)
        shutil.copytree(self.moved, wt)
        assert named_worktree.unavailable(saved)
        assert not lanes.commit_block(saved)
        assert not git(wt, "diff", "--cached", "--name-only")
        assert autonomy.run_branch(self.paths, self.rec(rid), wt)[0] is None
        with self.assertRaisesRegex(ValueError, "worktree"):
            named_worktree.require_undo(self.rec(rid), snap)
        with self.assertRaisesRegex((ValueError, RuntimeError), "worktree"):
            workspace.undo(self.paths, rid, apply=True)
        assert (wt / "shared.txt").read_text().strip() == "agent"

    def test_branch_change_during_a_queue_run_stops_its_check(self):
        self.req.destination, self.req.queue_run = None, "q-test"
        real = delegate.execute

        def switch(*args, **kwargs):
            result = real(*args, **kwargs)
            self.wt, = self.wt.parent.iterdir()
            git(self.wt, "switch", "-qc", "user")
            return result

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "execute", switch):
            record = delegate.run(self.req, self.paths)
        assert record["worktree_changed"] and not record["ok"] and len(self.calls()) == 1
        assert not (self.wt / "checked").exists() and not lanes.commit_block(record)
        assert git(self.wt, "log", "-1", "--format=%s") == "base"
        assert not git(self.wt, "diff", "--cached", "--name-only")

    def test_active_piece_is_blocked_before_staging_a_replacement(self):
        item = wq.add(self.work, "one", "edit shared.txt", to="codex", mode="write", minutes=5)
        real = delegate.execute
        got = {}

        def swap_after_agent(*args, **kwargs):
            result = real(*args, **kwargs)
            self.wt, = self.wt.parent.iterdir()
            self.replace(same_registration=True)
            return result

        with (mock.patch.dict(os.environ, self.env, clear=True),
              mock.patch.object(delegate, "execute", swap_after_agent)):
            out = workqueue._one(item, self.work, "claude", self.paths, load_config(self.paths), worktree=True, got=got)
        current = wq.load(self.work)["items"][item["id"]]
        assert out["status"] == current["status"] == "blocked", out
        assert "worktree" in out["needs_lead"] and not got.get("again")
        assert current["run"] and not current["live"] and not current["resume"]
        assert git(self.wt, "log", "-1", "--format=%s") == "base"
        assert not git(self.wt, "diff", "--cached", "--name-only")
        assert (self.wt / "shared.txt").read_bytes() == b"replacement"
        assert (self.moved / "shared.txt").read_text().strip() == "agent"
        assert len(self.calls()) == 1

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
