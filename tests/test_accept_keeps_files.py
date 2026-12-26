"""What lies in the project folder and is not in git is never written over when work goes in: ccx says no and touches nothing.
Real git, the real command line, fake sub-agents."""
import json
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
         "a file for a folder": (FREE + "open('out','w').write('theirs')", "out/mine.txt", "out/: "),
         "never ignored": ("open('new.txt','w').write('theirs')", "new.txt", "new.txt")}
MINE = b"mine\r\nand only here\n"


def put(root, name):
    (root / name).parent.mkdir(parents=True, exist_ok=True)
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
    with mock.patch.object(inway, "_run", side_effect=inway._Unknown):                    # git does not say: then nothing is written
        out = autonomy.merge_branch(repo, "side", "m")
    assert (out["merged"], out["in_way"]) == (False, []) and "cannot tell" in out["error"] and (repo / "notes.txt").read_bytes() == MINE


def git_is(old):
    """A git before 2.38, which cannot work a merge out beforehand; or this one, which has to: then nothing is worked out by hand."""
    real = inway._run

    def run(at, *args, **how):
        if args[0] == "merge-tree":
            raise inway._Unknown
        return real(at, *args, **how)
    return mock.patch.object(inway, "_run", run) if old else mock.patch.object(inway, "_by_hand", side_effect=AssertionError)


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
    for old_git in (False, True):
        with git_is(old_git):
            assert inway.by_merge(repo, "side") == []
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
    with git_is(old_git):
        assert inway.by_merge(repo / "sub", "side") == ["sub/说明.txt"]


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


def kept(repo, name, old_git):
    """The merge of `side` is refused because of this file, which stays."""
    put(repo, name)
    head = git(repo, "rev-parse", "HEAD")
    with git_is(old_git):
        out = autonomy.merge_branch(repo, "side", "m")
    assert name in out["in_way"], out
    assert (repo / name).read_bytes() == MINE and git(repo, "rev-parse", "HEAD") == head and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("old_git", [False, True])
def test_a_file_that_the_project_no_longer_tracks_and_the_work_changed(tmp_path, old_git):
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "conf.json").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")
    side(repo, lambda: (repo / "conf.json").write_text("theirs", encoding="utf-8"))
    git(repo, "rm", "-q", "--cached", "conf.json")
    (repo / ".gitignore").write_text("conf.json\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ours alone")
    kept(repo, "conf.json", old_git)


@pytest.mark.parametrize("old_git", [False, True])
@pytest.mark.parametrize("who", ["ours", "theirs"])
@pytest.mark.parametrize("to", ["new", "deep/old", "new/old"])
def test_a_new_file_that_git_moves_along_with_its_folder(tmp_path, old_git, to, who):
    repo, _ = repo_with_run(tmp_path, lines=0)
    git(repo, "config", "merge.directoryRenames", "true")
    (repo / "old").mkdir()
    for n in "123":
        (repo / "old" / n).write_text(f"{n}\n" * 9, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")

    def one():
        (repo / "old" / "notes.txt").write_text("one", encoding="utf-8")

    def other():
        git(repo, "mv", "old", "aside")
        (repo / to).parent.mkdir(exist_ok=True)
        git(repo, "mv", "aside", to)
    side(repo, one if who == "ours" else other)
    (other if who == "ours" else one)()
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ours")
    (repo / ".git" / "info" / "exclude").write_text("notes.txt\n", encoding="utf-8")
    kept(repo, f"{to}/notes.txt", old_git)


@pytest.mark.parametrize("old_git", [False, True])
def test_the_name_that_git_gives_one_side_of_a_conflict(tmp_path, old_git):
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "c").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")

    def change():
        (repo / "c").unlink()
        (repo / "c").mkdir()
        (repo / "c" / "x").write_text("2", encoding="utf-8")
    side(repo, change)
    (repo / "c").write_text("ours", encoding="utf-8")
    git(repo, "commit", "-qam", "ours")
    (repo / ".git" / "info" / "exclude").write_text("c~HEAD\n", encoding="utf-8")
    kept(repo, "c~HEAD", old_git)


