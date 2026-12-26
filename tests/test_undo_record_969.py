"""#969: what an `--apply` left undone has to be in `undone.json`, or the page says "Undone". Real git in a
temp folder; no model, no real CLI."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ui, workspace  # noqa: E402
from ccx.workspace import undo  # noqa: E402
import test_undo_chain_gap_890 as gap  # noqa: E402
from test_ui_undo_partial_892 import offers_undo, piece  # noqa: E402
from test_undo_shared_dir_833 import RID, _git, end, start  # noqa: E402
from test_undo_shared_dir_833 import env as env833  # noqa: E402,F401

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="the undo snapshot needs git")


def quiet(repo):
    """No background git process of this test's repo outlives a command."""
    _git(repo, "config", "gc.auto", "0")
    _git(repo, "config", "maintenance.auto", "false")


@pytest.fixture
def env(env833):  # noqa: F811
    quiet(env833[0])
    return env833


def record(p, rid=RID):
    return json.loads((p.runs / rid / "undone.json").read_text(encoding="utf-8"))


def copy_fails_for(monkeypatch, name):
    """The stand-in for a full disk: copying that one file raises, every other copy is the real one."""
    real = shutil.copy2

    def flaky(src, dst, **kw):
        if Path(src).name == name:
            raise OSError("disk full")
        return real(src, dst, **kw)
    monkeypatch.setattr(shutil, "copy2", flaky)


def move_fails_for(monkeypatch, name):
    """In use by another program just then: that new file of the run cannot be moved aside, when the rest is done already."""
    real = workspace._move_new

    def held(repo, src, dst):
        if src.name == name:
            raise FileExistsError(name)
        return real(repo, src, dst)
    monkeypatch.setattr(workspace, "_move_new", held)


def test_a_file_that_cannot_be_moved_puts_the_rest_back_as_it_was(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "new.txt"])
    move_fails_for(monkeypatch, "new.txt")
    out = undo(p, RID, apply=True)
    assert out["not_moved"] == ["new.txt"] and workspace.undo_exit(out) == 2
    assert (repo / "new.txt").exists() and (repo / "mine.py").read_text(encoding="utf-8") == "by agent\n"
    assert "new.txt" in out["refused"] and "every file is as it was" in out["refused"] and not (run_dir / "undone.json").exists()
    assert offers_undo(piece(p, run_dir))


def test_a_file_that_git_hides_is_recorded_and_the_page_says_partly(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    monkeypatch.setattr(workspace.lineends, "hidden", lambda *_: ["other.txt"])
    out = undo(p, RID, apply=True)
    assert out["applied"] and out["hidden_from_git"] == ["other.txt"] and workspace.undo_exit(out) == 2
    pc = piece(p, run_dir)
    assert pc["undone"] and pc["undo_left"] == {"not_restored": ["other.txt"], "not_restored_n": 1} and not offers_undo(pc)


def test_a_file_whose_copy_failed_keeps_the_rest_as_it_is_too(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "other.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "other.txt"])
    copy_fails_for(monkeypatch, "mine.py")
    out = undo(p, RID, apply=True)
    assert out["not_restored"] == ["mine.py"] and "mine.py" in out["refused"] and workspace.undo_exit(out) == 2
    assert (repo / "other.txt").read_text(encoding="utf-8") == "by agent\n" and not (run_dir / "undone.json").exists()
    assert offers_undo(piece(p, run_dir))


@pytest.mark.parametrize("how", ["add", "commit"])
def test_a_new_file_of_the_run_that_was_only_given_to_git_later_goes_too(env, how):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new é.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "new é.py"])
    _git(repo, "add", "new é.py")
    if how == "commit":
        _git(repo, "commit", "-qm", "lead")
    out = undo(p, RID, apply=True)
    assert out["move_aside"] == ["new é.py"] and "left_alone" not in out and not (repo / "new é.py").exists()
    assert not {"new_left", "not_undone"} & set(record(p))
    pc = piece(p, run_dir)
    assert pc["undone"] and "undo_left" not in pc


def test_files_the_run_did_not_make_are_not_in_new_left(env):
    repo, p, run_dir = env
    (repo / "before.txt").write_text("untracked before the run\n", encoding="utf-8")
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    (repo / "after.txt").write_text("another session, after the run\n", encoding="utf-8")
    _git(repo, "add", "before.txt", "after.txt")
    out = undo(p, RID, apply=True)
    assert out["left_alone"] == ["after.txt", "before.txt"]
    assert "new_left" not in record(p) and "not_restored" not in record(p)
    pc = piece(p, run_dir)
    assert pc["undone"] and "undo_unreadable" not in pc and "undo_left" not in pc


def test_a_changed_tracked_file_keeps_the_rest_as_it_is_too(env):
    """The run took mine.py out of the index (it is untracked at its end), someone added it again afterwards,
    with other text: nothing is undone, and nothing is recorded."""
    repo, p, run_dir = env
    start(repo, run_dir)
    _git(repo, "rm", "-q", "--cached", "mine.py")
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "other.txt").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "other.txt"])
    (repo / "mine.py").write_text("later\n", encoding="utf-8")
    _git(repo, "add", "mine.py")
    assert undo(p, RID, apply=True)["changed_since"] == ["mine.py"]
    assert (repo / "other.txt").read_text(encoding="utf-8") == "by agent\n" and not (run_dir / "undone.json").exists()


def test_the_records_of_runs_undone_together_get_the_new_lists_too(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    repo, p = gap.env.__wrapped__(tmp_path, monkeypatch)
    quiet(repo)
    gap.first_run(repo, p)
    gap.cache(repo)
    gap.resume(repo, p, gap.SECOND, gap.FIRST)
    monkeypatch.setattr(workspace.lineends, "hidden", lambda *_: ["other.txt"])
    assert undo(p, gap.FIRST, apply=True)["also_undone"] == [gap.SECOND]
    first, second = record(p, gap.FIRST), record(p, gap.SECOND)
    for done in (first, second):
        assert done["not_restored"] == ["other.txt"]
    assert "lists_scope" not in first and second["lists_scope"] == "group"


@pytest.mark.parametrize("content", [
    '{"ts": 5, "not_restored": "mine.py"}', '{"ts": 5, "new_left": [1]}', '{"ts": 5, "new_left": null}',
    '{"ts": 5, "not_restored": {"a": 1}}',
])
def test_a_new_key_of_the_wrong_shape_is_unreadable_not_an_error(env, content):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, [])
    (run_dir / "undone.json").write_text(content, encoding="utf-8")
    pc = piece(p, run_dir)
    assert pc["undo_unreadable"] is True and "undone" not in pc and "undo_left" not in pc


def test_the_new_words_exist_in_both_languages():
    s = json.loads((Path(ui.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
    for k in ("j_undo_unrestored", "j_undo_new_left"):
        for lg in ("zh", "en"):
            assert k in s[lg], f"{lg}: {k}"
