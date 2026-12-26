"""What lies in the project folder and is not in git is never written over when work goes in: ccx says no and touches nothing.
Real git, the real command line, fake sub-agents."""
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import accept, automerge, autonomy, inway  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run  # noqa: E402,F401
from test_autonomy_merge_commits import edit_record, snapshot  # noqa: E402

RULES = ".ccx/\nnotes.txt\nbuild\nout/\n"
FREE = "open('.gitignore','w').write('.ccx/\\n'); "
# {what: (what the run does, where the person's file is, the name that the answer gives)}
CASES = {"no longer ignored": (FREE + "open('notes.txt','w').write('theirs')", "notes.txt", "notes.txt"),
         "still ignored": ("import subprocess as s; open('notes.txt','w').write('theirs'); s.run(['git','add','-f','notes.txt'])", "notes.txt", "notes.txt"),
         "a folder of that name": (FREE + "import os; os.mkdir('build'); open('build/x','w').write('theirs')", "build", "build"),
         "a file for a folder": (FREE + "open('out','w').write('theirs')", "out/mine.txt", "out/mine.txt"),
         "never ignored": ("open('new.txt','w').write('theirs')", "new.txt", "new.txt")}
MINE = b"mine\r\nand only here\n"


def put(root, name):
    (root / name).parent.mkdir(exist_ok=True)
    (root / name).write_bytes(MINE)


@pytest.mark.parametrize("what", CASES)
def test_an_accept_writes_over_nothing_that_is_not_in_git(proj, what):  # noqa: F811
    do, name, said = CASES[what]
    proj.commit({".gitignore": RULES})
    run = proj.give(do + "; open('a.txt','w').write('two\\n')", "make it")["run_id"]
    put(proj.work, name)
    before = proj.state()
    out = proj.accept(run, code=2)
    assert said in out["refused"][0]["why"] and "nothing was touched" in out["refused"][0]["why"], out
    assert (proj.work / name).read_bytes() == MINE and proj.state()[:2] == before[:2]
    assert (proj.work / "a.txt").read_text(encoding="utf-8") == "one\n"
    (proj.work / name).rename(proj.work.parent / "kept")       # moved away as it says, and asked again
    if "/" in name:
        (proj.work / name).parent.rmdir()
    proj.accept(run)
    assert (proj.work / "a.txt").read_text(encoding="utf-8") == "two\n"


@pytest.mark.parametrize("what", CASES)
def test_nor_does_a_merge_by_ccx_itself(tmp_path, what):
    do, name, said = CASES[what]
    repo, run_id = repo_with_run(tmp_path, lines=0)
    (repo / ".gitignore").write_text(RULES, encoding="utf-8", newline="")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "rules")
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "merge", "-q", "--ff-only", "work")
    snapshot(run_id, wt)
    subprocess.run([sys.executable, "-c", do + "; open('a.py','a').write('y = 1\\n')"], cwd=wt, check=True)
    edit_record(run_id, checked_tree=full_tree(wt))
    put(repo, name)
    head = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"] is False and (repo / name).read_bytes() == MINE and git(repo, "rev-parse", "HEAD") == head, out
    assert any(said in x and "nothing was touched" in x for x in out["why_not"]), out["why_not"]


def test_both_ways_in_go_through_the_same_look(tmp_path):
    """Whatever else says no to a run before that."""
    repo, run_id = repo_with_run(tmp_path, lines=0)
    git(repo, "switch", "-qc", "side")
    (repo / "notes.txt").write_text("theirs", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "side")
    git(repo, "switch", "-q", "work")
    (repo / ".git" / "info" / "exclude").write_text("notes.txt\n", encoding="utf-8")
    put(repo, "notes.txt")
    out = autonomy.merge_branch(repo, "side", "m")
    assert (out["merged"], out["in_way"], out["conflicts"]) == (False, ["notes.txt"], []) and (repo / "notes.txt").read_bytes() == MINE
    with mock.patch.object(inway, "_git_z", return_value=(128, [])):                    # git does not say: then nothing is written
        out = autonomy.merge_branch(repo, "side", "m")
    assert (out["merged"], out["in_way"]) == (False, []) and "cannot tell" in out["error"] and (repo / "notes.txt").read_bytes() == MINE


def side(repo, change):
    """A branch `side` on which `change()` was done, and the work branch checked out again."""
    git(repo, "switch", "-qc", "side")
    change()
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-qm", "side")
    git(repo, "switch", "-q", "work")


def test_what_is_gits_is_not_in_the_way(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "f").write_text("1", encoding="utf-8")
    (repo / "d").mkdir()
    (repo / "d" / "x").write_text("1", encoding="utf-8")
    (repo / "Name.txt").write_text("1\n2\n3\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")

    def change():                                              # a folder for a file, a file for a folder, another spelling
        (repo / "f").unlink()
        (repo / "f").mkdir()
        (repo / "f" / "y").write_text("2", encoding="utf-8")
        (repo / "d" / "x").unlink()
        (repo / "d").rmdir()
        (repo / "d").write_text("2", encoding="utf-8")
        git(repo, "mv", "Name.txt", "name.txt")
        (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    side(repo, change)
    assert inway.by_merge(repo, "work", "side") == []
    assert autonomy.merge_branch(repo, "side", "m")["merged"] is True
    assert (repo / "f" / "y").is_file() and (repo / "d").is_file() and "name.txt" in os.listdir(repo)


@pytest.mark.parametrize("old_git", [False, True])
def test_the_project_is_a_folder_of_a_bigger_repository(tmp_path, old_git):
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "sub").mkdir()
    (repo / "sub" / "z").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "sub")
    side(repo, lambda: (repo / "sub" / "说明.txt").write_text("theirs", encoding="utf-8"))
    put(repo, "sub/说明.txt")
    real = inway._git_z
    with mock.patch.object(inway, "_git_z", lambda at, *a: (129, []) if old_git and a[0] == "merge-tree" else real(at, *a)):
        assert inway.by_merge(repo / "sub", "work", "side") == ["sub/说明.txt"]


def test_a_merge_that_stops_with_a_conflict_writes_over_nothing_either(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)

    def change():
        (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
        (repo / "notes.txt").write_text("theirs", encoding="utf-8")
    side(repo, change)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    git(repo, "commit", "-qam", "ours")
    (repo / ".git" / "info" / "exclude").write_text("notes.txt\n", encoding="utf-8")
    put(repo, "notes.txt")
    out = autonomy.merge_branch(repo, "side", "m")
    assert out["in_way"] == ["notes.txt"] and (repo / "notes.txt").read_bytes() == MINE and git(repo, "status", "--porcelain") == ""


def test_taking_a_merge_back_writes_over_nothing_that_was_made_since(tmp_path):
    """The merge removed a file and tells git to ignore it; the joint check made one of that name, and then failed."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "notes.txt").write_text("old", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")

    def change():
        (repo / "notes.txt").unlink()
        (repo / ".gitignore").write_text("notes.txt\n", encoding="utf-8")
    side(repo, change)
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    put(repo, "notes.txt")
    why, _ = accept._take_back(repo, "work", "refs/heads/work", head, prev)
    assert "notes.txt" in why and (repo / "notes.txt").read_bytes() == MINE and git(repo, "rev-parse", "HEAD") == head
    (repo / "notes.txt").unlink()
    assert accept._take_back(repo, "work", "refs/heads/work", head, prev) == (None, None)
    assert (repo / "notes.txt").read_text(encoding="utf-8") == "old"
