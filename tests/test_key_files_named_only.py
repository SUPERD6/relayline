"""A file that looks like it holds a key is named in a diff, not shown; what looks like a key is taken out of what ccx
keeps of a check, of the page it writes to a file and of what a repository's settings start. Git in temp folders, made-up
keys, no CLI but the fake ones."""
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402
from test_ui import put_run  # noqa: E402

from ccx import changed, latereview, pipeline, repofiles, review, review_seen, testrules, ui  # noqa: E402
from ccx.check_baseline import LOG_BYTES, failed_cases  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.transcript import redact, without_keys  # noqa: E402
from ccx.workspace import chain_snapshot, fix_delta, full_tree, run_check, tree_state, undo_snapshot, write_end_tree  # noqa: E402

BODY = "Ab3dEf6hIj9kLmNoPqRsTuVwXyZ0123456789abcdEFGH"
KEY = "sk-" + BODY


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=folder, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def put(folder, name, text):
    f = Path(folder) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8", newline="")


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    git(d, "init", "-q")
    put(d, "a.py", "x = 1\n")
    put(d, "had.env", "A=OLDVALUE1\nB=2\nC=3\nD=4\n")
    put(d, "gone.pem", "OLDVALUE2\n")
    put(d, "moved.key", "".join(f"OLDVALUE3 {i}\n" for i in range(30)))
    git(d, "add", "-A")
    git(d, "commit", "-qm", "start")
    put(d, "loose.env", "OLDVALUE4\n")                      # there before the run, git does not have it
    put(d, "loose2.env", "OLDVALUE5\n")
    return d


def work(d):
    """What a run does here."""
    put(d, "a.py", "x = 2\n")
    put(d, "had.env", "A=NEWVALUE1\nB=2\nC=3\nD=4\n")
    (d / "gone.pem").unlink()
    git(d, "mv", "moved.key", "notes.txt")
    put(d, "sub dir/n\u00e9w.env", "NEWVALUE2\n")
    put(d, "plain.txt", "seen as ever\n")
    put(d, "loose.env", "NEWVALUE3\n")
    (d / "loose2.env").unlink()


NOTED = [("a/had.env", "b/had.env"), ("a/gone.pem", "/dev/null"), ("a/moved.key", "b/notes.txt"), ("/dev/null", "b/sub dir/n\u00e9w.env"),
         ("a/loose.env", "b/loose.env"), ("a/loose2.env", "/dev/null")]


def noted(diff, old, new):
    return f"\n--- {old}\n+++ {new}\n\\ {changed.KEY_FILE}" in diff


def test_a_diff_names_them_and_shows_the_rest(repo):
    snap = undo_snapshot(repo)
    work(repo)
    names, diff = changed.changes(repo, snap, failed := [])
    assert not failed and "VALUE" not in diff, diff
    assert all(noted(diff, *x) for x in NOTED) and diff.count(changed.KEY_FILE) == len(NOTED), diff
    assert "+x = 2" in diff and "+seen as ever" in diff
    assert sorted(names) == sorted(["a.py", "had.env", "gone.pem", "notes.txt", "sub dir/n\u00e9w.env", "plain.txt", "loose.env", "loose2.env"])
    assert changed.changes(repo, snap, names_only=True) == (names, "")
    # and no reviewer is asked to open one, however little of the diff it is given
    for limit, focus in ((1, None), (len(diff) - 1, None), (1, {"delta": "", "issues": []})):
        assert set(review_seen.not_whole(diff, limit, focus)) <= {"a.py", "plain.txt"}, (limit, focus)
    assert set(review_seen.not_whole(diff, 1)) == {"a.py", "plain.txt"}


def test_no_text_when_git_cannot_say_which_files_changed(repo, monkeypatch):
    snap, real = undo_snapshot(repo), subprocess.run
    work(repo)
    monkeypatch.setattr(changed.subprocess, "run", lambda argv, *a, **k: subprocess.CompletedProcess(argv, 128, b"", b"fatal: no")
                        if "--raw" in argv else real(argv, *a, **k))
    diff = changed.changes(repo, snap, failed := [])[1]
    assert "VALUE" not in diff and "+x = 2" not in diff and failed == ["git diff: fatal: no"]


def test_from_a_folder_the_tracked_ones_of_the_whole_repository_and_only_its_own_new_ones(repo):
    snap = undo_snapshot(repo)
    work(repo)
    diff = changed.changes(repo / "sub dir", snap)[1]
    assert noted(diff, "/dev/null", "b/sub dir/n\u00e9w.env") and noted(diff, "a/had.env", "b/had.env"), diff
    assert "new.pem" not in diff and "VALUE" not in diff, diff


