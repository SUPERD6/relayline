"""A run in one folder of a repository: its review is given everything that changed in the repository, and is told by
name what it is not given."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from ccx import changed, delegate, review
from ccx.assessment import review_status
from ccx.config import Paths
from ccx.delegate import Request
from ccx.receipt import evidence
from ccx.workspace import undo_snapshot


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


def reviewed(tmp_path, monkeypatch, repo, snap, claimed, folder="sub", asked_in=None, **more):
    """(what the reviewer is given, record["review"])"""
    p, asked = Paths(tmp_path / "hub"), []
    (p.runs / "r1").mkdir(parents=True)
    monkeypatch.setattr("ccx.workspace.run_snapshot", lambda *a, **k: snap)
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])

    def reviewer(req, _):
        asked.append(req.brief)
        return {"ok": True, "agent": req.to, "run_id": "r", "attempts": [],
                "result": {"status": "done", "summary": "REVIEW: pass", "open_questions": []}}
    rec = {"run_id": "r1", "to": "codex", "agent": "codex", "attempts": [], "ok": True, "cwd": str(repo / folder), "review": None,
           "result": {"status": "done", "summary": "s", "files_changed": claimed}, **more}
    review.review_run(Request(to="codex", brief="b", mode="write", cwd=asked_in or repo / folder, review="on"), p, {}, rec, repo / folder,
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
