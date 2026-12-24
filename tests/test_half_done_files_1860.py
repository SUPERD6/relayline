"""Which changed files a receipt adds to the ones the agent named (#1860); the runs themselves: test_carry_on.py."""
import os
import subprocess

import pytest

from ccx import leadview, receipt
from ccx.timeouts import FILES, before_takeover, not_said


@pytest.fixture()
def snap(tmp_path):
    (tmp_path / "sub").mkdir()
    for name in ("b.py", "sub/__init__.py"):
        (tmp_path / name).write_text("1\n", encoding="utf-8")
    for args in (["init", "-q"], ["add", "b.py", "sub/__init__.py"],
                 ["-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    (tmp_path / "b.py").write_text("2\n", encoding="utf-8")
    (tmp_path / "sub" / "__init__.py").write_text("2\n", encoding="utf-8")
    return {"repo": str(tmp_path), "base": "HEAD", "untracked": []}


BOTH = ["b.py", "sub/__init__.py"]
TWO = [{"agent": "codex", "session_id": "a"}, {"agent": "claude", "session_id": "b"}]


@pytest.mark.parametrize("said, left", [
    (None, BOTH), ("b.py", BOTH), (7, BOTH), ([], BOTH), (["b.py"], BOTH[1:]), (["./b.py"], BOTH[1:]),
    (["__init__.py"], BOTH), (["{top}/b.py", "sub/__init__.py"], []), (["//host/share/b.py", "b\0.py", 3], BOTH)])
def test_what_the_agent_named_is_left_out(snap, said, left):
    said = [str(x).replace("{top}", snap["repo"]) for x in said] if isinstance(said, list) else said
    rec = {"result": {"files_changed": said}, "attempts": TWO, "cwd": snap["repo"]}
    assert sorted(not_said(rec, snap)) == left


def test_a_name_counts_from_the_folder_of_the_run_and_else_from_the_top(snap):
    sub = os.path.join(snap["repo"], "sub")
    for said in ("__init__.py", "sub/__init__.py", os.path.join(sub, "__init__.py")):
        assert not_said({"result": {"files_changed": [said]}, "attempts": TWO, "cwd": sub}, snap) == ["b.py"]


def test_a_renamed_file_has_both_names(snap):
    subprocess.run(["git", "checkout", "-q", "b.py"], cwd=snap["repo"], check=True)
    subprocess.run(["git", "mv", "b.py", "moved.py"], cwd=snap["repo"], check=True)
    assert sorted(not_said({"result": None, "cwd": snap["repo"]}, snap)) == ["b.py", "moved.py", "sub/__init__.py"]


def test_what_was_committed_since_is_not_left_there(snap):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", *args], cwd=snap["repo"], check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=snap["repo"], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()
    snap = {**snap, "base": head, "head": head}
    git("commit", "-qm", "y", "b.py")
    assert before_takeover(snap) == BOTH[1:]
    git("mv", "b.py", "moved.py")
    assert before_takeover(snap) == ["b.py", "moved.py", "sub/__init__.py"]
    git("commit", "-qam", "z")
    assert before_takeover(snap) == []
    assert before_takeover(None) is None and before_takeover({**snap, "base": "0" * 40}) is None


def test_a_link_is_a_file_of_its_own(snap, tmp_path):
    try:
        os.symlink("b.py", tmp_path / "link.py")
        os.symlink(tmp_path, tmp_path.parent / f"{tmp_path.name}-too", target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    rec = {"result": {"files_changed": ["link.py"]}, "attempts": TWO, "cwd": snap["repo"]}
    assert sorted(not_said(rec, snap)) == BOTH
    other = f"{snap['repo']}-too"                      # the same folder by another name
    rec = {"result": {"files_changed": [f"{other}/b.py"]}, "attempts": TWO, "cwd": other}
    assert sorted(not_said(rec, snap)) == ["link.py", "sub/__init__.py"]


def test_the_agent_s_own_list_is_enough_when_it_worked_alone(snap):
    rec = {"result": {"files_changed": []}, "attempts": TWO[:1], "cwd": snap["repo"]}
    assert not_said(rec, snap) == []
    assert not_said({**rec, "attempts": [{**TWO[0], "contributed": False}, TWO[1]]}, snap) == []
    assert not_said({"kind": "timeout", "cwd": snap["repo"]}, snap) == [] == not_said({}, None)
    assert not_said({"cwd": snap["repo"]}, {**snap, "repo": snap["repo"] + "/gone"}) == []


@pytest.mark.parametrize("said, by_git, shown", [
    (["a"], None, {"files_changed": ["a"]}), ("a", None, {"files_changed": "a"}), (7, 5, {"files_changed": 7}),
    (None, {"files": ["b"], "more": 0}, {"files_changed": ["b"]}),
    (["a"], {"files": ["b"], "more": 3}, {"files_changed": ["a", "b"], "files_changed_more": 3})])
def test_an_odd_list_is_shown_as_it_is(said, by_git, shown):
    assert receipt._files(said, by_git) == shown


def test_the_one_line_says_how_many_are_left_out():
    res = {"run_id": "x", "ok": True, "status": "done", "files_changed": ["a"] * FILES, "files_changed_more": 3,
           "check": None}
    assert leadview.line(res)["files_changed_more"] == 3