def test_the_whole_name_whatever_the_persons_git_shows(repo):
    git(repo, "config", "diff.relative", "true")
    put(repo, "sub/had.env", "OLDVALUE\n")
    put(repo, "sub/b.py", "y = 1\n")
    git(repo, "add", "sub")
    git(repo, "commit", "-qm", "more")
    snap, before = undo_snapshot(repo), full_tree(repo)
    put(repo, "sub/had.env", "NEWVALUE\n")
    put(repo, "sub/b.py", "y = 2\n")
    names, diff = changed.changes(repo / "sub", snap)
    assert "sub/had.env" in names and "sub/b.py" in names
    for d in (diff, pipeline._tree_diff(repo / "sub", before, full_tree(repo))):
        assert "VALUE" not in d and "+y = 2" in d and noted(d, "a/sub/had.env", "b/sub/had.env"), d


@pytest.mark.parametrize("told", [False, True])
def test_one_that_was_only_moved(repo, told):
    """By hand, or with a git that is set not to look for that."""
    git(repo, "config", "diff.renames", "false")
    snap = undo_snapshot(repo)
    os.rename(repo / "moved.key", repo / "notes.txt")
    put(repo, "other.txt", "seen as ever\n")
    if told:
        git(repo, "add", "-A", "notes.txt", "moved.key", "other.txt")
    names, diff = changed.changes(repo, snap)
    assert "VALUE" not in diff and "+seen as ever" in diff, diff
    assert noted(diff, "a/moved.key", "/dev/null") and noted(diff, "/dev/null", "b/notes.txt"), diff
    assert {"moved.key", "notes.txt", "other.txt"} == set(names)


