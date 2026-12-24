"""#896, #897, #898: `ccx undo` after the usual git commands a run may use on its files.

#896: a path the run added to the git index (`git add` of a new file, the new name of a `git mv`) is not in the run's
base, so it cannot be checked out from it: the whole undo failed with `git checkout failed: ` and nothing after it.
#897: with git's rename detection only the new name of a `git mv` was listed: the old one, made again, was only moved
aside instead of being put back. #898: a file taken out of the index (`git rm --cached`) and left as the run ended was
said to have changed after the run. Real git in a temp folder; no model, no real CLI."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ui, viewdata  # noqa: E402
from ccx.workspace import undo  # noqa: E402
from test_undo_shared_dir_833 import RID, end, env, start  # noqa: E402,F401  (env is a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")
LATE = "changed again after it ended"
NAMES = [("new.txt", "b.txt"), ("新 文件.txt", "改 名 后.txt")]      # plain; with spaces and Chinese


def git(repo, *args) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=repo, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL)
    return r.stdout.decode("utf-8")


def index(repo) -> list[str]:
    return sorted(x for x in git(repo, "ls-files", "-z").split("\0") if x)


def status(repo) -> list[str]:
    """`git status` without ccx's own folder: what undo left different from the commit."""
    return sorted(x for x in git(repo, "status", "--porcelain", "-z", "--untracked-files=all").split("\0")
                  if x and not x[3:].startswith(".ccx/"))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def trash(repo) -> Path:
    return repo / ".ccx" / "undo" / RID


def commit(repo, name: str, text: str = "orig\n") -> None:
    write(repo / name, text)
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", f"add {name}")


def case_insensitive(repo) -> bool:
    probe = repo / "CaseProbe896"
    probe.write_text("", encoding="utf-8")
    try:
        return (repo / "caseprobe896").exists()
    finally:
        probe.unlink()


# ---- #896: what the run added to the index ----------------------------------------------------------------------

@pytest.mark.parametrize("new, _", NAMES)
def test_a_new_file_the_run_added_to_the_index_is_moved_aside_and_taken_out_of_it(env, new, _):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / new, "from the run\n")
    git(repo, "add", "--", new)
    end(repo, p, run_dir, [new])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([], [new], [new])
    assert "in the git index now but not before the run" in dry["warning"] and "also moved aside" in dry["warning"]
    out = undo(p, RID, apply=True)                     # raised `git checkout failed: ` before
    assert out["applied"] and out["move_aside"] == [new]
    assert not (repo / new).exists() and read(trash(repo) / new) == "from the run\n"
    assert new not in index(repo) and status(repo) == []


def test_a_staged_file_edited_again_before_the_end_keeps_its_last_content(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "new.txt", "staged\n")
    git(repo, "add", "new.txt")
    write(repo / "new.txt", "staged\nand edited, not staged\n")
    end(repo, p, run_dir, ["new.txt"])
    undo(p, RID, apply=True)
    assert read(trash(repo) / "new.txt") == "staged\nand edited, not staged\n" and status(repo) == []


@pytest.mark.parametrize("old, new", [("mine.py", "b.txt"), ("other.txt", "改 名 后.txt")])
def test_git_mv_puts_the_old_name_back_and_moves_the_new_one_aside(env, old, new):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "mv", "--", old, new)
    end(repo, p, run_dir, [old, new])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([old], [new], [new])
    out = undo(p, RID, apply=True)
    assert out["applied"]
    assert read(repo / old) == "orig\n" and not (repo / new).exists() and read(trash(repo) / new) == "orig\n"
    assert old in index(repo) and new not in index(repo) and status(repo) == []


def test_git_mv_into_another_folder_and_an_edit(env):
    repo, p, run_dir = env
    commit(repo, "src/deep/a.py")
    start(repo, run_dir)
    (repo / "lib").mkdir()
    git(repo, "mv", "src/deep/a.py", "lib/a.py")
    write(repo / "lib/a.py", "moved and edited\n")
    end(repo, p, run_dir, ["lib/a.py"])
    out = undo(p, RID, apply=True)
    assert (out["restore"], out["move_aside"]) == (["src/deep/a.py"], ["lib/a.py"])
    assert read(repo / "src/deep/a.py") == "orig\n" and read(trash(repo) / "lib/a.py") == "moved and edited\n"
    assert status(repo) == []


