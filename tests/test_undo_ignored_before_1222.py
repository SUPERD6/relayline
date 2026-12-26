"""#1222: a file that git ignored when the run started is not in the snapshot's list of untracked files. When the
run changed a tracked .gitignore so that the file is no longer ignored (and, for the first case, `git add`ed it), undo
judged "was it there before" by the .gitignore of now, took the file for the run's new file and moved it aside. Now it
is judged by the .gitignore files of the start (the snapshot's base): what they ignored stays where it is. Real git in
a temp folder; no model, no real CLI."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import grants, snapshots, ui, workspace  # noqa: E402
from ccx.workspace import undo  # noqa: E402
from test_undo_shared_dir_833 import RID, end, env, start  # noqa: E402,F401  (env is a fixture)
from test_undo_staged_896 import git, index, read, status, trash, write  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")
SECRETS = ["secret.env", "sub dir/密 钥.env"]                # plain; a folder with a space, a Chinese name


def committed_ignore(repo, rules: str, where: str = ".gitignore") -> None:
    write(repo / where, rules)
    git(repo, "add", "--", where)
    git(repo, "commit", "-qm", f"ignore rules in {where}")


def drop_rule(repo, where: str = ".gitignore", text: str = "# nothing is ignored\n") -> None:
    write(repo / where, text)


@pytest.mark.parametrize("secret", SECRETS)
def test_an_ignored_file_the_run_added_after_loosening_gitignore_stays_on_disk(env, secret):
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n*.env\n")
    write(repo / secret, "token\n")                          # ignored: not in the snapshot's list
    start(repo, run_dir)
    drop_rule(repo)
    git(repo, "add", "--", secret)
    end(repo, p, run_dir, [".gitignore"])
    dry = undo(p, RID)
    assert dry["move_aside"] == [] and dry["restore"] == [".gitignore"] and dry["unstage"] == [secret]
    assert "may have been there before the run" in dry["warning"] and secret in dry["warning"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / secret) == "token\n" and not (trash(repo) / secret).exists()
    assert secret not in index(repo) and read(repo / ".gitignore") == "secret.env\n*.env\n"
    assert status(repo) == []                                # ignored again, and out of the index
    assert out["backed_up"] == [".gitignore"]
    done = json.loads((p.runs / RID / "undone.json").read_text(encoding="utf-8"))
    assert done["left_untracked"] == [secret]


@pytest.mark.parametrize("secret", SECRETS)
def test_an_ignored_file_that_loosening_gitignore_made_untracked_is_not_moved_aside(env, secret):
    repo, p, run_dir = env
    committed_ignore(repo, "*.env\n")
    write(repo / secret, "token\n")
    start(repo, run_dir)
    drop_rule(repo)
    write(repo / "new.txt", "the run's own new file\n")
    end(repo, p, run_dir, [".gitignore", "new.txt"])
    dry = undo(p, RID)
    assert dry["move_aside"] == ["new.txt"] and dry["restore"] == [".gitignore"]
    assert dry["left_ignored"] == [secret] and "or did when the run started" in dry["warning"]
    out = undo(p, RID, apply=True)
    assert out["applied"] and read(repo / secret) == "token\n" and not (repo / "new.txt").exists()
    assert read(trash(repo) / "new.txt") == "the run's own new file\n" and not (trash(repo) / secret).exists()
    assert status(repo) == []


def test_a_nested_gitignore_is_read_from_the_start_too(env):
    repo, p, run_dir = env
    committed_ignore(repo, "*.cache\n", "sub dir/.gitignore")
    write(repo / "sub dir/data.cache", "kept\n")
    start(repo, run_dir)
    write(repo / "outside.cache", "not ignored there: the nested rules do not reach it\n")
    drop_rule(repo, "sub dir/.gitignore")
    end(repo, p, run_dir, ["sub dir/.gitignore"])
    dry = undo(p, RID)
    assert dry["restore"] == ["sub dir/.gitignore"] and dry["move_aside"] == ["outside.cache"]
    assert dry["left_ignored"] == ["sub dir/data.cache"]


def test_a_file_the_run_made_that_the_start_rules_ignored_is_left_too_and_said(env):
    """Cannot be told from one that was there before: left, listed, never moved (less, not more)."""
    repo, p, run_dir = env
    committed_ignore(repo, "*.log\n")
    start(repo, run_dir)
    write(repo / "run.log", "made by the run\n")
    drop_rule(repo)
    end(repo, p, run_dir, [".gitignore", "run.log"])
    dry = undo(p, RID)
    assert dry["move_aside"] == [] and dry["left_ignored"] == ["run.log"]
    undo(p, RID, apply=True)
    assert read(repo / "run.log") == "made by the run\n"


def test_a_gitignore_the_run_deleted_is_read_from_the_start(env):
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    (repo / ".gitignore").unlink()
    end(repo, p, run_dir, [".gitignore"])
    dry = undo(p, RID)
    assert dry["restore"] == [".gitignore"] and dry["move_aside"] == [] and dry["left_ignored"] == ["secret.env"]


def test_a_gitignore_the_run_did_not_touch_changes_nothing(env):
    """The usual case: the same answer as before this change, and no `left_ignored`."""
    repo, p, run_dir = env
    committed_ignore(repo, "*.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    write(repo / "new.txt", "new\n")
    write(repo / "also.env", "ignored, made by the run\n")
    end(repo, p, run_dir, ["new.txt", "also.env"])
    dry = undo(p, RID)
    assert dry["move_aside"] == ["new.txt"] and "left_ignored" not in dry


def test_a_gitignore_the_run_made_only_adds_rules_and_changes_nothing(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    write(repo / ".gitignore", "*.txt\n")
    write(repo / "new.txt", "ignored now\n")
    end(repo, p, run_dir, [".gitignore", "new.txt"])
    dry = undo(p, RID)
    assert dry["move_aside"] == [".gitignore"] and "left_ignored" not in dry


def test_when_the_start_rules_cannot_be_read_nothing_is_moved(env, monkeypatch):
    """In doubt a file stays: the preview says so, and --apply does not move it."""
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    drop_rule(repo)
    write(repo / "new.txt", "new\n")
    end(repo, p, run_dir, [".gitignore", "new.txt"])
    from ccx import workspace
    real = workspace._git_z
    monkeypatch.setattr(workspace, "_git_z",
                        lambda cwd, *a: (128, []) if a[:1] == ("ls-tree",) and "-r" in a else real(cwd, *a))
    dry = undo(p, RID)
    assert dry["move_aside"] == [] and sorted(dry["left_ignored"]) == ["new.txt", "secret.env"]
    out = undo(p, RID, apply=True)
    assert read(repo / "secret.env") == "token\n" and read(repo / "new.txt") == "new\n" and out["applied"]


def test_the_page_names_it_first_and_says_partly_undone_afterwards(env):
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    drop_rule(repo)
    end(repo, p, run_dir, [".gitignore"])
    said = ui.undo_preview(p, RID)
    assert said["restore"] == [".gitignore"] and "left as they are" in said["not_checked"] and "secret.env" in said["not_checked"]
    undo(p, RID, apply=True)
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    pc = ui.piece_of_run(ui.Reader(p), {**rec, "mode": "write"}, None, 2e9, "t")
    assert pc["undo_left"] == {"left_ignored": ["secret.env"], "left_ignored_n": 1}


def test_a_gitignore_that_was_edited_again_is_left_with_all_the_rest(env):
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    drop_rule(repo)
    end(repo, p, run_dir, [".gitignore"])
    drop_rule(repo, text="# edited again after the run ended\n")
    dry = undo(p, RID)
    assert dry["restore"] == dry["move_aside"] == [] and dry["changed_since"] == [".gitignore"]
    assert undo(p, RID, apply=True)["applied"] is False and read(repo / "secret.env") == "token\n"


def test_a_gitignore_the_run_made_in_a_folder_unignores_what_the_start_ignored(env):
    repo, p, run_dir = env
    committed_ignore(repo, "*.env\n")
    write(repo / "sub/secret.env", "token\n")                # ignored by the root file at the start
    start(repo, run_dir)
    write(repo / "sub/.gitignore", "!*.env\n")               # the run's own new file: it un-ignores the secret
    end(repo, p, run_dir, ["sub/.gitignore"])
    dry = undo(p, RID)
    assert dry["move_aside"] == ["sub/.gitignore"] and dry["left_ignored"] == ["sub/secret.env"]
    undo(p, RID, apply=True)
    assert read(repo / "sub/secret.env") == "token\n" and not (repo / "sub/.gitignore").exists()


def test_an_untracked_gitignore_the_run_deleted_leaves_what_it_ignored_and_what_cannot_be_told(env):
    repo, p, run_dir = env
    write(repo / ".gitignore", "secret.env\n")                # never committed
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    (repo / ".gitignore").unlink()
    write(repo / "new.txt", "new\n")
    end(repo, p, run_dir, ["new.txt"])
    dry = undo(p, RID)
    assert dry["move_aside"] == [] and sorted(dry["left_ignored"]) == ["new.txt", "secret.env"]
    out = undo(p, RID, apply=True)
    assert out["applied"] is False and ".gitignore" in out["cannot_undo"]          # no copy of it was kept here: said, not "done"
    assert read(repo / "secret.env") == "token\n" and read(repo / "new.txt") == "new\n"


def test_an_untracked_gitignore_of_the_start_that_is_still_there_is_read(env):
    repo, p, run_dir = env
    write(repo / ".gitignore", "*.cache\n")                   # never committed, still there at the end
    write(repo / "sub dir/data.cache", "kept\n")
    start(repo, run_dir)
    write(repo / "sub dir/.gitignore", "!*.cache\n")          # the run's own new file: it un-ignores the cache
    write(repo / "new.txt", "new\n")
    end(repo, p, run_dir, ["sub dir/.gitignore", "new.txt"])
    dry = undo(p, RID)
    assert dry["left_ignored"] == ["sub dir/data.cache"]
    assert sorted(dry["move_aside"]) == ["new.txt", "sub dir/.gitignore"]


@pytest.mark.parametrize("how", ["the copy", "saved again", "no copy", "exclude"])
def test_rules_that_git_does_not_track_are_those_of_the_start_too(env, how):
    """An untracked .gitignore that the run edited is still there, but says something else now; so with `.git/info/exclude`."""
    repo, p, run_dir = env
    rules = repo / (".git/info/exclude" if how == "exclude" else ".gitignore")
    write(rules, "shop.db\n# mine\n")                         # never committed
    write(repo / "shop.db", "orders\n")
    start(repo, run_dir)
    if how != "no copy":
        snapshots.start(run_dir, repo)
    write(rules, "*.log\n# mine\n")
    write(repo / "new.txt", "new\n")
    end(repo, p, run_dir, [".gitignore", "new.txt"])
    if how == "saved again":
        write(rules, "*.log\n# mine\n\n\n\n*.tmp\n")
    dry = undo(p, RID)
    assert "shop.db" in dry["left_ignored"] and "shop.db" not in dry["move_aside"], dry
    assert how == "no copy" or dry["move_aside"] == ["new.txt"]
    undo(p, RID, apply=True)
    assert read(repo / "shop.db") == "orders\n" and (how == "no copy" or not (repo / "new.txt").exists())


@pytest.mark.parametrize("how", ["itself", "a folder of its own", "by exclude", "gone", "a new one", "not told", "not read", "other bytes"])
def test_rules_in_a_file_that_is_ignored_itself(env, how, monkeypatch):
    """git names such a .gitignore in none of its lists."""
    repo, p, run_dir = env
    rules = repo / (".venv/.gitignore" if how == "a folder of its own" else ".gitignore")
    said, kept = {"itself": ".gitignore\nshop.db\n", "a folder of its own": "*\n", "by exclude": "shop.db\n"}.get(how, ".gitignore\nshop.db\n"), rules.parent / "shop.db"
    if how in ("by exclude", "a new one"):
        write(repo / ".git/info/exclude", "/.gitignore\nsub/.gitignore\n" + ("shop.db\n" if how == "a new one" else ""))
    if how != "a new one":
        rules.parent.mkdir(exist_ok=True)
        rules.write_bytes(said.encode() + ("\u6570\u636e/\n".encode("gbk") if how == "other bytes" else b""))
    write(kept, "orders\n")
    if how == "not told":
        monkeypatch.setattr(workspace, "_unlisted_rules", lambda repo: None)
    if how == "not read":
        real = Path.read_bytes
        monkeypatch.setattr(Path, "read_bytes", lambda f: (_ for _ in ()).throw(PermissionError(13, "in use")) if f == rules else real(f))
    start(repo, run_dir)
    monkeypatch.undo()
    if how == "gone":
        rules.unlink()
    elif how == "a new one":
        write(rules, "!shop.db\n")
    else:
        write(rules, ".gitignore\n")
    write(repo / "new.txt", "new\n")
    end(repo, p, run_dir, ["new.txt"])
    dry = undo(p, RID)
    name = kept.relative_to(repo).as_posix()
    assert name in dry["left_ignored"] and name not in dry["move_aside"], dry
    assert how in ("not told", "not read") or dry["move_aside"] == ["new.txt"]
    grants.content_hash({}, json.loads((run_dir / "undo.json").read_text(encoding="utf-8")))


def test_a_gitignore_is_known_by_its_name_whatever_the_case_the_disk_folds():
    from ccx.workspace import _is_ignore_file
    assert [_is_ignore_file(n) for n in (".gitignore", "a/.GitIgnore", "sub dir/.gitignore", ".gitignore2", "x.gitignore")] \
        == [True, True, True, False, False]


def test_the_start_rules_are_read_whatever_git_variables_the_caller_has_set(env, monkeypatch):
    """ccx may run from a git hook, with GIT_DIR / GIT_WORK_TREE in its environment."""
    repo, p, run_dir = env
    committed_ignore(repo, "secret.env\n")
    write(repo / "secret.env", "token\n")
    start(repo, run_dir)
    drop_rule(repo)
    end(repo, p, run_dir, [".gitignore"])
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    dry = undo(p, RID)
    assert dry["left_ignored"] == ["secret.env"] and dry["move_aside"] == []
