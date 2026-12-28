"""#2251: choose where to write, leaving the checkout that gave out the work alone. Local Git and fakes."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from ccx import (accept, automerge, autonomy, cli, closing, filemoves, grant_dispatch, guardrails, handoff, landed,
                 lineends, named_worktree, queue, same_task, snapshots, swap, workspace)
from ccx.commands.delegation import dispatch_op
from ccx.config import Paths, load_config
from test_delegate_v02 import CHECKPOINT
from test_queue_accept import AcceptEnv, git


class TestNamedWorktree(AcceptEnv):
    run_args = ("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write",
                "--review", "off", "--worktree")
    names = ("--worktree-dir", "parser", "--new-branch", "feature/parser")

    def setUp(self):
        super().setUp()
        self.repo()
        self.work = workspace.canonical(self.work)
        self.head = git(self.work, "rev-parse", "HEAD")
        self.env["FAKE_WRITE"] = "shared.txt=agent"

    def preview(self, *options):
        return self.j(*self.run_args, *options, "--dry-run", "edit shared.txt")["worktree_preview"]

    def start(self, plan, *options):
        return self.j(*self.run_args, *options, "--confirm-worktree", plan["confirm"], "edit shared.txt")

    def task(self):
        return subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"],
                              cwd=self.work, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def interrupted_step(self):
        task, rid, info = self.task(), "20261227-174500-abcd", {}
        plan = workspace.worktree_plan(self.work, "parser", "feature/first", None, None)
        wt = workspace.make_worktree(self.work, rid, destination=plan, base_info=info)
        # Killed after run.json, before either a session id or a ledger row.
        d = Paths(self.hub).runs / rid
        d.mkdir(parents=True)
        (d / "brief.md").write_text("edit shared.txt", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": rid, "to": "codex", "mode": "write", "cwd": str(wt), "branch": plan["branch"],
            "session_id": None, "attempts": [], "state": "running", "task": task, "step": 1, "ts": time.time(),
            "first_rung": "codex:gpt-6-luna:low", "review_mode": "off", **info}), encoding="utf-8")
        return task, rid, wt

    def test_task_restart_checks_the_original_owner_before_using_a_recycled_path(self):
        task, _, wt = self.interrupted_step()
        moved = wt.with_name("moved")
        git(self.work, "worktree", "move", str(wt), str(moved))
        self.start(self.preview(*self.names), *self.names)
        self.env["FAKE_WRITE"] = "shared.txt=wrong"
        result = self.ccx("task", "resume", task)
        assert result.returncode == 3 and "named worktree" in result.stdout, result.stdout + result.stderr
        assert len(self.calls()) == 1 and (wt / "shared.txt").read_text().strip() == "agent"
        assert (moved / "shared.txt").read_text() == (self.work / "shared.txt").read_text() == "base\n"

    def test_task_restart_keeps_the_owner_for_later_resumes(self):
        task, rid, wt = self.interrupted_step()
        out = self.j("task", "resume", task)
        assert out["restarted"] == rid and (wt / "shared.txt").read_text().strip() == "agent"
        assert out["branch"] == "feature/first" and out["base_sha"] == self.head
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
        self.start(self.preview(*self.names), *self.names)
        self.env["FAKE_WRITE"] = "shared.txt=wrong"
        result = self.ccx("resume", out["run_id"], "edit shared.txt")
        assert result.returncode == 3 and "named worktree" in result.stdout, result.stdout + result.stderr
        assert len(self.calls()) == 2 and (wt / "shared.txt").read_text().strip() == "agent"

    def test_quota_handoff_never_falls_back_to_the_project_for_a_missing_checkout(self):
        task = self.task()
        plan = self.preview(*self.names)
        out = self.j(*self.run_args, *self.names, "--confirm-worktree", plan["confirm"], "--task", task,
                     "--step", "1", "--no-fallback", "edit shared.txt", env={"FAKE_STATUS": "quota"}, code=2)
        wt = Path(plan["worktree"])
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
        before = len(self.calls())
        d = Paths(self.hub).runs / out["run_id"]
        for missing in (False, True):
            if missing:
                (d / "run.json").rename(d / "lost.json")  # only the ledger row still names the checkout
            result = self.ccx("task", "resume", task)
            assert result.returncode == 3 and "worktree" in result.stdout, result.stdout + result.stderr
            assert len(self.calls()) == before and (self.work / "shared.txt").read_text() == "base\n"
        (d / "lost.json").rename(d / "run.json")
        git(self.work, "worktree", "move", str(wt.with_name("moved")), str(wt))
        done = self.j("task", "resume", task, env={"FAKE_WRITE": "shared.txt=handoff"})
        assert done["handoff"] == "codex -> claude (quota)" and done["branch"] == plan["branch"]
        assert (wt / "shared.txt").read_text().strip() == "handoff"
        assert (self.work / "shared.txt").read_text() == "base\n"

    def test_undo_separates_two_named_copies_with_the_same_path(self):
        p = Paths(self.hub)
        first = self.start(self.preview(*self.names), *self.names)
        wt = Path(first["worktree"])
        moved = wt.with_name("moved")
        git(self.work, "worktree", "move", str(wt), str(moved))
        options = ("--worktree-dir", "parser", "--new-branch", "feature/second")
        self.env["FAKE_WRITE"] = "shared.txt=second"
        second = self.start(self.preview(*options), *options)["run_id"]
        self.accept(second)
        assert (self.work / "shared.txt").read_text().strip() == "second"
        undo = self.j("undo", second, "--apply")
        assert undo["applied"] and undo["taken_out_of"] == "work"
        assert (self.work / "shared.txt").read_text() == "base\n"
        assert (wt / "shared.txt").read_text().strip() == "second"
        assert (moved / "shared.txt").read_text().strip() == "agent"
        assert landed.recorded(p, first["run_id"], landed.copies(p))[1:] == ([], [])

    def test_independent_run_in_a_named_copy_keeps_its_identity(self):
        first = self.start(self.preview(*self.names), *self.names)
        wt = Path(first["worktree"])
        inside = wt / "src"
        inside.mkdir()
        self.env["FAKE_WRITE"] = "shared.txt=another"
        other = self.j(*self.run_args[:-1], "--new", "--cwd", str(inside), "edit shared.txt")
        assert (inside / "shared.txt").read_text().strip() == "another"
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
        options = ("--worktree-dir", "parser", "--new-branch", "feature/second")
        self.start(self.preview(*options), *options)
        (wt / "src").mkdir()
        (wt / "src" / "shared.txt").write_text("another", encoding="utf-8")
        self.env["FAKE_WRITE"] = "shared.txt=wrong"
        for args in (("resume", other["run_id"], "edit shared.txt"), ("undo", other["run_id"], "--apply")):
            result = self.ccx(*args)
            assert result.returncode == 3 and "named worktree" in result.stdout, result.stdout + result.stderr
        assert len(self.calls()) == 3 and (wt / "src" / "shared.txt").read_text() == "another"

    def test_undo_still_protects_another_job_in_the_same_named_copy(self):
        first = self.start(self.preview(*self.names), *self.names)
        self.env["FAKE_WRITE"] = "second.txt=second"
        second = self.j("run", "--after", first["run_id"], "--to", "codex", "--mode", "write", "edit second.txt")
        self.accept(second["run_id"])
        d = Paths(self.hub).runs / first["run_id"]
        rec = {**self.rec(first["run_id"]), "task_id": "another"}
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        result = self.j("undo", second["run_id"], "--apply", code=2)
        assert "another job" in result["in_project"] and first["run_id"] in result["in_project"]
        assert (self.work / "shared.txt").read_text().strip() == "agent"
        assert (self.work / "second.txt").read_text().strip() == "second"

    def test_choose_both_with_a_named_start(self):
        git(self.work, "switch", "-qc", "topic")
        (self.work / "topic.txt").write_text("topic\n", encoding="utf-8")
        git(self.work, "add", "topic.txt")
        git(self.work, "commit", "-qm", "topic only")
        start = git(self.work, "rev-parse", "HEAD")
        git(self.work, "switch", "-q", "work")
        (self.work / "shared.txt").write_text("unfinished\n", encoding="utf-8")
        args = (*self.names, "--from-branch", "topic")
        plan = self.preview(*args)
        assert plan == self.preview(*args)
        wt = self.work.parent / ".ccx-worktrees" / self.work.name / "parser"
        assert Path(plan["worktree"]) == wt
        assert (plan["branch"], plan["base_ref"], plan["base_sha"]) == ("feature/parser", "refs/heads/topic", start)
        assert not wt.exists() and not self.calls() and not git(self.work, "branch", "--list", "feature/parser")
        out = self.start(plan, *args)
        for row in (out, self.rec(out["run_id"])):
            assert row["branch"] == plan["branch"] and row["base_sha"] == start
        record = self.rec(out["run_id"])
        assert autonomy.run_branch(Paths(self.hub), record, wt) == (plan["branch"], None)
        with self.assertRaisesRegex(ValueError, "named worktree"):
            named_worktree.require({**record, "base_sha": self.head})
        assert Path(out["worktree"]) == wt and (wt / "topic.txt").read_text() == "topic\n"
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/feature/parser"
        assert git(wt, "rev-parse", "HEAD") == start
        assert (wt / "shared.txt").read_text().strip() == "agent"
        assert git(self.work, "symbolic-ref", "HEAD") == "refs/heads/work"
        assert git(self.work, "rev-parse", "HEAD") == self.head
        assert (self.work / "shared.txt").read_text() == "unfinished\n"

    def test_resume_handoff_undo_and_cleanup_keep_the_same_checkout(self):
        p = Paths(self.hub)
        plan = self.preview(*self.names)
        assert plan["base_sha"] == self.head and plan["base_ref"] == "refs/heads/work"
        original = self.start(plan, *self.names)
        wt = Path(plan["worktree"])
        self.env["FAKE_WRITE"] = "shared.txt=resumed"
        resumed = self.j("resume", original["run_id"], "edit shared.txt once more")
        assert (wt / "shared.txt").read_text().strip() == "resumed"
        self.env["FAKE_WRITE"] = "shared.txt=handoff"
        after = self.j("run", "--after", resumed["run_id"], "--from", "user", "--to", "codex",
                       "--tier", "T1", "--mode", "write", "--review", "off", "edit shared.txt")
        assert (wt / "shared.txt").read_text().strip() == "handoff"
        history = {r["run_id"]: r for r in handoff._recent_runs(p, self.work)}
        for row in (original, resumed, after):
            assert Path(row["worktree"]) == wt and row["branch"] == "feature/parser"
            assert row["base_sha"] == self.head
            assert autonomy.run_branch(p, self.rec(row["run_id"]), wt) == ("feature/parser", None)
            note = history[row["run_id"]]
            assert (self.work / note["worktree"]).resolve() == wt and note["branch"] == plan["branch"]
        assert guardrails.prune_project(self.work, p)["worktrees"]["kept"][0]["reason"] == "dirty_working_tree"
        assert self.j("undo", after["run_id"], "--apply")["applied"]
        assert (wt / "shared.txt").read_text() == "base\n"
        # Undo keeps a copy of the work. Pruning must wait for the person to put it somewhere else.
        kept = guardrails.prune_project(self.work, p, apply=True)["worktrees"]["kept"]
        assert kept[0]["reason"] == "ignored_files" and ".ccx/undo" in kept[0]["ignored"]
        (wt / ".ccx" / "undo").rename(self.work.parent / "undo-backup")
        leave, errors, _ = closing.needed(self.work, p)
        assert not errors and wt not in leave
        removed = guardrails.prune_project(self.work, p, apply=True, leave=leave)["worktrees"]["removed"]
        assert [(Path(i["path"]), i["branch"]) for i in removed] == [(wt, "feature/parser")]
        assert not wt.exists() and git(self.work, "rev-parse", "feature/parser") == self.head
        assert git(self.work, "rev-parse", "HEAD") == self.head
        assert (self.work / "shared.txt").read_text() == "base\n"

    def test_moved_checkout_and_replacement_are_left_alone(self):
        p = Paths(self.hub)
        args = ("--worktree-dir", "parser")
        plan = self.preview(*args)
        out = self.start(plan, *args)
        wt, rid = Path(out["worktree"]), out["run_id"]
        moved = wt.with_name("moved")
        git(self.work, "worktree", "move", str(wt), str(moved))
        git(self.work, "worktree", "add", "-q", "-b", "ccx/other", str(wt))
        assert handoff._recent_runs(p, self.work)[-1]["worktree_changed"]
        for cmd in (("resume", rid, "edit shared.txt"), ("run", "--after", rid, "edit shared.txt"),
                    ("undo", rid, "--apply")):
            result = self.ccx(*cmd)
            assert result.returncode and "named worktree" in result.stdout, result.stdout + result.stderr
        assert len(self.calls()) == 1
        info = automerge.merge(p, rid, {"level": "L2", "auto_merge": True}, apply=True)
        assert not info["merged"] and info["branch"] == plan["branch"] and "named worktree" in info["why_not"][0]
        assert "named worktree" in self.accept(rid, code=2)["refused"][0]["why"]
        kept = guardrails.prune_project(self.work, p, apply=True)["worktrees"]["kept"]
        assert {Path(r["path"]) for r in kept if r["reason"] == "named_worktree_changed"} == {wt, moved}
        assert (moved / "shared.txt").read_text().strip() == "agent"
        assert (wt / "shared.txt").read_text() == (self.work / "shared.txt").read_text() == "base\n"

    def test_only_branch_in_inside_layout_and_defaults_unchanged(self):
        self.j("config", "set", "worktree.location", "inside")
        args = ("--new-branch", "topic/parser")
        plan = self.preview(*args)
        assert plan == self.preview(*args)
        assert Path(plan["worktree"]).parent == self.work / ".ccx" / "worktrees"
        out = self.start(plan, *args)
        assert out["worktree"] == plan["worktree"] and out["branch"] == "topic/parser"
        old = self.j(*self.run_args, "edit shared.txt")
        wt = Path(old["worktree"])
        assert wt == self.work / ".ccx" / "worktrees" / old["run_id"]
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/ccx/" + old["run_id"]
        assert "named_worktree" not in self.rec(old["run_id"])

    def test_accept_by_run_uses_the_verified_named_branch(self):
        plan = self.preview(*self.names)
        run = self.start(plan, *self.names)["run_id"]
        assert autonomy.original_head(Paths(self.hub), self.rec(run), [run], Path(plan["worktree"])) == self.head
        assert [item["run"] for item in self.accept(run, "--dry-run")["plan"]] == [run]
        assert git(self.work, "rev-parse", "HEAD") == self.head and not self.items()
        assert (self.work / "shared.txt").read_text() == "base\n"
        accepted = self.accept(run)
        assert accepted["accepted"][0]["run"] == run and accepted["into"] == "work"
        assert (self.work / "shared.txt").read_text().strip() == "agent"
        row, = queue.load(self.work)["items"].values()
        assert row["branch"] == plan["branch"] and row["worktree"] == plan["worktree"]
        assert git(self.work, "symbolic-ref", "HEAD") == "refs/heads/work"

    def test_batch_accept_leaves_a_replacement_at_the_next_path_unstaged(self):
        p = Paths(self.hub)
        git(self.work, "branch", "start-point")
        first = self.piece("first", {"first.txt": "one"})
        next_run = self.start(self.preview(*self.names), *self.names)
        wt, rid = Path(next_run["worktree"]), next_run["run_id"]
        moved = wt.with_name("moved")

        def joint(*args, **kwargs):
            if not moved.exists():
                git(self.work, "worktree", "move", str(wt), str(moved))
                opts = ("--worktree-dir", wt.name, "--new-branch", "feature/other", "--from-branch", "start-point")
                self.env["FAKE_WRITE"] = "other.txt=other"
                self.start(self.preview(*opts), *opts)
            return {"cmd": "joint", "passed": True, "exit": 0, "seconds": 0.1, "tail": ""}

        with mock.patch.object(accept, "run_check", joint):
            out, code = accept.accept(p, load_config(p), self.work, [first, rid], check="joint")
        assert code == 2 and [x["id"] for x in out["accepted"]] == [first], out
        assert "named worktree" in out["refused"][0]["why"]
        assert git(wt, "rev-parse", "HEAD") == git(moved, "rev-parse", "HEAD") == self.head
        assert git(wt, "status", "--porcelain") == "?? other.txt"
        assert (moved / "shared.txt").read_text().strip() == "agent"
        assert (self.work / "first.txt").read_text() == "one" and not (self.work / "other.txt").exists()
        assert (self.work / "shared.txt").read_text() == "base\n"
        assert not self.rec(rid).get("verdict") and not (p.runs / rid / "merge.json").exists()

    def test_accept_stops_if_the_checkout_changes_after_commit(self):
        p = Paths(self.hub)
        run = self.start(self.preview(*self.names), *self.names)
        wt, rid = Path(run["worktree"]), run["run_id"]
        commit = autonomy.commit_sha

        def switch(*args, **kwargs):
            result = commit(*args, **kwargs)
            git(wt, "switch", "-qc", "other")
            return result

        with mock.patch.object(autonomy, "commit_sha", switch):
            out, code = accept.accept(p, load_config(p), self.work, [rid])
        assert code == 2 and "named worktree" in out["refused"][0]["why"], out
        assert git(wt, "rev-parse", "HEAD") == git(self.work, "rev-parse", run["branch"]) != self.head
        assert git(self.work, "rev-parse", "HEAD") == self.head
        assert not self.rec(rid).get("verdict") and not (p.runs / rid / "merge.json").exists()

    def test_accept_rechecks_the_checkout_after_comparing_commits(self):
        p = Paths(self.hub)
        run = self.start(self.preview(*self.names), *self.names)
        wt, rid = Path(run["worktree"]), run["run_id"]
        moved = wt.with_name("moved")
        merges = autonomy.merges_of

        def move(*args):
            result = merges(*args)
            git(self.work, "worktree", "move", str(wt), str(moved))
            return result

        with mock.patch.object(autonomy, "merges_of", move):
            out, code = accept.accept(p, load_config(p), self.work, [rid])
        assert code == 2 and "named worktree" in out["refused"][0]["why"], out
        assert git(moved, "rev-parse", "HEAD") == git(self.work, "rev-parse", run["branch"]) != self.head
        assert git(self.work, "rev-parse", "HEAD") == self.head and not self.rec(rid).get("verdict")

    def test_accept_after_returning_a_named_checkout_ignores_the_intervening_job(self):
        first = self.start(self.preview(*self.names), *self.names)
        wt = Path(first["worktree"])
        original, other = wt.with_name("original"), wt.with_name("other")
        git(self.work, "worktree", "move", str(wt), str(original))
        opts = ("--worktree-dir", wt.name, "--new-branch", "feature/other")
        self.env["FAKE_WRITE"] = "other.txt=other"
        second = self.start(self.preview(*opts), *opts)
        git(self.work, "worktree", "move", str(wt), str(other))
        git(self.work, "worktree", "move", str(original), str(wt))
        out = self.accept(first["run_id"])
        assert [x["run"] for x in out["accepted"]] == [first["run_id"]]
        assert "changed_after" not in out["accepted"][0]
        assert (self.work / "shared.txt").read_text().strip() == "agent" and not (self.work / "other.txt").exists()
        assert git(other, "status", "--porcelain") == "?? other.txt"
        assert not self.rec(second["run_id"]).get("verdict")

    def test_accept_still_waits_for_later_changes_in_the_same_named_checkout(self):
        first = self.start(self.preview(*self.names), *self.names)
        self.env["FAKE_WRITE"] = "other.txt=other"
        other = self.j(*self.run_args[:-1], "--new", "--cwd", first["worktree"], "edit other.txt")
        out = self.accept(first["run_id"], code=2)
        assert other["run_id"] in out["refused"][0]["why"]
        assert git(self.work, "rev-parse", "HEAD") == self.head and not self.items()

    def test_verify_does_not_credit_a_clean_replacement_to_the_original_run(self):
        self.env["FAKE_WRITE"] = "a.txt=first"
        first = self.start(self.preview(*self.names), *self.names)
        wt, rid = Path(first["worktree"]), first["run_id"]
        moved = wt.with_name("moved")
        git(self.work, "worktree", "move", str(wt), str(moved))
        opts = ("--worktree-dir", wt.name)
        self.env["FAKE_WRITE"] = "b.txt=second"
        second = self.start(self.preview(*opts), *opts)
        self.accept(second["run_id"])
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/ccx/parser" and not git(wt, "status", "--porcelain")
        # The queue asks the same question without going through the standalone verify command.
        assert accept.landed_head(self.work, {"run": rid, "worktree": str(wt)}, p=Paths(self.hub)) is None
        out = self.j("verify", rid, "--ok", "1")
        assert self.rec(rid)["verdict"]["ok"] and not (Paths(self.hub).runs / rid / "merge.json").exists(), out
        assert "in_project" not in out and "named worktree" in out["not_in_project"]["why"]
        assert (moved / "a.txt").read_text().strip() == "first" and not (self.work / "a.txt").exists()
        assert (self.work / "b.txt").read_text().strip() == "second"

    def test_verify_of_an_automatic_run_does_not_use_a_moved_named_copy(self):
        rid, wt = self.cleaned_automatic()
        opts = ("--worktree-dir", "parser")
        self.env["FAKE_WRITE"] = "other.txt=second"
        second = self.start(self.preview(*opts), *opts)
        self.accept(second["run_id"])
        git(self.work, "worktree", "move", second["worktree"], str(wt))
        assert accept.landed_head(self.work, {"run": rid, "worktree": str(wt)}, p=Paths(self.hub)) is None
        out = self.j("verify", rid, "--ok", "1")
        assert "in_project" not in out and not (Paths(self.hub).runs / rid / "merge.json").exists(), out
        assert "named worktree" in out["not_in_project"]["why"]
        assert (self.work / "shared.txt").read_text() == "base\n"

    def test_verify_recognizes_a_manual_merge_of_the_named_branch(self):
        first = self.start(self.preview(*self.names), *self.names)
        wt, rid = Path(first["worktree"]), first["run_id"]
        git(wt, "commit", "-qam", "first")
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", first["branch"])
        head = git(self.work, "rev-parse", "HEAD")
        out = self.j("verify", rid, "--ok", "1")
        assert "in_project" in out and "not_in_project" not in out, out
        note = json.loads((Paths(self.hub).runs / rid / "merge.json").read_text(encoding="utf-8"))
        assert (note["result"], note["at"]) == ("by_hand", head) and git(self.work, "rev-parse", "HEAD") == head

    def reviewed_copy(self):
        """A local Git checkout with synthetic check and review records, as in test_autonomy.repo_with_run."""
        p, rid, info = Paths(self.hub), "20261227-174500-abcd", {}
        git(self.work, "config", "user.name", "t")
        git(self.work, "config", "user.email", "t@t")
        plan = workspace.worktree_plan(self.work, "parser", "feature/first", None, None)
        wt = workspace.make_worktree(self.work, rid, destination=plan, base_info=info)
        d = p.runs / rid
        d.mkdir(parents=True)
        snap = {**workspace.undo_snapshot(wt), "named_worktree": info["named_worktree"]}
        (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
        (wt / "shared.txt").write_text("agent\n", encoding="utf-8")
        rec = {"run_id": rid, "mode": "write", "state": "finished", "ok": True, "result": {"status": "done"},
               "cwd": str(wt), "branch": plan["branch"], "check": {"cmd": "true", "passed": True, "exit": 0},
               "review": {"verdict": "pass"}, "checked_tree": workspace.full_tree(wt), **info}
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return p, rid, wt, {"level": "L2", "auto_merge": True}

    def test_manual_merge_does_not_mix_two_commits_of_the_named_branch(self):
        p, rid, wt, _ = self.reviewed_copy()
        git(wt, "commit", "-qam", "only in this copy")
        tip = git(wt, "rev-parse", "HEAD")
        in_head = accept._in_head

        def rewind(root, ref, seen, at):
            # The branch has a commit beyond the fork. During the ancestry check alone it points at the fork.
            git(wt, "branch", "-m", "saved")
            git(wt, "switch", "-qc", "feature/first", self.head)
            result = in_head(root, ref, seen, at)
            git(wt, "branch", "-m", "at-fork")
            git(wt, "switch", "-q", "saved")
            git(wt, "branch", "-m", "feature/first")
            return result

        with mock.patch.object(accept, "_in_head", rewind):
            head = accept.merged_by_hand(p, self.work, {"run": rid, "worktree": str(wt)})
        assert git(self.work, "rev-parse", "at-fork") == git(self.work, "rev-parse", "HEAD") == self.head
        assert git(wt, "rev-parse", "HEAD") == tip != self.head
        assert head is None and not (p.runs / rid / "merge.json").exists()

    def test_manual_merge_rechecks_the_named_tip_before_recording(self):
        p, rid, wt, _ = self.reviewed_copy()
        git(wt, "commit", "-qam", "first")
        git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", "feature/first")
        confirmed = autonomy._confirmed

        def commit_more(root):
            result = confirmed(root)
            (wt / "shared.txt").write_text("more\n", encoding="utf-8")
            git(wt, "commit", "-qam", "not merged")
            return result

        with mock.patch.object(autonomy, "_confirmed", commit_more):
            head = accept.merged_by_hand(p, self.work, {"run": rid, "worktree": str(wt)})
        assert (wt / "shared.txt").read_text() == "more\n" and (self.work / "shared.txt").read_text() == "agent\n"
        assert head is None and not (p.runs / rid / "merge.json").exists()

    def undo_notes(self, *names):
        p, rid, wt, _ = self.reviewed_copy()
        (wt / "shared.txt").write_bytes((self.work / "shared.txt").read_bytes())
        for name in names:
            (wt / name).write_bytes(b"first")
        workspace.mark_run_end(p.runs / rid, wt)
        return p, rid, wt

    def replace_copy(self, wt):
        git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
        plan = workspace.worktree_plan(self.work, wt.name, "feature/other", None, None)
        workspace.make_worktree(self.work, "20261227-174501-abcd", destination=plan)
        (wt / "note.txt").write_bytes(b"second")

    def test_undo_rechecks_the_checkout_before_making_any_backup(self):
        p, rid, wt = self.undo_notes("note.txt")
        plan = workspace.notkept.not_back

        def replace_after_plan(*args):
            result = plan(*args)
            self.replace_copy(wt)
            return result

        with mock.patch.object(workspace.notkept, "not_back", replace_after_plan):
            out = workspace.undo(p, rid, apply=True, wrong=True)
        assert not out["applied"] and "named worktree" in out["refused"], out
        assert (wt.with_name("moved") / "note.txt").read_bytes() == b"first"
        assert (wt / "note.txt").read_bytes() == b"second" and not (wt / ".ccx" / "undo").exists()
        assert not (p.runs / rid / "undone.json").exists() and not self.rec(rid).get("verdict")

    def test_undo_rechecks_the_checkout_after_the_final_index_read(self):
        p, rid, wt = self.undo_notes("note.txt")
        changed = workspace._changed_index

        def replace_after_read(*args, **kwargs):
            result = changed(*args, **kwargs)
            if "checked_out" in kwargs:
                self.replace_copy(wt)
            return result

        with mock.patch.object(workspace, "_changed_index", replace_after_read):
            out = workspace.undo(p, rid, apply=True)
        assert not out["applied"] and "named worktree" in out["refused"], out
        assert (wt.with_name("moved") / "note.txt").read_bytes() == b"first"
        assert (wt / "note.txt").read_bytes() == b"second" and not (wt / ".ccx" / "undo").exists()
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_leaves_git_temp_files_in_a_replacement_checkout(self):
        p, rid, wt, _ = self.reviewed_copy()
        workspace.mark_run_end(p.runs / rid, wt)
        run = subprocess.run
        other = wt / ".merge_file_other"

        def replace_after_checkout(argv, **kwargs):
            result = run(argv, **kwargs)
            if "checkout-index" in argv and "--temp" in argv:
                self.replace_copy(wt)
                other.write_bytes(b"second")
            return result

        with mock.patch.object(subprocess, "run", replace_after_checkout):
            out = workspace.undo(p, rid, apply=True)
        assert other.read_bytes() == b"second"
        assert not out["applied"] and "named worktree" in out["refused"], out
        assert not (p.runs / rid / "undone.json").exists() and not (p.runs / rid / "undo-work").exists()

    def test_undo_rechecks_the_branch_before_putting_a_tracked_file_back(self):
        p, rid, wt, _ = self.reviewed_copy()
        workspace.mark_run_end(p.runs / rid, wt)
        steps = workspace.undoback.Steps

        def switch_after_comparisons(*args):
            result = steps(*args)
            git(wt, "switch", "-qc", "other")
            return result

        with mock.patch.object(workspace.undoback, "Steps", switch_after_comparisons):
            out = workspace.undo(p, rid, apply=True)
        assert not out["applied"] and "named worktree" in out["refused"], out
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/other"
        assert (wt / "shared.txt").read_text() == "agent\n" and not (p.runs / rid / "undone.json").exists()

    def test_undo_can_still_roll_back_and_retry_in_the_original_checkout(self):
        p, rid, wt = self.undo_notes("a.txt", "note.txt")
        move = workspace._move_new

        def held(repo, src, dst):
            if src == wt / "note.txt":
                raise PermissionError("in use")
            move(repo, src, dst)

        with mock.patch.object(workspace, "_move_new", held):
            out = workspace.undo(p, rid, apply=True)
        assert not out["applied"] and out["not_moved"] == ["note.txt"], out
        assert (wt / "a.txt").read_bytes() == (wt / "note.txt").read_bytes() == b"first"
        assert not (p.runs / rid / "undone.json").exists()
        retry = workspace.undo(p, rid, apply=True)
        assert retry["applied"] and (p.runs / rid / "undone.json").exists(), retry
        assert all((Path(retry["moved_to"]) / name).read_bytes() == b"first" for name in ("a.txt", "note.txt"))

    def tracked_pair(self):
        (self.work / "extra.txt").write_bytes(b"base")
        git(self.work, "add", "extra.txt")
        git(self.work, "commit", "-qm", "pair")
        p, rid, wt, _ = self.reviewed_copy()
        (wt / "extra.txt").write_bytes(b"agent")
        workspace.mark_run_end(p.runs / rid, wt)
        return p, rid, wt

    def test_undo_rechecks_ownership_between_tracked_files(self):
        p, rid, wt = self.tracked_pair()
        # Windows pins the backup directories for existing files. Restoring deleted files
        # has no such hold. On POSIX both copies can even contain the same edits.
        names = {"extra.txt", "shared.txt"}
        if os.name == "nt":
            for name in names:
                (wt / name).unlink()
            workspace.mark_run_end(p.runs / rid, wt)
        place, written = swap.place, []

        def replace_after_first(src, target, was):
            place(src, target, was)
            written.append(target.name)
            if len(written) == 1:
                self.replace_copy(wt)
                for name in names:
                    if os.name == "nt":
                        (wt / name).unlink()
                    else:
                        (wt / name).write_text("agent\n" if name == "shared.txt" else "agent", encoding="utf-8")

        with mock.patch.object(swap, "place", replace_after_first):
            with self.assertRaisesRegex(RuntimeError, "half-way.*named worktree"):
                workspace.undo(p, rid, apply=True)
        assert len(written) == 1 and (wt.with_name("moved") / written[0]).read_text().strip() == "base"
        for name in names:
            assert not (wt / name).exists() if os.name == "nt" else (wt / name).read_text().strip() == "agent"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_rechecks_branch_between_matching_tracked_files(self):
        p, rid, wt = self.tracked_pair()
        place, written = swap.place, []

        def change_branch(src, target, was):
            place(src, target, was)
            written.append(target.name)
            if len(written) == 1:
                git(wt, "switch", "-qc", "other")

        with mock.patch.object(swap, "place", change_branch):
            with self.assertRaisesRegex(RuntimeError, "half-way.*named worktree"):
                workspace.undo(p, rid, apply=True)
        assert len(written) == 1 and git(wt, "symbolic-ref", "HEAD") == "refs/heads/other"
        assert sorted((wt / n).read_text().strip() for n in ("shared.txt", "extra.txt")) == ["agent", "base"]
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_never_refreshes_the_replacement_index(self):
        p, rid, wt, _ = self.reviewed_copy()
        (wt / "shared.txt").unlink()
        workspace.mark_run_end(p.runs / rid, wt)
        read = lineends._git

        def replace_after_ls_files(repo, *args, **kwargs):
            result = read(repo, *args, **kwargs)
            if args[:3] == ("ls-files", "-s", "-v") and "shared.txt" in args:
                self.replace_copy(wt)
                (wt / "shared.txt").write_bytes(b"staged by another job")
                git(wt, "add", "shared.txt")
            return result

        with mock.patch.object(lineends, "_git", replace_after_ls_files):
            with self.assertRaisesRegex(RuntimeError, "half-way.*named worktree"):
                workspace.undo(p, rid, apply=True)
        assert git(wt, "show", ":shared.txt") == "staged by another job"
        assert (wt.with_name("moved") / "shared.txt").read_text() == "base\n"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_rechecks_the_branch_before_retrying_a_busy_rename(self):
        p, rid, wt, _ = self.reviewed_copy()
        workspace.mark_run_end(p.runs / rid, wt)
        replace = os.replace
        old = swap.aside(wt / "shared.txt")

        def busy(src, dst):
            if Path(dst).name == old.name and git(wt, "branch", "--show-current") == "feature/first":
                git(wt, "switch", "-qc", "other")
                raise PermissionError("in use")
            return replace(src, dst)

        with (mock.patch.object(os, "replace", busy),
              self.assertRaisesRegex(RuntimeError, "half-way.*named worktree")):
            workspace.undo(p, rid, apply=True)
        assert not old.exists() and (wt / "shared.txt").read_text() == "agent\n"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_leaves_line_ends_in_a_replacement_checkout(self):
        git(self.work, "config", "core.autocrlf", "input")
        (self.work / "shared.txt").write_bytes(b"before\n")
        git(self.work, "commit", "-qam", "LF")
        p, rid, wt, _ = self.reviewed_copy()
        (wt / "shared.txt").write_bytes(b"before\r\n")
        snapshots.start(p.runs / rid, wt)
        (wt / "shared.txt").unlink()
        workspace.mark_run_end(p.runs / rid, wt)
        write = lineends._write

        def replace_before_write(*args):
            self.replace_copy(wt)
            write(*args)

        with (mock.patch.object(lineends, "_write", replace_before_write),
              self.assertRaisesRegex(RuntimeError, "half-way.*named worktree")):
            workspace.undo(p, rid, apply=True)
        assert (wt / "shared.txt").read_bytes() == b"before\n"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_leaves_another_automatic_checkout_and_its_temporary_file(self):
        p, rid = Paths(self.hub), "20261227-174500-abcd"
        wt = workspace.make_worktree(self.work, rid, base="head")
        (p.runs / rid).mkdir(parents=True)
        workspace.keep_snapshot(p.runs / rid, workspace.undo_snapshot(wt))
        (wt / "shared.txt").unlink()
        workspace.mark_run_end(p.runs / rid, wt)
        copy = swap.copy_file

        def replace_after_copy(src, dst):
            copy(src, dst)
            git(self.work, "worktree", "move", str(wt), str(wt.with_name("moved")))
            git(self.work, "worktree", "add", "-qb", "other", str(wt))
            (wt / "shared.txt").unlink()
            dst.write_bytes(b"unrelated")

        with (mock.patch.object(swap, "copy_file", replace_after_copy),
              self.assertRaisesRegex(RuntimeError, "half-way.*worktree")):
            workspace.undo(p, rid, apply=True)
        assert not (wt / "shared.txt").exists() and swap.beside(wt / "shared.txt").read_bytes() == b"unrelated"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_stops_between_tracked_files_during_rollback(self):
        p, rid, wt = self.tracked_pair()
        place, restored = swap.place, []

        def replace_during_rollback(src, target, was):
            place(src, target, was)
            if "undo" in src.parts:
                restored.append(target.name)
                if len(restored) == 1:
                    self.replace_copy(wt)
                    # This checkout too has copies, and its tracked files match the base.
                    other = wt / ".ccx" / "undo" / rid
                    other.mkdir(parents=True)
                    for n in ("shared.txt", "extra.txt"):
                        (other / n).write_bytes(b"unrelated")

        with (mock.patch.object(lineends, "put_back", side_effect=OSError("in use")),
              mock.patch.object(swap, "place", replace_during_rollback),
              self.assertRaisesRegex(RuntimeError, "half-way.*named worktree")):
            workspace.undo(p, rid, apply=True)
        assert len(restored) == 1 and not git(wt, "diff", "--name-only")
        assert not (p.runs / rid / "undone.json").exists()

    def test_preview_stops_between_interrupted_file_recoveries(self):
        p, rid, wt = self.tracked_pair()
        put, restored = swap.put, []

        def interrupted():
            for name in ("shared.txt", "extra.txt"):
                (wt / name).rename(swap.aside(wt / name))

        def replace_after_first(src, dst):
            put(src, dst)
            restored.append(dst.name)
            if len(restored) == 1:
                self.replace_copy(wt)
                interrupted()

        interrupted()
        with mock.patch.object(swap, "put", replace_after_first):
            out = workspace.undo(p, rid)
        assert len(restored) == 1 and "named worktree" in out["refused"], out
        for name in ("shared.txt", "extra.txt"):
            assert not (wt / name).exists() and swap.aside(wt / name).read_text().strip() == "base"
        assert not (p.runs / rid / "undone.json").exists()

    def test_undo_never_rolls_back_into_a_replacement_checkout(self):
        p, rid, wt = self.undo_notes("a.txt", "note.txt")
        move = workspace._move_new
        backup = Path(".ccx") / "undo" / rid / "a.txt"

        def replace_after_move(repo, src, dst):
            move(repo, src, dst)
            if src == wt / "a.txt":
                self.replace_copy(wt)
                (wt / backup).parent.mkdir(parents=True)
                (wt / backup).write_bytes(b"unrelated")

        with mock.patch.object(workspace, "_move_new", replace_after_move):
            with self.assertRaisesRegex(RuntimeError, "half-way.*named worktree"):
                workspace.undo(p, rid, apply=True)
        moved = wt.with_name("moved")
        assert (moved / backup).read_bytes() == (moved / "note.txt").read_bytes() == b"first"
        assert (wt / backup).read_bytes() == b"unrelated" and not (wt / "a.txt").exists()
        assert (wt / "note.txt").read_bytes() == b"second" and not (p.runs / rid / "undone.json").exists()

    def test_undo_stops_if_the_checkout_changes_during_rollback(self):
        p, rid, wt = self.undo_notes("a.txt", "b.txt", "note.txt")
        move = workspace._move_new
        backup = Path(".ccx") / "undo" / rid / "b.txt"

        def replace_during_rollback(repo, src, dst):
            if src == wt / "note.txt":
                raise PermissionError("in use")
            move(repo, src, dst)
            if dst == wt / "a.txt":
                self.replace_copy(wt)
                (wt / backup).parent.mkdir(parents=True)
                (wt / backup).write_bytes(b"unrelated")

        with mock.patch.object(workspace, "_move_new", replace_during_rollback):
            with self.assertRaisesRegex(RuntimeError, "half-way.*named worktree"):
                workspace.undo(p, rid, apply=True)
        assert (wt.with_name("moved") / backup).read_bytes() == b"first"
        assert (wt / backup).read_bytes() == b"unrelated" and not (wt / "b.txt").exists()
        assert not (p.runs / rid / "undone.json").exists()

    def test_auto_merge_does_not_commit_matching_files_in_a_reused_directory(self):
        p, rid, wt, level = self.reviewed_copy()
        count, moved = autonomy._numstat, wt.with_name("moved")

        def replace_after_count(*args):
            result = count(*args)
            git(self.work, "worktree", "move", str(wt), str(moved))
            plan = workspace.worktree_plan(self.work, wt.name, "feature/other", None, None)
            workspace.make_worktree(self.work, "20261227-174501-abcd", destination=plan)
            (wt / "shared.txt").write_bytes((moved / "shared.txt").read_bytes())
            return result

        with mock.patch.object(autonomy, "_numstat", replace_after_count):
            out = automerge.merge(p, rid, level, apply=True)
        assert not out["merged"] and not out["can_merge"] and "named worktree" in out["why_not"][0], out
        assert git(self.work, "rev-parse", "HEAD") == git(wt, "rev-parse", "HEAD") == git(moved, "rev-parse", "HEAD") == self.head
        assert not git(wt, "diff", "--cached", "--name-only") and git(wt, "diff", "--name-only") == "shared.txt"
        assert (self.work / "shared.txt").read_text() == "base\n" and not (p.runs / rid / "merge.json").exists()

    def test_auto_merge_does_not_commit_on_another_branch_after_staging(self):
        p, rid, wt, level = self.reviewed_copy()
        add = autonomy.staging.add_all

        def switch(command, at, env=None):
            result = add(command, at, env)
            if env is None:  # _numstat uses a temporary index first
                git(wt, "switch", "-qc", "other")
            return result

        with mock.patch.object(autonomy.staging, "add_all", switch):
            out = automerge.merge(p, rid, level, apply=True)
        assert not out["merged"] and "named worktree" in out["why_not"][0], out
        assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/other" and git(wt, "rev-parse", "HEAD") == self.head
        assert git(wt, "diff", "--cached", "--name-only") == "shared.txt"
        assert git(self.work, "rev-parse", "HEAD") == self.head and not (p.runs / rid / "merge.json").exists()

    def test_auto_merge_rechecks_the_checkout_after_comparing_the_commit(self):
        p, rid, wt, level = self.reviewed_copy()
        merges = autonomy.merges_of

        def switch(*args):
            result = merges(*args)
            git(wt, "switch", "-qc", "other")
            return result

        with mock.patch.object(autonomy, "merges_of", switch):
            out = automerge.merge(p, rid, level, apply=True)
        assert not out["merged"] and not out["can_merge"] and "named worktree" in out["why_not"][0], out
        assert git(self.work, "rev-parse", "HEAD") == self.head and not (p.runs / rid / "merge.json").exists()
        assert git(wt, "rev-parse", "HEAD") == git(self.work, "rev-parse", "feature/first") != self.head
        git(wt, "switch", "-q", "feature/first")
        assert automerge.merge(p, rid, level, apply=True)["merged"]
        assert (self.work / "shared.txt").read_text() == "agent\n"

    def test_default_branch_names_are_reserved_even_if_unused(self):
        for name in ("main", "master"):
            if git(self.work, "branch", "--list", name):
                git(self.work, "branch", "-m", name, "original-" + name)
        for name in ("main", "MaIn", "master", "MASTER"):
            with self.subTest(branch=name), self.assertRaisesRegex(ValueError, "reserved"):
                workspace.worktree_plan(self.work, "parser", name, None, None)
        result = self.ccx(*self.run_args, "--new-branch", "main", "--dry-run", "edit shared.txt")
        assert result.returncode == 3 and "reserved" in result.stdout
        assert not self.calls() and not git(self.work, "branch", "--list", "main", "master")
        git(self.work, "branch", "main")
        plan = self.preview("--worktree-dir", "parser", "--from-branch", "main")
        assert plan["base_ref"] == "refs/heads/main" and plan["branch"] == "ccx/parser"

    def cleaned_automatic(self):
        first = self.j(*self.run_args, "edit shared.txt")
        rid, wt = first["run_id"], Path(first["worktree"])
        assert wt.name == rid and git(wt, "symbolic-ref", "HEAD") == "refs/heads/ccx/" + rid
        git(wt, "restore", "--", "shared.txt")         # put aside the fake edit before pruning the finished copy
        assert not git(wt, "status", "--porcelain")
        removed = guardrails.prune_project(self.work, Paths(self.hub), apply=True)["worktrees"]["removed"]
        assert [Path(row["path"]) for row in removed] == [wt] and not wt.exists()
        return rid, wt

    def test_a_freed_automatic_folder_is_reserved_even_with_another_branch(self):
        rid, wt = self.cleaned_automatic()
        for leaf in (rid, "20261227-174500-ABCD"):
            with self.subTest(leaf=leaf), self.assertRaisesRegex(ValueError, "reserved"):
                workspace.worktree_plan(self.work, leaf, "feature/new", None, None)
        with self.assertRaisesRegex(ValueError, "reserved"):
            workspace.worktree_plan(self.work, "unused", "CcX/" + rid.upper(), None, None)
        result = self.ccx(*self.run_args, "--worktree-dir", rid, "--new-branch", "feature/new", "--dry-run", "edit shared.txt")
        assert result.returncode == 3 and "reserved" in result.stdout
        assert not wt.exists() and not git(self.work, "branch", "--list", "feature/new")
        assert git(self.work, "rev-parse", "ccx/" + rid) == self.head and len(self.calls()) == 1

    def test_a_named_copy_moved_to_a_freed_automatic_folder_cannot_be_written_by_the_old_run(self):
        rid, wt = self.cleaned_automatic()
        # Leave the same contents as the first fake edit. Even a matching snapshot is not ownership.
        plan = self.preview(*self.names)
        self.start(plan, *self.names)
        git(self.work, "worktree", "move", plan["worktree"], str(wt))
        self.env["FAKE_WRITE"] = "shared.txt=wrong"
        for command in (("run", "--after", rid, "--mode", "write", "edit shared.txt"),
                        ("resume", rid, "edit shared.txt"), ("undo", rid, "--apply")):
            result = self.ccx(*command)
            assert result.returncode == 3 and "named worktree" in result.stdout, result.stdout + result.stderr
        assert len(self.calls()) == 2
        assert (wt / "shared.txt").read_text().strip() == "agent"
        assert (self.work / "shared.txt").read_text() == "base\n"

    def test_a_past_task_does_not_override_the_current_main_when_work_is_ahead(self):
        if not git(self.work, "branch", "--list", "main"):
            git(self.work, "branch", "-m", "master", "main")
        p, old = Paths(self.hub), "20261227-174500-abcd"
        d = p.runs / old
        d.mkdir(parents=True)
        # A stale record from before main was reserved. That checkout is gone.
        record = {"run_id": old, "state": "finished", "mode": "write", "branch": "main",
                  "cwd": str(workspace.worktree_path(self.work, "former")), "named_worktree": {"branch": "main", "owner": old}}
        (d / "run.json").write_text(json.dumps(record), encoding="utf-8")
        git(self.work, "commit", "--allow-empty", "-qm", "only in work")
        out = self.j(*self.run_args, "edit shared.txt")
        wt = Path(out["worktree"])
        git(wt, "restore", "--", "shared.txt")
        assert wt.name == out["run_id"] and git(wt, "rev-parse", "HEAD") == git(self.work, "rev-parse", "work")
        for apply in (False, True):
            trees = guardrails.prune_project(self.work, p, apply=apply)["worktrees"]
            assert not trees["candidates"] and not trees["removed"]
            assert [(Path(t["path"]), t["reason"]) for t in trees["kept"]] == [(wt, "unmerged_commits")]
        assert wt.is_dir() and git(self.work, "rev-parse", "main") == self.head

    def test_prune_does_not_use_a_named_feature_as_the_target_for_any_copy(self):
        for name in ("main", "master"):
            if git(self.work, "branch", "--list", name):
                git(self.work, "branch", "-m", name, "original-" + name)
        args = ("--new-branch", "feature/parser")
        plan = self.preview(*args)
        self.start(plan, *args)
        wt = Path(plan["worktree"])
        git(wt, "commit", "-qam", "not merged into work")
        sibling = wt.with_name("sibling")
        git(self.work, "worktree", "add", "-q", "-b", "ccx/sibling", str(sibling), "feature/parser")
        for apply in (False, True):
            trees = guardrails.prune_project(self.work, Paths(self.hub), apply=apply)["worktrees"]
            assert not trees["candidates"] and not trees["removed"]
            assert {Path(t["path"]) for t in trees["kept"] if t["reason"] == "unmerged_commits"} == {wt, sibling}
        assert (self.work / "shared.txt").read_text() == "base\n"
        assert git(self.work, "rev-parse", "HEAD") == self.head
        # A manual branch switch after creation must not make both copies disposable.
        git(wt, "switch", "-qc", "main")
        for apply in (False, True):
            trees = guardrails.prune_project(self.work, Paths(self.hub), apply=apply)["worktrees"]
            assert not trees["candidates"] and not trees["removed"]
            assert {Path(t["path"]) for t in trees["kept"]} == {wt, sibling}
        assert git(self.work, "rev-parse", "work") == self.head

    def test_a_regular_main_is_still_the_target_for_prune(self):
        if not git(self.work, "branch", "--list", "main"):
            git(self.work, "branch", "main")
        primary = self.work.parent / "primary"
        git(self.work, "worktree", "add", "-q", str(primary), "main")
        git(primary, "commit", "--allow-empty", "-qm", "on main but not on work")
        sibling = workspace.worktree_path(self.work, "sibling")
        git(self.work, "worktree", "add", "-q", "-b", "ccx/sibling", str(sibling), "main")
        trees = guardrails.prune_project(self.work, Paths(self.hub))["worktrees"]
        assert [Path(t["path"]) for t in trees["candidates"]] == [sibling]
        removed = guardrails.prune_project(self.work, Paths(self.hub), apply=True)["worktrees"]["removed"]
        assert [Path(t["path"]) for t in removed] == [sibling] and not sibling.exists()
        assert primary.is_dir() and git(primary, "symbolic-ref", "HEAD") == "refs/heads/main"
        assert git(self.work, "rev-parse", "HEAD") == self.head

    def test_take_verifies_a_named_copy_even_if_the_files_match(self):
        plan = self.preview(*self.names)
        record = self.rec(self.start(plan, *self.names)["run_id"])
        wt, p = Path(plan["worktree"]), Paths(self.hub)
        git(wt, "switch", "-qc", "other")
        with self.assertRaisesRegex(filemoves.Cannot, "named worktree"):
            filemoves.take(p, [record])
        assert not filemoves.taken(p, record) and (self.work / "shared.txt").read_text() == "base\n"
        git(wt, "switch", "-q", plan["branch"])
        made = filemoves._made

        def switch_after_reading(*args):
            result = made(*args)
            git(wt, "switch", "-q", "other")
            return result

        with mock.patch.object(filemoves, "_made", side_effect=switch_after_reading), \
                self.assertRaisesRegex(filemoves.Cannot, "named worktree"):
            filemoves.take(p, [record])
        assert not filemoves.taken(p, record) and (self.work / "shared.txt").read_text() == "base\n"
        git(wt, "switch", "-q", plan["branch"])
        assert filemoves.take(p, [record]) == 1
        assert (self.work / "shared.txt").read_text().strip() == "agent"

    def test_failed_creation_only_releases_its_own_lock_and_reports_the_checkout(self):
        for case in ("check", "write", "unlock", "relocked"):
            with self.subTest(case=case):
                plan = workspace.worktree_plan(self.work, case, "feature/" + case, None, None)
                wt, branch = Path(plan["worktree"]), plan["branch"]
                check, ask, open_path = named_worktree._check, named_worktree._git, Path.open
                attempted = []

                def fail_check(*args):
                    if case == "relocked":
                        git(self.work, "worktree", "unlock", str(wt))
                        git(self.work, "worktree", "lock", "--reason", "someone else", str(wt))
                    if case in ("check", "relocked"):
                        raise ValueError("interrupted")
                    return check(*args)

                def fail_write(path, *args, **kwargs):
                    if case == "write" and path.name == "ccx-named-worktree" and args == ("x",):
                        raise OSError("interrupted")
                    return open_path(path, *args, **kwargs)

                def fail_unlock(at, *args):
                    if case == "unlock" and args[:2] == ("worktree", "unlock") and not attempted:
                        attempted.append(True)
                        raise ValueError("interrupted")
                    return ask(at, *args)

                with mock.patch.object(named_worktree, "_check", side_effect=fail_check), \
                        mock.patch.object(Path, "open", fail_write), \
                        mock.patch.object(named_worktree, "_git", side_effect=fail_unlock), \
                        self.assertRaises((ValueError, OSError)) as error:
                    workspace.make_worktree(self.work, case, destination=plan)
                assert git(wt, "symbolic-ref", "HEAD") == "refs/heads/" + branch
                assert git(self.work, "rev-parse", branch) == self.head
                assert (wt / "shared.txt").read_text() == (self.work / "shared.txt").read_text() == "base\n"
                locked = Path(git(wt, "rev-parse", "--absolute-git-dir")) / "locked"
                if case == "relocked":
                    assert locked.read_text().strip() == "someone else"
                else:
                    assert not locked.exists()
                assert all(s in str(error.exception) for s in (str(wt), branch, "git worktree list", "interrupted"))

    def test_missing_confirmation_or_changed_destination_or_commit_refused_before_start(self):
        plan = self.preview(*self.names)
        token = ("--confirm-worktree", plan["confirm"])
        for args in (self.names, ("--worktree-dir", "elsewhere", *self.names[2:], *token),
                     (*self.names[:2], "--new-branch", "elsewhere", *token)):
            r = self.ccx(*self.run_args, *args, "edit shared.txt")
            assert r.returncode == 3 and "--confirm-worktree" in r.stdout
        git(self.work, "commit", "--allow-empty", "-qm", "moved")
        r = self.ccx(*self.run_args, *self.names, *token, "--bg", "edit shared.txt")
        assert r.returncode == 3 and "--confirm-worktree" in r.stdout
        assert not Path(plan["worktree"]).exists() and not self.calls()
        assert not git(self.work, "branch", "--list", plan["branch"])

    def test_taken_after_preview_including_empty_folder_or_branch(self):
        plan = self.preview(*self.names)
        wt = Path(plan["worktree"])
        wt.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "already exists"):
            workspace.make_worktree(self.work, "other", destination=plan)
        assert not list(wt.iterdir()) and not git(self.work, "branch", "--list", plan["branch"])
        other = workspace.worktree_plan(self.work, "other", plan["branch"], None, None)
        git(self.work, "branch", plan["branch"])
        git(self.work, "pack-refs", "--all")
        with self.assertRaisesRegex(ValueError, "branch"):
            workspace.make_worktree(self.work, "other", destination=other)
        assert git(self.work, "rev-parse", plan["branch"]) == self.head
        assert not Path(other["worktree"]).exists()

    def test_no_reuse_if_base_changes_under_lock(self):
        git(self.work, "branch", "topic")
        git(self.work, "commit", "--allow-empty", "-qm", "next")
        plan = workspace.worktree_plan(self.work, "parser", "feature/parser", None, "topic")
        lock = workspace._worktree_lock

        def moved(root):
            git(root, "branch", "-f", "topic", "HEAD")
            return lock(root)

        with mock.patch.object(workspace, "_worktree_lock", side_effect=moved), self.assertRaisesRegex(ValueError, "changed"):
            workspace.make_worktree(self.work, "other", from_branch="topic", destination=plan)
        assert not Path(plan["worktree"]).exists()
        assert not git(self.work, "branch", "--list", plan["branch"])

    def test_reject_an_alias_or_deleted_ref_even_when_head_has_the_right_name(self):
        plan = workspace.worktree_plan(self.work, "parser", "feature/parser", None, None)
        info = {}
        wt = workspace.make_worktree(self.work, "first", destination=plan, base_info=info)
        record = {**info, "cwd": str(wt), "branch": plan["branch"]}
        named_worktree.require(record)
        branch = "refs/heads/" + plan["branch"]
        git(wt, "symbolic-ref", "refs/heads/alias", branch)
        git(wt, "symbolic-ref", "HEAD", "refs/heads/alias")
        with self.assertRaisesRegex(ValueError, "named worktree"):
            named_worktree.require(record)
        git(wt, "symbolic-ref", "HEAD", branch)
        git(wt, "update-ref", "-d", branch)
        with self.assertRaisesRegex(ValueError, "named worktree"):
            named_worktree.require(record)
        assert git(self.work, "rev-parse", "HEAD") == self.head

    def test_non_directory_parent_is_not_offered_in_preview(self):
        occupied = self.work.parent / ".ccx-worktrees"
        occupied.write_text("mine", encoding="utf-8")
        with self.assertRaises(ValueError):
            workspace.worktree_plan(self.work, "parser", "valid", None, None)
        assert occupied.read_text() == "mine"

    def test_unusable_names_conflicting_refs_and_redirects(self):
        for leaf in ("", "..", "../next", "sub/next", r"sub\next", r"C:\out", ".git", "NUL.txt", "x:stream", "alias."):
            with self.subTest(leaf=leaf), self.assertRaises(ValueError):
                workspace.worktree_plan(self.work, leaf, "valid", None, None)
        git(self.work, "branch", "series")
        git(self.work, "tag", "tag")
        git(self.work, "symbolic-ref", "refs/heads/dangling", "refs/heads/missing")
        for branch in ("", "work", "HEAD", "-B", "@{-1}", "refs/heads/topic", "a..b", "x.lock", "x~1",
                       "series/nested", "SERIES", "dangling", "tag", "FETCH_HEAD"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                workspace.worktree_plan(self.work, "parser", branch, None, None)
        plan = workspace.worktree_plan(self.work, "parser", "valid", None, None)
        target, link = self.work.parent / "other", Path(plan["worktree"]).parent
        target.mkdir()
        link.parent.mkdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "redirected"):
            workspace.make_worktree(self.work, "other", destination=plan)
        assert not list(target.iterdir()) and not git(self.work, "branch", "--list", "valid")

    def test_plans_and_incompatible_run_options_cannot_silently_drop_names(self):
        tasks = [{"brief": "edit a.py"}, {"brief": "edit b.py", "new_branch": "feature/parser"}]
        assert "ccx run" in self.plan({"tasks": tasks}, code=3)
        assert self.items() == {}
        result = self.ccx("batch", str(self.work / "plan.json"))
        assert result.returncode == 3 and "ccx run" in result.stdout
        for args in (("--mode", "read"), ("--no-worktree",), ("--base", "upstream"), ("--proposal", "old")):
            r = self.ccx(*self.run_args, *self.names, *args, "--dry-run", "edit shared.txt")
            assert r.returncode == 3 and "worktree" in r.stdout, r.stdout + r.stderr
        assert not self.calls() and not git(self.work, "branch", "--list", "feature/parser")

    def test_both_grant_paths_bind_options_only_when_given(self):
        def payload(options):
            args = cli.parse([*self.run_args, "--cwd", str(self.work), *options, "edit shared.txt"])
            return (grant_dispatch.operation(Paths(self.hub), args)["payload"],
                    dispatch_op(args, self.work, mode="write", brief="edit shared.txt")["payload"])

        for old, new in zip(payload(()), payload((*self.names, "--confirm-worktree", "fingerprint"))):
            added = {k: new[k] for k in new.keys() - old.keys()}
            assert added == {"worktree_dir": "parser", "new_branch": "feature/parser", "confirm_worktree": "fingerprint"}

    def test_background_creation_and_changed_branch(self):
        args = (*self.names, "--from-branch", "work")
        plan = self.preview(*args)
        out = self.start(plan, *args, "--bg", "--wait", "90")
        rid, wt = out["run_id"], Path(plan["worktree"])
        assert out["branch"] == plan["branch"] and out["worktree"] == plan["worktree"]
        git(wt, "switch", "-qc", "other")
        self.env["FAKE_WRITE"] = "shared.txt=wrong"
        refused = self.ccx("resume", rid, "--bg", "edit shared.txt")
        assert refused.returncode == 3 and "named worktree" in refused.stdout
        assert len(self.calls()) == 1 and (wt / "shared.txt").read_text().strip() == "agent"
        assert not git(self.work, "status", "--porcelain")

    def test_inherited_repository_redirects_cannot_steer_a_named_checkout(self):
        elsewhere = self.work.parent / "elsewhere"
        elsewhere.mkdir()
        r = self.ccx(*self.run_args, *self.names, "--dry-run", "edit shared.txt",
                     env={"GIT_WORK_TREE": str(elsewhere)})
        assert r.returncode == 3 and "overrides" in r.stdout
        assert not self.calls() and not list(elsewhere.iterdir())

    def test_quota_handoff_does_not_follow_a_redirected_path_when_only_the_ledger_survives(self):
        from ccx import ledger
        task = self.task()
        old = workspace.worktree_path(self.work, "parser")
        old.parent.mkdir(parents=True)
        ledger.append(Paths(self.hub), {"run_id": "20261227-174500-abcd", "to": "codex", "mode": "write",
                                       "task": task, "step": 1, "kind": "quota", "ts": time.time(), "cwd": str(old)})
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.work), str(old))
        else:
            old.symlink_to(self.work, target_is_directory=True)
        result = self.ccx("task", "resume", task)
        assert result.returncode == 3 and "worktree" in result.stdout, result.stdout + result.stderr
        assert not self.calls() and (self.work / "shared.txt").read_text() == "base\n"


def test_option_names_are_part_of_task_identity(tmp_path):
    one = {"brief": "edit", "mode": "write", "worktree": True}
    variants = (one, dict(one, worktree_dir="auto"), dict(one, new_branch="auto"), dict(one, new_branch="other"))
    assert len({same_task.key_of(x, tmp_path) for x in variants}) == len(variants)