def test_a_file_untracked_before_the_run_that_it_added_to_the_index_stays_where_it_is(env):
    """Its content before the run was never recorded: undo takes it out of the index again and leaves the file."""
    repo, p, run_dir = env
    write(repo / "notes.txt", "mine, before the run\n")
    start(repo, run_dir)
    write(repo / "notes.txt", "mine, before the run\nthe run's line\n")
    git(repo, "add", "-A")
    end(repo, p, run_dir, [])
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["unstage"]) == ([], [], ["notes.txt"])
    assert "nothing_to_undo" not in dry
    assert "may have been there before the run (untracked then" in dry["warning"] and "notes.txt" in dry["warning"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / "notes.txt") == "mine, before the run\nthe run's line\n"
    assert "notes.txt" not in index(repo) and status(repo) == ["?? notes.txt"]
    assert not (trash(repo) / "notes.txt").exists()


@pytest.mark.parametrize("existed", [False, True], ids=["new", "untracked-at-start"])
def test_a_blocked_index_only_file_keeps_its_only_copy(env, existed):
    """#1471: a path left on disk under #896 has no move for the #900 refusal to catch."""
    repo, p, run_dir = env
    name = "d/notes.txt"
    if existed:
        write(repo / name, "untracked")
    start(repo, run_dir)
    write(repo / name, "only in the index")
    git(repo, "add", "--", name)
    (repo / name).unlink()
    write(repo / "mine.py", "another edit")
    end(repo, p, run_dir, [name, "mine.py"])
    (repo / "d").rmdir()
    write(repo / "d", "later file")

    dry = undo(p, RID)
    out = undo(p, RID, apply=True)
    assert read(repo / "d") == "later file"
    assert name in index(repo) and git(repo, "show", f":0:{name}") == "only in the index"
    if not existed:
        assert not out["applied"] and "not real folders now: d." in out["refused"]
        assert read(repo / "mine.py") == "another edit" and not (run_dir / "undone.json").exists()
        return
    assert dry["move_aside"] == [] and "cannot inspect" in dry["warning"]
    assert "takes them out of the index" not in dry["warning"]
    assert out["applied"] and out["not_restored"] == [name] and "NOT put back" in out["warning"]
    if os.name == "nt":
        assert f"Kept in the git index: {name}" in out["warning"]
    assert out["backed_up"] == ["mine.py"] and read(trash(repo) / "mine.py") == "another edit"
    assert read(repo / "mine.py") == "orig\n"
    done = json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))
    assert done["not_restored"] == [name] and "left_untracked" not in done


@pytest.mark.parametrize("original", ["untracked", "new", "gitlink"])
def test_a_directory_is_not_a_copy_of_a_staged_file(env, original):
    """#1471: only a gitlink names a commit. An empty folder cannot replace a staged blob."""
    repo, p, run_dir = env
    name = "notes"
    if original != "new":
        write(repo / name, "untracked")
    start(repo, run_dir)
    write(repo / name, "only in the index")
    git(repo, "add", "--", name)
    (repo / name).unlink()
    (repo / name).mkdir()
    if original == "gitlink":
        git(repo, "update-index", "--cacheinfo", f"160000,{git(repo, 'rev-parse', 'HEAD').strip()},{name}")
    write(repo / "mine.py", "another edit")
    end(repo, p, run_dir, [name, "mine.py"])

    dry = undo(p, RID)
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / "mine.py") == "orig\n" and read(trash(repo) / "mine.py") == "another edit"
    assert (repo / name).is_dir() and not list((repo / name).iterdir()) and dry["move_aside"] == []
    done = json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))
    if original == "gitlink":
        assert name not in index(repo) and "not_restored" not in out and done["left_untracked"] == [name]
    else:
        assert name in index(repo) and git(repo, "show", f":0:{name}") == "only in the index"
        assert "takes them out of the index" not in dry["warning"] and name in dry["warning"]
        assert done["not_restored"] == out["not_restored"] == [name] and "left_untracked" not in done
        assert f"Kept in the git index: {name}" in out["warning"]


