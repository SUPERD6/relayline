"""#1112: `ccx q accept` takes a merge back from the branch it confirmed, never from whatever is checked out by
then, and does not accept a piece when the project was switched or got a commit meanwhile. Git in temp folders; the
other process is played by a stub that acts right before or after a given git call, by a hook, or inside the joint
check."""
import json
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from ccx import accept as acc, autonomy, queue as wq, stillthere
from ccx.config import Paths, load_config
from test_queue_accept import AcceptEnv, git

OK = {"cmd": "x", "exit": 0, "passed": True, "seconds": 1.0, "tail": ""}
BAD = {"cmd": "x", "exit": 1, "passed": False, "seconds": 1.0, "tail": "boom"}


def the_merge(a):
    return "merge" in a and "--no-ff" in a


def the_read_tree(a):
    return "read-tree" in a and "-u" in a


def follow(root, text):
    """Do what a `warning` says, in its order, as a person would. -> (the git commands that were refused, what was in
    somebody's own files, which are put aside)"""
    refused, kept = [], {}
    root = Path((re.search(r'git -C "([^"]*)"', text) or [None, root])[1])

    def do(*a):
        rc = subprocess.run(["git", *a], cwd=root, capture_output=True).returncode
        if rc:
            refused.append(a[0])
        return rc == 0

    def names(after):
        m = re.search(after + r"([^:(;]*)", text)
        return m.group(1).strip().split(", ") if m else []
    for x in names("not from this merge: "):
        kept[x] = (root / x).read_text(encoding="utf-8") if (root / x).exists() else None
        (root / x).unlink(missing_ok=True)
    if " rebase --quit`" in text:
        do("rebase", "--quit")
    if " reset`" in text:
        do("reset")
    for x in kept:
        if x in git(root, "ls-tree", "-r", "--name-only", "HEAD").splitlines():
            do("checkout", "HEAD", "--", x)
    for cmd, files in re.findall(r"`git -C \"[^\"]*\" ([^`]*) FILE` for each of: ([^(;]*)", text):
        for x in files.strip().split(", "):
            do(*cmd.split(), x)
    for x in names("git left over: "):
        (root / x).unlink()
    if " commit -m " in text:
        do("commit", "-m", "Take the piece out again")
    lines = [x for x in text.splitlines() if not x.startswith("#")]

    def run(line):
        return all(do(*shlex.split(part)[3:]) for part in line.split(" && "))
    if len(lines) == 2:                                     # the one that drops nothing is for when the other stops
        branch = re.search(r"--no-guess (\S+)", lines[0]).group(1)
        head = re.search(r"branch --contains (\w+)`", text).group(1)
        if branch in git(root, "branch", "--contains", head).replace("*", " ").split():
            run(lines[1]) or run(lines[0])
    elif lines:
        run(lines[0])
    return refused, kept


