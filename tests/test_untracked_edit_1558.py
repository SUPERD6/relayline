"""A write run that changes a file git does not track yet has changed something: it is counted, and a review that was
asked for runs or says why it did not (#1558). Fake CLIs only."""
import json
import os
import subprocess

import pytest

from ccx import coverage, review, workspace
from ccx.config import Paths
from test_ccx import Env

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
    f.parent.mkdir(exist_ok=True)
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
    monkeypatch.setattr(workspace, "MARK_HASH_BYTES", 4)
    monkeypatch.setattr(workspace, "MARKS_MAX", 2)
    for n in ("a1", "a2", "a3", "a4"):
        write(repo / n, "123456\n")
        os.utime(repo / n, (1000, 1000))
    snap = workspace.undo_snapshot(repo)
    assert [type(m) for m in snap["untracked_marks"].values()] == [list, list]          # a3, a4: only the time
    assert workspace.untracked_changed(snap) == {}
    write(repo / "a1", "12345678\n")
    write(repo / "a3", "654321\n")
    os.utime(repo / "a3", (snap["taken"] + 5, snap["taken"] + 5))
    (repo / "a4").unlink()
    assert workspace.untracked_changed(snap) == {"a1": "changed", "a3": "changed", "a4": "gone"}


def test_the_total_that_is_read_has_a_limit(repo, monkeypatch):
    monkeypatch.setattr(workspace, "MARK_HASH_TOTAL", 10)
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