@pytest.mark.parametrize("existed", [True, False], ids=["untracked", "new"])
def test_a_directory_replacing_a_staged_file_after_preview_keeps_the_index(env, existed):
    from ccx import workspace
    repo, p, run_dir = env
    name = "notes"
    if existed:
        write(repo / name, "untracked")
    start(repo, run_dir)
    write(repo / name, "staged")
    git(repo, "add", "--", name)
    write(repo / "mine.py", "independent")
    end(repo, p, run_dir, [name, "mine.py"])

    def replace(plan):
        assert plan["unstage"] == [name] and plan["move_aside"] == ([] if existed else [name])
        (repo / name).unlink()
        (repo / name).mkdir()

    out = workspace._undo(p, RID, apply=True, check_plan=replace)
    assert name in index(repo) and git(repo, "show", f":0:{name}") == "staged"
    assert (repo / name).is_dir() and out["move_aside"] == [] and read(repo / "mine.py") == "orig\n"
    done = json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))
    assert done["not_restored"] == out["not_restored"] == [name] and "left_untracked" not in done
    assert f"Kept in the git index: {name}" in out["warning"]


def test_the_page_sends_a_file_only_taken_out_of_the_index_to_the_terminal(env):
    repo, p, run_dir = env
    write(repo / "notes.txt", "mine\n")
    start(repo, run_dir)
    git(repo, "add", "-A")
    end(repo, p, run_dir, [])
    with pytest.raises(LookupError, match="take files out of the git index.*notes.txt"):
        ui.undo_preview(p, RID)


def test_a_staged_new_file_edited_after_the_run_ended_is_left_whole(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "new.txt", "from the run\n")
    git(repo, "add", "new.txt")
    end(repo, p, run_dir, ["new.txt"])
    write(repo / "new.txt", "from the run\nyours, after it\n")
    dry = undo(p, RID)
    assert dry["left_alone"] == ["new.txt"] and "unstage" not in dry and dry["move_aside"] == []
    undo(p, RID, apply=True)
    assert read(repo / "new.txt") == "from the run\nyours, after it\n" and "new.txt" in index(repo)


def test_a_failed_checkout_says_what_git_said_and_changes_no_file(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "mine.py", "by the run\n")
    write(repo / "new.txt", "from the run\n")
    git(repo, "add", "new.txt")
    end(repo, p, run_dir, ["mine.py", "new.txt"])
    lock = Path(git(repo, "rev-parse", "--absolute-git-dir").strip()) / "index.lock"
    lock.write_text("", encoding="utf-8")                   # another git command is running: checkout must fail
    try:
        with pytest.raises(RuntimeError) as e:
            undo(p, RID, apply=True)
    finally:
        lock.unlink()
    msg = str(e.value)
    assert msg.startswith("git checkout failed") and "index.lock" in msg        # git's own reason, not empty
    assert "no file was moved aside or taken out of the index" in msg and str(trash(repo)) in msg
    assert read(repo / "mine.py") == "by the run\n" and read(repo / "new.txt") == "from the run\n"
    assert "new.txt" in index(repo) and not (run_dir / "undone.json").exists()
    out = undo(p, RID, apply=True)                         # nothing in the way any more: it goes through
    assert out["applied"] and read(repo / "mine.py") == "orig\n" and status(repo) == []


# ---- #897: `git mv a b`, then a made again ------------------------------------------------------------------------

@pytest.mark.parametrize("old, new", [("mine.py", "b.txt"), ("other.txt", "改 名 后.txt")])
def test_a_name_moved_away_and_made_again_is_put_back_not_moved_aside(env, old, new):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "mv", "--", old, new)
    write(repo / old, "RECREATED\n")
    end(repo, p, run_dir, [old, new])
    dry = undo(p, RID)
    assert old in dry["restore"] and old not in dry["move_aside"] and dry["move_aside"] == [new]
    out = undo(p, RID, apply=True)
    assert out["backed_up"] == [old]
    assert read(repo / old) == "orig\n" and read(trash(repo) / old) == "RECREATED\n"
    assert read(trash(repo) / new) == "orig\n" and not (repo / new).exists() and status(repo) == []


def test_a_name_made_again_and_edited_after_the_run_is_left_whole(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "b.txt")
    write(repo / "mine.py", "RECREATED\n")
    end(repo, p, run_dir, ["mine.py", "b.txt"])
    write(repo / "mine.py", "RECREATED\nyours, after it\n")
    dry = undo(p, RID)
    assert dry["left_alone"] == ["mine.py"] and "mine.py" not in dry["restore"] + dry["move_aside"]
    undo(p, RID, apply=True)
    assert read(repo / "mine.py") == "RECREATED\nyours, after it\n" and not (repo / "b.txt").exists()