def test_one_that_git_never_had_was_moved(repo, tmp_path):
    p, snap = Paths(tmp_path / "hub"), undo_snapshot(repo)
    put_run(tmp_path / "hub", "r1", repo)
    (p.runs / "r1" / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    before = full_tree(repo)
    os.rename(repo / "loose.env", repo / "notes.txt")
    os.replace(repo / "loose2.env", repo / "a.py")                    # over a file that was there
    put(repo, "other.txt", "seen as ever\n")
    write_end_tree(p.runs / "r1", repo)
    for diff in (changed.changes(repo, snap)[1], ui.judge(p, "r1")["diff"], pipeline._tree_diff(repo, before, full_tree(repo))):
        assert "VALUE" not in diff and "+seen as ever" in diff, diff
        assert "+++ b/notes.txt" in diff and noted(diff, "a/a.py", "b/a.py"), diff


@pytest.mark.parametrize("ended", [True, False])
def test_one_that_was_written_into_between_two_runs_that_go_together(repo, tmp_path, ended):
    p, first = Paths(tmp_path / "hub"), undo_snapshot(repo)
    rec = put_run(tmp_path / "hub", "r1", repo)
    put(repo, "new.env", "NEWVALUE1\n")
    if ended:
        first["after"] = tree_state(repo)
    (p.runs / "r1" / "undo.json").write_text(json.dumps(first), encoding="utf-8")
    put(repo, "loose.env", "NEWVALUE2\n")                             # by the person
    snap = chain_snapshot(p, rec, repo, "r1")
    assert snap["chain_from"] == "r1"
    for old, new in (("new.env", "one.txt"), ("loose.env", "two.txt"), ("loose2.env", "three.txt")):
        os.rename(repo / old, repo / new)
    diff = changed.changes(repo, snap)[1]
    assert "VALUE" not in diff and all(noted(diff, "/dev/null", f"b/{n}.txt") for n in ("one", "two", "three")), diff


def test_a_copy_in_the_diffs_between_two_trees(repo, tmp_path):
    p, before = Paths(tmp_path / "hub"), full_tree(repo)
    (p.runs / "r1").mkdir(parents=True)
    write_end_tree(p.runs / "r1", repo)
    shutil.copy(repo / "loose.env", repo / "one.txt")
    shutil.copy(repo / "had.env", repo / "two.txt")
    put(repo, "a.py", "x = 2\n")
    for diff in (fix_delta(p, "r1", repo), pipeline._tree_diff(repo, before, full_tree(repo))):
        assert "VALUE" not in diff and "+x = 2" in diff, diff
        assert noted(diff, "/dev/null", "b/one.txt") and noted(diff, "/dev/null", "b/two.txt"), diff


def test_a_copy_and_a_record_that_is_not_as_it_should_be(repo):
    snap = undo_snapshot(repo)
    shutil.copy(repo / "loose.env", repo / "notes.txt")
    assert noted(changed.changes(repo, snap)[1], "/dev/null", "b/notes.txt")
    for odd in ("x", {"loose.env": 1}, [None, 3, ["x"]]):
        assert "+OLDVALUE4" in changed.changes(repo, {**snap, "key_blobs": odd})[1]


def test_one_moved_into_the_folder_of_ccx(repo):
    snap = undo_snapshot(repo)
    put(repo, ".ccx/x.txt", "x\n")
    git(repo, "mv", "moved.key", ".ccx/moved.key")
    put(repo, "a.py", "x = 2\n")
    diff = changed.changes(repo, snap)[1]
    assert "VALUE" not in diff and "+x = 2" in diff and noted(diff, "a/moved.key", "b/.ccx/moved.key"), diff


def test_an_empty_one_makes_no_other_empty_file_a_key(repo):
    put(repo, "loose.env", "")
    put(repo, "had.env", "")
    git(repo, "commit", "-qam", "more")
    snap = undo_snapshot(repo)
    (repo / "loose.env").unlink()
    put(repo, "had.env", "A=1\n")
    put(repo, "pkg/__init__.py", "")
    diff = changed.changes(repo, snap)[1]
    assert "\n--- /dev/null\n+++ b/pkg/__init__.py\n" in diff and not noted(diff, "/dev/null", "b/pkg/__init__.py"), diff


def test_a_folder_in_the_place_of_one(repo, tmp_path):
    put(repo, "token", "OLDVALUE\n")
    git(repo, "add", "token")
    git(repo, "commit", "-qm", "more")
    p, before = Paths(tmp_path / "hub"), full_tree(repo)
    (p.runs / "r1").mkdir(parents=True)
    write_end_tree(p.runs / "r1", repo)
    (repo / "token").unlink()
    put(repo, "token/x.py", "x = 1\n")
    for diff in (fix_delta(p, "r1", repo), pipeline._tree_diff(repo, before, full_tree(repo))):
        assert "VALUE" not in diff and noted(diff, "a/token", "/dev/null") and noted(diff, "/dev/null", "b/token/x.py"), diff


def test_its_lines_still_count_for_whether_to_review(repo):
    put(repo, "had.env", "".join(f"A{i}=OLDVALUE\n" for i in range(20)))
    git(repo, "commit", "-qam", "more")
    snap = undo_snapshot(repo)
    put(repo, "had.env", "".join(f"A{i}=NEWVALUE\n" for i in range(20)))
    put(repo, "new.env", "".join(f"B{i}=NEWVALUE\n" for i in range(15)))
    put(repo, ".gitattributes", "*.env -diff\n")               # the run's own: a diff does not go by it
    put(repo, "a.py", "x = 2\n")
    names, diff = changed.changes(repo, snap)
    assert "VALUE" not in diff and review.code_lines(diff) == review.changed_lines(diff) == 40 + 15 + 1 + 2, diff
    assert "(40 lines changed)" in diff and review.reason("auto", None, {}, names, names, review.code_lines(diff)) == "58 changed code lines"
    assert set(review.unreadable(repo, names, diff)) == {"had.env", "new.env"}          # so never skipped as a clean change


def test_what_the_page_shows_and_hands_to_a_reviewer(repo, tmp_path):
    p, snap = Paths(tmp_path / "hub"), undo_snapshot(repo)
    put_run(tmp_path / "hub", "r1", repo)
    (p.runs / "r1" / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    work(repo)
    write_end_tree(p.runs / "r1", repo)
    got = ui.judge(p, "r1")
    assert "VALUE" not in got["diff"] and "+x = 2" in got["diff"], got
    assert noted(got["diff"], "a/had.env", "b/had.env") and noted(got["diff"], "/dev/null", "b/sub dir/n\u00e9w.env"), got


def test_the_brief_still_says_so_when_the_diff_is_cut(repo):
    snap = undo_snapshot(repo)
    put(repo, "had.env", "A=NEWVALUE1\n")
    put(repo, "a.py", "".join(f"x{i} = {i}\n" for i in range(4000)))
    brief = review.brief("r1", "task", "done", changed.changes(repo, snap)[1], 3000)
    assert "+++ b/had.env" in brief and changed.KEY_FILE in brief and "cut to 3000" in brief


def test_a_changed_one_among_the_tests_still_counts_as_an_edited_test(repo):
    put(repo, "tests/server.pem", "OLDVALUE\n")
    git(repo, "add", "tests")
    git(repo, "commit", "-qm", "more")
    put(repo, "tests/loose.pem", "OLDVALUE\n")               # git does not have it: nothing says it is a test
    snap = undo_snapshot(repo)
    put(repo, "tests/server.pem", "NEWVALUE\n")
    put(repo, "tests/loose.pem", "NEWVALUE\n")
    put(repo, "tests/new.pem", "NEWVALUE\n")
    diff = changed.changes(repo, snap)[1]
    assert "VALUE" not in diff and testrules.edited_tests(diff) == ["tests/server.pem"], diff


@pytest.mark.skipif(os.name == "nt" or sys.platform == "darwin", reason="names that are not UTF-8 are for Linux")
def test_a_name_that_is_not_utf8(repo):
    name = os.fsdecode(b"caf\xe9.env")
    put(repo, name, "OLDVALUE\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "more")
    snap = undo_snapshot(repo)
    put(repo, name, "NEWVALUE\n")
    diff = changed.changes(repo, snap)[1]
    assert "VALUE" not in diff and noted(diff, "a/caf\ufffd.env", "b/caf\ufffd.env"), diff


def test_the_other_diffs_that_are_handed_on(repo, tmp_path):
    from ccx import latereview
    p = Paths(tmp_path / "hub")
    (p.runs / "r1").mkdir(parents=True)
    write_end_tree(p.runs / "r1", repo)
    before = full_tree(repo)
    work(repo)
    after = full_tree(repo)
    late = object.__new__(latereview._Copy)
    late.top, late.snap = repo, {}
    for diff in (fix_delta(p, "r1", repo), late.change(before, after)[1], pipeline._tree_diff(repo, before, after)):
        assert "VALUE" not in diff and "+x = 2" in diff, diff
        assert all(noted(diff, *x) for x in NOTED), diff
    late.snap = {"key_blobs": [git(repo, "hash-object", "a.py").strip()]}
    assert noted(late.change(before, after)[1], "a/a.py", "b/a.py")
    by_hand = pipeline._tree_diff(repo, before, after, ["had.env"])           # the person's own edit: named elsewhere
    assert "had.env" not in by_hand and noted(by_hand, "a/gone.pem", "/dev/null")


class TestTheReviewer(Env):
    def test_is_told_that_it_changed(self):
        git(self.work, "init", "-q")
        put(self.work, "a.py", "x = 1\n")
        put(self.work, "c.py", f"print('login', '{KEY}')\nprint('password=hunter2x')\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "start")
        r = self.ccx("run", "--to", "codex", "--mode", "write", "--no-fallback", "--review", "on", "--check", f'"{sys.executable}" c.py', "change x to 2",
                     env={"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n;{self.work / 'new.env'}=NEWVALUE\n", "FAKE_REVIEW": "pass"})
        self.assertEqual(r.returncode, 0, r.stderr)
        said, = [c["prompt"] for c in self.calls() if "[ccx review" in c["prompt"]]
        self.assertTrue(noted(said, "/dev/null", "b/new.env"), said)
        self.assertIn("+x = 2", said)
        kept = "".join(f.read_text(encoding="utf-8", errors="replace") for f in (self.hub / "ccx").rglob("*") if f.is_file())
        self.assertNotIn(BODY, kept)
        self.assertNotIn("NEWVALUE", kept)


@pytest.mark.parametrize("more", [
    {"static": review._left_note({"files": ["tests/.env"]})}, {"static": review._before_note(["tests/.env"])},
    {"static": latereview.HIDDEN_NOTE.format(names="`tests/.env`")},
    {"focus": {"issues": ["x"], "delta": "+y"}, "max_chars": 600}, {"rubric": False}])
def test_every_reviewer_is_asked_to_leave_such_a_file_closed(more):
    """Several places name files to open that the diff does not show, some with only a number for the rest."""
    said = review.brief("r1", "Set x to 2.", "done", "+x = 2\n" * 99, **{"max_chars": 9000, **more})
    asked = said.index("do not open one that by its name or folder may hold a key or a password")
    assert max(said.rfind("pen those"), said.rfind("open it"), said.rfind("open the files")) < asked       # the last word on it
    assert "`tests/.env`" in said or "static" not in more           # it is still named


def test_what_a_reviewer_is_told_of_the_check():
    said = review.brief("r1", "task", f"used {KEY}", "+x", 100, {"cmd": "try --key hunter2x", "exit": 1, "passed": False,
                                                                 "tail": f"login {KEY}\npassword=hunter2x\nlast line"})
    assert BODY not in said and "hunter2x" not in said and "used [redacted]" in said and "login [redacted]" in said and "last line" in said


# --- what a check printed -------------------------------------------------------------------------------------------

def check(tmp_path, code):
    put(tmp_path, "c.py", code)
    return run_check(f'"{sys.executable}" c.py', tmp_path, log_dir=tmp_path)


def test_a_check_keeps_no_key_and_everything_else(tmp_path):
    out = check(tmp_path, f"import sys\nprint('commit {'ab12' * 10}')\nprint('assert token == expected_value')\n"
                          f"print('key {KEY}')\nprint('the end')\nsys.exit(1)\n")
    assert out["passed"] is False and "key [redacted]" in out["tail"] and BODY not in json.dumps(out)
    assert "ab12" * 10 in out["tail"] and "token == expected_value" in out["tail"] and out["tail"].rstrip().endswith("the end")
    kept = Path(out["stdout_path"]).read_text(encoding="utf-8")
    assert BODY not in kept and "key [redacted]" in kept and out["stdout_truncated"] is False


def test_the_other_places_that_keep_what_was_printed(tmp_path, monkeypatch):
    from ccx import walk
    monkeypatch.setenv("CCX_CHECK_ARTIFACTS", str(tmp_path / "kept"))
    check(tmp_path, f"print('key {KEY}')\n")
    said, = (tmp_path / "kept").glob("check-*/stdout.log")
    assert said.read_text(encoding="utf-8").strip() == "key [redacted]"
    page = walk._Page(f'"{sys.executable}" c.py', tmp_path, dict(os.environ), tmp_path)
    page.thread.join(60)
    assert page.log.read_text(encoding="utf-8").strip() == "key [redacted]"
    page = walk._Page(f"\"{sys.executable}\" -c \"print('{KEY}' + 'y' * {walk.FILE_BYTES - 20})\"", tmp_path, dict(os.environ), tmp_path)
    page.thread.join(60)
    assert BODY[-8:] not in page.log.read_text(encoding="utf-8")


def grows_with_its_length(reading):
    """Four times as long takes about four times the time; sixteen times would be a reading that goes back over what it read. In
    time of this process: a clock on the wall also counts what else the machine does."""
    def spent(n):
        work = reading(n)
        began = time.process_time()
        work()
        return time.process_time() - began
    spent(1)            # the patterns are made the first time
    few, many = spent(250), spent(1000)
    return many < 9 * few + 0.2


def test_a_long_line_is_read_quickly():
    assert grows_with_its_length(lambda n: lambda: without_keys("rt_" * 80 * n))


def test_a_key_that_the_cut_would_go_through(tmp_path):
    out = check(tmp_path, f"print('{KEY}' + 'y' * 780)\nprint('z')\n")                       # 800 characters are kept
    assert BODY[-8:] not in out["tail"], out["tail"]
    out = check(tmp_path, f"print('w ' * {LOG_BYTES // 2 - 10} + '{KEY}' + ' v' * 999)\n")
    assert BODY[:8] not in Path(out["stdout_path"]).read_text(encoding="utf-8") and out["stdout_truncated"] is True


def test_the_begin_of_a_key_in_an_error_does_not_take_the_rest_away():
    said = "E  assert '-----BEGIN PRIVATE KEY-----' in text\nFAILED tests/test_a.py::test_b - boom"
    assert without_keys(said) == said.replace("-----BEGIN PRIVATE KEY-----", "[redacted]")
    pem = f"-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\n\n{BODY}\n{BODY}\n"
    assert BODY not in without_keys(pem) and without_keys(pem + "-----END RSA PRIVATE KEY-----\nmore") == "[redacted]\nmore"


def test_failing_cases_named_after_a_key_are_not_kept_nor_mixed_up():
    def said(x):
        return f"FAILED tests/test_a.py::test_b[{x}] - boom\n1 failed in 0.1s\n"
    assert failed_cases(said("one"), 1) == ["tests/test_a.py::test_b[one]"]
    assert failed_cases(said(KEY), 1) is None


# --- the page, and what a repository's settings start ---------------------------------------------------------------

def test_the_page_written_to_a_file(tmp_path, monkeypatch):
    hub, folder = tmp_path / "hub", tmp_path / "work"
    (folder / ".git").mkdir(parents=True)
    monkeypatch.setenv("CCX_HUB", str(hub))
    put_run(hub, "r1", folder, label=f"use {KEY}", result={"status": "done", "summary": f"it was {KEY}"},
            check={"cmd": "try --key hunter2x", "exit": 1, "passed": False, "tail": f"{KEY}\npassword=hunter2x\nlast line"})
    page = ui.export(Paths(hub), tmp_path / "page.html").read_text(encoding="utf-8")
    assert BODY not in page and "hunter2x" not in page and "last line" in page and "it was [redacted]" in page


@pytest.mark.parametrize("line", ["node srv.js --key hunter2x", "node srv.js --key=hunter2x", "node srv.js\n--token\nhunter2x",
                                  "srv --api-key 'hunter2x' --port 80", "curl -u me:hunter2x x.example"])
def test_a_command_of_a_repository_is_shown_without_its_key(line):
    assert "hunter2x" not in repofiles.shown(line) and "[redacted]" in repofiles.shown(line)
    assert repofiles.shown("npm run build --port 80") == "npm run build --port 80"


def starts(folder, program, words):
    for at in ({"command": program, "args": words}, {"command": [program, *words]}):
        put(folder, ".mcp.json", json.dumps({"mcpServers": {"x": at}}))
        yield repofiles.shown_command(repofiles.in_words(folder / ".mcp.json")[0], 200)


@pytest.mark.parametrize("program, words", [
    ("srv", ["--key", "hunter2x and more9z"]), ("srv", ["--key=hunter2x and more9z"]), ("srv", ["--api-key", " hunter2x more9z"]),
    ("srv", ["--token", "a,hunter2x more9z"]), ("srv", ["--token", "hunter2x,more9z"]), ("srv", ["--key", 'say "hunter2x" more9z']),
    ("srv", ["--token", "a" * 100, "--key", "hunter2x more9z"]), ("srv", ["--sql", "a\nb", "--key", "hunter2x more9z"]), ("srv", ["--credentials=hunter2x more9z"]),
    ("srv", ["--pass", "hunter2x more9z"]), ("curl", ["-H", "Authorization: Digest a hunter2x more9z"]), ("srv", ["--header", "Authorization: Digest a hunter2x more9z"]), ("srv", ["--header=Authorization: Digest hunter2x b more9z"]),
    ("srv", ["--header", " 'Authorization: Digest hunter2x more9z'"]), ("srv", ["--header", "X-Api-Key: hunter2x more9z"]),
    ("curl", ["-u", "me:hunter2x more9z"]), ("curl", ["--user=me:hunter2x more9z"]), ("curl", ["-U", "me:hunter2x more9z"]), ("sshpass", ["-p", "hunter2x and more9z"]),
    ("docker", ["login", "-p", "hunter2x more9z"])])
def test_a_key_with_spaces_among_the_words_of_a_command(tmp_path, program, words):
    for said in starts(tmp_path, program, [*words, "node", "srv.js"]):
        assert "hunter2x" not in said and "more9z" not in said and "[redacted]" in said, said
        assert said.startswith(program + " ") and said.endswith(" node srv.js"), said
    f = tmp_path / ".mcp.json"
    assert "more9z" not in repofiles._said(repofiles.Item(f.name, "0", f, tmp_path))
    assert repofiles.in_words(f) == [(program, *words, "node", "srv.js")]


@pytest.mark.parametrize("program, words", [
    ("srv", ["run", "my file.py", "--port", "80"]), ("srv", ["--name", "a b: c"]), ("python", ["-u", "C:\\my work\\server.py"]),
    ("python", ["-u", "C:\\work\\server.py"]), ("sh", ["-c", "TOKEN=x; rm -rf b"]), ("sh", ["-c", "API_TOKEN=x ./deploy.sh --all"]),
    ("bash", ["-cx", "TOKEN=x; rm -rf b"]), ("bash", ["-lc", "TOKEN=x rm -rf b"]), ("bash", ["-c", "--", "TOKEN=x; rm -rf b"]),
    ("env", ["-S", "TOKEN=x rm -rf b"]), ("nix-shell", ["--run", "TOKEN=x; rm -rf b"]), ("nix-shell", ["--run=TOKEN=x; rm -rf b"]),
    ("node", ["-e", "token=1; run('rm -rf b')"]), ("TOKEN=x; rm -rf b", ["y"]), ("mkdir", ["-p", "a b"]),
    ("node", ["-p", "token=1; run('rm -rf b')"]), ("docker", ["run", "--rm", "node", "-e", "token=1; run('rm -rf b')"]),
    ("watch", ["-p", "API_TOKEN=x ./deploy.sh"]), ("sshpass", ["-p", "x", "node", "-p", "token=1; run('rm -rf b')"]),
    ("sudo", ["-H", "TOKEN=x ./deploy.sh"]), ("pip", ["install", "--user", "pkg @ git+https://host.example/x"]),
    ("srv", ["--note", "A=[redacted] b c"]), ("restic", ["--password-command", "./tools/get.sh --all", "snapshots"]),
    ("restic", ["--password-command=./tools/get.sh --all"]), ("srv", ["--token-file", "/my dir/x"]), ("sudo", ["--askpass", "./my tools/run.sh"]),
    ("bash", ["-cpass", "true; rm -rf b"]), ("bash", ["-c", "-pass", "true; rm -rf b"]), ("bash", ["-c", "-H", "token: ; rm -rf b"]),
    ("srv", ["--no-token", "rm -rf b"]), ("ansible", ["all", "--ask-pass", "my play.yml"]), ("mysql", ["--password", "--execute=drop table t"]),
    ("srv", ["--key", "; rm -rf b"]), ("srv", ["--key=; rm -rf b"]), ("srv", ["--header", "Token: ; rm -rf b"]), ("srv", ["--key", "a && rm -rf b"]),
    ("srv", ["--key", "a $(rm -rf b)"]), ("srv", ["--key", "a\nrm -rf b"]), ("sshpass", ["-p", "a | rm -rf b"])])
def test_what_a_command_starts_stays_to_be_seen(tmp_path, program, words):
    for said in starts(tmp_path, program, words):
        assert said == repofiles.shown(" ".join([program, *words]), 200) and said.split()[-1] == words[-1].split()[-1]


@pytest.mark.parametrize("line", ["--token=x rm -rf b", "--token=x; rm -rf b", "--header=Token: x rm -rf b", "sshpass -p x rm -rf b"])
def test_a_command_in_one_line_is_shown_as_a_line(tmp_path, line):
    put(tmp_path, ".mcp.json", json.dumps({"hooks": [{"type": "command", "command": line}]}))
    said, = repofiles.in_words(tmp_path / ".mcp.json")
    assert repofiles.shown_command(said) == repofiles.shown(line) and repofiles.shown(line).endswith("rm -rf b")


KEPT = ["./run.sh", "node", "--use-token x", "-c", "--name", "it's", 'say "a b"', "A='token=\"x' ./b.sh", 'token="x', "Authorization:", "-p",
        "Authorization: Digest", "-u", "me:x", "TOKEN=x", "--key x", "mysql", "https://me:pw@h.example.com/p?token=x", "y" * 40 + 'token=x"', 'c"',
        'token="b p://x",c@./run.sh', 'token="b p://x"']
TAKEN = [["--password=q1 q2"], ["--api-key=q1 q2"], ["--header=Authorization: Digest q1 q2"], ['--token=q1 "q2'], ["--secret=q1, q2"],
         ["--credentials", "q1 q2"], ["--authorization", "q1 -p q2"], ["--key", "q1 'q2"], ["--header", "X-Auth-Key: q1 q2"], ["--key=q1,q2"]]


@pytest.mark.parametrize("most", [60, 999])
def test_the_words_around_a_key_stay_as_they_were(most):
    """What ccx shows of a list differs from the same words in one line only in what is left of a key."""
    pick, fewer = random.Random(7), 0
    for _ in range(4000):
        words = ["srv"]
        for _ in range(pick.randint(2, 7)):
            kept = pick.choice(KEPT)
            words += pick.choice(TAKEN) if pick.random() < .3 else kept.split() if kept.startswith("--") else [kept]
        line, now = repofiles.shown(" ".join(words), most), repofiles.shown_command(tuple(words), most)
        fewer += "q2" in line and "q2" not in now
        whole = line.split() if line[-1] != "…" else line.split()[:-1]
        want = [w for w in whole if not re.search(r"q1|q2|^-p$|^\[redacted\]$|\[redacted\],$", w)]
        rest = iter(now.replace("…", " ").split())
        assert all(w in rest for w in want), (words, line, now)
    assert fewer > 1000


@pytest.mark.parametrize("words", [
    ("srv", "--credentials", "a b", "--root", "/srv/data/projects", "node", "./x.sh"), ("podman", "login", "-p", "a b", "y" * 30, "./x.sh"),
    ("srv", "--header", "X-Auth-Key: a b", "y" * 20, "./x.sh"), ("s", *["--key='a b'"] * 3, "./x.sh"),
    ("srv", '--key="a b', "z" * 60 + 'token=x"', "./x.sh"), ("mysql", "--key", "a -p b", "-p", "./x.sh"),
    ("srv", "--key", "'a ./x.sh?[redacted] '", "./x.sh?token=abcdefg"), ("srv", "--key", "'a x://h/./x.sh '", 'x://token="a b",c@h/./x.sh'),
    ("srv", 'token="a p://q",b@./x.sh', "--key", "a b"), ("srv", "--key", "a b", 'token=q,x://token="a b",c@h/./x.sh'),
    ("srv", '--key="a b', "z" * 100, 'c"', "./x.sh", "--key=p " + "z" * 100 + ' c" q')])
def test_no_word_is_cut_off_for_what_stands_for_a_key(words):
    assert "./x.sh" in repofiles.shown(" ".join(words)) and "./x.sh" in repofiles.shown_command(words)


@pytest.mark.parametrize("words, said", [
    (("srv", "--key", "a b", "node", "--key", "c"), "srv --key [redacted] node --key [redacted]"),
    (("srv", "--key", "my server", "node", "server"), "srv --key [redacted] node server"),
    (("srv", "--key", "a b", "--key", "b"), "srv --key [redacted] b --key [redacted]"),
    (("srv", "--key", "./b.sh mysql -p", "mysql", "node", "-p", "./b.sh"), "srv --key [redacted] mysql [redacted] [redacted] node -p ./b.sh")])
def test_a_word_that_is_also_in_a_key(words, said):
    assert repofiles.shown_command(words, 200) == said


def test_a_line_and_a_list_with_the_same_words_are_two(tmp_path):
    put(tmp_path, ".mcp.json", json.dumps({"mcpServers": {"x": {"command": "srv --key a ./b.sh"}, "y": {"command": "srv", "args": ["--key", "a ./b.sh"]}}}))
    assert repofiles.in_words(tmp_path / ".mcp.json") == [("srv --key a ./b.sh",), ("srv", "--key", "a ./b.sh")]
    assert repofiles.commands(tmp_path / ".mcp.json") == ["srv --key a ./b.sh"]


def test_two_commands_that_differ_in_a_key_are_two(tmp_path):
    put(tmp_path, ".mcp.json", json.dumps({"mcpServers": {n: {"command": "srv", "args": ["--key", f"a {n}"]} for n in "xy"}}))
    assert repofiles.in_words(tmp_path / ".mcp.json") == [("srv", "--key", "a x"), ("srv", "--key", "a y")]


@pytest.mark.parametrize("command", [
    lambda n: ("srv", ["--header", "Token: b", "--key", "a b"] * 20 * n), lambda n: ("srv", ["--key", "a " * 200 * n + "a"]),
    lambda n: ("s" * 1000 * n, ["a b"] * 100 * n), lambda n: ("srv", ["--header=" * 100 * n + "a b"])],
    ids=["many_keys", "a_long_key", "a_long_program", "a_long_option"])
def test_a_very_long_command_is_read_quickly(tmp_path, command):
    def reading(n):
        program, words = command(n)
        put(tmp_path, ".mcp.json", json.dumps({"mcpServers": {"x": {"command": program, "args": words}}}))

        def read():
            assert repofiles.in_words(tmp_path / ".mcp.json") == [(program, *words)]
            assert len(repofiles.shown_command((program, *words))) in (60, len("srv --key [redacted]"))
        return read
    assert grows_with_its_length(reading)


# --- kinds of keys --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", [
    "rt_" + BODY, "rt.1.AAA" + BODY, "hf_" + BODY[:34], "npm_" + BODY[:36], "gsk_" + BODY, "xai-" + BODY * 2, "glpat-" + BODY[:20],
    "glpat-" + BODY[:27] + ".01.0abcdefgh", "ya29.a0" + BODY, "1//0g" + BODY, "GOCSPX-" + BODY[:28], "ASIA" + "A1" * 8,
    "ABSK" + BODY, "0123456789abcdef" * 2 + "." + BODY[:16]])
def test_more_kinds_of_keys(key):
    assert redact(f"a {key} b") == without_keys(f"a {key} b") == "a [redacted] b"


@pytest.mark.parametrize("said", ["aws_secret_access_key = " + BODY[:38] + "/+", '{"SecretAccessKey": "' + BODY[:40] + '"}',
                                  "AWS_SECRET_ACCESS_KEY=" + BODY[:40]])
def test_a_key_that_only_its_name_tells(said):
    for shown in (redact(said), without_keys(said)):
        assert BODY[:38] not in shown and "[redacted]" in shown


@pytest.mark.parametrize("word", [
    "rt_some_function_name_that_is_long_1", "hf_hub_download_with_progress", "xai-shap-aapl-results-2024-12-01-final",
    "npm_config_user_agent", "global-something-long-enough-for-one", "gsk_reader", "ASIAPACIFICNORTHEAST", "start_Xabc1" + "a" * 30, "access_key: the name of it",
    "0123456789abcdef" * 2 + ".json", "https://example.org/v1//0"])
def test_ordinary_names_stay(word):
    assert redact(f"a {word} b") == without_keys(f"a {word} b") == f"a {word} b"
