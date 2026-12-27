"""#2176: start elsewhere without switching the person's checkout. Local Git and fake CLIs only."""
import json
from pathlib import Path
from unittest import mock

from ccx import automerge, autonomy, nod, same_task, workspace
from ccx.config import Paths
from test_queue_accept import AcceptEnv, git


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

    def test_dispatch_uses_local_tracking_ref_without_contacting_remote(self):
        remote = self.work.parent / "empty.git"
        git(self.work, "init", "-q", "--bare", str(remote))
        git(self.work, "remote", "add", "team", str(remote))
        git(self.work, "branch", "--set-upstream-to=team/next", "work")
        trace = self.work.parent / "git-trace"
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write",
                     "--review", "off", "--worktree", "--from-branch", "team/next", "edit shared.txt",
                     env={"GIT_TRACE": trace.as_posix()})
        rec = self.rec(out["run_id"])
        assert rec["base_sha"] == self.start
        assert rec["remote_main"]["not_checked"] == ["team"]
        said = trace.read_text(encoding="utf-8")
        assert "worktree add" in said and "git fetch" not in said and "ls-remote" not in said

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
        out = self.q("run", "--once", code=2)
        assert "topic/next" in out["results"][0]["skipped"]
        assert self.items()[item["id"]]["status"] == "todo"
        assert not self.calls() and not git(self.work, "status", "--porcelain")

    def test_missing_start_is_not_treated_as_head(self):
        for sha in (None, "HEAD"):
            start = autonomy.upstream_start(Paths(self.hub), {"worktree_base": "branch", "base_sha": sha})
            assert start and "unknown" in start