def test_with_diff_renames_set_in_the_config_the_old_name_is_still_listed(env):
    repo, p, run_dir = env
    git(repo, "config", "diff.renames", "copies")
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "b.txt")
    end(repo, p, run_dir, [])
    assert undo(p, RID)["restore"] == ["mine.py"]


# ---- #898: out of the index, still on disk ------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["mine.py", "sub dir/文件 一.txt"])
def test_a_file_taken_out_of_the_index_and_left_alone_after_the_run_is_put_back(env, name):
    repo, p, run_dir = env
    if name != "mine.py":
        commit(repo, name)
    start(repo, run_dir)
    git(repo, "rm", "-q", "--cached", "--", name)
    write(repo / name, "rewritten by the run\n")
    end(repo, p, run_dir, [name])
    dry = undo(p, RID)
    assert "left_alone" not in dry and "nothing_to_undo" not in dry and LATE not in dry["warning"]
    assert dry["restore"] == [name] and dry["move_aside"] == []
    out = undo(p, RID, apply=True)
    assert out["backed_up"] == [name] and read(trash(repo) / name) == "rewritten by the run\n"
    assert read(repo / name) == "orig\n" and name in index(repo) and status(repo) == []


def test_git_rm_then_made_again_is_put_back(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "rm", "-q", "mine.py")
    write(repo / "mine.py", "made again\n")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert dry["restore"] == ["mine.py"] and "left_alone" not in dry
    undo(p, RID, apply=True)
    assert read(repo / "mine.py") == "orig\n" and read(trash(repo) / "mine.py") == "made again\n"


def test_a_file_taken_out_of_the_index_and_edited_after_the_run_is_still_left(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "rm", "-q", "--cached", "mine.py")
    write(repo / "mine.py", "rewritten by the run\n")
    end(repo, p, run_dir, ["mine.py"])
    write(repo / "mine.py", "rewritten by the run\nyours, after it\n")
    dry = undo(p, RID)
    assert dry["left_alone"] == ["mine.py"] and LATE in dry["nothing_to_undo"]
    undo(p, RID, apply=True)
    assert read(repo / "mine.py") == "rewritten by the run\nyours, after it\n"


def test_out_of_the_index_with_line_ending_conversion_is_compared_as_git_stores_it(env):
    """The end tree holds what git would add (CRLF made LF here): the file on disk is read the same way."""
    repo, p, run_dir = env
    git(repo, "config", "core.autocrlf", "true")
    start(repo, run_dir)
    git(repo, "rm", "-q", "--cached", "mine.py")
    (repo / "mine.py").write_bytes(b"rewritten\r\nby the run\r\n")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert dry["restore"] == ["mine.py"] and "left_alone" not in dry


# ---- case only (one file on Windows and macOS, two on Linux) ------------------------------------------------------

def test_a_case_only_git_mv_is_put_back_under_its_old_name(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "Mine.py")
    write(repo / "Mine.py", "renamed and edited\n")
    end(repo, p, run_dir, ["Mine.py"])
    dry = undo(p, RID)
    assert dry["restore"] == ["mine.py"] and dry["unstage"] == ["Mine.py"]
    if case_insensitive(repo):                # one file: put back, the other spelling's index entry removed, no move
        assert dry["move_aside"] == [] and dry["aliases"] == {"Mine.py": "mine.py"}
        assert "only that index entry goes: Mine.py" in dry["warning"]
    else:                                     # two files: the new one is the run's
        assert dry["move_aside"] == ["Mine.py"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / "mine.py") == "orig\n"
    assert "mine.py" in os.listdir(repo) and "Mine.py" not in os.listdir(repo)
    kept = trash(repo) / "Mine.py" if not case_insensitive(repo) else trash(repo) / "mine.py"
    assert read(kept) == "renamed and edited\n"
    assert index(repo) == ["later.txt", "mine.py", "other.txt"] and status(repo) == []