class TargetEnv(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            git(self.work, "config", k, v)
        self.q1 = self.piece("one", {"a.txt": "a\n", "shared.txt": "A\n"})
        git(self.work, "checkout", "-q", "-b", "other")
        self.commit("other.txt", "other's own")                 # a commit of its own, or a wrong reset is not seen
        git(self.work, "checkout", "-q", "work")
        self.tip = {b: self.at(b) for b in ("work", "other")}

    def at(self, ref):
        return git(self.work, "rev-parse", ref)

    def commit(self, name, msg):
        (self.work / name).write_text(msg + "\n", encoding="utf-8")
        git(self.work, "add", name)
        git(self.work, "commit", "-qm", msg)

    def status(self):
        return git(self.work, "status", "--porcelain").splitlines()

    def land(self, *ids, result=OK, during=None, before=None, after=None, act=None):
        """accept() with a stubbed joint check (`during` runs inside it) and `act` run once, right before / after the
        first git call that `before` / `after` picks. -> (output, exit code)"""
        real, done, self.checks = autonomy._git, [], []

        def fake(cwd, *args, **kw):
            if before and not done and before(args):
                done.append(1)
                act()
            out = real(cwd, *args, **kw)
            if after and not done and after(args):
                done.append(1)
                act()
            return out

        def run(*a, **k):
            self.checks.append(a)
            if during:
                during()
            return dict(result)
        p = Paths(self.hub)
        with mock.patch.object(autonomy, "_git", fake), mock.patch.object(acc, "run_check", run):
            out = acc.accept(p, load_config(p), self.work, list(ids) or [self.q1], check="x")
        self.assertTrue(done or not act, "the other process was never played")
        return out

    def leave(self):
        git(self.work, "checkout", "-q", "other")

    def verdict(self):
        return wq.load(self.work)["items"][self.q1].get("verdict")

    def by_hand(self, text):
        """-> the steps git refused; self.kept: somebody's files, put aside"""
        self.assertTrue(text.startswith("# "), text)
        refused, self.kept = follow(self.work, text)
        return refused

    def hook(self, name, body):
        """a hook that plays somebody once, as if from another terminal"""
        flag = (self.work.parent / "played").as_posix()
        h = self.work / ".git" / "hooks" / name
        h.parent.mkdir(exist_ok=True)
        h.write_text(f'#!/bin/sh\n[ -e "{flag}" ] && exit 0\ntouch "{flag}"\nunset GIT_DIR GIT_INDEX_FILE GIT_PREFIX\n'
                     f"{body}\nexit 0\n", encoding="utf-8", newline="\n")
        h.chmod(0o755)

    def has_piece(self, ref="work"):
        return "a.txt" in git(self.work, "ls-tree", "--name-only", ref).split()


class TestDuringTheCheck(TargetEnv):
    """The long window: seconds to minutes."""

    def test_switched_away(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        for result in (OK, BAD):
            with self.subTest(passed=result["passed"]):
                out, code = self.land(self.q1, q2, result=result, during=self.leave)
                row = out["rolled_back"][0]
                self.assertEqual((code, out["accepted"], len(self.checks)), (2, [], 1))
                self.assertIn("switched from work to other", row["project_moved"])
                self.assertIn("git status", row["warning"])
                self.assertEqual(out["refused"][0]["id"], q2)                  # the batch stops
                self.assertEqual((self.at("work"), self.at("other")), (self.tip["work"], self.tip["other"]))
                self.assertEqual((self.status(), self.verdict()), ([], None))
                self.assertIn("switched", self.ledger_rows("q_accept")[-1]["project_moved"])
                git(self.work, "checkout", "-q", "work")

    def test_a_new_branch_made_during_the_check_keeps_the_merge_and_is_named(self):
        out, _ = self.land(during=lambda: git(self.work, "checkout", "-q", "-b", "fresh"))
        row = out["rolled_back"][0]
        self.assertEqual((self.at("work"), self.at("fresh^1")), (self.tip["work"], self.tip["work"]))
        self.assertIn("made on top of it: fresh", row["warning"])
        self.assertEqual(self.status(), [])                     # its files are not taken from under it

    def test_detached(self):
        out, _ = self.land(during=lambda: git(self.work, "checkout", "-q", "--detach"))
        self.assertIn("no branch", out["rolled_back"][0]["project_moved"])
        self.assertEqual(self.at("work"), self.tip["work"])

    def test_somebody_commits_on_top(self):
        for result in (OK, BAD):
            with self.subTest(passed=result["passed"]):
                git(self.work, "reset", "-q", "--keep", self.tip["work"])
                out, code = self.land(result=result, during=lambda: self.commit("mine.txt", "mine"))
                row = out["rollback_failed"][0]
                self.assertEqual((code, out["accepted"], self.status(), self.verdict()), (2, [], [], None))
                self.assertIn("work moved", row["project_moved"])
                self.assertEqual(git(self.work, "log", "-1", "--format=%s"), "mine")
                self.assertEqual(self.by_hand(row["warning"]), ["merge-base"])   # their commit is not dropped
                self.assertEqual(git(self.work, "log", "-2", "--format=%s").splitlines()[1], "mine")   # reverted on top
                self.assertEqual((self.has_piece(), (self.work / "mine.txt").exists()), (False, True))

    def test_the_target_checked_out_elsewhere_is_left_alone(self):
        wt = self.work.parent / "elsewhere"

        def act():
            self.leave()
            git(self.work, "worktree", "add", "-q", str(wt), "work")
        out, _ = self.land(during=act)
        self.assertIn("checked out in", out["rollback_failed"][0]["why"])
        self.assertEqual(self.at("work"), out["rollback_failed"][0]["head"])
        self.assertEqual(git(wt, "status", "--porcelain"), "")

    def test_files_staged_on_the_other_branch_are_left_alone(self):
        """the same files with the same content, but put there by somebody"""
        def act():
            self.leave()
            for name, text in (("a.txt", "a\n"), ("shared.txt", "A\n")):
                (self.work / name).write_text(text, encoding="utf-8")
                git(self.work, "add", name)
        out, _ = self.land(during=act)
        self.assertEqual((out["rolled_back"][0]["id"], self.at("work")), (self.q1, self.tip["work"]))
        self.assertEqual(self.status(), ["A  a.txt", "M  shared.txt"])

    def rebase(self, where):
        """`work` stopped on a conflict: its HEAD is detached there, but the rebase will write the branch"""
        r = subprocess.run(["git", "rebase", "-q", "forked"], cwd=where, capture_output=True)
        self.assertNotEqual(r.returncode, 0)

    def test_a_branch_in_the_middle_of_a_rebase_is_left_alone(self):
        git(self.work, "checkout", "-q", "-b", "forked")
        self.commit("shared.txt", "F")
        git(self.work, "checkout", "-q", "work")
        wt = self.work.parent / "elsewhere"

        def elsewhere():
            self.leave()
            git(self.work, "worktree", "add", "-q", str(wt), "work")
            self.rebase(wt)
        for where, act, end in [(*x, end) for end in ("--abort", "--continue") for x in (
                (self.work, lambda: self.rebase(self.work)), (wt, elsewhere))]:
            with self.subTest(where=where.name, end=end):
                out, _ = self.land(during=act)
                row = out["rollback_failed"][0]
                self.assertIn("rebase", row["why"])
                self.assertEqual(self.at("work"), row["head"])
                for step in ("git -C", "FILE", "delete"):                      # HEAD is the rebase's: no such steps
                    self.assertNotIn(step, row["warning"])
                self.assertIn("finish or abort the rebase of work first", row["warning"])
                if end == "--continue":
                    (where / "shared.txt").write_text("A\n", encoding="utf-8")
                    git(where, "add", "shared.txt")
                git(where, "-c", "core.editor=true", "rebase", end)
                self.assertEqual(git(where, "status", "--porcelain"), "")
                self.assertEqual((self.at("work") == row["head"], self.has_piece()), (end == "--abort", True))
                if where == wt:
                    git(self.work, "worktree", "remove", str(wt))
                    git(self.work, "checkout", "-q", "work")
                self.assertIn(f"run `ccx q accept {self.q1}` again", row["warning"])
                self.assertEqual(self.land()[0]["accepted"][0]["id"], self.q1)
                self.assertEqual(((self.work / "shared.txt").read_text(encoding="utf-8"), self.status()), ("A\n", []))
                wq.update(self.work, self.q1, status="done", verdict=None, merged=None)
                git(self.work, "reset", "-q", "--hard", self.tip["work"])

    def test_an_old_rebase_that_was_never_finished(self):
        """somebody went back to the branch and worked on: an abort would now drop all of that"""
        git(self.work, "checkout", "-q", "-b", "forked")
        self.commit("c.txt", "F")
        git(self.work, "checkout", "-q", "work")
        self.commit("c.txt", "W")
        self.rebase(self.work)
        git(self.work, "checkout", "-q", "-f", "work")
        self.commit("later.txt", "later")
        tip = self.at("work")
        for name, act in (("mine", lambda: self.commit("mine.txt", "mine")), ("left", self.leave)):
            with self.subTest(name):
                text = self.land(during=act)[0]["rollback_failed"][0]["warning"]
                self.assertNotIn("finish or abort", text)
                self.assertIn("never --abort", text)
                self.by_hand(text)
                self.assertEqual((self.has_piece(), self.status()), (False, []))
                self.assertEqual(git(self.work, "diff", "--name-only", tip, "work"), {"mine": "mine.txt"}.get(name, ""))
                git(self.work, "checkout", "-q", "work")
                git(self.work, "reset", "-q", "--hard", tip)
                self.rebase(self.work)                                         # once more for the second
                git(self.work, "checkout", "-q", "-f", "work")
                self.commit("later.txt", f"later {name}")
                tip = self.at("work")

    def test_the_merge_kept_or_reverted_after_a_commit_on_top(self):
        """a revert leaves the piece's commit in the branch: nothing is merged any more and its changes are not there"""
        q2 = self.piece("two", {"b.txt": "b\n"}, deps=[self.q1])
        out, _ = self.land(during=lambda: self.commit("mine.txt", "mine"))
        text = out["rollback_failed"][0]["warning"]
        self.assertIn(f"ccx q accept {self.q1}` again", text)
        on_top = self.at("work")
        out, _ = self.land()                                                   # kept: accepted as it is
        self.assertEqual((out["accepted"][0]["id"], self.at("work")), (self.q1, on_top))
        wq.update(self.work, self.q1, status="done", verdict=None, merged=None)
        self.by_hand(text)
        out, code = self.land(self.q1, q2)
        self.assertEqual((code, out["accepted"], self.checks, self.verdict()), (2, [], [], None))
        self.assertIn("a.txt, shared.txt", out["refused"][0]["why"])
        self.assertNotIn("project_moved", out["refused"][0])
        self.assertEqual(out["refused"][1]["id"], q2)                          # what waits on it is not let go
        git(self.work, "revert", "--no-edit", "HEAD")
        self.assertEqual([x["id"] for x in self.land(self.q1, q2)[0]["accepted"]], [self.q1, q2])

    def test_in_already_by_a_fast_forward_and_reverted(self):
        sha = git(wq.load(self.work)["items"][self.q1]["worktree"], "rev-parse", "HEAD")
        run = wq.load(self.work)["items"][self.q1]["run"]
        git(self.work, "merge", "-q", "--ff-only", sha)
        self.assertEqual(self.land()[0]["accepted"][0]["id"], self.q1)         # nothing came after it
        wq.update(self.work, self.q1, status="done", verdict=None, merged=None)
        git(self.work, "revert", "--no-edit", "HEAD")
        start = self.hub / "ccx" / "runs" / run / "undo.json"
        start.unlink()
        self.assertIn("no record of where its work started", self.land()[0]["refused"][0]["why"])
        start.write_text(json.dumps({"head": self.tip["work"]}), encoding="utf-8")
        self.assertIn("a.txt, shared.txt", self.land()[0]["refused"][0]["why"])
        for known in (True, False):                             # a commit that ccx did not make is looked at only here
            with self.subTest(known=known), mock.patch.object(acc, "_gone", return_value=set()), mock.patch.object(
                    stillthere, "_merge_tree", stillthere._merge_tree if known else lambda *a: None):
                why = self.land()[0]["refused"][0]["why"]
                self.assertIn("does not mean lost: a.txt, shared.txt", why)
                self.assertEqual(("2.40" in why, "cannot tell" in why), (not known, not known))
        git(self.work, "revert", "--no-edit", "HEAD")
        self.assertEqual(self.land()[0]["accepted"][0]["id"], self.q1)

    def test_a_check_that_only_fails_is_not_the_project_moving(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        out, code = self.land(self.q1, q2, result=BAD)
        self.assertEqual([x["id"] for x in out["rolled_back"]], [self.q1, q2])
        self.assertFalse(any("project_moved" in x or "warning" in x for x in out["rolled_back"]))
        self.assertEqual((self.at("work"), self.status()), (self.tip["work"], []))


class TestAroundTheMerge(TargetEnv):
    """The short window `git merge` in the project leaves: told afterwards, not prevented."""

    def test_landed_on_another_branch_is_told_and_can_be_taken_out_by_hand(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        out, code = self.land(self.q1, q2, before=the_merge, act=self.leave)
        row = out["rollback_failed"][0]
        self.assertEqual((code, out["accepted"], self.checks, self.verdict()), (2, [], [], None))
        self.assertEqual(out["refused"][0]["id"], q2)
        self.assertIn("went into other", row["project_moved"])
        self.assertEqual((out["into"], row["into"]), ("work", "other"))
        logged = self.ledger_rows("q_accept")[-1]
        self.assertEqual([logged[x] for x in ("into", "confirmed_into", "off_target", "from")],
                         ["other", "work", True, self.tip["other"]])
        self.assertEqual(self.at("other^1"), self.tip["other"])
        self.assertEqual(self.at("work"), self.tip["work"])
        self.leave_for_work_and_back()
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual((self.at("other"), self.status()), (self.tip["other"], []))
        self.assertEqual(self.at("work"), self.tip["work"])

    def leave_for_work_and_back(self):
        git(self.work, "checkout", "-q", "work")                # wherever the project is by then

    def test_the_hand_steps_do_not_drop_a_later_commit_on_that_branch(self):
        out, _ = self.land(before=the_merge, act=self.leave)
        self.commit("later.txt", "later")
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), ["merge-base"])
        self.assertEqual(git(self.work, "log", "-2", "--format=%s", "other").splitlines()[1], "later")
        self.assertFalse(self.has_piece("other"))

    def test_the_hand_steps_when_the_merge_is_out_already(self):
        out, _ = self.land(before=the_merge, act=self.leave)
        git(self.work, "reset", "-q", "--keep", self.tip["other"])
        self.commit("later.txt", "later")
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), [])   # nothing to do, no revert
        self.assertEqual(git(self.work, "log", "-1", "--format=%s", "other"), "later")

    def test_landed_on_a_branch_made_right_before_the_merge(self):
        out, _ = self.land(before=the_merge, act=lambda: git(self.work, "checkout", "-q", "-b", "fresh"))
        row = out["rollback_failed"][0]
        self.assertIn("went into fresh", row["project_moved"])
        self.assertEqual(self.at("work"), self.tip["work"])
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual((self.at("fresh"), self.status()), (self.tip["work"], []))

    def test_landed_on_a_detached_head(self):
        out, _ = self.land(before=the_merge, act=lambda: git(self.work, "checkout", "-q", "--detach"))
        row = out["rollback_failed"][0]
        self.assertIn("switch back to work", row["warning"])
        self.assertEqual(self.at("work"), self.tip["work"])

    def test_a_commit_right_before_the_merge(self):
        out, _ = self.land(before=the_merge, act=lambda: self.commit("mine.txt", "mine"))
        row = out["rollback_failed"][0]
        self.assertIn("on top of", row["project_moved"])
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual((git(self.work, "log", "-1", "--format=%s"), self.status()), ("mine", []))

    def test_switched_right_after_the_merge_is_not_checked(self):
        out, _ = self.land(after=the_merge, act=self.leave)
        self.assertEqual((self.checks, out["accepted"], self.status()), ([], [], []))
        self.assertIn("nothing was checked", out["rolled_back"][0]["why"])
        self.assertIn("switched from work to other", out["rolled_back"][0]["project_moved"])
        self.assertEqual((self.at("work"), self.at("other")), (self.tip["work"], self.tip["other"]))

    def test_an_index_thrown_away_during_the_merge_is_not_checked(self):
        """the check would look at the files without the piece"""
        self.hook("pre-merge-commit", "git reset -q --hard")
        out, _ = self.land()
        self.assertEqual((self.checks, out["rolled_back"][0]["id"]), ([], self.q1))
        self.assertIn("a.txt, shared.txt", out["rolled_back"][0]["project_moved"])
        self.assertEqual((self.at("work"), self.status()), (self.tip["work"], []))

    def test_a_commit_during_the_merge_that_took_the_piece_along_is_told(self):
        self.hook("pre-merge-commit", "echo m > mine.txt; git add mine.txt; git commit -qm mine")
        out, _ = self.land()
        row = out["rollback_failed"][0]
        self.assertEqual((self.checks, self.has_piece(), self.verdict()), ([], True, None))
        self.assertIn("a.txt, shared.txt", row["why"])
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual(git(self.work, "diff", "--name-only", self.tip["work"], "work"), "mine.txt")
        self.assertEqual(self.status(), [])

    def test_a_commit_during_the_merge_that_took_a_file_both_sides_changed(self):
        """that file is neither as in the piece nor as in the branch before"""
        lines = [f"{n}\n" for n in range(9)]
        (self.work / "long.txt").write_text("".join(lines), encoding="utf-8")
        git(self.work, "add", "long.txt")
        git(self.work, "commit", "-qm", "long")
        q = self.piece("three", {"long.txt": "".join([*lines[:8], "piece\n"])})
        (self.work / "long.txt").write_text("".join(["ours\n", *lines[1:]]), encoding="utf-8")
        git(self.work, "commit", "-qam", "ours")
        tip = self.at("work")
        real = autonomy._git
        for known in (True, False):
            with self.subTest(known=known):
                self.hook("pre-merge-commit", "echo m > mine.txt; git add mine.txt; git commit -qm mine")
                (self.work.parent / "played").unlink(missing_ok=True)

                def no_merge_tree(cwd, *a, **k):                               # git before 2.38
                    return (129, "usage") if "merge-tree" in a and not known else real(cwd, *a, **k)
                with mock.patch.object(autonomy, "_git", no_merge_tree):
                    out, _ = self.land(q)
                row = out["rollback_failed"][0]
                self.assertIn("long.txt", row["why"])
                self.assertEqual("may have" in row["why"], not known)
                self.assertEqual(self.by_hand(row["warning"]), [])
                self.assertEqual(git(self.work, "diff", "--name-only", tip, "work"), "mine.txt")
                git(self.work, "reset", "-q", "--hard", tip)

    def test_a_post_merge_hook_that_commits_is_no_stranger(self):
        """its commit was there before the check, so the check speaks for it; it is not dropped when the check fails"""
        self.hook("post-merge", "echo v > version.txt; git add version.txt; git commit -qm version")
        out, code = self.land()
        self.assertEqual((code, out["accepted"][0]["head"], len(self.checks)), (0, self.at("work"), 1))
        self.assertEqual(git(self.work, "log", "-1", "--format=%s"), "version")
        (self.work.parent / "played").unlink()
        q2 = self.piece("two", {"b.txt": "b\n"})
        out, _ = self.land(q2, result=BAD)
        self.assertIn("the post-merge hook committed", out["rollback_failed"][0]["why"])
        self.assertNotIn("project_moved", out["rollback_failed"][0])           # nobody did anything
        self.by_hand(out["rollback_failed"][0]["warning"])
        self.assertEqual(git(self.work, "ls-tree", "--name-only", "work").split(),
                         [".gitignore", "a.txt", "shared.txt", "version.txt"])
        tip = self.at("work")                                                  # the hook's commit is dropped meanwhile
        (self.work.parent / "played").unlink()
        out, _ = self.land(self.piece("five", {"e.txt": "e\n"}), result=BAD,
                           during=lambda: git(self.work, "reset", "-q", "--keep", tip))
        self.assertIn("work moved", out["rollback_failed"][0]["project_moved"])
        self.assertNotIn("hook", out["rollback_failed"][0]["why"])

    def test_edits_and_added_files_stop_the_batch_but_the_piece_is_accepted(self):
        """the same right after the merge and during the check; by a person or a post-merge hook"""
        def edit():
            (self.work / "shared.txt").write_text("edited\n", encoding="utf-8")

        def add():
            (self.work / "mine.txt").write_text("m\n", encoding="utf-8")
            git(self.work, "add", "mine.txt")
        ids = [self.q1, *(self.piece(f"p{n}", {f"b{n}.txt": "b\n"}) for n in range(5))]
        right_after = {"after": the_merge}
        for n, (how, act, name) in enumerate(((right_after, edit, "shared.txt"), (right_after, add, "mine.txt"),
                                              ({}, edit, "shared.txt"), ({}, add, "mine.txt"),
                                              ({}, None, "shared.txt"))):
            with self.subTest(n=n):
                if act is None:
                    self.hook("post-merge", "echo hook > shared.txt")
                kw = {**how, "act": act} if how else {"during": act}
                out, code = self.land(ids[n], ids[-1], **kw)
                self.assertEqual((code, [x["id"] for x in out["accepted"]], len(self.checks)), (2, [ids[n]], 1))
                self.assertEqual(out["dirty_after"], [{"id": ids[n], "files": [name]}])
                self.assertEqual(out["refused"][0]["id"], ids[-1])
                git(self.work, "reset", "-q", "--hard")

    def test_switched_before_the_second_piece(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        real, n = autonomy.commit_sha, []

        def commit(*a, **k):
            n.append(1)
            if len(n) == 2:
                self.leave()
            return real(*a, **k)
        with mock.patch.object(autonomy, "commit_sha", commit):
            out, code = self.land(self.q1, q2)
        self.assertEqual((code, [x["id"] for x in out["accepted"]], [x["id"] for x in out["refused"]]),
                         (2, [self.q1], [q2]))
        self.assertEqual((self.at("work"), self.at("other")), (out["accepted"][0]["head"], self.tip["other"]))


class TestTakingBack(TargetEnv):
    def test_switched_while_taking_back(self):
        for name, before in (("look", lambda a: "update-index" in a), ("branch", lambda a: a[0] == "update-ref"),
                             ("branch moved", lambda a: "ORIG_HEAD" in a), ("files", the_read_tree)):
            with self.subTest(before=name):
                git(self.work, "checkout", "-q", "work")
                out, _ = self.land(result=BAD, before=before, act=self.leave)
                self.assertIn("switched from work to other", out["rolled_back"][0]["project_moved"])
                self.assertEqual((self.at("work"), self.at("other")), (self.tip["work"], self.tip["other"]))
                self.assertEqual(self.status(), [])

    def test_back_again_right_before_the_branch_moves(self):
        """then the merge's files are there again, and are the ones to take out"""
        out, _ = self.land(during=self.leave, before=lambda a: a[0] == "update-ref",
                           act=lambda: git(self.work, "checkout", "-q", "work"))
        self.assertEqual((out["rolled_back"][0]["id"], self.at("work"), self.status()), (self.q1, self.tip["work"], []))

    def test_a_branch_made_right_before_the_branch_moves_keeps_its_files(self):
        out, _ = self.land(result=BAD, before=lambda a: a[0] == "update-ref",
                           act=lambda: git(self.work, "checkout", "-q", "-b", "fresh"))
        self.assertIn("switched from work to fresh", out["rolled_back"][0]["project_moved"])
        self.assertEqual((self.at("work"), self.has_piece("fresh"), self.status()), (self.tip["work"], True, []))

    def test_a_commit_while_taking_back_is_kept(self):
        for name, before in (("look", lambda a: "update-index" in a), ("branch", lambda a: a[0] == "update-ref")):
            with self.subTest(before=name):
                git(self.work, "reset", "-q", "--keep", self.tip["work"])
                out, _ = self.land(result=BAD, before=before, act=lambda: self.commit("mine.txt", "mine"))
                row = out["rollback_failed"][0]
                self.assertEqual(git(self.work, "log", "-1", "--format=%s"), "mine")
                self.assertIn("work moved", row["project_moved"])
                self.assertIn("revert --no-edit -m 1", row["warning"])

    def test_a_commit_that_took_the_piece_along_is_no_clean_rollback(self):
        out, _ = self.land(result=BAD, before=the_read_tree, act=lambda: self.commit("mine.txt", "mine"))
        row = out["rollback_failed"][0]
        self.assertEqual((self.has_piece(), self.at("work^1")), (True, self.tip["work"]))
        self.assertIn("a.txt, shared.txt", row["why"])
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual(git(self.work, "diff", "--name-only", self.tip["work"], "work"), "mine.txt")
        self.assertEqual(self.status(), [])

    def test_a_commit_without_the_piece_is_a_rollback_and_gets_no_advice(self):
        """pushed in from elsewhere at that moment, or made once the files were written"""
        def push():
            c = self.work.parent / "clone"
            git(self.work.parent, "clone", "-q", str(self.work), str(c))
            (c / "pushed.txt").write_text("p\n", encoding="utf-8")
            git(c, "add", "-A")
            git(c, "commit", "-qm", "pushed")
            git(self.work, "config", "receive.denyCurrentBranch", "ignore")
            git(c, "push", "-q", "origin", "work")
        for how, act, name in (({"after": the_read_tree}, lambda: self.commit("mine.txt", "mine"), "mine.txt"),
                               ({"before": the_read_tree}, push, "pushed.txt")):
            with self.subTest(name=name):
                git(self.work, "reset", "-q", "--keep", self.tip["work"])
                out, _ = self.land(result=BAD, act=act, **how)
                row = out["rolled_back"][0]
                self.assertIn("work moved", row["project_moved"])
                self.assertNotIn("git -C", row["warning"])
                self.assertEqual(git(self.work, "diff", "--name-only", self.tip["work"], "work"), name)

    def test_a_commit_that_took_the_piece_along_before_leaving(self):
        def act():
            self.commit("mine.txt", "mine")
            self.leave()
        out, _ = self.land(result=BAD, before=lambda a: "ORIG_HEAD" in a, act=act)
        self.assertTrue(self.has_piece())
        self.assertIn("a.txt, shared.txt", out["rollback_failed"][0]["why"])
        self.by_hand(out["rollback_failed"][0]["warning"])
        self.assertFalse(self.has_piece())

    def test_files_that_cannot_follow_are_never_a_rollback(self):
        """switched away with the merge's files staged, one of them edited: git writes nothing, the branch is out"""
        def act():
            (self.work / "shared.txt").write_text("mine\n", encoding="utf-8")
            git(self.work, "checkout", "-q", "-b", "fresh")
        out, _ = self.land(result=BAD, before=the_read_tree, act=act)
        row = out["rollback_failed"][0]
        self.assertEqual(self.at("work"), self.tip["work"])
        self.assertIn("switched from work to fresh", row["project_moved"])
        self.assertIn("somebody's own changes, not from this merge: shared.txt", row["warning"])
        self.assertIn("delete what git left over: a.txt", row["warning"])

    def test_the_merge_taken_back_is_orig_head_as_before(self):
        self.land(result=BAD)
        self.assertEqual(self.at("ORIG_HEAD"), self.ledger_rows("q_accept")[-1]["head"])

    def test_an_index_thrown_away_names_the_steps(self):
        out, _ = self.land(result=BAD, before=the_read_tree, act=lambda: git(self.work, "reset", "-q"))
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), [])
        self.assertEqual((self.at("work"), self.status(), self.kept), (self.tip["work"], [], {}))

    def test_an_edit_of_the_same_file_is_not_overwritten(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        out, _ = self.land(self.q1, q2, result=BAD,
                           during=lambda: (self.work / "shared.txt").write_text("mine\n", encoding="utf-8"))
        self.assertEqual((self.work / "shared.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self.at("work"), out["rollback_failed"][0]["head"])   # the branch stays with the files
        self.assertEqual(out["refused"][0]["id"], q2)
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), [])
        self.assertEqual(self.kept, {"shared.txt": "mine\n"})                  # never among the files to drop
        self.assertEqual((self.at("work"), self.status()), (self.tip["work"], []))

    @unittest.skipUnless(sys.platform == "win32", "only Windows keeps an open file from being replaced")
    def test_a_file_held_open_is_listed_and_can_be_sorted_out_by_hand(self):
        """git stops half way, as `git reset --keep` did; nothing is put back for the person."""
        import ctypes
        self.commit("gone.txt", "to be deleted")
        self.tip["work"] = self.at("work")
        wt = self.piece("three", {"a1.txt": "a\n", "shared.txt": "A\n"})
        tree = wq.load(self.work)["items"][wt]["worktree"]
        git(tree, "rm", "-q", "gone.txt")
        git(tree, "commit", "-qm", "gone")
        k = ctypes.windll.kernel32
        k.CreateFileW.restype = ctypes.c_void_p
        held = []
        out, _ = self.land(wt, result=BAD, during=lambda: held.append(
            k.CreateFileW(str(self.work / "shared.txt"), 0x80000000, 1, None, 3, 0, None)))
        k.CloseHandle(ctypes.c_void_p(held[0]))
        row = out["rollback_failed"][0]
        self.assertEqual(self.at("work"), row["head"])
        self.assertIn("delete what git left over: gone.txt", row["warning"])
        self.assertEqual(self.by_hand(row["warning"]), [])
        self.assertEqual((self.at("work"), self.status()), (self.tip["work"], []))


class TestNames(TargetEnv):
    """#1125: a branch or file name can come from somebody else's repo; the text may be pasted whole into a shell."""

    def check(self, out):
        text = out["rollback_failed"][0]["warning"].replace(str(self.work), "ROOT")
        self.assertNotIn("$(x)", text)
        for line in text.splitlines():
            self.assertTrue(line.startswith(("# ", 'git -C "ROOT" ')), line)
            if line.startswith("#"):
                self.assertNotRegex(line.replace("&&", ""), r"[<>|^%!&$]")
            else:
                self.assertIn(" switch --no-guess <branch> && ", line)
        return text

    def test_no_odd_name_is_in_a_command_or_a_note(self):
        branch, name = "w$(x);y", "$(x);z.txt"
        git(self.work, "checkout", "-q", "-b", branch)
        q = self.piece("odd", {name: "z\n"})

        def commit():
            self.commit("mine.txt", "mine")
            (self.work / name).write_text("edited\n", encoding="utf-8")
        out, _ = self.land(q, during=commit)                                   # files to sort out, then the merge
        self.assertIn("not from this merge: ??x??z.txt", self.check(out))
        self.assertEqual(out["into"], branch)                                  # the exact name is there
        git(self.work, "reset", "-q", "--hard", "work")
        q = self.piece("odd2", {name: "z\n"})
        out, _ = self.land(q, result=BAD, before=the_read_tree, act=lambda: self.commit("mine.txt", "mine"))
        self.assertIn("out of that commit", self.check(out))                   # no merge, the piece in their commit
        git(self.work, "reset", "-q", "--hard", "work")
        q = self.piece("odd3", {name: "z\n"})
        git(self.work, "checkout", "-q", "other")
        git(self.work, "branch", "-q", "-f", "o$(x)")
        git(self.work, "checkout", "-q", branch)
        out, _ = self.land(q, before=the_merge, act=lambda: git(self.work, "checkout", "-q", "o$(x)"))
        self.check(out)                                                        # landed on another branch
        self.assertEqual(out["rollback_failed"][0]["into"], "o$(x)")

    def test_an_odd_name_mixed_into_a_commit_during_the_merge(self):
        q = self.piece("odd", {"$(x);z.txt": "z\n"})
        self.hook("pre-merge-commit", "echo m > mine.txt; git add mine.txt; git commit -qm mine")
        out, _ = self.land(q)
        self.assertIn("rm -- FILE` for each of: ??x??z.txt", self.check(out))


class TestSubdirectory(TargetEnv):
    """The project is a folder of a bigger repo: git names files from the top of it."""

    def setUp(self):
        super().setUp()
        self.top = self.work
        (self.top / "sub").mkdir()
        (self.top / "sub" / "in.txt").write_text("base\n", encoding="utf-8")
        git(self.top, "add", "-A")
        git(self.top, "commit", "-qm", "sub")
        self.tip["work"] = self.at("work")
        self.work = self.top / "sub"
        it = wq.add(self.work, "sub", "sub")["id"]
        q1 = self.piece("four", {"a.txt": "a\n", "shared.txt": "A\n"})
        self.assertNotEqual(it, q1)
        self.q1 = q1

    def test_the_steps_name_files_from_the_top_and_work(self):
        wt = git(wq.load(self.work)["items"][self.q1]["worktree"], "rev-parse", "--show-toplevel")
        (Path(wt) / "sub" / "in.txt").write_text("piece\n", encoding="utf-8")
        git(wt, "commit", "-qam", "more")
        out, _ = self.land(result=BAD, before=the_read_tree, act=lambda: git(self.work, "reset", "-q"))
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), [])
        self.assertEqual((self.at("work"), self.status(), self.kept), (self.tip["work"], [], {}))
        (self.top / ".git" / "hooks").mkdir(exist_ok=True)
        self.work, sub = self.top, self.work                                   # the hook goes into the repo
        self.hook("pre-merge-commit", "echo m > mine.txt; git add mine.txt; git commit -qm mine")
        self.work = sub
        out, _ = self.land()
        self.assertIn("sub/in.txt", out["rollback_failed"][0]["why"])
        self.assertEqual(self.by_hand(out["rollback_failed"][0]["warning"]), [])
        self.assertEqual(git(self.work, "diff", "--name-only", self.tip["work"], "work"), "mine.txt")


