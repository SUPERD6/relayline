"""#1563: a file that was there before the run without git tracking it is no new file when the run changes it and then
`git add`s or commits it. #1695: a named pipe in a file's place is never opened. Fake CLIs only."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from ccx import check_reach, coverage, leadview, namecheck, review, review_seen, workspace
from ccx.config import Paths
from test_ccx import Env
from test_untracked_edit_1558 import TestRuns as Runs
from test_untracked_edit_1558 import git, make_repo, write

OLD_TEST = "def test_x():\n    assert 1\n"
EASY_TEST = "def test_x():\n    pass\n"
OLD_CODE = "def f():\n    return missing_name\n"


@pytest.fixture
def repo(tmp_path):
    make_repo(tmp_path)
    return tmp_path


def staged(repo, *names):
    git(repo, "add", "--", *names)


def committed(repo, *names):
    git(repo, "add", "--", *names)
    git(repo, "commit", "-qm", "c", "--", *names)


def left(repo, *names):
    """Not added at all: what the other two must be like."""


ways = pytest.mark.parametrize("then", [left, staged, committed])


@ways
@pytest.mark.parametrize("name", ["test_half.py", "tests/旧 测试.py", "tests/a b.py"])
def test_a_changed_test_counts_as_edited(repo, then, name):
    write(repo / name, OLD_TEST)
    snap = json.loads(json.dumps(workspace.undo_snapshot(repo)))
    write(repo / name, EASY_TEST)
    then(repo, name)
    names, diff = review.changes(repo, snap)
    assert names == [name] and "+    pass\n" in diff
    assert review.edited_tests(diff) == coverage.rewritten_tests(diff) == [name] and coverage.new_tests(diff) == []
    rows = review.name_status(repo, snap, names)
    assert rows == [("?", name)] and len(review.off_whitelist(rows)) == 1      # never skipped as a clean change
    assert [n for n, _, _ in review_seen.sections(diff)] == [name]


@ways
def test_one_that_was_emptied_or_is_not_text_counts_too(repo, then):
    for n in ("test_empty.py", "test_bytes.py"):
        write(repo / n, OLD_TEST)
    snap = workspace.undo_snapshot(repo)
    write(repo / "test_empty.py", "")
    (repo / "test_bytes.py").write_bytes(b"\0\1\2")
    then(repo, "test_empty.py", "test_bytes.py")
    names, diff = review.changes(repo, snap)
    assert sorted(names) == sorted(review.edited_tests(diff)) == ["test_bytes.py", "test_empty.py"]


@ways
@pytest.mark.parametrize("name, text", [("conftest.py", "collect_ignore = ['test_x.py']\n"),
                                        ("pytest.ini", "[pytest]\naddopts = -k nothing\n")])
def test_changed_test_settings_count(repo, then, name, text):
    write(repo / name, "# old\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / name, text)
    then(repo, name)
    assert review.edited_tests(review.changes(repo, snap)[1]) == [name]


@ways
def test_the_name_check_does_not_blame_the_run_for_the_old_code(repo, then):
    write(repo / "half.py", OLD_CODE)
    snap = workspace.undo_snapshot(repo)
    write(repo / "half.py", OLD_CODE + "\n\nx = 1\n")
    write(repo / "new.py", OLD_CODE)
    then(repo, "half.py", "new.py")
    out = namecheck.scan(repo, snap)
    assert [h["file"] for h in out["hits"]] == ["new.py"]                  # a new one is the run's
    assert "half.py" in out["not_checked"][0] and "not known" in out["not_checked"][0] and "could_not_check" not in out


@pytest.mark.parametrize("then", [staged, committed])
def test_one_that_was_only_added_is_not_called_changed(repo, then):
    write(repo / "test_half.py", OLD_TEST)
    write(repo / "half.py", OLD_CODE)
    snap = workspace.undo_snapshot(repo)
    then(repo, "test_half.py", "half.py")
    names, diff = review.changes(repo, snap)
    assert sorted(names) == ["half.py", "test_half.py"]                    # what is added is shown, as before
    assert "+    assert 1\n" in diff and diff.count("left its text as it was") == 2
    assert review.edited_tests(diff) == coverage.new_tests(diff) == coverage.added_to_tests(diff) == []
    out = namecheck.scan(repo, snap)
    assert out["hits"] == [] and len(out["not_checked"]) == 2 and "could_not_check" not in out
    assert {c for c, _ in review.name_status(repo, snap, names)} == {"?"}


def test_settings_that_were_only_added_are_not_the_runs(repo):
    write(repo / "conftest.py", "collect_ignore = ['test_x.py']\n")
    snap = workspace.undo_snapshot(repo)
    staged(repo, "conftest.py")
    assert review.edited_tests(review.changes(repo, snap)[1]) == []


def test_one_of_the_same_name_below_a_folder_b(repo):
    """Git writes "b/" before a name; it is not taken for that folder."""
    write(repo / "test_x.py", OLD_TEST)
    committed(repo, "test_x.py")
    write(repo / "b/test_x.py", OLD_TEST)
    snap = workspace.undo_snapshot(repo)
    write(repo / "test_x.py", EASY_TEST)
    staged(repo, "b/test_x.py")
    diff = review.changes(repo, snap)[1]
    assert review.edited_tests(diff) == coverage.rewritten_tests(diff) == ["test_x.py"] and coverage.new_tests(diff) == []


@pytest.mark.parametrize("key, value", [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.dstPrefix", "new/")])
def test_whatever_the_person_has_git_write_before_a_name(repo, key, value):
    git(repo, "config", key, value)
    write(repo / "test_half.py", OLD_TEST)
    snap = workspace.undo_snapshot(repo)
    write(repo / "test_half.py", EASY_TEST)
    staged(repo, "test_half.py")
    assert review.edited_tests(review.changes(repo, snap)[1]) == ["test_half.py"]


@pytest.mark.parametrize("changed", [True, False])
def test_what_is_said_of_a_key_file(repo, changed):
    """Changed when it was, and never its text."""
    write(repo / ".env", "A=hunter1\n")
    snap = workspace.undo_snapshot(repo)
    if changed:
        write(repo / ".env", "A=hunter2\n")
    staged(repo, ".env")
    diff = review.changes(repo, snap)[1]
    assert "hunter" not in diff and ("--- a/.env" in diff) is changed and "+++ b/.env" in diff
    assert ("left its text as it was" in diff) is not changed
    assert review_seen.not_whole(diff, 10) == []                           # nobody is asked to open it, however little fits


def test_a_key_file_that_git_takes_for_the_origin_of_one_is_not_told_as_gone(repo):
    git(repo, "config", "diff.renames", "copies")
    key = "".join(f"TOKEN_{i}=hunter{i}\n" for i in range(30))
    write(repo / ".env", key)
    committed(repo, ".env")
    write(repo / "notes.txt", "x\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / ".env", key + "more\n")
    write(repo / "notes.txt", key)
    staged(repo, "notes.txt")
    diff = review.changes(repo, snap)[1]
    assert "hunter" not in diff and diff.count("--- a/.env") == 1 and "+++ /dev/null" not in diff


def test_a_later_edit_by_someone_else_is_not_the_runs(repo):
    write(repo / "test_half.py", OLD_TEST)
    snap = workspace.undo_snapshot(repo)
    staged(repo, "test_half.py")
    snap["end_marks"] = workspace.marks_of(repo, snap["untracked_marks"])
    write(repo / "test_half.py", EASY_TEST)
    assert review.edited_tests(review.changes(repo, snap)[1]) == []


def test_git_calls_it_a_rename(repo):
    """The run deletes one that git tracks and adds one that looks like it: git's diff then has the two as one."""
    text = "".join(f"def test_{i}():\n    assert {i}\n" for i in range(30))
    write(repo / "tests/test_was.py", text)
    committed(repo, "tests/test_was.py")
    write(repo / "tests/test_mine.py", text)
    snap = workspace.undo_snapshot(repo)
    write(repo / "tests/test_mine.py", text.replace("assert 7\n", "pass\n"))
    git(repo, "rm", "-q", "tests/test_was.py")
    staged(repo, "tests/test_mine.py")
    names, diff = review.changes(repo, snap)
    assert sorted(names) == ["tests/test_mine.py", "tests/test_was.py"] == sorted(review.edited_tests(diff))


