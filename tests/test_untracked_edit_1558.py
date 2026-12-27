"""A write run that changes a file git does not track yet has changed something: it is counted, and a review that was
asked for runs or says why it did not (#1558). Fake CLIs only."""
import contextlib
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

import pytest

from ccx import coverage, leadview, namecheck, review, review_seen, untracked, workspace
from ccx.config import Paths
from test_ccx import Env
from test_undo_blocked_parent_895 import _link_folder

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def git(cwd, *args):
    subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True)


def make_repo(folder):
    git(folder, "init", "-q")
    for k, v in (("gc.auto", "0"), ("maintenance.auto", "false"), ("core.autocrlf", "false")):
        git(folder, "config", k, v)
    (folder / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(folder, "add", "a.py")
    git(folder, "commit", "-qm", "init")


class TestRuns(Env):
    def setUp(self):
        super().setUp()
        make_repo(self.work)
        (self.work / "half.py").write_text("x = 1\n", encoding="utf-8")

    def run_ccx(self, *extra, write="half.py=x = 222\n", **env):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-worktree", "--no-fallback", *extra, "edit half.py",
                     env={"FAKE_WRITE_CODEX": f"{self.work}{os.sep}{write}" if write else "", **env})
        self.assertIn(r.returncode, (0, 2), r.stderr)
        out = json.loads(r.stdout)
        return out, json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))

    def reviewer_saw(self):
        return "\n".join(json.dumps(c) for c in self.calls() if "[ccx review" in json.dumps(c))

    def test_an_edit_of_an_untracked_file_is_reviewed(self):
        out, rec = self.run_ccx("--review", "on")
        self.assertIn("1 changed file that git did not track", rec["diffstat"])
        self.assertEqual(rec["review"]["reason"], "asked", rec["review"])
        self.assertNotEqual(rec["review"]["verdict"], "not-run", rec["review"])
        self.assertIn("x = 222", self.reviewer_saw())
        self.assertIn("review", out)

    @unittest.skipUnless(os.name == "nt", "only git on Windows lists what is behind a linked folder")
    def test_an_edit_behind_a_junction_is_a_change(self):
        """#1654, a whole run: the junction was there before it."""
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "notes.txt").write_text("one SECRET\n", encoding="utf-8")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.work / "linked"), str(outside)], check=True,
                       capture_output=True, stdin=subprocess.DEVNULL)
        listed = subprocess.run([*GIT, "status", "--short", "--untracked-files=all"], cwd=self.work, check=True,
                                capture_output=True, encoding="utf-8").stdout
        self.assertIn("?? linked/notes.txt", listed)
        out, rec = self.run_ccx("--review", "off", write=f"linked{os.sep}notes.txt=two two SECRET\n")
        self.assertNotEqual(out.get("kind"), "no_changes", out)
        self.assertIn("1 changed file that git did not track", rec["diffstat"])
        self.assertNotIn("SECRET", (Paths(self.hub).runs / out["run_id"] / "undo.json").read_text(encoding="utf-8"))
        out, _ = self.run_ccx("--review", "off", write=None)
        self.assertEqual(out["kind"], "no_changes")

    def test_an_edit_of_a_staged_new_file_is_reviewed(self):
        git(self.work, "add", "half.py")
        _, rec = self.run_ccx("--review", "on")
        self.assertNotEqual(rec["review"]["verdict"], "not-run", rec["review"])
        self.assertIn("x = 222", self.reviewer_saw())
        self.assertIn("1 file changed", rec["diffstat"])

    def test_a_staged_file_edited_again_before_the_run(self):
        git(self.work, "add", "half.py")
        (self.work / "half.py").write_text("x = 2\n", encoding="utf-8")
        _, rec = self.run_ccx("--review", "on")
        self.assertIn("x = 222", self.reviewer_saw())
        self.assertIn("1 file changed", rec["diffstat"])

    def test_a_review_that_was_asked_for_and_found_no_change_says_so(self):
        out, rec = self.run_ccx("--review", "on", write=None)
        self.assertEqual((out["kind"], out["review"]["verdict"], out["review"]["reason"]), ("no_changes", "not-run", "asked"))
        self.assertIn("no change", out["review"]["error"])

    def test_a_change_only_to_an_ignored_file_says_so(self):
        (self.work / ".gitignore").write_text("half.py\n", encoding="utf-8")
        out, _ = self.run_ccx("--review", "on")
        self.assertEqual(out["review"]["verdict"], "not-run")
        self.assertIn(".gitignore", out["review"]["error"])

    def test_a_risky_task_says_so_too_and_a_plain_one_stays_quiet(self):
        out, _ = self.run_ccx("--risk", "critical", write=None)
        self.assertEqual((out["review"]["verdict"], out["review"]["reason"]), ("not-run", "risk critical"))
        out, rec = self.run_ccx(write=None)
        self.assertNotIn("review", rec)
        out, rec = self.run_ccx("--review", "off", "--risk", "critical", write=None)
        self.assertNotIn("review", rec)


    def resumed(self, first, edit, second):
        """The record of a run that goes on from one that wrote `first`; `edit` is done by the person in between."""
        out, _ = self.run_ccx("--review", "off", write=first)
        if edit:
            (self.work / "half.py").write_text(edit, encoding="utf-8")
        r = self.ccx("resume", out["run_id"], "--review", "on", "go on",
                     env={"FAKE_WRITE_CODEX": f"{self.work}{os.sep}{second}" if second else ""})
        self.assertIn(r.returncode, (0, 2), r.stderr)
        new = json.loads(r.stdout)
        return new, json.loads((Paths(self.hub).runs / new["run_id"] / "run.json").read_text(encoding="utf-8"))

    def test_the_persons_own_edit_between_two_runs_is_not_the_sub_agents(self):
        _, rec = self.resumed("a.py=x = 5\n", "mine = 333\n", "a.py=x = 6\n")
        self.assertIn("x = 6", self.reviewer_saw())
        self.assertNotIn("mine = 333", self.reviewer_saw())
        self.assertNotIn("did not track", rec["diffstat"])

    def test_a_resumed_run_still_shows_what_the_first_one_changed(self):
        self.resumed("half.py=x = 222\n", None, "a.py=x = 6\n")
        self.assertIn("x = 222", self.reviewer_saw())

    def test_an_edit_by_the_resumed_run_counts_after_the_persons_own(self):
        self.resumed("a.py=x = 5\n", "mine = 333\n", "half.py=x = 444\n")
        self.assertIn("x = 444", self.reviewer_saw())

    def test_the_receipt_of_a_review_that_found_no_change_is_partial(self):
        check = f'"{sys.executable}" -c "print(1)"'
        out, _ = self.run_ccx("--review", "on", "--check", check, write=None)
        self.assertEqual(leadview.receipt_status({**out, "status": "done", "ok": True}), "partial")

    def test_the_tests_kind_of_review_says_so_and_keeps_the_other_note(self):
        tiers = Paths(self.hub).user_tiers
        tiers.parent.mkdir(parents=True, exist_ok=True)
        tiers.write_text('[review]\nmode = "tests"\n', encoding="utf-8")
        out, _ = self.run_ccx("--review", "on", write=None)
        self.assertEqual(out["review"]["verdict"], "unknown", out)
        self.assertRegex(out["needs_lead"], "^no_changes: .*; test review Unknown: ccx saw no change")