@pytest.mark.skipif(sys.platform != "linux", reason="other systems have no names that are no text")
@pytest.mark.parametrize("old_git", [False, True])
def test_a_name_that_is_no_utf8(tmp_path, old_git):
    repo, _ = repo_with_run(tmp_path, lines=0)
    name = os.fsdecode(b"\xe9.txt")
    side(repo, lambda: (repo / name).write_text("theirs", encoding="utf-8"))
    (repo / ".git" / "info" / "exclude").write_text("*.txt\n", encoding="utf-8")
    put(repo, name)
    with git_is(old_git):
        out = autonomy.merge_branch(repo, "side", "m")
    assert out["in_way"] == ["\ufffd.txt"] and json.dumps(out, ensure_ascii=False).encode() and (repo / name).read_bytes() == MINE


@pytest.mark.skipif(os.name == "nt", reason="making a link takes a right there")
def test_a_link_where_a_folder_is_to_be(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)

    def change():
        (repo / "data").mkdir()
        (repo / "data" / "x").write_text("theirs", encoding="utf-8")
    side(repo, change)
    (tmp_path / "far").mkdir()
    (repo / "data").symlink_to(tmp_path / "far")
    (repo / ".git" / "info" / "exclude").write_text("data\n", encoding="utf-8")
    assert autonomy.merge_branch(repo, "side", "m")["in_way"] == ["data"] and (repo / "data").is_symlink()


def test_a_repository_of_its_own_stays_where_it_is_and_is_not_in_the_way(tmp_path):
    """Git leaves the folder of a submodule alone, when one comes in and when a merge that took one out is taken back."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    inner = repo / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "x").write_text("1", encoding="utf-8")
    git(inner, "add", ".")
    git(inner, "commit", "-qm", "inner")
    git(repo, "switch", "-qc", "side")
    git(repo, "-c", "advice.addEmbeddedRepo=false", "add", "inner")
    git(repo, "commit", "-qm", "side")
    git(repo, "switch", "-q", "work")
    assert (inner / "x").is_file()
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    assert head != prev and (inner / "x").read_text(encoding="utf-8") == "1"
    git(repo, "switch", "-qc", "none")
    git(repo, "rm", "-q", "--cached", "inner")
    git(repo, "commit", "-qm", "out")
    assert inway.by_tree(repo, "HEAD", head) == []


@pytest.mark.parametrize("old_git", [False, True])
def test_a_file_for_a_submodule(tmp_path, old_git):
    """Git deletes the whole folder then, commits that are only there and all."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    inner = repo / "inner"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "x").write_text("1", encoding="utf-8")
    git(inner, "add", ".")
    git(inner, "commit", "-qm", "inner")
    git(repo, "-c", "advice.addEmbeddedRepo=false", "add", "inner")
    git(repo, "commit", "-qm", "before")
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt"))
    git(tmp_path / "wt", "rm", "-q", "inner")
    (tmp_path / "wt" / "inner").write_text("theirs", encoding="utf-8")
    git(tmp_path / "wt", "add", ".")
    git(tmp_path / "wt", "commit", "-qm", "side")
    with git_is(old_git):
        out = autonomy.merge_branch(repo, "side", "m")
    assert out["in_way"] == ["inner/"] and (inner / "x").read_text(encoding="utf-8") == "1" and git(inner, "log", "--format=%s") == "inner", out


def test_what_cannot_be_told_is_no_and_is_said(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)
    side(repo, lambda: (repo / "n").write_text("1", encoding="utf-8"))
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    for how in ({"side_effect": UnicodeDecodeError("utf-8", b"x", 0, 1, "no")}, {"side_effect": PermissionError}):
        with mock.patch.object(inway, "blocked_parents", **how):
            assert inway.by_tree(repo, prev, head) is None
    with mock.patch.object(inway, "by_tree", return_value=None):
        why, _ = accept._take_back(repo, "work", "refs/heads/work", head, prev)
        assert "cannot tell" in why and git(repo, "rev-parse", "HEAD") == head and (repo / "n").is_file()
        assert "look yourself" in accept._by_hand(repo, "work", head, prev)
        git(repo, "reset", "-q", "--hard", prev)                                        # out by now: nothing to be careful about
        assert "no file is left to sort out" in accept._by_hand(repo, "work", head, prev)