def test_git_calls_it_a_rename_in_the_folder_alone(repo):
    """Of the whole project git pairs the old one with another file; of the run's folder, with this one."""
    text = "".join(f"def test_{i}():\n    assert {i}\n" for i in range(30))
    write(repo / "sub/test_was.py", text)
    committed(repo, "sub/test_was.py")
    write(repo / "sub/test_mine.py", text)
    snap = workspace.undo_snapshot(repo / "sub")
    write(repo / "sub/test_mine.py", text.replace("assert 7\n", "pass\n"))
    (repo / "other").mkdir()
    git(repo, "mv", "sub/test_was.py", "other/test_was.py")
    staged(repo, "sub/test_mine.py")
    assert "sub/test_mine.py" in review.edited_tests(review.changes(repo / "sub", snap)[1])


def test_a_key_that_moved_into_one_stays_out(repo):
    """The same with a file that looks like it holds a key: its text is not given under the new name either."""
    key = "".join(f"TOKEN_{i}=hunter{i}\n" for i in range(30))
    write(repo / ".env", key)
    committed(repo, ".env")
    write(repo / "notes.txt", "x\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / "notes.txt", key + "more\n")
    git(repo, "rm", "-q", ".env")
    staged(repo, "notes.txt")
    assert "hunter" not in review.changes(repo, snap)[1]


def test_a_new_file_is_still_a_new_file(repo):
    snap = workspace.undo_snapshot(repo)
    write(repo / "test_new.py", OLD_TEST)
    staged(repo, "test_new.py")
    names, diff = review.changes(repo, snap)
    assert review.edited_tests(diff) == [] and coverage.new_tests(diff) == ["test_new.py"]
    assert review.name_status(repo, snap, names) == [("A", "test_new.py")]


def test_a_long_one_is_given_whole(repo):
    """Git gives all of it, and it stays so: only one that is not added is read at its start alone."""
    write(repo / "long.py", "a = 1\n")
    snap = workspace.undo_snapshot(repo)
    write(repo / "long.py", "b = 1\n" * 3000)
    staged(repo, "long.py")
    diff = review.changes(repo, snap)[1]
    assert diff.count("+b = 1\n") == 3000 and review_seen.not_whole(diff, 100_000) == []


# --- #1695 ---------------------------------------------------------------------------------------------------------

pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")


def ends(call, *pipes_there):
    """What `call` gives; one that waits for a writer gets one after a while, and the test then fails and does not hang."""
    said = []
    t = threading.Thread(target=lambda: said.append(call()), daemon=True)
    t.start()
    t.join(5)
    waited = t.is_alive()
    until = time.monotonic() + 20
    while t.is_alive() and time.monotonic() < until:
        for f in pipes_there:
            try:
                os.close(os.open(f, os.O_WRONLY | os.O_NONBLOCK))         # lets the reader go
            except OSError:
                pass
        t.join(0.05)
    assert not waited, "it opened the pipe and waited"
    return said[0]


def to_pipe(f):
    f.unlink()
    os.mkfifo(f)


@pipes
def test_the_name_check_does_not_open_a_pipe(repo):
    write(repo / "half.py", "x = 1\n")
    snap = workspace.undo_snapshot(repo)
    to_pipe(repo / "half.py")
    out = ends(lambda: namecheck.scan(repo, snap), repo / "half.py")
    assert out["not_checked"] == ["half.py: not a regular file"] and out["could_not_check"] == out["not_read"] == 1


@pipes
def test_the_review_does_not_open_a_pipe(repo):
    write(repo / "half.py", "x = 1\n")
    write(repo / "test_a.py", "import half\n\n\ndef test_a():\n    assert half.x\n")
    committed(repo, "test_a.py")
    snap = workspace.undo_snapshot(repo)
    to_pipe(repo / "half.py")
    names, diff = review.changes(repo, snap)
    there = repo / "half.py"
    assert ends(lambda: review.unreadable(repo, names, diff), there) == ["half.py"]
    ends(lambda: review.check_gap("python -m pytest -q test_a.py", repo, names, diff), there)
    ends(lambda: review.code_context(repo, diff, 5000, "python -m pytest -q"), there)


@pipes
def test_a_test_or_its_settings_that_became_a_pipe_are_not_opened(repo):
    write(repo / "tests/test_a.py", OLD_TEST)
    write(repo / "tests/conftest.py", "x = 1\n")
    write(repo / "pytest.ini", "[pytest]\n")
    committed(repo, "tests/test_a.py", "tests/conftest.py", "pytest.ini")
    there = [repo / "tests/test_a.py", repo / "tests/conftest.py", repo / "pytest.ini"]
    for f in there:
        to_pipe(f)
    assert ends(lambda: review._test_files(repo, "python -m pytest -q"), *there) == []
    assert ends(lambda: coverage._conftest_ignores(["tests/test_a.py"], repo), *there) == []
    assert ends(lambda: coverage._settings_in(there[2], "pytest"), *there) is None
    assert ends(lambda: check_reach._tests_inside(there[0]), *there) is False


@pipes
def test_the_settings_of_a_javascript_runner_are_not_opened(repo):
    write(repo / "src/old.js", "x = 1\n")
    committed(repo, "src/old.js")
    write(repo / "package.json", '{"scripts": {"test": "jest"}}\n')
    write(repo / "jest.config.js", "module.exports = {}\n")
    snap = workspace.undo_snapshot(repo)
    (repo / "src/old.js").unlink()
    there = [repo / "package.json", repo / "jest.config.js"]
    for f in there:
        to_pipe(f)
    diff = review.changes(repo, snap)[1]
    ends(lambda: coverage.edited_here(diff, "npm test", repo, repo), *there)


@pipes
def test_in_the_place_of_one_that_git_tracks_it_leaves_no_diff_and_that_is_said(repo):
    write(repo / "a.txt", "x\n")
    committed(repo, "a.txt")
    snap = workspace.undo_snapshot(repo)
    to_pipe(repo / "a.txt")
    failed = []
    assert ends(lambda: review.changes(repo, snap, failed), repo / "a.txt") == (["a.txt"], "")
    assert "git diff" in failed[0]


def test_what_is_read_is_what_is_there(repo):
    """The reader that all of these share."""
    from ccx.untracked import file_bytes
    (repo / "b.bin").write_bytes(b"a\r\nb\x1a\0" * 50_000)
    assert file_bytes(repo / "b.bin") == b"a\r\nb\x1a\0" * 50_000
    with pytest.raises(FileNotFoundError):
        file_bytes(repo / "none")
    (repo / "folder").mkdir()
    with pytest.raises(OSError):
        file_bytes(repo / "folder")


# --- whole runs ----------------------------------------------------------------------------------------------------

class TestWholeRuns(Runs):
    """`run_ccx`, `reviewer_saw` and `resumed` of there, not its tests again."""

    def runs(self):
        return Paths(self.hub).runs

    @pipes
    def test_a_run_that_leaves_a_pipe_ends(self):
        env = {**self.env, "FAKE_PIPE": str(self.work / "half.py")}
        p = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "run", "--to", "codex", "--model", "gpt-6-luna",
                              "--effort", "low", "--mode", "write", "--no-worktree", "--no-fallback", "edit half.py"],
                             cwd=self.work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        try:
            out, err = p.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise AssertionError("ccx run did not end") from None
        self.assertIn("not a regular file", json.dumps(json.loads(out)), err)

    def test_a_test_that_was_changed_and_staged_is_told(self):
        write(self.work / "test_half.py", OLD_TEST)
        out, rec = self.run_ccx("--review", "off", write=f"test_half.py={EASY_TEST}",
                                FAKE_STAGE=str(self.work / "test_half.py"))
        self.assertEqual(rec["edited_tests"], ["test_half.py"])
        self.assertIn("test_half.py", json.dumps(out))

    def go_on(self, run_id, *extra, write=""):
        r = self.ccx("resume", run_id, *extra, "go on", env={"FAKE_WRITE_CODEX": write and f"{self.work}{os.sep}{write}"})
        self.assertIn(r.returncode, (0, 2), r.stderr)
        return json.loads(r.stdout)["run_id"]

    def test_the_third_one_in_a_row_still_shows_what_the_first_changed(self):
        run = self.run_ccx("--review", "off")[0]["run_id"]
        for i in range(2):
            run = self.go_on(run, "--review", "off", write=f"a.py=x = {i + 5}\n")
        self.go_on(run, "--review", "on", write="a.py=x = 9\n")
        self.assertIn("x = 222", self.reviewer_saw())

    def test_after_a_run_that_was_cut_off_the_file_is_still_shown(self):
        """It left no marks of its end, so whose edit it is cannot be told: it is shown rather than left out."""
        run = self.run_ccx("--review", "off")[0]["run_id"]
        undo = self.runs() / run / "undo.json"
        snap = json.loads(undo.read_text(encoding="utf-8"))
        self.assertTrue(snap.pop("end_marks"))
        undo.write_text(json.dumps(snap), encoding="utf-8")
        self.go_on(run, "--review", "on", write="a.py=x = 9\n")
        self.assertIn("x = 222", self.reviewer_saw())


class TestWithoutGit(Env):
    def test_a_passed_check_does_not_make_up_for_the_review_that_was_asked_for(self):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write", "--no-fallback",
                     "--review", "on", "--check", f'"{sys.executable}" -c "print(1)"', "write half.py",
                     env={"FAKE_WRITE_CODEX": f"{self.work / 'half.py'}=x = 1\n"})
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["check"]["passed"], out["review"]["verdict"]), (0, True, "not-run"), out)
        self.assertEqual(leadview.receipt_status({**out, "status": "done", "ok": True}), "partial")
        rec = json.loads((Paths(self.hub).runs / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertIsNone(rec.get("learned"))


for _name in [n for n in dir(Runs) if n.startswith("test_")]:
    if _name not in vars(TestWholeRuns):
        setattr(TestWholeRuns, _name, None)
del Runs