class TestWithoutGit(Env):
    def test_a_review_that_was_asked_for_says_why_it_did_not_run(self):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--review", "on", "write half.py",
                     env={"FAKE_WRITE_CODEX": f"{self.work / 'half.py'}=x = 1\n"})
        out = json.loads(r.stdout)
        self.assertEqual((out["review"]["verdict"], out["review"]["reason"]), ("not-run", "asked"), out)
        self.assertIn("no git repository", out["review"]["error"])


@pytest.fixture
def repo(tmp_path):
    make_repo(tmp_path)
    return tmp_path


def write(f, text):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def test_every_way_an_untracked_file_can_change(repo):
    for n in ("same.py", "touched.py", "edited.py", "sub/gone.py", "旧 文件.py", "added.py", "committed.py"):
        write(repo / n, "x = 1\n")
    snap = json.loads(json.dumps(workspace.undo_snapshot(repo)))
    assert workspace.unchanged(snap) is True and workspace.diffstat(snap) == "no changes"
    os.utime(repo / "touched.py", (1, 1))
    assert workspace.unchanged(snap, since=0) is True              # its text is the same
    st = os.stat(repo / "edited.py")
    write(repo / "edited.py", "x = 2\n")
    os.utime(repo / "edited.py", ns=(st.st_atime_ns, st.st_mtime_ns))          # same size, same time
    assert workspace.unchanged(snap) is False
    (repo / "sub" / "gone.py").unlink()
    write(repo / "旧 文件.py", "x = 3\n")
    write(repo / "added.py", "x = 4\n")
    git(repo, "add", "added.py")                                   # git's own diff has these two
    git(repo, "add", "committed.py")
    git(repo, "commit", "-qm", "c", "--", "committed.py")
    assert workspace.untracked_changed(snap) == {"edited.py": "changed", "sub/gone.py": "gone", "旧 文件.py": "changed"}
    names, diff = review.changes(repo, snap)
    assert sorted(names) == sorted(["edited.py", "sub/gone.py", "旧 文件.py", "added.py", "committed.py"])
    assert "+x = 2\n" in diff and "+x = 3\n" in diff and "--- a/sub/gone.py\n+++ /dev/null\n" in diff
    assert "3 changed files that git did not track before the run" in workspace.diffstat(snap)


