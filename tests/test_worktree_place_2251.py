"""The person says where the working folders go and what their branches are called (#2251), and ccx still knows later whose
they are: to put a run in, take it out again, clear away what is in and leave everything else alone (#1949)."""
import errno
import json
import os
import shutil
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, closing, gitpaths, grant_actions, grant_dispatch, grants, guardrails, leftover, printed, queueruns, same_task, whochanged, workspace
from ccx import queue as wq
from ccx.commands import delegation, workqueue
from ccx.config import Paths
from ccx.gitpaths import canonical
from test_project_close import proj, record  # noqa: F401
from test_queue_accept import AcceptEnv, git

A, B = "20300131-093000-1a2b", "20300131-093000-3c4d"


class TestPlace(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.folder = canonical(self.work.parent) / "my trees"
        self.folder.mkdir()
        self.j("config", "set", "worktree.location", str(self.folder))
        self.env["FAKE_WRITE"] = "shared.txt=agent"

    def go(self, *args):
        return self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off",
                      "--worktree", *args, "edit shared.txt")

    def test_a_run_in_the_named_folder_goes_in_comes_out_and_is_cleared_away(self):
        said = self.go("--branch", "team/", "--dry-run")["worktree"]
        assert said["branch"] == "team/RUN_ID" and said["from"] == git(self.work, "rev-parse", "HEAD")
        assert Path(said["folder"]).is_relative_to(self.folder) and not list(self.folder.iterdir())
        rid = self.go("--branch", "team/")["run_id"]
        rec, wt = self.rec(rid), Path(self.rec(rid)["cwd"])
        assert str(wt) == said["folder"].replace("RUN_ID", rid) and rec["branch"] == f"team/{rid}"
        assert f"worktree {wt.as_posix()}\n" in git(self.work, "worktree", "list", "--porcelain").replace("\\", "/")
        assert git(self.work, "branch", "--show-current") == "work" and gitpaths.worktree_repo(wt) == canonical(self.work)
        assert not git(self.work, "branch", "--list", "ccx/*")

        p, root = Paths(self.hub), canonical(self.work)
        assert guardrails.belongs(wt, root) and not guardrails.not_ccxs(root)
        assert guardrails.belongs(wt, wt) and guardrails.belongs(wt / "deep", wt)          # asked in the worktree itself, as beside the project
        assert not guardrails.prune_project(root, p, apply=True)["worktrees"]["removed"] and wt.is_dir()     # work is in it
        git(wt, "commit", "-qam", "done")
        self.j("verify", rid, "--ok", "1")
        got = self.accept(rid)["accepted"]
        assert [x["run"] for x in got] == [rid], got
        assert (self.work / "shared.txt").read_text(encoding="utf-8").strip() == "agent"
        assert self.j("undo", rid, "--apply")["applied"]
        assert (self.work / "shared.txt").read_text(encoding="utf-8").strip() == "base"
        assert (wt / "shared.txt").read_text(encoding="utf-8").strip() == "agent"        # its own copy keeps it

    def test_what_is_in_is_cleared_away_also_when_the_setting_is_another_now(self):
        rid = self.go("--branch", "fix-login")["run_id"]
        wt = Path(self.rec(rid)["cwd"])
        git(wt, "commit", "-qam", "done")
        self.j("config", "set", "worktree.location", "sibling")
        p, root = Paths(self.hub), canonical(self.work)
        base = git(root, "branch", "--list", "main", "master", "--format=%(refname:short)")
        git(root, "checkout", "-q", base)
        look = guardrails.prune_project(root, p)["worktrees"]
        assert [(w["branch"], w["reason"]) for w in look["kept"]] == [(f"fix-login-{rid}", "unmerged_commits")]
        git(root, "merge", "-q", f"fix-login-{rid}")
        self.j("verify", rid, "--ok", "1")
        got = guardrails.prune_project(root, p, apply=True)["worktrees"]
        assert [w["path"] for w in got["removed"]] == [str(wt)] and not wt.exists(), got
        assert gitpaths.worktree_repo(wt) == root and git(root, "rev-parse", f"fix-login-{rid}")          # the branch stays

    def test_the_list_that_an_uninstall_leaves_names_them(self):
        rid = self.go("--branch", "team/")["run_id"]
        wt = Path(self.rec(rid)["cwd"])
        said = " ".join(leftover._projects(Paths(self.hub)))
        assert str(wt.parent) in said and "`git branch" in said, said

    def test_with_the_note_or_the_drive_gone_ccx_still_knows_them(self):
        rid = self.go("--branch", "ccx/fix")["run_id"]
        wt, p, root = Path(self.rec(rid)["cwd"]), Paths(self.hub), canonical(self.work)
        assert self.rec(rid)["branch"] == f"ccx/fix-{rid}"
        own = wt.parent / "own"                                   # one the person made in that folder: never cleared from here
        git(root, "worktree", "add", "-q", "-b", "mine", str(own), "HEAD")
        note = wt.parent / ".project"
        for said in (None, b"", b"some/where"):
            note.unlink(missing_ok=True)
            if said is not None:
                note.write_bytes(said)
            assert guardrails.belongs(wt, root)
            look = guardrails.prune_project(root, p, apply=True)["worktrees"]
            assert {(w["branch"], w["reason"]) for w in look["kept"]} >= {(f"ccx/fix-{rid}", "dirty_working_tree"), ("mine", "non_ccx_branch")}
            assert own.is_dir() and wt.is_dir()
        self.folder.rename(self.folder.with_name("unplugged"))
        assert str(wt.parent) in " ".join(leftover._projects(p))
        assert guardrails.belongs(wt, root) and not guardrails.belongs(wt, root.parent / "other")
        look = guardrails.prune_project(root, p, apply=True)["worktrees"]
        assert not look["removed"] and (self.folder.with_name("unplugged") / wt.relative_to(self.folder)).is_dir(), look
        assert f"ccx/fix-{rid}" in git(root, "branch", "--list", "ccx/*")

    def test_a_folder_that_lies_in_another_project_does_not_make_them_that_ones(self):
        other = canonical(self.work.parent) / "other"
        trees = other / "trees"
        trees.mkdir(parents=True)
        git(other, "init", "-q")
        self.j("config", "set", "worktree.location", str(trees))
        wt = Path(self.rec(self.go()["run_id"])["cwd"])
        assert wt.is_relative_to(other) and guardrails.belongs(wt, canonical(self.work)) and not guardrails.belongs(wt, other)

    def test_a_branch_that_starts_like_ccxs_own_is_taken_in_too(self):
        rid = self.go("--branch", "ccx/fix-login")["run_id"]
        git(Path(self.rec(rid)["cwd"]), "commit", "-qam", "done")
        self.j("verify", rid, "--ok", "1")
        assert [x["run"] for x in self.accept(rid)["accepted"]] == [rid]

    def test_two_projects_of_one_name_do_not_meet(self):
        other = canonical(self.work.parent) / "elsewhere" / self.work.name
        other.mkdir(parents=True)
        git(other, "init", "-q")
        git(other, "commit", "-q", "--allow-empty", "-m", "base")
        with mock.patch.dict(os.environ, self.env):
            a, b = workspace.make_worktree(self.work, A), workspace.make_worktree(other, B)
        root = canonical(self.work)
        assert (gitpaths.worktree_repo(a), gitpaths.worktree_repo(b)) == (root, other)
        assert guardrails.belongs(a, root) and not guardrails.belongs(b, root)
        # what another project has in the same folder is not cleared from here, whatever the names say
        assert not guardrails.prune_project(root, Paths(self.hub), apply=True)["worktrees"]["errors"] and b.is_dir()

    def refused(self, *args):
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", *args,
                     "edit shared.txt")
        assert r.returncode and not self.calls() and not list(self.folder.glob("*/*/2*")), r.stdout + r.stderr
        assert len(git(self.work, "worktree", "list").splitlines()) == 1 and git(self.work, "branch", "--list", "*-*") == ""
        return r.stdout + r.stderr

    def test_a_branch_name_that_cannot_be_is_refused_before_anything_is_made(self):
        for start in ("-x", "a b", "refs/heads/x", "x..y", "a//b", "$(x)", ".x", ""):
            for bg in ((), ("--bg",)):
                assert "--branch" in self.refused("--worktree", f"--branch={start}", *bg), start
        for how in ((), ("--bg",), ("--dry-run",)):
            assert "--worktree" in self.refused("--branch", "team/", *how), how
            assert "write run" in self.refused("--worktree", "--branch", "team/", "--mode", "read", *how), how
        git(self.work, "branch", "team")                          # git has no room for team/... beside it
        for how in ((), ("--bg",), ("--dry-run",)):
            assert "branch team" in self.refused("--worktree", "--branch", "team/", *how), how

    def test_a_folder_that_cannot_be_used_is_refused_before_anything_is_made(self):
        def wrong(at, bg=()):
            Paths(self.hub).settings.write_text(f"[worktree]\nlocation = {json.dumps(str(at))}\n", encoding="utf-8")
            return self.refused("--worktree", *bg)
        for bg in ((), ("--bg",)):
            assert "no folder" in wrong(self.folder / "gone", bg)
            assert "set it to inside" in wrong(self.work, bg)
            assert "full path" in wrong("some/where", bg)
        r = self.ccx("config", "set", "worktree.location", str(self.folder / "gone"))
        assert r.returncode and "Make it first" in r.stdout + r.stderr

    def test_with_the_drive_gone_nothing_of_a_list_or_a_batch_counts_as_failed(self):
        ids = [self.q("add", what, "--mode", "write", "--to", "codex", "--from-branch", "work")["id"] for what in ("edit shared.txt", "edit more")]
        away = self.folder.rename(self.folder.with_name("away"))
        r = self.ccx("q", "run")
        for one in ids:
            it = self.items()[one]
            assert (it["status"], it.get("failures") or 0, it.get("live"), it.get("run")) == ("todo", 0, None, None), r.stdout + r.stderr
        assert "there is no folder" in r.stdout and '"no folder"' in r.stdout and not self.calls(), r.stdout + r.stderr
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"brief": "edit shared.txt", "from_branch": "work", "to": "codex", "tier": "T1", "review": "off"},
                                              {"brief": "what is in shared.txt?", "mode": "read", "to": "codex", "tier": "T1"}]}), encoding="utf-8")
        write, read = self.j("batch", str(plan), "--from", "user", code=2)["results"]
        assert "there is no folder" in write["skipped"] and read["ok"], (write, read)      # the other one is done all the same
        away.rename(self.folder)
        self.q("run")
        assert {self.items()[one]["status"] for one in ids} == {"done"}

    def a_yes(self, argv, strength):
        """A one-time yes to this command, as a person gives it."""
        p, a = Paths(self.hub), cli.parse(list(argv))
        if strength == "recorded":
            op, guard = delegation.dispatch_op(a, self.work, executor="codex", mode="write", brief="edit shared.txt"), grants.cli_guard(p)
        else:
            op, guard = grant_dispatch.operation(p, a), grant_actions.guard(p)
        gid = guard.draft(**op, strength=strength)["id"]
        if strength == "recorded":
            guard.record(gid, "test:issued")
        else:
            guard.approve(gid, type("Person", (), {"name": "test:person", "__call__": lambda self, said: grants.VERIFIED})())
        return gid

    def yes_is(self, gid):
        return grants.read_rows(grants.ledger_path(Paths(self.hub)))[gid]["state"]

    def test_a_yes_is_not_used_up_while_the_folder_is_gone(self):
        run = ("run", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--no-escalate", "--worktree", "--cwd", str(self.work),
               "edit shared.txt")
        self.q("add", "edit shared.txt", "--mode", "write", "--to", "codex", "--from-branch", "work", "--minutes", "5")
        self.j("q", "budget", "10")
        away = self.folder.with_name("away")
        for strength, argv in (("recorded", run), ("verified", run), ("verified", ("q", "run", "--max", "1", "--from", "claude", "--cwd", str(self.work)))):
            with mock.patch.dict(os.environ, self.env):
                gid = self.a_yes(argv, strength)
            n = 2 if argv[0] == "q" else 1
            with_yes = (*argv[:n], "--grant", gid, *argv[n:])
            was, calls = self.yes_is(gid), len(self.calls())
            self.folder.rename(away)
            r = self.ccx(*with_yes)
            assert "there is no folder" in r.stdout + r.stderr and self.yes_is(gid) == was and len(self.calls()) == calls, r.stdout + r.stderr
            away.rename(self.folder)
            r = self.ccx(*with_yes)
            assert len(self.calls()) > calls and self.yes_is(gid) == "done", r.stdout + r.stderr

    def test_a_piece_half_done_on_the_drive_waits_for_it(self):
        one = self.q("add", "edit shared.txt", "--mode", "write", "--to", "codex", "--from-branch", "work")["id"]
        self.q("run")
        it = self.items()[one]
        assert Path(it["worktree"]).is_relative_to(self.folder)
        wq.update(self.work, one, status="todo", resume="limit", failures=0)
        away, calls = self.folder.rename(self.folder.with_name("away")), len(self.calls())
        r = self.ccx("q", "run")
        now = self.items()[one]
        assert "its work so far is in" in r.stdout and '"no_folder"' in r.stdout and len(self.calls()) == calls, r.stdout + r.stderr
        assert '"skipped": "plug in or unlock the drive of ' in r.stdout, r.stdout          # first: a list with several has room for no more
        assert (now["status"], now["resume"], now["run"], now.get("failures") or 0) == ("todo", "limit", it["run"], 0)
        assert (self.work / "shared.txt").read_text(encoding="utf-8").strip() == "base"
        # what can be done without the drive is done
        other = self.q("add", "what is in shared.txt?", "--mode", "read", "--to", "codex")["id"]
        self.j("q", "budget", "10")
        wq.update(self.work, one, resume=True)          # it is asked first
        argv = ("--max", "1", "--from", "claude", "--cwd", str(self.work))
        with mock.patch.dict(os.environ, self.env):
            gid = self.a_yes(("q", "run", *argv), "verified")
        r = self.ccx("q", "run", "--grant", gid, *argv)
        assert (self.items()[one]["status"], self.items()[other]["status"]) == ("todo", "done"), r.stdout + r.stderr
        calls = len(self.calls())
        # one that ended while the queue was cut off: what it did is not looked for, nor done over, until the drive is back
        wq.update(self.work, one, status="doing", resume=False, live=it["run"], run=None, worktree=None, branch=None)
        resume = ("--from", "claude", "--cwd", str(self.work))
        with mock.patch.dict(os.environ, self.env):
            gid = self.a_yes(("q", "resume", *resume), "verified")
        r = self.ccx("q", "resume", "--grant", gid, *resume)
        assert "its work so far is in" in r.stdout and self.yes_is(gid) == "approved", r.stdout + r.stderr
        r = self.ccx("q", "resume")
        now = self.items()[one]
        assert "its work so far is in" in r.stdout and (now["status"], now["live"]) == ("doing", it["run"]), r.stdout + r.stderr
        assert len(self.calls()) == calls
        away.rename(self.folder)
        self.q("resume")
        now = self.items()[one]
        assert (now["status"], now["run"], now["worktree"]) == ("done", it["run"], it["worktree"]) and len(self.calls()) == calls
        wq.update(self.work, one, status="todo", resume="limit")
        self.env["FAKE_WRITE"] = "shared.txt=more"
        said = self.q("run")
        now = self.items()[one]
        assert now["status"] == "done", json.dumps([now, said])
        assert now["worktree"] == it["worktree"] and self.rec(now["run"])["resumed_from"] == it["run"]

    def test_a_folder_that_takes_nothing_is_told_like_one_that_is_gone(self):
        wt = workspace.worktree_path(canonical(self.work), A, str(self.folder))
        for no, kind in ((errno.EROFS, workspace.NoPlace), (errno.EACCES, workspace.NoPlace), (errno.ENOSPC, workspace.diskroom.DiskFull)):
            with mock.patch.object(Path, "mkdir", side_effect=OSError(no, os.strerror(no))), pytest.raises(kind, match="cannot be used now"):
                workspace._named_folder(canonical(self.work), wt, str(self.folder))
        read_only, locked = OSError(errno.EROFS, "read-only"), PermissionError(errno.EACCES, "locked")
        with mock.patch.dict(os.environ, self.env):
            opened = os.open

            def refuse(why):
                def there(path, *args, **kw):
                    if "my trees" in str(path):
                        raise why
                    return opened(path, *args, **kw)
                return mock.patch.object(os, "open", there)
            with refuse(read_only), pytest.raises(workspace.NoPlace):
                workspace.place_preview(self.work)              # so also before a yes is used up
            used = workspace.worktree_path(canonical(self.work), B, str(self.folder / "used"))         # all there, from before
            used.parent.mkdir(parents=True)
            (used.parent / ".project").write_text(str(canonical(self.work)), encoding="utf-8")
            for look in (True, False):
                with refuse(locked), pytest.raises(workspace.NoPlace, match="cannot be used now"):
                    workspace._named_folder(canonical(self.work), used, str(self.folder / "used"), look=look)
                workspace._named_folder(canonical(self.work), used, str(self.folder / "used"), look=look)
            assert [x.name for x in used.parent.iterdir()] == [".project"]
            shutil.rmtree(self.folder / "used")
            assert not list(self.folder.iterdir()) and workspace.place_preview(self.work) and not list(self.folder.iterdir())
            canon = workspace.canonical
            with mock.patch.object(workspace, "canonical", side_effect=lambda x: (_ for _ in ()).throw(locked) if "my trees" in str(x) else canon(x)):
                with pytest.raises(workspace.NoPlace, match="cannot be used now"):
                    workspace.place_preview(self.work)
        with mock.patch.object(Path, "is_dir", side_effect=locked):
            assert workspace.place_away(str(wt)) is None        # the folder is there
            assert "plug in" in workspace.place_away(str(wt).replace("my trees", "gone"))

    def test_pieces_that_start_together_do_not_take_the_drive_for_one_that_refuses(self):
        def go(n):
            wt = workspace.worktree_path(canonical(self.work), f"20300131-093000-{n:04x}", str(self.folder))
            both.wait()
            for _ in range(20):
                workspace._named_folder(canonical(self.work), wt, str(self.folder))
            return wt.parent
        both = threading.Barrier(4)
        workspace._named_folder(canonical(self.work), workspace.worktree_path(canonical(self.work), A, str(self.folder)), str(self.folder))
        with mock.patch.object(workspace.time, "time_ns", return_value=1), ThreadPoolExecutor(4) as ex:      # a clock that moves on slowly
            place = {*ex.map(go, range(4))}.pop()
        assert [x.name for x in place.iterdir()] == [".project"]
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(errno.EACCES, "held by a scanner")):
            workspace._named_folder(canonical(self.work), place / A, str(self.folder))

    def test_a_run_on_a_locked_drive_is_still_known(self):
        wt, root = workspace.worktree_path(canonical(self.work), A, str(self.folder)), canonical(self.work)
        canon, other = gitpaths.canonical, root.parent / "other"
        other.mkdir()

        def locked(path):
            if "my trees" in str(path):
                raise OSError(errno.EIO, "locked")
            return canon(path)
        with mock.patch.object(gitpaths, "canonical", locked):
            assert queueruns._here(wt, root) and not queueruns._here(wt, other)
            copy = workqueue._copy_of({"cwd": str(wt), "branch": "b"}, root)
        assert copy == {"worktree": str(wt), "branch": "b"}
        self.folder.rmdir()                             # what a locked drive looks like to `isdir`
        assert "unlock" in workspace.place_away(copy["worktree"])

    def test_only_a_folder_of_the_setting_is_a_drive_that_may_be_away(self):
        """In ccx's own two places the project, or the folder it is in, was moved: what was half done begins again, as before."""
        gone = canonical(self.work.parent) / "moved" / "proj"
        for how, away in (("sibling", False), ("inside", False), (str(gone), True)):
            assert bool(workspace.place_away(str(workspace.worktree_path(gone, A, how)))) is away, how
        assert not workspace.place_away(None) and not workspace.place_away("") and not workspace.place_away("x")

    def test_a_place_a_name_and_a_start_together_from_the_background_to_what_is_taken_in(self):
        git(self.work, "switch", "-qc", "topic/next")
        (self.work / "more.txt").write_text("on the topic\n", encoding="utf-8")
        git(self.work, "add", "more.txt")
        git(self.work, "commit", "-qm", "topic")
        topic = git(self.work, "rev-parse", "HEAD")
        rid = self.go("--branch", "team/", "--from-branch", "topic/next", "--bg")["run_id"]
        self.ccx("show", rid, "--wait", "60")
        rec = self.rec(rid)
        wt = Path(rec["cwd"])
        assert (rec["ok"], rec["branch"], rec["base_ref"], rec["base_sha"]) == (True, f"team/{rid}", "refs/heads/topic/next", topic)
        assert wt.is_relative_to(self.folder) and (wt / "more.txt").is_file()
        self.env["FAKE_WRITE"] = "more.txt=second"
        again = self.rec(self.j("resume", rid, "edit more.txt too")["run_id"])
        assert (again["cwd"], again["branch"]) == (str(wt), f"team/{rid}")
        git(wt, "commit", "-qam", "done")
        self.j("verify", again["run_id"], "--ok", "1")
        look = json.loads(self.ccx("autonomy", "merge", again["run_id"]).stdout)
        assert (look["branch"], look["into"], look["merged"]) == (f"team/{rid}", "topic/next", False), look
        got = self.accept(again["run_id"])["accepted"]
        assert [x["run"] for x in got] == [again["run_id"]], got
        assert [(self.work / n).read_text(encoding="utf-8").strip() for n in ("shared.txt", "more.txt")] == ["agent", "second"]