def test_a_case_only_git_mv_edited_after_the_run_keeps_the_edit(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "Mine.py")
    end(repo, p, run_dir, ["Mine.py"])
    write(repo / "Mine.py", "yours, after the run\n")
    dry = undo(p, RID)
    if case_insensitive(repo):                # one file: left whole, its index entry too
        assert dry["left_alone"] == ["Mine.py", "mine.py"] and "nothing_to_undo" in dry
    else:                                     # two files: the gone old name comes back, the edited one stays
        assert dry["left_alone"] == ["Mine.py"] and dry["restore"] == ["mine.py"]
    undo(p, RID, apply=True)
    assert "Mine.py" in os.listdir(repo) and read(repo / "Mine.py") == "yours, after the run\n"
    assert "Mine.py" in index(repo)


def test_a_case_only_rename_out_of_the_index_left_alone_after_the_run_is_put_back(env):
    """#898 under another spelling: `git rm --cached mine.py`, renamed MINE.py and rewritten; nobody touched it after
    the run. Where case does not count that is one file, the run's own work: put back, the rewrite in the copy."""
    repo, p, run_dir = env
    if not case_insensitive(repo):
        pytest.skip("needs a case-insensitive file system")
    start(repo, run_dir)
    git(repo, "rm", "-q", "--cached", "mine.py")
    (repo / "mine.py").rename(repo / "MINE.py")
    write(repo / "MINE.py", "rewritten\n")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert "left_alone" not in dry and dry["restore"] == ["mine.py"] and dry["aliases"] == {"MINE.py": "mine.py"}
    undo(p, RID, apply=True)
    assert read(repo / "mine.py") == "orig\n" and read(trash(repo) / "mine.py") == "rewritten\n" and status(repo) == []


def test_a_case_only_git_mv_whose_copy_fails_stays_as_it_is_in_the_index_too(env, monkeypatch):
    repo, p, run_dir = env
    if not case_insensitive(repo):
        pytest.skip("needs a case-insensitive file system")
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "Mine.py")
    write(repo / "Mine.py", "renamed and edited\n")
    end(repo, p, run_dir, ["Mine.py"])

    def broken(src, dst, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(shutil, "copy2", broken)
    out = undo(p, RID, apply=True)
    assert out["not_restored"] == ["mine.py"]
    assert "Mine.py" in os.listdir(repo) and read(repo / "Mine.py") == "renamed and edited\n"
    assert "Mine.py" in index(repo) and "mine.py" not in index(repo)


@pytest.mark.parametrize("unreadable,when", [
    ("Mine.py", "from-start"), ("mine.py", "from-start"), ("Mine.py", "first-only"), ("mine.py", "first-only"),
    ("Mine.py", "after-pairing"), ("mine.py", "after-pairing"), (".", "listing"),
])
def test_a_failed_inspection_keeps_both_spellings(env, monkeypatch, unreadable, when):
    from ccx import workspace
    repo, p, run_dir = env
    if not case_insensitive(repo):
        pytest.skip("needs a case-insensitive file system")
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "Mine.py")
    write(repo / "Mine.py", "staged")
    git(repo, "add", "Mine.py")
    write(repo / "Mine.py", "working")
    write(repo / "other.txt", "another edit")
    write(repo / "new.txt", "new")
    git(repo, "add", "new.txt")
    end(repo, p, run_dir, ["Mine.py", "other.txt", "new.txt"])
    same_files = workspace._same_files
    inspect = os.listdir if when == "listing" else os.lstat
    failed = []

    def denied(path, *args, **kwargs):
        # Windows Path equality ignores case. Fail only the exact spelling.
        if str(path) == str(repo / unreadable) and (when == "from-start" or not failed):
            failed.append(unreadable)
            raise PermissionError("cannot inspect this spelling")
        return inspect(path, *args, **kwargs)

    def pair(*args):
        pairs = same_files(*args)
        if pairs.get("Mine.py") == "mine.py":
            patch.setattr(os, "lstat", denied)
        return pairs

    with monkeypatch.context() as patch:
        if when == "listing":
            patch.setattr(os, "listdir", denied)
        elif when != "after-pairing":
            patch.setattr(os, "lstat", denied)
        else:
            patch.setattr(workspace, "_same_files", pair)
        out = undo(p, RID, apply=True)
    assert "Mine.py" in os.listdir(repo) and read(repo / "Mine.py") == "working"
    assert index(repo) == ["Mine.py", "later.txt", "other.txt"] and git(repo, "show", ":0:Mine.py") == "staged"
    assert failed and out.get("aliases") == {"Mine.py": "mine.py"}
    assert out["applied"] and sorted(out["not_restored"]) == ["Mine.py", "mine.py"] and out["move_aside"] == ["new.txt"]
    assert "only that index entry goes" not in out["warning"]
    assert "also puts back into the git index" not in out["warning"]
    if os.name == "nt":
        assert out["warning"].endswith("Kept in the git index: Mine.py")
    assert out["backed_up"] == ["other.txt"] and read(repo / "other.txt") == "orig\n"
    assert read(trash(repo) / "other.txt") == "another edit" and read(trash(repo) / "new.txt") == "new"
    assert json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))["not_restored"] == out["not_restored"]