def test_a_file_too_big_to_hash_is_told_by_its_size_or_time(repo, monkeypatch):
    monkeypatch.setattr(untracked, "MARK_HASH_BYTES", 4)
    monkeypatch.setattr(untracked, "MARKS_MAX", 2)
    for n in ("a1", "a2", "a3", "a4"):
        write(repo / n, "123456\n")
        os.utime(repo / n, (1000, 1000))
    snap = workspace.undo_snapshot(repo)
    assert [type(m) for m in snap["untracked_marks"].values()] == [list] * 4
    assert workspace.untracked_changed(snap) == {}
    write(repo / "a1", "12345678\n")
    write(repo / "a3", "654321\n")
    os.utime(repo / "a3", (snap["taken"] + 5, snap["taken"] + 5))
    (repo / "a4").unlink()
    assert workspace.untracked_changed(snap) == {"a1": "changed", "a3": "changed", "a4": "gone"}
    del snap["untracked_marks"]["a3"], snap["untracked_marks"]["a4"]                    # an older ccx left those out: only the time
    assert workspace.untracked_changed(snap) == {"a1": "changed", "a3": "changed", "a4": "gone"}


def test_the_total_that_is_read_has_a_limit(repo, monkeypatch):
    monkeypatch.setattr(untracked, "MARK_HASH_TOTAL", 10)
    for n in ("a1", "a2"):
        write(repo / n, "1234567\n")
    assert [type(m) for m in workspace.undo_snapshot(repo)["untracked_marks"].values()] == [str, list]


def test_no_text_of_an_untracked_file_goes_into_the_record(repo):
    write(repo / "key.txt", "hunter2-hunter2\n")
    assert "hunter2" not in json.dumps(workspace.undo_snapshot(repo))


def test_a_snapshot_of_an_older_ccx_still_reads(repo):
    write(repo / "half.py", "x = 1\n")
    snap = workspace.undo_snapshot(repo)
    old = {k: v for k, v in snap.items() if k not in ("untracked_marks", "taken")}
    assert workspace.unchanged(old, since=0) is False and workspace.unchanged(old, since=2**40) is True
    write(repo / "half.py", "x = 2\n")
    assert workspace.diffstat(old) == "no changes" and review.changes(repo, old) == ([], "")


