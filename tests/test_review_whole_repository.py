"""A run in one folder of a repository: its review is given everything that changed in the repository, and is told by
name what it is not given."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ccx import changed, delegate, pipeline, review, review_seen
from ccx.assessment import review_status
from ccx.config import Paths
from ccx.delegate import Request
from ccx.receipt import evidence
from ccx.workspace import fix_delta, full_tree, undo_snapshot, write_end_tree


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


def put(repo, name, text):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    top = tmp_path / "work"
    top.mkdir()
    git(top, "init", "-q")
    git(top, "config", "core.autocrlf", "false")
    for name in ("sub/a.py", "shared/b.py", "shared/c.py"):
        put(top, name, "x = 1\n")
    git(top, "add", "sub", "shared")
    git(top, "commit", "-qm", "init")
    put(top, "shared/notes.txt", "one\n")
    return top


def reviewed(tmp_path, monkeypatch, repo, snap, claimed, folder="sub", asked_in=None, answer="REVIEW: pass", cfg=None, **more):
    """(what the reviewer is given, record["review"])"""
    p, asked = Paths(tmp_path / "hub"), []
    (p.runs / "r1").mkdir(parents=True)
    monkeypatch.setattr("ccx.workspace.run_snapshot", lambda *a, **k: snap)
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])

    def reviewer(req, _):
        asked.append(req.brief)
        return {"ok": True, "agent": req.to, "run_id": "r", "attempts": [],
                "result": {"status": "done", "summary": answer, "open_questions": []}}
    rec = {"run_id": "r1", "to": "codex", "agent": "codex", "attempts": [], "ok": True, "cwd": str(repo / folder), "review": None,
           "result": {"status": "done", "summary": "s", "files_changed": claimed}, **more}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=asked_in or repo / folder, review="on"), p, cfg or {}, rec, repo / folder,
                      p.runs / "r1", run_agent=reviewer)
    assert len(asked) == 1 and rec["review"]["verdict"] == "pass"
    return asked[0], rec["review"]


@pytest.mark.parametrize("claimed", [["a.py", "../shared/b.py"], ["sub/a.py"], None], ids=["named", "not named", "no list"])
def test_a_tracked_file_outside_the_folder_is_in_what_the_reviewer_reads(repo, tmp_path, monkeypatch, claimed):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "shared/b.py", "x = 333\n")
    (repo / "shared/c.py").unlink()
    text, _ = reviewed(tmp_path, monkeypatch, repo, snap, claimed)
    assert "+x = 2" in text and "+x = 333" in text and "--- a/shared/c.py" in text


def test_only_the_files_asked_for_wherever_they_are(repo):
    """What others changed since is left out, inside the run's folder and outside; the run's own is there in both, its folder first."""
    snap = undo_snapshot(repo / "sub")
    for name in ("sub/a.py", "shared/b.py", "shared/c.py", "sub/new.py", "sub/theirs.py"):
        put(repo, name, "x = 2\n")
    mine = ["shared/b.py", "sub/a.py", "sub/new.py"]
    names, text = changed.changes(repo / "sub", snap, failed := [], only=mine)
    assert (sorted(names), failed) == (mine, [])
    assert [n for n in ("sub/a.py", "sub/new.py", "shared/b.py") if f"+++ b/{n}" in text] == ["sub/a.py", "sub/new.py", "shared/b.py"]
    assert text.index("b/sub/a.py") < text.index("b/shared/b.py") and "c.py" not in text and "theirs" not in text
    assert changed.changes(repo / "sub", snap, only=[]) == ([], "")
    git(repo, "mv", "shared/c.py", "sub/moved.py")                          # out of one half into the other: once, as a move or as both
    text = changed.changes(repo / "sub", snap, only=["sub/moved.py", "shared/c.py"])[1]
    assert text.count("+++ b/sub/moved.py") + text.count("rename to sub/moved.py") >= 1 and text.count("diff --git a/shared/c.py") == 1


def test_every_name_of_the_change_has_its_text(repo):
    """The two halves of one answer: a list of names that is longer than the diff says more was read than was."""
    snap = undo_snapshot(repo / "sub")
    for name in ("sub/a.py", "shared/b.py", "sub/new.py"):
        put(repo, name, "x = 2\n")
    for folder in ("sub", "shared", "."):
        names, diff = changed.changes(repo / folder, snap)
        for name in names:
            assert f"+++ b/{name}\n" in diff, (folder, name)


def test_a_key_file_outside_the_folder_is_named_without_its_text(repo):
    put(repo, "shared/had.env", "OLDVALUE\n")
    git(repo, "add", "shared/had.env")
    git(repo, "commit", "-qm", "more")
    snap = undo_snapshot(repo / "sub")
    put(repo, "shared/had.env", "NEWVALUE\n")
    names, diff = changed.changes(repo / "sub", snap)
    assert names == ["shared/had.env"] and "+++ b/shared/had.env" in diff and "VALUE" not in diff


@pytest.mark.parametrize("written", ["shared/new.py", "../shared/new.py", "{top}/shared/new.py"])
def test_an_untracked_one_the_run_names_is_its_own(repo, tmp_path, monkeypatch, written):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "shared/new.py", "made = 1\n")
    put(repo, "shared/other.txt", "PRIVATE\n")
    put(repo, "shared/notes.txt", "PRIVATE too\n")
    text, said = reviewed(tmp_path, monkeypatch, repo, snap, ["a.py", written.format(top=repo)])
    assert "+++ b/shared/new.py" in text and "+made = 1" in text
    # what nobody named may be another session's: by name only, to the reviewer and in the record
    assert "PRIVATE" not in text
    for name in ("shared/other.txt", "shared/notes.txt"):
        assert name in text.split("Not in the diff above: ")[1].split(" (paths")[0]
        assert name in said["notes"][0] and "shared/new.py" not in said["notes"][0]


def test_a_name_in_its_own_folder_is_not_taken_for_one_at_the_top(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/new.py", "made = 1\n")
    put(repo, "new.py", "PRIVATE = 1\n")
    text, _ = reviewed(tmp_path, monkeypatch, repo, snap, ["new.py", str(repo / "sub" / "new.py")])
    assert "+made = 1" in text and "PRIVATE" not in text and "Not in the diff above: new.py" in text


def test_a_name_it_deleted_or_that_differs_in_case_is_not_one_at_the_top(repo, tmp_path, monkeypatch):
    put(repo, "sub/gone.txt", "old\n")
    git(repo, "add", "sub/gone.txt")
    git(repo, "commit", "-qm", "more")
    snap = undo_snapshot(repo / "sub")
    (repo / "sub/gone.txt").unlink()
    put(repo, "gone.txt", "PRIVATE\n")
    put(repo, "readme.md", "PRIVATE\n")
    text, _ = reviewed(tmp_path, monkeypatch, repo, snap, ["gone.txt", *(["README.md"] if os.path.normcase("A") == "A" else [])])
    assert "PRIVATE" not in text


def test_names_are_taken_as_seen_from_the_folder_however_deep(repo, tmp_path, monkeypatch):
    put(repo, "packages/api/a.py", "x = 1\n")
    snap = undo_snapshot(repo / "packages/api")
    put(repo, "packages/shared/new.py", "made = 1\n")
    put(repo, "shared/new.py", "PRIVATE = 1\n")
    put(repo, "packages/up.py", "made = 2\n")
    put(repo, "up.py", "PRIVATE = 2\n")
    text, said = reviewed(tmp_path, monkeypatch, repo, snap, ["../shared/new.py", "../up.py"], folder="packages/api")
    assert "+made = 1" in text and "+made = 2" in text and "PRIVATE" not in text
    assert "packages/" not in said["notes"][0] and "shared/new.py" in said["notes"][0]


@pytest.mark.parametrize("claimed, whole", [(["a.py"], "passed"), (None, "unknown")])
def test_a_pass_is_in_doubt_when_nobody_can_say_whose_the_unseen_file_is(repo, tmp_path, monkeypatch, claimed, whole):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "shared/new.py", "made = 1\n")
    _, said = reviewed(tmp_path, monkeypatch, repo, snap, claimed)
    assert "shared/new.py" in said["notes"][0] and review_status({"review": {**said, "independent": True}}) == whole


def test_no_review_when_git_cannot_list_the_new_files_beside(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    real = changed._said

    def said(cwd, *args, **kw):
        if args[0] == "ls-files" and Path(cwd) == Path(snap["repo"]):
            kw["failed"].append("git ls-files: no")
            return b""
        return real(cwd, *args, **kw)
    monkeypatch.setattr(changed, "_said", said)
    monkeypatch.setattr("ccx.workspace.run_snapshot", lambda *a, **k: snap)
    p = Paths(tmp_path / "hub")
    (p.runs / "r1").mkdir(parents=True)
    rec = {"run_id": "r1", "to": "codex", "agent": "codex", "attempts": [], "ok": True, "cwd": str(repo / "sub"), "review": None,
           "result": {"status": "done", "summary": "s", "files_changed": ["a.py"]}}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=repo / "sub", review="on"), p, {}, rec, repo / "sub",
                      p.runs / "r1", run_agent=lambda *a: pytest.fail("a reviewer was asked"))
    assert (rec["review"]["verdict"], rec["review"]["error"]) == ("not-run", "git ls-files: no")


def test_an_earlier_round_without_a_list_keeps_it_in_doubt(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "shared/new.py", "made = 1\n")
    listed = {"files_changed": ["b.py"]}
    long = {f"old{i}": {"result": listed, "resumed_from": f"old{i + 1}"} for i in range(5)}
    cases = [({"old0": {"result": listed}}, "passed"), ({"old0": {"result": {}}}, "unknown"), ({"old0": {"result": None}}, "unknown"),
             ({}, "unknown"), ({"old0": None}, "unknown"), (long, "unknown")]
    for n, (before, whole) in enumerate(cases):
        for run_id, rec in before.items():
            folder = Paths(tmp_path / str(n) / "hub").runs / run_id
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        _, said = reviewed(tmp_path / str(n), monkeypatch, repo, snap, ["a.py"], resumed_from="old0")
        assert review_status({"review": {**said, "independent": True}}) == whole, before


def test_the_reviewer_that_runs_tests_is_held_to_it_too(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "shared/new.py", "made = 1\n")
    monkeypatch.setattr("ccx.workspace.run_snapshot", lambda *a, **k: snap)
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])
    monkeypatch.setattr("ccx.review_tests.run_review", lambda req, p, cfg, record, *a, **k: record.update(
        review={"verdict": "pass", "independent": True, "review_mode": "tests", "tests_run": 1}))
    for claimed, whole, level in ((["a.py"], "passed", "independent_verified"), (None, "unknown", "unverified")):
        p = Paths(tmp_path / str(whole))
        (p.runs / "r1").mkdir(parents=True)
        rec = {"run_id": "r1", "to": "codex", "agent": "codex", "attempts": [], "ok": True, "cwd": str(repo / "sub"), "review": None,
               "result": {"status": "done", "summary": "s", "files_changed": claimed}}
        review.review_run(Request(to="codex", brief="b", mode="write", cwd=repo / "sub", review="on"), p, {"review": {"mode": "tests"}},
                          rec, repo / "sub", p.runs / "r1", run_agent=None)
        assert (review_status(rec), evidence(rec)["evidence_level"]) == (whole, level), rec["review"]


def test_a_check_that_ran_none_of_the_run_s_own_tests_is_not_their_proof(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/test_new.py", "def test_a():\n    pass\n")
    monkeypatch.setattr(delegate, "run_snapshot", lambda *a, **k: snap)
    for nothing, own in (("", True), ("it only lists the tests", False)):
        chk = {"cmd": "pytest test_new.py", "passed": True, "none_ran": nothing}
        assert delegate._self_checked_now(Paths(tmp_path / "hub"), {}, repo / "sub", chk) is own


def test_a_run_started_through_a_link_names_files_by_it(repo, tmp_path, monkeypatch):
    link = tmp_path / "link"
    try:
        link.symlink_to(repo, target_is_directory=True)
        (repo / "sub/way").symlink_to(repo / "shared", target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    snap = undo_snapshot(repo / "sub")
    for name in ("one", "two", "three"):
        put(repo, f"shared/{name}.py", f"made_{name} = 1\n")
    # delegate.run goes on with the real folder, and only the request has it as it was written
    text, _ = reviewed(tmp_path, monkeypatch, repo, snap, [f"{link}/shared/one.py", "way/two.py", f"{link}/sub/../shared/three.py"],
                       asked_in=link / "sub")
    assert all(f"+made_{name} = 1" in text for name in ("one", "two", "three")), text


def test_the_run_s_own_folder_comes_first(repo):
    snap = undo_snapshot(repo / "sub")
    put(repo, "a/z.py", "x = 1\n")
    git(repo, "add", "a/z.py")
    put(repo, "sub/a.py", "x = 2\n")
    put(repo, "sub/new.py", "x = 2\n")
    diff = changed.changes(repo / "sub", snap)[1]
    assert diff.index("sub/a.py") < diff.index("b/sub/new.py") < diff.index("a/z.py"), diff


def test_new_files_git_could_not_list_stop_the_review(repo, monkeypatch):
    snap, said = undo_snapshot(repo / "sub"), changed._said
    monkeypatch.setattr(changed, "_said", lambda cwd, *a, failed=None, **k: (failed.append("timed out"), b"")[1] if "--others" in a and failed is not None
                        else said(cwd, *a, failed=failed, **k))
    assert changed.beside(repo / "sub", snap, why := []) == [] and why == ["timed out"]


def test_nothing_is_said_when_the_run_was_at_the_top(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo)
    put(repo, "shared/other.txt", "seen\n")
    text, said = reviewed(tmp_path, monkeypatch, repo, snap, ["sub/a.py"], folder=".")
    assert "+seen" in text and "Not in the diff above" not in text and not said.get("notes")


def test_in_a_worktree_of_its_own_everything_is_the_run_s(repo, tmp_path, monkeypatch):
    snap = undo_snapshot(repo / "sub")
    put(repo, "shared/new.py", "made = 1\n")
    monkeypatch.setattr(review, "worktree_repo", lambda *a, **k: repo)
    text, _ = reviewed(tmp_path, monkeypatch, repo, snap, [])
    assert "+made = 1" in text and "Not in the diff above" not in text


@pytest.mark.parametrize("answer, stands", [
    ("REVIEW: pass", "unknown"), ("REVIEW: pass\nNOT OPENED: none", "passed"), ("REVIEW: pass, all good.\n**NOT OPENED:** `none`.", "passed"),
    ("REVIEW: pass. NOT OPENED: none.", "passed"), ("REVIEW: pass, NOT OPENED: none", "passed"), ("REVIEW: pass\nNOT OPENED: none (unit by unit)", "passed"),
    ("REVIEW: pass\nNOT OPENED: none (unable to read a big one)", "unknown"), ("REVIEW: pass\nNOT OPENED: none (I read all of them)", "passed"),
    ("REVIEW: pass\nNOT OPENED: none, but a.py was too long", "unknown"), ("REVIEW: pass\nNOT OPENED: none — shared/b.py aside", "unknown"),
    ("REVIEW: pass\nNOT OPENED: shared/b.py", "unknown"), ("REVIEW: pass\nNOT OPENED: none of the shared ones", "unknown")])
def test_what_the_diff_shown_leaves_out_is_named_and_a_pass_without_it_is_in_doubt(tmp_path, monkeypatch, repo, answer, stands):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "".join(f"a{i} = {i}\n" for i in range(2000)))
    put(repo, "shared/b.py", "x = 3\n")
    given, got = reviewed(tmp_path, monkeypatch, repo, snap, ["sub/a.py", "shared/b.py"], answer=answer)
    assert "+x = 3" not in given and "`sub/a.py`, `shared/b.py`" in given and given.rstrip().endswith("those you did not.")
    assert review_status({"review": got}) == stands
    assert "`../` from the folder you are in" in given
    assert got["not_opened"] == ([] if stands == "passed" else ["shared/b.py"] if "shared/b.py" in answer else ["sub/a.py", "shared/b.py"])
    assert ("shared/b.py" in str(got.get("notes"))) is (stands != "passed")


def test_a_long_new_file_is_named_too_and_a_change_that_is_all_there_asks_for_nothing(tmp_path, monkeypatch, repo):
    snap = undo_snapshot(repo / "sub")
    put(repo, "sub/a.py", "x = 2\n")
    given, got = reviewed(tmp_path, monkeypatch, repo, snap, ["sub/a.py"])
    assert "NOT OPENED" not in given and "not_opened" not in got and review_status({"review": got}) == "passed"
    put(repo, "sub/new.py", "n = 1\n" * 1000)
    given, got = reviewed(tmp_path / "two", monkeypatch, repo, snap, ["sub/a.py", "sub/new.py"])
    assert "Not whole in what is shown here: `sub/new.py` (paths" in given and got["not_opened"] == ["sub/new.py"]


DIFF = ("diff --git a/x y.py b/x y.py\nindex 1..2\n--- a/x y.py\n+++ b/x y.py\n@@ -1 +1 @@\n--- a\n+++ b\n"
        "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
        "diff --git a/i.png b/i.png\nindex 1..2\nBinary files a/i.png and b/i.png differ\n"
        "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
        "\n--- /dev/null\n+++ b/n.py\n+--- q\n+++ r\n+a\n")


def test_the_files_of_a_diff():
    names = ["x y.py", "new.py", "i.png", "gone.py", "n.py"]
    assert [name for name, _, _ in review_seen.sections(DIFF)] == names
    assert "".join(text for _, _, text in review_seen.sections(DIFF)).replace("\n", "") == DIFF.replace("\n", "")
    for n in range(1, len(DIFF)):
        left = [x for x in review_seen.not_whole(DIFF, n) if x != "i.png" or n < DIFF.index("diff --git a/gone")]
        assert left == names[len(names) - len(left):] and left, n
    assert review_seen.not_whole(DIFF, len(DIFF)) == ["i.png"]
    assert "`gone.py` (deleted), `n.py`" in (said := review_seen.named(["gone.py", "n.py"], DIFF)) and "nothing to open" in said and "nothing to open" not in review_seen.named(["n.py"], DIFF)
    many = "".join(f"\n--- /dev/null\n+++ b/f{i}.py\n+x\n" for i in range(review_seen.MOST + 1))
    said = {"verdict": "pass"}
    review_seen.settle(said, review_seen.not_whole(many, 1), {"summary": "REVIEW: pass\nNOT OPENED: none"})
    assert said["status"] == "not all seen" and "and 1 more" in review_seen.named(review_seen.not_whole(many, 1))


def test_another_commit_of_a_submodule_shows_nothing_of_what_changed():
    text = "diff --git a/lib b/lib\n--- a/lib\n+++ b/lib\n@@ -1 +1 @@\n-Subproject commit " + "a" * 40 + "\n+Subproject commit " + "b" * 40 + "-dirty\n"
    assert review_seen.not_whole(text, 10_000) == ["lib"]


def test_however_the_person_s_git_shows_a_submodule(repo, tmp_path):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@e.invalid"]

    def at(commit):
        subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"160000,{commit * 40},lib"], cwd=repo, check=True)
    (repo / "lib").mkdir()
    at("a")
    subprocess.run([*git, "commit", "-qm", "lib"], cwd=repo, check=True)
    subprocess.run([*git, "config", "diff.submodule", "log"], cwd=repo, check=True)
    snap, before = undo_snapshot(repo), full_tree(repo)
    (tmp_path / "runs").mkdir()
    write_end_tree(tmp_path / "runs", repo)
    at("b")
    assert review_seen.not_whole(changed.changes(repo, snap)[1], 100_000) == ["lib"]
    assert review_seen.not_whole(fix_delta(SimpleNamespace(runs=tmp_path), "runs", repo), 100_000) == ["lib"]
    assert "Subproject commit " + "b" * 40 in pipeline._tree_diff(repo, before, full_tree(repo))


@pytest.mark.skipif(sys.platform != "linux", reason="such a name cannot be given to a file there")
def test_a_file_whose_name_is_no_text_is_not_shown_as_empty(repo):
    snap = undo_snapshot(repo)
    with open(os.fsencode(repo) + b"/caf\xe9.py", "wb") as f:
        f.write(b"x = 1\n")
    names = review_seen.not_whole(changed.changes(repo, snap)[1], 100_000)
    assert names == ["caf\ufffd.py"]


@pytest.mark.parametrize("word, some", [("uninspected: a.py", True), ("a.py unread", True), ("listed under docs", False), ("until now", False), ("unless generated ones count", True), ("the unit files too", False)])
def test_nothing_was_left_out_and_yet_something_was(word, some):
    said = {"verdict": "pass"}
    review_seen.settle(said, ["a.py"], {"summary": f"REVIEW: pass\nNOT OPENED: none ({word})"})
    assert (said.get("status") == "not all seen") == some, said


@pytest.mark.parametrize("with_link", [False, True], ids=["regular", "file-link"])
def test_a_file_whose_text_no_diff_gives_is_named_and_a_key_file_only_by_ccx(repo, with_link):
    snap = undo_snapshot(repo)
    put(repo, "logo.png", "")
    (repo / "logo.png").write_bytes(b"\0\1\2")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@e.invalid"]
    subprocess.run([*git, "add", "logo.png"], cwd=repo, check=True)
    if with_link:
        try:
            (repo / "to").symlink_to("logo.png")
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                pytest.skip("Windows denied permission to create the file symlink")
            raise
    put(repo, "deploy.env", "PASSWORD=x\n")
    put(repo, "notes.py", f"# {changed.KEY_FILE}\n" + "x = 1\n" * 1000)       # a file that says so of itself is not one
    diff = changed.changes(repo, snap)[1]
    if with_link:
        assert "+logo.png" in diff.splitlines()  # the target name, not the binary contents
    names = review_seen.not_whole(diff, 100_000)
    assert names == ["logo.png", "notes.py"]
    assert not review_seen.UNSEEN.search("\n+Binary files a and b differ\n Binary files a and b differ\nBinary files a/x and /dev/null differ\n")


@pytest.mark.parametrize("seen, left", [(True, ["b.py"]), (False, ["a.py", "b.py", "c.py"])])
def test_the_fix_alone_stands_for_the_change_only_after_one_who_saw_it_all(seen, left):
    """[review] fix_rereview = "focus", for a change that is longer than a brief."""
    part = {n: f"\n--- /dev/null\n+++ b/{n}.py\n" + "+x\n" * 40 for n in "abc"}
    focus = {"issues": ["[must] a.py:1"], "delta": part["a"] + part["b"], "seen": seen}
    text = review.brief("r", "t", "s", "".join(part.values()), 200, focus=focus)
    assert review_seen.not_whole("".join(part.values()), 200, focus) == left and ", ".join(f"`{n}`" for n in left) in text


def test_the_line_about_what_was_not_opened_is_no_problem_found():
    got = review.verdict({"status": "done", "summary": "REVIEW: issues", "open_questions": ["[must] a.py:1", "NOT OPENED: b.py"]})
    assert got["issues"] == ["[must] a.py:1"] and "notes" not in got
    assert review.verdict({"status": "done", "summary": "no word", "open_questions": ["NOT OPENED: none"]})["verdict"] == "unclear"