@pytest.mark.parametrize("name, run", [
    (f"ccx/{A}", A), ("ccx/demo-q2", "demo-q2"), (f"team/{A}", A), (f"fix-login-{A}", A), (f"a/b-{A}", A), (f"ccx/fix-login-{A}", A),
    (f"ccx/team/{A}", A),
    ("main", None), ("team/fix", None), (f"x{A}", None), (f"team/{A}-more", None), (f"team/{A}\n", None), ("", None), (None, None)])
def test_which_branches_are_ccxs(name, run):
    assert printed.branch_run(name) == run


def test_a_note_that_is_no_note_changes_nothing(tmp_path):
    wt = canonical(tmp_path) / ".ccx-worktrees" / "repo" / A
    wt.mkdir(parents=True)
    for said in (b"", b"some/where", b"\xff\xfe"):
        (wt.parent / ".project").write_bytes(said)
        assert gitpaths.worktree_repo(wt) == canonical(tmp_path) / "repo"


def test_worktrees_behind_a_link_are_of_the_project_git_says(proj, tmp_path):  # noqa: F811
    root, p = proj
    store = canonical(tmp_path) / "store"
    store.mkdir()
    try:
        (root / ".ccx" / "worktrees").symlink_to(store, target_is_directory=True)
    except OSError:
        if os.environ.get("CI"):
            raise
        pytest.skip("this account cannot make symbolic links")
    wt = workspace.worktree_path(root, A, "inside")
    git(root, "worktree", "add", "-q", "-b", f"ccx/{A}", str(wt), "HEAD")
    assert wt.parent == store and guardrails.belongs(wt, root) and guardrails.belongs(wt / "deep", root)
    other = canonical(tmp_path) / "other"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "commit", "-q", "--allow-empty", "-m", "base")
    git(other, "worktree", "add", "-q", "-b", f"ccx/{B}", str(store / B), "HEAD")
    assert not guardrails.belongs(store / B, root) and not guardrails.belongs(store / "gone", root)
    record(p, wt, A, state="running", host=socket.gethostname(), ccx_pid=os.getpid())
    said = closing.close(root, p, anyway=True)
    assert (said["mode"], said["why"]) == ("refused", "running"), said


def test_two_notes_that_name_each_other_are_not_followed_for_ever(tmp_path):
    a, b = (canonical(tmp_path) / ".ccx-worktrees" / x / A for x in ("a", "b"))
    for one, other in ((a, b), (b, a)):
        one.mkdir(parents=True)
        (one.parent / ".project").write_text(str(other), encoding="utf-8")
    assert whochanged._main(a) in (a, b) and not guardrails.belongs(a, canonical(tmp_path) / "x")


def test_a_yes_and_the_same_task_are_for_that_branch_name(tmp_path):
    def said(*more):
        a = cli.parse(["run", "--to", "codex", "--mode", "write", "--worktree", "--cwd", str(tmp_path), *more, "edit it"])
        return (delegation.dispatch_op(a, tmp_path, executor="codex", mode="write", brief="edit it")["payload"],
                grant_dispatch.operation(Paths(tmp_path / "hub"), a)["payload"], same_task.key(a, "edit it"))
    plain, team, fix = said(), said("--branch", "team/"), said("--branch", "fix")
    assert all(len({json.dumps(x[i], sort_keys=True, default=str) for x in (plain, team, fix)}) == 3 for i in range(3))
    assert not any("branch" in x for x in plain[:2])                 # a yes from before the option existed still fits