def test_an_untracked_test_that_was_changed_counts_as_an_edited_test(repo):
    write(repo / "test_half.py", "def test_x():\n    assert 1\n")
    write(repo / "test_gone.py", "def test_y():\n    assert 1\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / "test_half.py", "def test_x():\n    pass\n")
    (repo / "test_gone.py").unlink()
    names, diff = review.changes(repo, snap)
    assert sorted(review.edited_tests(diff)) == sorted(coverage.rewritten_tests(diff)) == ["test_gone.py", "test_half.py"]
    assert coverage.new_tests(diff) == []
    rows = review.name_status(repo, snap, names)
    assert sorted(rows) == [("?", "test_gone.py"), ("?", "test_half.py")]
    assert len(review.off_whitelist(rows)) == 2                    # never skipped as a clean change


def test_only_untracked_files_in_the_folder_of_the_run_go_to_the_reviewer(repo):
    for n in ("proj/in.py", "other/notes.txt", "project2/x.py"):
        write(repo / n, "x = 1\n")
    snap = workspace.undo_snapshot(repo / "proj")
    for n in ("proj/in.py", "other/notes.txt", "project2/x.py"):
        write(repo / n, "private = 2\n")
    names, diff = review.changes(repo / "proj", snap)
    assert names == ["proj/in.py"] and "notes" not in diff and "+private = 2\n" in diff
    assert review.changes(repo / "proj", snap, names_only=True) == (["proj/in.py"], "")


def test_a_nested_repository_is_still_told_by_its_folder(repo):
    (repo / "sub").mkdir()
    make_repo(repo / "sub")
    snap = workspace.undo_snapshot(repo)
    assert snap["untracked"] == ["sub/"] and snap["untracked_marks"] == {"sub/": None}
    os.utime(repo / "sub", (1000, 1000))
    assert workspace.unchanged(snap, since=2000) is True
    os.utime(repo / "sub", (3000, 3000))
    assert workspace.unchanged(snap, since=2000) is False


def test_a_file_that_could_not_be_looked_at_before_is_not_called_deleted(repo, monkeypatch):
    write(repo / "half.py", "x = 1\n")
    monkeypatch.setattr(untracked, "_mark", lambda f, hashed: (_ for _ in ()).throw(FileNotFoundError()))
    snap = workspace.undo_snapshot(repo)
    assert snap["untracked_marks"] == {"half.py": None} and workspace.untracked_changed(snap) == {}


def test_an_untracked_file_that_was_added_and_then_deleted_is_gone(repo):
    write(repo / "half.py", "x = 1\n")
    snap = workspace.undo_snapshot(repo)
    git(repo, "add", "half.py")
    (repo / "half.py").unlink()
    assert workspace.untracked_changed(snap) == {"half.py": "gone"}


def test_a_cache_or_log_next_to_the_tests_is_no_edited_test(repo):
    for n in ("tests/__pycache__/test_x.pyc", "tests/out.log"):
        write(repo / n, "1\n")
    snap = workspace.undo_snapshot(repo)
    for n in ("tests/__pycache__/test_x.pyc", "tests/out.log"):
        write(repo / n, "2\n")
    names, diff = review.changes(repo, snap)
    assert len(names) == 2 and "its old text" in diff
    assert review.edited_tests(diff) == [] == coverage.rewritten_tests(diff)


def test_a_long_file_is_read_only_at_its_start(repo):
    write(repo / "long.txt", "a\n" * 5000)
    write(repo / "huge.txt", "a\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / "long.txt", "b\n" * 5000)
    write(repo / "huge.txt", "c\n" * (600 << 10))
    diff = review.changes(repo, snap)[1]
    assert "first 4000 of 10000 characters" in diff
    assert diff.count("+c\n") == 2000
    assert f"first 4000 characters of {os.stat(repo / 'huge.txt').st_size} bytes" in diff


def test_the_undefined_name_check_does_not_blame_the_run_for_old_code(repo):
    write(repo / "half.py", "def f():\n    return missing_name\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / "half.py", "def f():\n    return missing_name\n\n\nx = 1\n")
    out = namecheck.scan(repo, snap)
    assert out["hits"] == [] and "not known" in out["not_checked"][0] and "could_not_check" not in out


@pytest.mark.skipif(os.name == "nt", reason="links need a right on Windows")
def test_a_link_is_shown_as_a_link(repo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("hunter2\n", encoding="utf-8")
    (repo / "link").symlink_to("a.py")
    snap = workspace.undo_snapshot(repo)
    (repo / "link").unlink()
    (repo / "link").symlink_to(outside)
    names, diff = review.changes(repo, snap)
    assert names == ["link"] and "hunter2" not in diff and f"+{outside}\n" in diff


def linked_out(repo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    write(outside / "n.py", "def f():\n    return SECRET\n")
    _link_folder(repo / "notes", outside)


def test_nothing_behind_a_folder_that_became_a_link_is_read(repo, tmp_path_factory):
    (repo / "notes").mkdir()
    write(repo / "notes" / "n.py", "x = 1\n")
    snap = workspace.undo_snapshot(repo)
    (repo / "notes" / "n.py").unlink()
    (repo / "notes").rmdir()
    linked_out(repo, tmp_path_factory)
    assert workspace.untracked_changed(snap) == {"notes/n.py": "gone"}
    names, diff = review.changes(repo, snap)
    assert "notes/n.py" in names and "SECRET" not in diff and "+++ /dev/null" in diff
    out = namecheck.scan(repo, snap)
    assert out["hits"] == [] and "SECRET" not in json.dumps(out) and "a link" in out["not_checked"][0]
    assert review.unreadable(repo, names, diff) == ["notes/n.py"]
    # linked by someone else between two runs: not what the sub-agent did
    later = {**snap}
    workspace._marks_for_next(later, snap["untracked_marks"])
    assert workspace.untracked_changed(later) == {}


@pytest.mark.parametrize("most", [5000, 1])
def test_what_was_behind_a_link_all_along_is_left_out(repo, tmp_path_factory, monkeypatch, most):
    """git lists what is behind a junction on Windows; past the most that are marked one by one, too."""
    linked_out(repo, tmp_path_factory)
    monkeypatch.setattr(untracked, "MARKS_MAX", most)
    names = ["a.py", "notes/n.py"]
    snap = {"repo": str(repo), "untracked": names, "untracked_marks": workspace.untracked_marks(repo, names),
            "taken": 1e12}
    assert workspace.untracked_changed(snap) == {}


def lists_too(monkeypatch, name):
    """What git on Windows does for a file behind a junction; there, it does so by itself."""
    real = subprocess.run

    def run(argv, *args, **kw):
        r = real(argv, *args, **kw)
        if "--others" in argv and os.name != "nt":
            r.stdout += name.encode() + b"\0" if isinstance(r.stdout, bytes) else name + "\0"
        return r
    monkeypatch.setattr(subprocess, "run", run)


def test_an_edit_behind_a_link_that_was_there_counts(repo, tmp_path_factory, monkeypatch):
    """#1654: told by size and write time; its text is neither read nor shown."""
    outside = tmp_path_factory.mktemp("outside")
    write(outside / "n.py", "def f():\n    return SECRET\n")
    write(outside / "same.py", "y = 1\n")
    _link_folder(repo / "notes", outside)
    git(repo, "config", "core.symlinks", "true")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.write_text("" if os.name == "nt" else "/notes\n", encoding="utf-8")     # only the files behind it matter here
    lists_too(monkeypatch, "notes/n.py")
    snap = json.loads(json.dumps(workspace.undo_snapshot(repo)))
    assert "notes/n.py" in snap["untracked"]
    assert workspace.unchanged(snap) is True and workspace.untracked_changed(snap) == {}
    write(outside / "n.py", "def f():\n    return SECRET + 1\n")
    os.utime(outside / "n.py", (snap["taken"] + 5, snap["taken"] + 5))
    assert workspace.unchanged(snap) is False
    assert workspace.untracked_changed(snap) == {"notes/n.py": "changed"}
    names, diff = review.changes(repo, snap)
    assert names == ["notes/n.py"] and "SECRET" not in diff and "its folder is a link" in diff
    assert "SECRET" not in json.dumps(snap)
    # someone else's edit after the run ended is not the next run's
    later = {**snap}
    workspace._marks_for_next(later, snap["untracked_marks"])
    assert workspace.untracked_changed(later) == {}


def test_a_new_file_behind_a_link_is_named_without_its_text(repo, tmp_path_factory, monkeypatch):
    snap = workspace.undo_snapshot(repo)
    linked_out(repo, tmp_path_factory)
    real = subprocess.run

    def lists_it(argv, *args, **kw):
        r = real(argv, *args, **kw)
        if "--others" in argv:
            r.stdout = b"notes/n.py\0" if isinstance(r.stdout, bytes) else "notes/n.py\0"
        return r
    monkeypatch.setattr(subprocess, "run", lists_it)
    names, diff = review.changes(repo, snap)
    assert "notes/n.py" in names and "SECRET" not in diff and "its folder is a link" in diff
    assert "notes/n.py" in review_seen.not_whole(diff, 100_000)                   # the reviewer is told of it
    assert namecheck.scan(repo, snap, names, diff)["hits"] == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_pipe_in_the_place_of_a_file_is_not_opened(repo):
    """Opening it would wait for a writer, for ever."""
    notes = repo / "pipe.txt"
    notes.write_text("x\n", encoding="utf-8")
    snap = workspace.undo_snapshot(repo)
    notes.unlink()
    os.mkfifo(notes)

    def writer():
        with contextlib.suppress(OSError):
            notes.write_text("piped\n", encoding="utf-8")
    threading.Thread(target=writer, daemon=True).start()       # without the fix the test then fails, and does not hang
    try:
        names, diff = review.changes(repo, snap)
    finally:
        os.close(os.open(notes, os.O_RDONLY | os.O_NONBLOCK))       # lets the writer go
    assert names == ["pipe.txt"] and "not a regular file" in diff and "piped" not in diff
    assert review_seen.not_whole(diff, 100_000) == ["pipe.txt"]
