"""#2176: start elsewhere without switching the person's checkout. Local Git and fake CLIs only."""
import json
import os
from pathlib import Path
from unittest import mock

import pytest

from ccx import automerge, autonomy, delegate, nod, queue as wq, same_task, workspace
from ccx.config import Paths
from ccx.request import Request
from test_queue_accept import AcceptEnv, git
from test_remote_main import COMMIT, Project


def test_matching_a_short_parent_still_distinguishes_a_named_start():
    named = {"from_branch": "topic/next", "from_ref": "refs/heads/topic/next"}
    item = {"title": "edit", "brief": "edit", "parent": "1", "status": "todo", **named}
    q = {"items": {"q1": {"title": "parent"}, "q2": item}}
    want = {"title": "edit", "brief": "edit", "parent": "q1"}
    assert wq._twin(q, want, None, ["q2"]) is None
    assert wq._twin(q, {**want, **named}, None, ["q2"]) is item


class TestProtectedBranch(Project):
    def test_protects_the_remote_default_even_when_named_develop(self):
        git(self.repo, "push", "-q", "origin", "main:develop")
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/develop")
        _, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:develop",
                              "--worktree", "--from-branch", "origin/develop", code=2)
        assert [x["branch"] for x in rec["remote_main"]["moved"]] == ["origin/develop"]