class TestUnchanged(TargetEnv):
    def test_a_healthy_project(self):
        q2 = self.piece("two", {"b.txt": "b\n"})
        (self.work / "note.txt").write_text("n\n", encoding="utf-8")
        out, code = self.land(self.q1, q2)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [self.q1, q2]))
        self.assertFalse(any("project_moved" in x for x in out["accepted"]))
        self.assertEqual(self.status(), ["?? note.txt"])

    def test_a_piece_that_was_in_before(self):
        out, _ = self.land()
        head = out["accepted"][0]["head"]
        wq.update(self.work, self.q1, status="done", verdict=None, merged=None)
        out, code = self.land(result=BAD)
        self.assertEqual((code, self.at("work")), (2, head))    # never reset past a merge this batch did not make
        row = out["rolled_back"][0]
        self.assertIn("work had this commit before, so nothing was taken back", row["why"])
        self.assertNotIn("warning", row)
        out, _ = self.land(during=lambda: git(self.work, "checkout", "-q", "-b", "fresh"))
        self.assertIn("switched from work to fresh", out["rolled_back"][0]["project_moved"])
        self.assertNotIn("made on top of it", out["rolled_back"][0]["warning"])
        git(self.work, "checkout", "-q", "work")
        out, code = self.land()
        self.assertEqual((code, out["accepted"][0]["head"], self.at("work")), (0, head, head))
        self.assertTrue(self.verdict())

    def test_the_branch_is_taken_by_its_full_name(self):
        git(self.work, "tag", "work", "other")
        out, code = self.land(result=BAD)
        self.assertEqual((code, out["rolled_back"][0]["id"]), (2, self.q1))
        self.assertEqual(self.at("refs/heads/work"), self.at("other~1"))
        out, code = self.land()
        self.assertEqual((code, len(out["accepted"])), (0, 1))


    def test_a_switch_while_the_branch_is_read(self):
        """its name and its commit are of one branch"""
        out, _ = self.land(after=lambda a: a[0] == "symbolic-ref", act=self.leave)
        self.assertEqual((out["into"], out["accepted"]), ("work", []))
        self.assertEqual((self.at("work"), self.at("other")), (self.tip["work"], self.tip["other"]))


if __name__ == "__main__":
    unittest.main()
