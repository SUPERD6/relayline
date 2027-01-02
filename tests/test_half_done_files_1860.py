"""Which changed files a receipt adds to the ones the agent named (#1860), and which it says the agent left out; the runs
themselves: test_carry_on.py, test_leadview.py."""
import json
import os
import subprocess

import pytest

from ccx import beside, leadview, receipt, unsaid
from ccx.config import Paths
from ccx.timeouts import FILES, before_takeover, not_said
from ccx.unsaid import left_unsaid
from ccx.workspace import undo_snapshot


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


@pytest.mark.parametrize("said, left", [
    ([], BOTH), (["b.py"], BOTH[1:]), (["./b.py", "{top}/sub/__init__.py"], []), (None, []),
    (["work/b.py", "sub/__init__.py"], []),                      # a name as seen from another folder
    (["__init__.py"], ["b.py"]), (["b.py", "b.py"], BOTH[1:])])
def test_what_the_agent_left_out_of_its_own_list(snap, tmp_path, said, left):
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "b.pyc").write_bytes(b"1")
    said = [x.replace("{top}", snap["repo"]) for x in said] if said is not None else None
    rec = {"result": {"files_changed": said}, "attempts": TWO[:1], "cwd": snap["repo"]}
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == left
    for more in ({"kind": "timeout"}, {"files_by_git": {"files": ["b.py"]}}, {"attempts": TWO}):       # said elsewhere
        assert left_unsaid(Paths(tmp_path / "hub"), {**rec, **more}, snap) == []
    assert left_unsaid(Paths(tmp_path / "hub"), rec, None) == [] == left_unsaid(None, rec, {**snap, "repo": snap["repo"] + "/gone"})


def test_a_name_that_was_used_does_not_stand_for_another_file(snap, tmp_path):
    (tmp_path / "sub" / "b.py").write_text("new\n", encoding="utf-8")
    rec = {"result": {"files_changed": ["b.py", "./b.py", "sub/__init__.py"]}, "attempts": TWO[:1], "cwd": snap["repo"]}
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["sub/b.py"]


def test_a_file_that_is_here_and_did_not_change_stands_for_no_other(snap, tmp_path):
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "b.py").write_text("same\n", encoding="utf-8")
    snap["untracked"].append("other/b.py")
    rec = {"result": {"files_changed": ["other/b.py", "sub/__init__.py"]}, "attempts": TWO[:1], "cwd": snap["repo"]}
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["b.py"]


def test_a_renamed_file_is_told_by_its_new_name(tmp_path, monkeypatch):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    for name in ("old.py", "gone.py"):
        (tmp_path / name).write_text("".join(f"{name} line {n}\n" for n in range(20)), encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "x")
    snap = undo_snapshot(tmp_path)
    (tmp_path / "old.py").rename(tmp_path / "new.py")
    (tmp_path / "gone.py").unlink()
    rec = {"result": {"files_changed": ["new.py"]}, "attempts": TWO[:1], "cwd": str(tmp_path)}
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["gone.py"]
    assert left_unsaid(Paths(tmp_path / "hub"), {**rec, "result": {"files_changed": []}}, snap) == ["gone.py", "new.py", "old.py"]
    (tmp_path / "new.py").write_text((tmp_path / "new.py").read_text(encoding="utf-8") + "one more\n", encoding="utf-8")
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["gone.py"]                  # and edited a little
    (tmp_path / "new.py").write_text("another text\n", encoding="utf-8")
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["gone.py", "old.py"]
    monkeypatch.setattr(unsaid, "_text_now", lambda path: open(tmp_path / "no-such", "rb"))           # a file that cannot be opened
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["gone.py", "old.py"]

    def slow(*_):
        raise subprocess.TimeoutExpired("git", 30)
    monkeypatch.setattr(unsaid, "_texts", slow)
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == ["gone.py", "old.py"]


def test_a_folder_moved_whole_is_told_by_its_new_names(tmp_path):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    (tmp_path / "old").mkdir()
    names = [f"m{n}.py" for n in range(40)]
    for name in names:
        (tmp_path / "old" / name).write_text(f"{name}\n" if name != "m0.py" else "", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "x")
    snap = undo_snapshot(tmp_path)
    (tmp_path / "old").rename(tmp_path / "new")
    for said in ([f"new/{n}" for n in names], ["new/", "old"]):
        rec = {"result": {"files_changed": said}, "attempts": TWO[:1], "cwd": str(tmp_path)}
        assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == []
    before = {f for f in (tmp_path / ".git" / "objects").rglob("*")}
    left_unsaid(Paths(tmp_path / "hub"), {**rec, "result": {"files_changed": ["new/m1.py"]}}, snap)
    assert {f for f in (tmp_path / ".git" / "objects").rglob("*")} == before


def test_the_folder_of_the_run_named_as_a_dot(snap, tmp_path_factory):
    rec = {"result": {"files_changed": ["."]}, "attempts": TWO[:1], "cwd": os.path.join(snap["repo"], "sub")}
    assert left_unsaid(Paths(tmp_path_factory.mktemp("hub")), rec, snap) == BOTH


@pytest.mark.parametrize("said, left", [(["sub/"], ["b.py"]), (["sub"], ["b.py"]), (["."], BOTH), (["b.py/inner.c", "su"], BOTH[1:])])
def test_a_folder_named_whole(snap, tmp_path, said, left):
    """The last: a file in a repository inside this one, of which git only gives the folder."""
    rec = {"result": {"files_changed": said}, "attempts": TWO[:1], "cwd": snap["repo"]}
    assert left_unsaid(Paths(tmp_path / "hub"), rec, snap) == left


def test_an_earlier_list_counts_only_where_its_changes_do(snap, tmp_path_factory):
    p = Paths(tmp_path_factory.mktemp("hub"))
    first = "20270101-000000-aaaaaa"
    (p.runs / first).mkdir(parents=True)
    (p.runs / first / "run.json").write_text(json.dumps({"run_id": first, "result": {"files_changed": ["b.py"]}}), encoding="utf-8")
    rec = {"result": {"files_changed": ["sub/__init__.py"]}, "attempts": TWO[:1], "cwd": snap["repo"], "resumed_from": first}
    assert left_unsaid(p, rec, {**snap, "chain_from": first}) == []
    assert left_unsaid(p, {**rec, "run_id": "20270101-000000-bbbbbb"}, snap) == ["b.py"]                    # the lead committed in between: counted from this run's start


def test_a_run_told_of_its_second_folder_does_not_name_files_of_the_first():
    rec = {"run_id": "x", "changed_not_said": {"files": ["b.py"]}, beside.KEY: {"cwd": "/two"}}
    assert "changed_not_said" not in beside.record(rec)


def test_the_recap_names_five_of_them():
    res = {"changed_not_said": [f"{n}.py" for n in range(7)], "changed_not_said_more": 2}
    assert leadview.receipt_notes(res) == ["also changed, not in the agent's list: 0.py, 1.py, 2.py, 3.py, 4.py and 4 more"]
    assert leadview.receipt_notes({"changed_not_said": ["a\n`b"]}) == ["also changed, not in the agent's list: a 'b"]