def test_the_way_out_of_a_merge_that_somebody_amended_names_it_too(tmp_path):
    """`git revert` writes over an ignored file just as well."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "out").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt"))
    git(tmp_path / "wt", "rm", "-q", "out")
    git(tmp_path / "wt", "commit", "-qm", "side")
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    git(repo, "commit", "-q", "--amend", "-m", "mine")
    (repo / ".git" / "info" / "exclude").write_text("notes.txt\n", encoding="utf-8")
    put(repo, "out/notes.txt")
    said = accept._by_hand(repo, "work", head, prev)
    assert said.index("out/: move them away first") < said.index("revert"), said


def test_all_that_goes_with_a_folder_is_named(tmp_path):
    """Whoever moves only the first one away loses the others in the next step."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "out").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")

    def change():
        (repo / "out").unlink()
        (repo / "out").mkdir()
        (repo / "out" / "a").write_text("a", encoding="utf-8")
    side(repo, change)
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    for n in ("out/b", "out/c", "out/d/1", "out/d/2"):
        put(repo, n)
    (repo / ".git" / "info" / "exclude").write_text("out/\n", encoding="utf-8")
    assert inway.by_tree(repo, head, prev) == ["out/b", "out/c", "out/d/"]
    git(repo, "rm", "-q", "--cached", "out/a")
    git(repo, "commit", "-qm", "not git's")                # what git left over lies among the person's own then
    said = accept._by_hand(repo, "work", head, prev)
    assert "out/: move them away first" in said and "left over" not in said, said


def test_what_git_left_over_is_only_to_be_deleted(tmp_path):
    """The same bytes are in a commit; another file of that name is moved away."""
    repo, _ = repo_with_run(tmp_path, lines=0)
    (repo / "gone").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "before")
    side(repo, lambda: (repo / "gone").unlink())
    prev = git(repo, "rev-parse", "HEAD")
    head = autonomy.merge_branch(repo, "side", "m")["head"]
    for text, says, not_that in (("1", "delete what git left over: gone (", "move them away"), ("2", "gone: move them away first", "left over")):
        (repo / "gone").write_text(text, encoding="utf-8")
        said = accept._by_hand(repo, "work", head, prev)
        assert says in said and not_that not in said, said
    (repo / "gone").unlink()
    (repo / "same").write_text("1", encoding="utf-8")
    try:
        os.symlink("same", repo / "gone")
    except OSError:                                        # Windows without the right to make one
        return
    said = accept._by_hand(repo, "work", head, prev)
    assert "gone: move them away first" in said and "left over" not in said, said


def test_two_that_share_no_history_are_gits_to_refuse(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)
    git(repo, "switch", "-q", "--orphan", "side")
    (repo / "n").write_text("1", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "side")
    git(repo, "switch", "-q", "work")
    out = autonomy.merge_branch(repo, "side", "m")
    assert "unrelated histories" in out["error"] and "in_way" not in out


@pytest.mark.skipif(os.name == "nt", reason="the limit is another there")
def test_a_very_long_name(tmp_path):
    repo, _ = repo_with_run(tmp_path, lines=0)
    side(repo, lambda: (repo / ("n" * 255)).write_text("1", encoding="utf-8"))
    with git_is(True):
        assert autonomy.merge_branch(repo, "side", "m")["merged"] is True


def test_a_check_that_fails_after_it_made_what_the_merge_had_removed(proj):  # noqa: F811
    """The merge cannot be taken back without losing that file, so it stays, is not accepted, and the way out names the file first."""
    proj.commit({"notes.txt": "old\n", "a.txt": "one\n"})
    run = proj.give("import os; os.remove('notes.txt'); open('.gitignore','a').write('notes.txt\\n')", "no notes")["run_id"]
    before = proj.git("rev-parse", "HEAD")
    check = f'"{sys.executable}" -c "open(\'notes.txt\',\'wb\').write({MINE!r}); raise SystemExit(1)"'
    out = proj.accept(run, "--check", check, code=2)
    row = out["rollback_failed"][0]
    assert (proj.work / "notes.txt").read_bytes() == MINE and proj.git("rev-parse", "HEAD") != before
    assert "notes.txt" in row["why"] and "never written over" in row["why"] and "nothing was touched" not in row["why"], row
    said = json.dumps(out, ensure_ascii=False)
    assert said.index("move them away first") < said.index("take the merge out"), said


def test_the_others_of_a_batch_go_on(proj):  # noqa: F811
    proj.commit({".gitignore": RULES})
    one = proj.give(CASES["no longer ignored"][0], "make notes")["run_id"]
    two = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    put(proj.work, "notes.txt")
    out = proj.accept(one, two, code=2)
    assert len(out["refused"]) == 1 and (proj.work / "a.txt").read_text(encoding="utf-8") == "two\n", out
    assert (proj.work / "notes.txt").read_bytes() == MINE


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