class TestFromBranch(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.original = git(self.work, "rev-parse", "HEAD")
        git(self.work, "switch", "-qc", "topic/next")
        (self.work / "shared.txt").write_text("topic\n", encoding="utf-8")
        (self.work / "inherited.txt").write_text("already here\n", encoding="utf-8")
        git(self.work, "add", "shared.txt", "inherited.txt")
        git(self.work, "commit", "-qm", "topic only")
        self.start = git(self.work, "rev-parse", "HEAD")
        git(self.work, "switch", "-q", "work")
        git(self.work, "update-ref", "refs/remotes/team/next", self.start)
        self.env["FAKE_WRITE"] = "shared.txt=agent"

    def move_after_preflight(self, *, background=False):
        """Move a synthetic branch on the exact hand-off, without timing a race or modifying the child."""
        root = Path(__file__).resolve().parents[1]
        self.ccx_entrypoint = self.work.parent / "move.py"
        self.ccx_entrypoint.write_text(f"""
import subprocess, sys
sys.path[:0] = [{str(root)!r}, {str(root / "tests" / "fakes")!r}]
from ccx import delegate
from ccx.commands import common
from ccx_wait import run_cli
original = {"common.detach" if background else "delegate.make_worktree"}
def move(*args, **kwargs):
    subprocess.run(["git", "update-ref", "refs/heads/topic/next", {self.original!r}, {self.start!r}], check=True)
    return original(*args, **kwargs)
{"common.detach" if background else "delegate.make_worktree"} = move
run_cli({str(root / "ccx.py")!r})
""", encoding="utf-8")

    def test_background_honours_the_parent_preview(self):
        self.move_after_preflight(background=True)
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--bg",
                     "--review", "off", "--worktree", "--from-branch", "topic/next", "edit shared.txt")
        assert out["base_preview"]["base_sha"] == self.start
        assert git(self.work, "rev-parse", "topic/next") == self.original
        rec = self.rec(out["run_id"])
        assert (rec["state"], rec.get("kind"), rec["ok"]) == ("finished", "refused", False)
        assert "changed" in rec["error"] and not rec["attempts"]
        assert not self.calls() and not git(self.work, "branch", "--list", "ccx/*")

    def test_queue_does_not_substitute_a_same_named_local_branch(self):
        qid = self.q("add", "edit shared.txt", "--from-branch", "team/next", "--to", "codex")["id"]
        git(self.work, "update-ref", "-d", "refs/remotes/team/next")
        git(self.work, "branch", "team/next", self.original)
        out = self.q("run", "--once")
        item = wq.load(self.work)["items"][qid]
        assert "refs/remotes/team/next" in out["results"][0]["skipped"]
        assert (item["status"], item["failures"], item["from_ref"]) == ("todo", 0, "refs/remotes/team/next")
        assert not self.calls() and not item.get("live")
        assert nod._hash(item) != nod._hash(dict(item, from_ref="refs/heads/team/next"))

    def test_queue_follows_the_same_ref_until_dispatch(self):
        qid = self.q("add", "edit shared.txt", "--from-branch", "team/next", "--to", "codex",
                     "--check", 'python -c "print(1)"')["id"]
        git(self.work, "switch", "-q", "topic/next")
        git(self.work, "commit", "-q", "--allow-empty", "-m", "later on the same branch")
        later = git(self.work, "rev-parse", "HEAD")
        git(self.work, "switch", "-q", "work")
        git(self.work, "update-ref", "refs/remotes/team/next", later, self.start)
        row = self.q("run", "--once")["results"][0]
        assert (row["id"], row["base_ref"], row["base_sha"]) == (qid, "refs/remotes/team/next", later)
        assert git(self.work, "rev-parse", "HEAD") == self.original

    def test_legacy_queue_short_name_without_a_namespace_cannot_switch_sources(self):
        old = wq.add(self.work, "edit shared.txt", "edit shared.txt", from_branch="team/next", to="codex")
        out = self.q("run", "--once")
        assert "no saved reference" in out["results"][0]["skipped"]
        assert wq.load(self.work)["items"][old["id"]]["status"] == "todo"
        assert not self.calls()

    def test_queue_holds_the_plan_preview_until_creation(self):
        qid = self.plan({"tasks": [{"brief": "edit shared.txt", "from_branch": "topic/next", "to": "codex"}]})["added"][0]
        self.move_after_preflight()
        out = self.q("run", "--once")
        item = wq.load(self.work)["items"][qid]
        assert "changed" in out["results"][0]["skipped"]
        assert (item["status"], item["failures"], item["from_ref"]) == ("todo", 0, "refs/heads/topic/next")
        assert not item.get("live") and not item.get("run") and not self.calls()

    def test_batch_holds_the_plan_preview_until_creation(self):
        self.plan({"tasks": [{"brief": "edit shared.txt", "from_branch": "topic/next", "to": "codex",
                              "tier": "T1", "review": "off"}]})
        self.move_after_preflight()
        out = self.j("batch", str(self.work / "plan.json"), "--from", "user", code=2)
        assert "changed" in out["results"][0]["skipped"]
        assert not self.calls() and not git(self.work, "branch", "--list", "ccx/*")

    def test_nested_python_test_paths_are_checked_on_the_selected_commit(self):
        args = ("run", "--dry-run", "--to", "codex", "--tier", "T1", "--mode", "write", "--worktree",
                "--from-branch", "topic/next", "--check")
        check = "python -m pytest pkg/tests/test_parser.py::test_it"
        r = self.ccx(*args, check, "edit shared.txt")
        assert r.returncode == 3 and "pkg/tests/test_parser.py" in json.loads(r.stdout)["error"]
        git(self.work, "switch", "-q", "topic/next")
        test = self.work / "pkg/tests/test_parser.py"
        test.parent.mkdir(parents=True)
        test.write_text("def test_it(): pass\n", encoding="utf-8")
        git(self.work, "add", "pkg/tests/test_parser.py")
        git(self.work, "commit", "-qm", "nested test")
        git(self.work, "switch", "-q", "work")
        self.j(*args, check, "edit shared.txt")
        assert not self.calls()

    def test_clean_line_keeps_the_branch_start(self):
        git(self.work, "switch", "-q", "topic/next")
        (self.work / "test_shared.py").write_text(
            "import unittest\nfrom pathlib import Path\nclass TestShared(unittest.TestCase):\n"
            "    def test_changed(self):\n        self.assertEqual(Path('shared.txt').read_text().strip(), 'agent')\n",
            encoding="utf-8")
        git(self.work, "add", "test_shared.py")
        git(self.work, "commit", "-qm", "check the change")
        start = git(self.work, "rev-parse", "HEAD")
        git(self.work, "switch", "-q", "work")
        assert not git(self.work, "status", "--porcelain")
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write",
                     "--review", "off", "--worktree", "--from-branch", "topic/next", "--no-ab",
                     "--check", "python -m unittest test_shared", "edit shared.txt", env={"CCX_LEAD_VIEW": "line"})
        assert out.get("view") == "line", json.dumps(out)
        assert (out["worktree_base"], out["base_ref"], out["base_sha"]) == ("branch", "refs/heads/topic/next", start)

    def test_local_start_inspect_and_undo_after_branch_moves(self):
        (self.work / "shared.txt").write_text("unfinished\n", encoding="utf-8")
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write",
                     "--review", "off", "--worktree", "--from-branch", "topic/next", "edit shared.txt")
        rid, wt = out["run_id"], Path(out["worktree"])
        rec = self.rec(rid)
        assert rec["worktree_base"] == "branch"
        assert (rec["base_ref"], rec["base_sha"]) == ("refs/heads/topic/next", self.start)
        assert (out["base_ref"], out["base_sha"]) == (rec["base_ref"], self.start)
        assert "unknown" in autonomy.upstream_start(Paths(self.hub), {**rec, "base_sha": self.original})
        assert "topic/next" in rec["base_note"] and "HEAD" not in rec["base_note"]
        assert git(wt, "rev-parse", "HEAD") == self.start
        assert git(wt, "symbolic-ref", "HEAD") == f"refs/heads/ccx/{rid}"
        assert not git(wt, "for-each-ref", "--format=%(upstream)", f"refs/heads/ccx/{rid}")
        git(self.work, "branch", "-f", "topic/next", self.original)
        preview = automerge.merge(Paths(self.hub), rid, {"level": "L2", "auto_merge": True})
        assert preview["files"] == ["shared.txt"], preview
        assert any(self.start[:12] in why for why in preview["why_not"]), preview
        assert self.j("undo", rid)["restore"] == ["shared.txt"]
        assert self.j("undo", rid, "--apply")["applied"]
        assert (wt / "shared.txt").read_text() == "topic\n"
        assert (wt / "inherited.txt").is_file()
        assert git(self.work, "symbolic-ref", "HEAD") == "refs/heads/work"
        assert git(self.work, "rev-parse", "HEAD") == self.original
        assert (self.work / "shared.txt").read_text() == "unfinished\n"

    def test_exact_remote_no_upstream_lookup_or_fetch(self):
        with mock.patch.object(workspace, "_upstream_state", side_effect=AssertionError("would refresh upstream")):
            info = {}
            wt = workspace.make_worktree(self.work, "remote", from_branch="team/next", base_info=info)
        assert info["base_ref"] == "refs/remotes/team/next"
        assert git(wt, "rev-parse", "HEAD") == info["base_sha"] == self.start
        assert git(self.work, "rev-parse", "HEAD") == self.original

    def test_named_start_checks_and_checks_out_the_commit_itself(self):
        git(self.work, "replace", self.start, self.original)
        preview = workspace.branch_start(self.work, "topic/next")
        assert preview["base_sha"] == self.start
        assert workspace.branch_has_path(self.work, self.start, "inherited.txt")
        tree = workspace.make_worktree(self.work, "actual", from_branch="topic/next", branch_preview=preview)
        assert (tree / "inherited.txt").read_text(encoding="utf-8") == "already here\n"

    def test_branch_moving_after_preflight_does_not_start_a_different_tree(self):
        preview = workspace.branch_start(self.work, "topic/next")
        git(self.work, "branch", "-f", "topic/next", self.original)
        with self.assertRaisesRegex(ValueError, "changed after preflight"):
            workspace.make_worktree(self.work, "moved", from_branch="topic/next", branch_preview=preview)
        assert not git(self.work, "branch", "--list", "ccx/*")

    def test_move_while_taking_the_worktree_lock_keeps_the_previewed_commit(self):
        preview = workspace.branch_start(self.work, "topic/next")
        lock = workspace._worktree_lock

        def moved(root):
            git(self.work, "update-ref", "refs/heads/topic/next", self.original, self.start)
            return lock(root)

        info = {}
        with mock.patch.object(workspace, "_worktree_lock", side_effect=moved):
            tree = workspace.make_worktree(self.work, "pinned", from_branch="topic/next",
                                           branch_preview=preview, base_info=info)
        assert git(self.work, "rev-parse", "topic/next") == self.original
        assert git(self.work, "rev-parse", "HEAD") == self.original
        assert git(tree, "rev-parse", "HEAD") == info["base_sha"] == self.start

    def test_dispatch_checks_the_remote_without_fetching(self):
        remote = self.work.parent / "empty.git"
        git(self.work, "init", "-q", "--bare", str(remote))
        git(self.work, "remote", "add", "team", str(remote))
        git(self.work, "push", "-q", "team", "work:develop")
        git(remote, "symbolic-ref", "HEAD", "refs/heads/develop")
        git(self.work, "branch", "--set-upstream-to=team/next", "work")
        trace = self.work.parent / "git-trace"
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write",
                     "--review", "off", "--worktree", "--from-branch", "team/next", "edit shared.txt",
                     env={"GIT_TRACE": trace.as_posix()})
        rec = self.rec(out["run_id"])
        assert rec["base_sha"] == self.start
        assert rec["remote_main"] == {"moved": []}
        said = trace.read_text(encoding="utf-8")
        assert "worktree add" in said and "git fetch" not in said and "ls-remote" in said

    def test_preflight_and_check_use_the_source_files_and_exact_command(self):
        git(self.work, "switch", "-q", "topic/next")
        tests = self.work / "tests"
        tests.mkdir()
        (tests / "test_source.py").write_text("from pathlib import Path\nassert Path('inherited.txt').is_file()\n",
                                             encoding="utf-8")
        (tests / "test_source_old.py").write_text("raise AssertionError('wrong test')\n", encoding="utf-8")
        (tests / "test_feature.py").write_text("def test_it(): pass\n", encoding="utf-8")
        git(self.work, "add", "tests")
        git(self.work, "commit", "-qm", "checks on the selected branch")
        git(self.work, "switch", "-q", "work")
        tests.mkdir()
        (tests / "test_source_old.py").write_text("pass\n", encoding="utf-8")
        self.j("run", "--dry-run", "--to", "codex", "--tier", "T1", "--mode", "write", "--worktree",
               "--from-branch", "topic/next", "--check", "python -m pytest tests/test_feature.py::test_it",
               "--preflight-files", "Summarise inherited.txt. Edit shared.txt")
        check = "python tests/test_source.py"
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write",
                     "--review", "off", "--worktree", "--from-branch", "topic/next", "--check", check,
                     "--preflight-files", "--strict-brief", "Read inherited.txt. Edit shared.txt")
        rec = self.rec(out["run_id"])
        assert rec["check_cmd"] == rec["check"]["cmd"] == check
        assert rec["check"]["passed"] and not rec.get("brief_warnings")

    def test_preflight_refuses_files_only_in_the_original_checkout(self):
        (self.work / "only_here.txt").write_text("local", encoding="utf-8")
        (self.work / "tests").mkdir()
        (self.work / "tests/test_here.py").write_text("pass", encoding="utf-8")
        args = ("run", "--to", "codex", "--tier", "T1", "--mode", "write", "--worktree",
                "--from-branch", "team/next", "--preflight-files", "--dry-run")
        r = self.ccx(*args, "--check", "python tests/test_here.py", "edit shared.txt")
        assert r.returncode == 3 and "tests/test_here.py" in json.loads(r.stdout)["error"], r.stdout + r.stderr
        for check, brief in (("git diff --quiet -- only_here.txt", "edit shared.txt"),
                             ("git diff --quiet -- inherited.txt", "Read only_here.txt. Edit shared.txt")):
            r = self.ccx(*args, "--check", check, brief)
            assert r.returncode == 2 and "only_here.txt" in json.loads(r.stdout)["error"], r.stdout + r.stderr
        assert not self.calls() and not git(self.work, "branch", "--list", "ccx/*")

    def test_split_read_piece_is_blocked_without_stopping_other_writers(self):
        parent = self.q("add", "edit shared.txt", "--from-branch", "topic/next", "--to", "codex",
                        "--check", 'python -c "print(1)"')["id"]
        parts = [{"title": brief, "brief": brief, "deps": []}
                 for brief in ("Read only: inspect inherited.txt", "edit shared.txt for the topic")]
        read, write = wq.add_split(self.work, wq.load(self.work)["items"][parent], parts)
        result = self.q("run", "--max", "1")
        items = wq.load(self.work)["items"]
        assert "stopped" not in result and items[read]["status"] == "blocked"
        assert any(r["id"] == read and r["status"] == "blocked" and "topic/next" in r["why"] for r in result["results"])
        assert items[read]["from_branch"] == "topic/next" and "read" in items[read]["summary"]
        assert items[read]["from_ref"] == items[write]["from_ref"] == "refs/heads/topic/next"
        assert not items[read].get("run") and not items[read].get("mode")
        assert self.rec(items[write]["run"])["base_sha"] == self.start
        assert not self.q("run", "--once")["results"]

    def test_dirty_batch_points_to_the_selected_branch(self):
        (self.work / "shared.txt").write_text("unfinished\n", encoding="utf-8")
        self.plan({"tasks": [{"id": "one", "brief": "edit shared.txt", "mode": "write", "review": "off",
                              "to": "codex", "tier": "T1", "from_branch": "topic/next"}]})
        batch = self.j("batch", str(self.work / "plan.json"), "--from", "user")
        note = batch["stale_base"]
        assert note["ids"] == ["one"] and "from_branch" in note["why"] and "commit first" not in note["why"]
        assert (self.work / "shared.txt").read_text() == "unfinished\n"

    def test_identity_and_queue_approval_are_branch_specific(self):
        item = {"brief": "edit shared.txt", "mode": "write", "worktree": True}
        items = [item, dict(item, from_branch="auto"), dict(item, from_branch="topic/next")]
        assert len({same_task.key_of(i, self.work) for i in items}) == 3
        assert len({nod._hash(i) for i in items}) == 3

    def test_no_revision_expressions_aliases_or_ambiguous_names(self):
        git(self.work, "branch", "team/next", self.original)
        git(self.work, "symbolic-ref", "refs/remotes/team/HEAD", "refs/remotes/team/next")
        git(self.work, "tag", "only-tag")
        before = git(self.work, "worktree", "list", "--porcelain")
        for name in ("", "HEAD", "topic", "topic/next~1", "@{-1}", "work^{tree}", "work:shared.txt",
                     "work\n", "-f", "refs/tags/only-tag", "only-tag", self.start, "team/HEAD", "team/next"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "ambiguous" if name == "team/next" else "branch"):
                workspace.make_worktree(self.work, "bad", from_branch=name)
        assert git(self.work, "worktree", "list", "--porcelain") == before
        for i, (ref, sha) in enumerate((("refs/remotes/team/next", self.start), ("refs/heads/team/next", self.original))):
            wt = workspace.make_worktree(self.work, f"exact-{i}", from_branch=ref)
            assert git(wt, "rev-parse", "HEAD") == sha

    def test_refuses_before_running_or_detaching(self):
        for flags in (("--worktree", "--bg", "--from-branch", "missing"), ("--from-branch", "work"),
                      ("--worktree", "--mode", "read", "--from-branch", "work")):
            r = self.ccx("run", "--to", "codex", "--tier", "T1", *flags, "edit shared.txt")
            assert r.returncode == 3 and "branch" in json.loads(r.stdout)["error"], r.stdout + r.stderr
        r = self.ccx("run", "--worktree", "--base", "upstream", "--from-branch", "work", "edit shared.txt")
        assert r.returncode == 2 and "--from-branch" in r.stderr and "--base" in r.stderr
        assert not self.calls()
        assert not git(self.work, "branch", "--list", "ccx/*")

    def test_a_run_goes_on_from_the_branch_of_another_run(self):
        """What a list does with a piece that needs one not yet taken in: its branch has a name with the run's number."""
        def work(branch):
            return self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--worktree",
                          "--from-branch", branch, "edit shared.txt")
        first = self.rec(work("topic/next")["run_id"])
        made = git(Path(first["cwd"]), "symbolic-ref", "--short", "HEAD")
        assert made == f"ccx/{first['run_id']}"
        git(Path(first["cwd"]), "commit", "-qam", "its work")
        self.env["FAKE_WRITE"] = "inherited.txt=next"
        second = self.rec(work(made)["run_id"])
        assert (second["base_ref"], second["base_sha"]) == (f"refs/heads/{made}", git(self.work, "rev-parse", made))
        assert (Path(second["cwd"]) / "shared.txt").read_text(encoding="utf-8").strip() == "agent"

    def test_queue_single_writer_accepts_only_onto_the_recorded_start(self):
        qid = self.q("add", "edit shared.txt", "--to", "codex", "--mode", "write", "--minutes", "5",
                     "--from-branch", "team/next", "--check", 'python -c "print(1)"')["id"]
        row = self.q("run")["results"][0]
        assert (row["base_ref"], row["base_sha"]) == ("refs/remotes/team/next", self.start)
        item = self.items()[qid]
        assert self.rec(item["run"])["base_sha"] == self.start
        assert (Path(item["worktree"]) / "inherited.txt").exists()
        git(self.work, "update-ref", "refs/remotes/team/next", self.original)
        refusal = self.accept(qid, code=2)["refused"][0]["why"]
        assert self.start[:12] in refusal and "git pull" not in refusal, refusal
        assert git(self.work, "rev-parse", "HEAD") == self.original
        assert not (self.work / "inherited.txt").exists()
        git(self.work, "merge", "--ff-only", self.start)  # the person brings in the starting commit
        assert self.accept(qid)["accepted"][0]["id"] == qid
        assert (self.work / "shared.txt").read_text().strip() == "agent"

    def test_plan_keeps_branch_and_does_not_combine_with_other_work(self):
        tasks = [{"id": str(i), "to": "codex", "brief": "edit shared.txt", "mode": "write", "tier": "T1",
                  "minutes": 2, "review": "off", "from_branch": name}
                 for i, name in enumerate(("topic/next", "work"))]
        out = self.plan({"tasks": tasks})
        assert len(out["added"]) == 2
        assert [i["from_branch"] for i in self.items().values()] == ["topic/next", "work"]
        for flags in (("--lanes", "1"), ("--merge",)):
            batch = self.j("batch", str(self.work / "plan.json"), "--from", "user", *flags)
            runs = [self.rec(row["run_id"]) for row in batch["results"]]
            assert {r["base_sha"] for r in runs} == {self.original, self.start}
            assert len({r["cwd"] for r in runs}) == 2

    def test_bad_plan_does_not_partially_start_or_enqueue(self):
        plan = {"tasks": [{"id": "one", "mode": "write", "brief": "edit one", "to": "codex", "tier": "T1"},
                          {"id": "two", "mode": "write", "brief": "edit two", "from_branch": "missing"}]}
        assert "missing" in self.plan(plan, code=3)
        assert self.items() == {}
        r = self.ccx("batch", str(self.work / "plan.json"), "--from", "user")
        assert r.returncode == 3 and "missing" in json.loads(r.stdout)["error"], r.stdout + r.stderr
        assert not self.calls()

    def test_branch_disappears_while_waiting_no_fallback_to_the_project(self):
        item = self.q("add", "edit shared.txt", "--from-branch", "topic/next", "--mode", "write", "--to", "codex")
        git(self.work, "branch", "-D", "topic/next")
        out = self.q("run", "--once")
        assert "topic/next" in out["results"][0]["skipped"]
        assert self.items()[item["id"]]["status"] == "todo"
        assert not self.calls() and not git(self.work, "status", "--porcelain")

    def test_a_branch_that_is_gone_stops_its_own_piece_alone(self):
        def add(what, *args):
            return self.q("add", what, "--mode", "write", "--to", "codex", "--minutes", "5", *args)["id"]
        gone = add("edit shared.txt", "--from-branch", "topic/next")
        other = add("edit another thing")
        git(self.work, "branch", "-D", "topic/next")
        r = self.ccx("q", "run", "--max", "1")
        now = self.items()
        assert (now[gone]["status"], now[other]["status"]) == ("todo", "done"), r.stdout + r.stderr
        assert "topic/next" in now[gone]["summary"] and not now[gone].get("failures")
        # and one that goes just before its worktree is made: the same
        git(self.work, "branch", "topic/next", self.start)
        self.env["FAKE_WRITE"] = "third.txt=new"
        third = add("edit a third thing")
        self.move_after_preflight()
        r = self.ccx("q", "run")
        now = self.items()
        assert (now[gone]["status"], now[third]["status"]) == ("todo", "done"), r.stdout + r.stderr
        assert f"{gone}: no start without its branch" in r.stdout

    def test_the_brief_says_that_the_branch_may_not_have_what_came_before(self):
        one = self.q("add", "one", "--brief", "say it", "--to", "codex", "--mode", "read")["id"]
        two = self.q("add", "two", "--to", "codex", "--mode", "write", "--dep", one, "--from-branch", "topic/next")["id"]
        self.q("run", "--from", "user")
        brief = (Path(self.hub) / "ccx" / "runs" / self.items()[two]["run"] / "prompt.md").read_text(encoding="utf-8")
        assert "starts from the branch topic/next: what they changed is in this folder only as far as" in brief

    def test_what_is_not_committed_there_is_said(self):
        first = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--worktree",
                       "edit shared.txt")["run_id"]
        self.env["FAKE_WRITE"] = "inherited.txt=next"
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--worktree",
                     "--from-branch", f"ccx/{first}", "edit inherited.txt")
        assert "without the uncommitted changes in" in r.stderr and first in r.stderr, r.stderr
        note = self.rec(json.loads(r.stdout)["run_id"])["base_note"]
        assert "commit them there first" in note and Path(self.rec(first)["cwd"]).name in note
        self.q("add", "edit inherited.txt", "--to", "codex", "--mode", "write", "--from-branch", f"ccx/{first}")
        assert "commit them there first" in self.q("run", "--from", "user")["results"][0]["base"]

    def test_going_on_from_a_run_with_another_start_is_refused(self):
        first = self.rec(self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off",
                                "--worktree", "--from-branch", "topic/next", "edit shared.txt")["run_id"])
        def fits(name, **kw):
            req = Request(brief="x", to="codex", mode="write", worktree=True, from_branch=name, **kw)
            return delegate._from_branch_fits(req, Paths(self.hub), first)
        fits("topic/next")
        fits("refs/heads/topic/next", branch_preview={"base_sha": self.start})
        for name, kw in (("work", {}), ("team/next", {}), ("topic/next", {"branch_preview": {"base_sha": self.original}})):
            with pytest.raises(ValueError, match="started somewhere else"):
                fits(name, **kw)
        with pytest.raises(ValueError, match="started somewhere else"):          # and the run itself asks
            with mock.patch.dict(os.environ, self.env):
                delegate.run(Request(brief="x", to="codex", mode="write", worktree=True, from_branch="work", resume_run=first["run_id"],
                                     cwd=Path(first["cwd"])), Paths(self.hub))

    def test_missing_start_is_not_treated_as_head(self):
        for sha in (None, "HEAD"):
            start = autonomy.upstream_start(Paths(self.hub), {"worktree_base": "branch", "base_sha": sha})
            assert start and "unknown" in start