# ---- review of #1209 -------------------------------------------------------------------------------------------

def test_a_nested_repository_from_before_the_run_that_it_added_is_never_moved(env):
    """`ls-files --others` lists a nested repository as `sub/`, `git add -A` turns it into `sub`."""
    repo, p, run_dir = env
    sub = repo / "sub"
    sub.mkdir()
    git(sub, "init", "-q")
    write(sub / "x.txt", "the nested repo's own\n")
    git(sub, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", "x.txt")
    git(sub, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "s")
    start(repo, run_dir)
    git(repo, "add", "-A")
    end(repo, p, run_dir, [])
    dry = undo(p, RID)
    assert (dry["move_aside"], dry["unstage"]) == ([], ["sub"])
    undo(p, RID, apply=True)
    assert read(sub / "x.txt") == "the nested repo's own\n" and "sub" not in index(repo)


def test_an_ignored_file_the_run_forced_into_the_index_stays_where_it_is(env):
    """Ignored files are not in the snapshot's list: whether it was there before cannot be told, so it stays."""
    repo, p, run_dir = env
    commit(repo, ".gitignore", "secret.env\n")
    write(repo / "secret.env", "key\n")
    start(repo, run_dir)
    git(repo, "add", "-f", "secret.env")
    end(repo, p, run_dir, [])
    dry = undo(p, RID)
    assert (dry["move_aside"], dry["unstage"]) == ([], ["secret.env"]) and "ignored by git" in dry["warning"]
    undo(p, RID, apply=True)
    assert read(repo / "secret.env") == "key\n" and "secret.env" not in index(repo)


def test_what_was_only_taken_out_of_the_index_is_recorded_and_the_page_says_partly_undone(env):
    repo, p, run_dir = env
    write(repo / "notes.txt", "mine\n")
    start(repo, run_dir)
    write(repo / "notes.txt", "mine\nthe run's\n")
    git(repo, "add", "-A")
    end(repo, p, run_dir, [])
    undo(p, RID, apply=True)
    assert json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))["left_untracked"] == ["notes.txt"]
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    pc = ui.piece_of_run(ui.Reader(p), {**rec, "mode": "write"}, None, 2e9, "t")
    assert pc["undo_left"] == {"left_untracked": ["notes.txt"], "left_untracked_n": 1}


def test_a_failed_update_index_says_what_was_put_back_and_moves_nothing(env, monkeypatch):
    from ccx import workspace
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / "mine.py", "by the run\n")
    write(repo / "new.txt", "from the run\n")
    git(repo, "add", "new.txt")
    end(repo, p, run_dir, ["mine.py", "new.txt"])
    real = workspace._git_said

    def failing(cwd, *args):
        return (128, "fatal: simulated") if "update-index" in args else real(cwd, *args)
    monkeypatch.setattr(workspace, "_git_said", failing)
    with pytest.raises(RuntimeError) as e:
        undo(p, RID, apply=True)
    msg = str(e.value)
    assert msg.startswith("git update-index failed: new.txt are still in the git index and no new file was moved")
    assert "put back already: mine.py" in msg and "fatal: simulated" in msg and str(trash(repo)) in msg
    assert read(repo / "mine.py") == "orig\n" and read(trash(repo) / "mine.py") == "by the run\n"
    assert read(repo / "new.txt") == "from the run\n" and "new.txt" in index(repo)
    assert not (run_dir / "undone.json").exists()


def test_what_the_run_added_under_ccx_is_never_moved(env):
    """#871: `.ccx/` is ccx's own folder (copies, other sessions' worktrees); with it not ignored, `git add -A` takes it."""
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / ".ccx" / "undo" / "other-run" / "mine.py", "another undo's copy\n")
    git(repo, "add", "-A")
    end(repo, p, run_dir, [])
    dry = undo(p, RID)
    assert dry["move_aside"] == [] and dry["unstage"] == [".ccx/undo/other-run/mine.py"]
    undo(p, RID, apply=True)
    assert read(repo / ".ccx" / "undo" / "other-run" / "mine.py") == "another undo's copy\n"
    assert index(repo) == ["later.txt", "mine.py", "other.txt"]


def test_a_file_under_an_ignored_folder_counts_as_ignored(env):
    repo, p, run_dir = env
    commit(repo, ".gitignore", "build/\n")
    start(repo, run_dir)
    write(repo / "build" / "out file.txt", "built\n")
    git(repo, "add", "-f", "--", "build/out file.txt")
    end(repo, p, run_dir, [])
    assert undo(p, RID)["move_aside"] == []
    undo(p, RID, apply=True)
    assert read(repo / "build" / "out file.txt") == "built\n" and "build/out file.txt" not in index(repo)


def test_both_pages_list_every_kind_of_file_an_undo_left():
    static = Path(ui.__file__).parent / "ui_static"
    for page in ("app.js", "workbench.js"):
        text = (static / page).read_text(encoding="utf-8")
        assert all(f'"{k}"' in text for k in viewdata.UNDO_LISTS), page


def test_missing_case_pair_at_backup_time_keeps_the_staged_spelling(env):
    from ccx import workspace
    repo, p, run_dir = env
    if not case_insensitive(repo):
        pytest.skip("needs a case-insensitive file system")
    start(repo, run_dir)
    git(repo, "mv", "mine.py", "Mine.py")
    write(repo / "Mine.py", "staged")
    git(repo, "add", "Mine.py")
    write(repo / "Mine.py", "working")
    write(repo / "other.txt", "independent")
    end(repo, p, run_dir, ["Mine.py", "other.txt"])

    def moved(plan):
        assert plan["aliases"] == {"Mine.py": "mine.py"}
        (repo / "Mine.py").rename(repo.parent / "moved-working-file")

    out = workspace._undo(p, RID, apply=True, check_plan=moved)
    assert "Mine.py" in index(repo) and git(repo, "show", ":0:Mine.py") == "staged"
    assert not (repo / "Mine.py").exists()
    assert read(repo / "other.txt") == "orig\n" and out["backed_up"] == ["other.txt"]
    assert sorted(out["not_restored"]) == ["Mine.py", "mine.py"]
    assert json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))["not_restored"] == out["not_restored"]


@pytest.mark.skipif(os.name != "nt", reason="Windows recovery copies")
@pytest.mark.parametrize("renamed", [False, True])
def test_an_edit_after_backup_is_preserved_with_its_index_entry(env, monkeypatch, renamed):
    from ccx import workspace

    repo, p, run_dir = env
    if renamed and not case_insensitive(repo):
        pytest.skip("needs a case-insensitive file system")
    start(repo, run_dir)
    name = "mine.py"
    if renamed:
        git(repo, "mv", name, "Mine.py")
        name = "Mine.py"
    write(repo / name, "staged")
    git(repo, "add", name)
    write(repo / name, "working")
    write(repo / "other.txt", "independent")
    end(repo, p, run_dir, [name, "other.txt"])
    copy = workspace._copy_aside
    changed = []

    def next_copy(src, target):
        copy(src, target)
        if src.name == "other.txt":
            current = repo / name
            old = current.stat()
            write(current, "updated")  # Same size and timestamp as the copy, but different bytes.
            os.utime(current, ns=(old.st_atime_ns, old.st_mtime_ns))
            changed.append(True)

    monkeypatch.setattr(workspace, "_copy_aside", next_copy)
    out = undo(p, RID, apply=True)
    assert changed == [True] and read(repo / name) == "updated"
    assert name in index(repo) and git(repo, "show", f":0:{name}") == "staged"
    assert "mine.py" in out["not_restored"] and read(repo / "other.txt") == "orig\n"
    if renamed:
        assert name in out["not_restored"] and "only that index entry goes" not in out["warning"]
