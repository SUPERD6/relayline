"""#833: in a folder other sessions write to, `ccx undo` leaves what appeared or changed after the run ended as it is
and says which files those are, and keeps a copy of a tracked file's current content before putting it back (what was
written during the run cannot be told apart). Real git in a temp folder; the end-to-end tests use the fake codex."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import ledger
from ccx.config import Paths
from ccx.workspace import mark_run_end, undo, undo_snapshot

OLD_WARNING = "also reverts any edits you made to these files after the run"     # still said without an end record
SCOPE = "files that appeared and tracked files that changed since the run ended are left as they are"
RID = "r833"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    for n in ("mine.py", "other.txt", "later.txt"):
        (repo / n).write_text("orig\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    p = Paths(hub=tmp_path / "hub")
    run_dir = p.runs / RID
    run_dir.mkdir(parents=True)
    return repo, p, run_dir


def start(repo, run_dir):
    (run_dir / "undo.json").write_text(json.dumps(undo_snapshot(repo)), encoding="utf-8")


def end(repo, p, run_dir, said):
    """The run is over: undo.json gets its `after`, run.json its result (what the agent said it changed)."""
    mark_run_end(run_dir, repo)
    ledger.write_record(run_dir, {"run_id": RID, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
                                  "result": {"status": "done", "files_changed": said}})


def test_late_files_are_left_as_they_are_and_named_the_rest_is_undone(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    (repo / "during.json").write_text("{}", encoding="utf-8")                  # another session, during the run
    (repo / "other.txt").write_text("another session, during\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "new_mine.py"])
    (repo / "after.txt").write_text("after the run\n", encoding="utf-8")        # after the run ended
    (repo / "later.txt").write_text("edit after the run\n", encoding="utf-8")
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"]) == (["mine.py", "other.txt"], ["during.json", "new_mine.py"])
    assert dry["left_alone"] == ["after.txt", "later.txt"]
    w = dry["warning"]
    assert w.startswith(SCOPE) and OLD_WARNING not in w
    assert "LEFT AS THEY ARE, tracked files changed since the run ended" in w and "later.txt; to take one back" in w
    assert "LEFT AS THEY ARE, new since the run ended (delete or move them yourself): after.txt" in w
    assert "not in the files the agent said it changed" in w and "during.json" in w and "other.txt" in w
    assert "--apply first copies the 2 tracked file(s) it puts back that exist now" in w
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out["moved_to"] == str(trash) and out["backed_up"] == ["mine.py", "other.txt"]
    assert out["left_alone"] == ["after.txt", "later.txt"]
    assert (repo / "later.txt").read_text(encoding="utf-8") == "edit after the run\n"     # untouched
    assert (repo / "after.txt").read_text(encoding="utf-8") == "after the run\n"
    assert not (trash / "later.txt").exists() and not (trash / "after.txt").exists()
    assert (trash / "other.txt").read_text(encoding="utf-8") == "another session, during\n"   # a during-run edit too
    assert (trash / "mine.py").read_text(encoding="utf-8") == "by agent\n"
    assert not (repo / "during.json").exists() and (trash / "new_mine.py").exists()    # during the run: as before
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"


def test_files_made_during_the_run_are_undone_as_before(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["new_mine.py"])
    dry = undo(p, RID)
    assert dry == {"run_id": RID, "restore": [], "move_aside": ["new_mine.py"], "applied": False,
                   "warning": dry["warning"]}                                   # no left_alone key: nothing came later
    assert dry["warning"].startswith(SCOPE) and "LEFT AS THEY ARE" not in dry["warning"]
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out == {"run_id": RID, "restore": [], "move_aside": ["new_mine.py"], "applied": True,
                   "warning": dry["warning"], "moved_to": str(trash), "verdict": out["verdict"]}


def test_the_run_s_own_tracked_edit_is_copied_too_and_only_the_warning_and_backed_up_differ(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert {k: v for k, v in dry.items() if k != "warning"} == {
        "run_id": RID, "restore": ["mine.py"], "move_aside": [], "applied": False}      # the preview copies nothing
    assert dry["warning"].startswith(SCOPE) and ". --apply first copies the 1 tracked file(s)" in dry["warning"]
    assert not (repo / ".ccx").exists()
    out = undo(p, RID, apply=True)
    assert out["backed_up"] == ["mine.py"] and out["moved_to"] == str(repo / ".ccx" / "undo" / RID)
    assert {k: v for k, v in out.items() if k not in ("backed_up", "moved_to", "warning", "verdict")} == {
        "run_id": RID, "restore": ["mine.py"], "move_aside": [], "applied": True}


def test_a_deleted_tracked_file_is_restored_not_copied(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    (repo / "other.txt").unlink()
    dry = undo(p, RID)
    w = dry["warning"]
    assert "copies the 1 tracked file(s) it puts back that exist now" in w and "mine.py" in w
    assert "tracked files that are gone now, --apply restores them: other.txt" in w
    out = undo(p, RID, apply=True)
    assert out["backed_up"] == ["mine.py"] and (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"


def test_a_tracked_path_that_became_a_folder_is_not_promised_a_copy_or_a_move(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "other.txt").unlink()
    (repo / "other.txt").mkdir()
    (repo / "other.txt" / "inner.txt").write_text("untracked inside\n", encoding="utf-8")
    end(repo, p, run_dir, ["other.txt"])
    w = undo(p, RID)["warning"]
    assert "tracked paths that are folders now: other.txt" in w and "#870" in w
    assert "LEFT AS THEY ARE" not in w and "inner.txt" not in w and "copies the" not in w


def folder_run(repo, p, run_dir):
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")            # a file that could be put back fine
    (repo / "other.txt").unlink()
    (repo / "other.txt").mkdir()
    (repo / "other.txt" / "inner.txt").write_text("untracked inside\n", encoding="utf-8")
    (repo / "new.txt").write_text("a new file\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "other.txt", "new.txt"])


def test_apply_refuses_before_touching_anything_when_a_tracked_path_is_a_folder(env):
    repo, p, run_dir = env
    folder_run(repo, p, run_dir)
    dry = undo(p, RID)
    assert "refused" not in dry and dry["applied"] is False                       # the preview is as before
    out = undo(p, RID, apply=True, wrong=True)
    assert out["applied"] is False and "not applied, nothing was changed" in out["refused"]
    assert "other.txt" in out["refused"] and f"ccx undo {RID} --apply" in out["refused"]
    assert "out of the repository" in out["refused"] and "out of the repository" in dry["warning"]
    assert (repo / "other.txt" / "inner.txt").read_text(encoding="utf-8") == "untracked inside\n"   # folder intact
    assert (repo / "mine.py").read_text(encoding="utf-8") == "by agent\n"          # no other file touched
    assert (repo / "new.txt").read_text(encoding="utf-8") == "a new file\n"
    assert not (repo / ".ccx").exists()                                            # no copy, no moved-aside file
    assert not (run_dir / "undone.json").exists()                                  # not recorded as undone
    assert "moved_to" not in out and "verdict" not in out and "backed_up" not in out
    rows = p.ledger.read_text(encoding="utf-8").splitlines() if p.ledger.exists() else []
    assert not [r for r in rows if '"undo"' in r]                                  # no undo event, no verdict


def test_after_moving_the_folder_away_apply_goes_through(env):
    repo, p, run_dir = env
    folder_run(repo, p, run_dir)
    assert "refused" in undo(p, RID, apply=True)
    (repo / "other.txt").rename(repo / "other_folder")
    out = undo(p, RID, apply=True)
    assert "refused" not in out and out["applied"] is True
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"
    assert out["left_alone"] == ["other_folder/inner.txt"]                  # new since the run ended: stays
    assert (repo / "other_folder" / "inner.txt").read_text(encoding="utf-8") == "untracked inside\n"
    assert (run_dir / "undone.json").exists()


def test_after_moving_the_folder_out_of_the_repository_apply_goes_through_and_keeps_it_outside(env):
    repo, p, run_dir = env
    folder_run(repo, p, run_dir)
    assert "refused" in undo(p, RID, apply=True)
    outside = repo.parent / "kept_folder"
    shutil.move(str(repo / "other.txt"), str(outside))
    out = undo(p, RID, apply=True)
    assert "refused" not in out and out["applied"] is True
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"
    assert (outside / "inner.txt").read_text(encoding="utf-8") == "untracked inside\n"   # untouched, outside
    assert not list((repo / ".ccx" / "undo" / RID).rglob("inner.txt"))                   # nothing of it moved aside


def test_a_failed_backup_leaves_that_file_alone_and_no_partial_copy(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "later.txt").write_text("edit after the run\n", encoding="utf-8")
    (repo / "other.txt").write_text("another edit\n", encoding="utf-8")
    end(repo, p, run_dir, [])
    real = shutil.copy2

    def flaky(src, dst, **kw):
        if Path(src).name == "later.txt":
            Path(dst).write_text("half", encoding="utf-8")        # a partial file, then the failure
            raise OSError("disk full")
        return real(src, dst, **kw)
    monkeypatch.setattr(shutil, "copy2", flaky)
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out["not_restored"] == ["later.txt"] and out["backed_up"] == ["other.txt"]
    assert "NOT put back" in out["warning"] and "later.txt" in out["warning"]
    assert (repo / "later.txt").read_text(encoding="utf-8") == "edit after the run\n"   # still there, not lost
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"
    assert (trash / "other.txt").read_text(encoding="utf-8") == "another edit\n"
    assert not (trash / "later.txt").exists() and not list(trash.rglob("*.ccx-tmp"))   # no partial, no leftover


def test_a_failed_backup_never_touches_an_earlier_backup(env, monkeypatch):
    repo, p, run_dir = env
    (repo / ".git" / "info" / "exclude").write_text(".ccx/\n", encoding="utf-8")   # as ccx itself advises
    start(repo, run_dir)                                                          # no end record: all is taken
    (repo / "later.txt").write_text("v1\n", encoding="utf-8")
    undo(p, RID, apply=True)
    (repo / "later.txt").write_text("v2\n", encoding="utf-8")
    real = shutil.copy2

    def broken(src, dst, **kw):
        Path(dst).write_text("", encoding="utf-8")
        raise OSError("disk full")
    monkeypatch.setattr(shutil, "copy2", broken)
    out = undo(p, RID, apply=True)
    monkeypatch.setattr(shutil, "copy2", real)
    assert out["not_restored"] == ["later.txt"]
    assert (repo / ".ccx" / "undo" / RID / "later.txt").read_text(encoding="utf-8") == "v1\n"
    assert (repo / "later.txt").read_text(encoding="utf-8") == "v2\n"


def test_three_applies_with_ccx_not_ignored_keep_every_copy_where_the_answer_says(env):
    repo, p, run_dir = env                                 # no .gitignore for .ccx/: ccx's own files show as untracked
    start(repo, run_dir)
    moved = []
    for i in (1, 2, 3):
        (repo / "other.txt").write_text(f"v{i}\n", encoding="utf-8")
        (repo / "new.txt").write_text(f"n{i}\n", encoding="utf-8")
        dry = undo(p, RID)
        assert not [n for n in dry["move_aside"] if n.startswith(".ccx/")], dry["move_aside"]   # only the real new file
        out = undo(p, RID, apply=True)
        assert out["move_aside"] == ["new.txt"]
        moved.append(Path(out["moved_to"]))
    assert len(set(moved)) == 3 and moved[0] == repo / ".ccx" / "undo" / RID      # the first apply: the layout as ever
    for i, root in enumerate(moved, 1):                    # each answer's folder holds its own apply's files
        assert (root / "other.txt").read_text(encoding="utf-8") == f"v{i}\n"
        assert (root / "new.txt").read_text(encoding="utf-8") == f"n{i}\n"
    under = [f for f in (repo / ".ccx" / "undo").rglob("*") if f.is_file()]
    assert len(under) == 6, under                          # nothing nested, nothing else
    assert not [f for f in under if ".ccx" in f.relative_to(repo / ".ccx").parts or f.name.endswith(".ccx-tmp")]


def test_a_file_the_run_left_under_ccx_is_not_something_undo_moves(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / ".ccx").mkdir()
    (repo / ".ccx" / "handoff.md").write_text("ccx's own notes\n", encoding="utf-8")   # written by ccx during a run
    (repo / "new.txt").write_text("n\n", encoding="utf-8")
    end(repo, p, run_dir, ["new.txt"])
    out = undo(p, RID, apply=True)
    assert out["move_aside"] == ["new.txt"]
    assert (repo / ".ccx" / "handoff.md").read_text(encoding="utf-8") == "ccx's own notes\n"


@pytest.mark.parametrize("ignored", [True, False])
def test_a_second_apply_never_overwrites_the_first_applys_copies(env, ignored):
    repo, p, run_dir = env
    if ignored:
        (repo / ".git" / "info" / "exclude").write_text(".ccx/\n", encoding="utf-8")
    start(repo, run_dir)
    (repo / "other.txt").write_text("v1\n", encoding="utf-8")
    (repo / "new.txt").write_text("n1\n", encoding="utf-8")
    first = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert first["moved_to"] == str(trash)                                      # the first apply: the layout as ever
    assert (trash / "other.txt").read_text(encoding="utf-8") == "v1\n"
    (repo / "other.txt").write_text("v2\n", encoding="utf-8")
    (repo / "new.txt").write_text("n2\n", encoding="utf-8")
    second = undo(p, RID, apply=True)
    assert second["moved_to"] != str(trash) and second["moved_to"].startswith(str(trash))
    got = {}
    for f in (repo / ".ccx" / "undo").rglob("*"):
        if f.is_file():
            got.setdefault(f.name, set()).add(f.read_text(encoding="utf-8"))
    assert got["other.txt"] == {"v1\n", "v2\n"} and got["new.txt"] == {"n1\n", "n2\n"}   # all four, each right
    assert (trash / "other.txt").read_text(encoding="utf-8") == "v1\n" if ignored else True


def test_a_run_without_an_end_record_says_so_and_copies_all(env):
    repo, p, run_dir = env
    start(repo, run_dir)                                  # no mark_run_end: no `after`
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "other.txt").write_text("someone else\n", encoding="utf-8")
    dry = undo(p, RID)
    assert dry["warning"].startswith(OLD_WARNING) and "no usable end-of-run record" in dry["warning"]
    assert "LEFT AS THEY ARE" not in dry["warning"] and "left_alone" not in dry
    out = undo(p, RID, apply=True)
    assert sorted(out["backed_up"]) == ["mine.py", "other.txt"]
    assert (repo / ".ccx" / "undo" / RID / "other.txt").read_text(encoding="utf-8") == "someone else\n"
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"


def test_long_lists_show_the_first_few_and_the_total(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, ["mine.py"])
    for i in range(12):
        (repo / f"late{i:02d}.txt").write_text("x", encoding="utf-8")
    dry = undo(p, RID)
    w = dry["nothing_to_undo"]                              # everything came after the run
    assert "late00.txt" in w and "late07.txt" in w and "late08.txt" not in w
    assert "(+4 more, 12 in all)" in w and len(dry["left_alone"]) == 12       # the key has them all


def test_an_absolute_path_the_agent_named_counts_and_a_listed_file_is_not_repeated(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, [str(repo / "mine.py")])        # named by its full path
    (repo / "after.txt").write_text("after\n", encoding="utf-8")
    w = undo(p, RID)["warning"]
    assert "not in the files the agent said" not in w     # mine.py is named; after.txt is already in the late list
    assert "new since the run ended (delete or move them yourself): after.txt" in w


def test_a_chain_does_not_use_the_agents_file_list(env):
    repo, p, run_dir = env
    snap = undo_snapshot(repo)
    snap["chain_from"] = "r0"
    (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    (repo / "mine.py").write_text("earlier run's work\n", encoding="utf-8")
    end(repo, p, run_dir, ["only_this_round.py"])
    w = undo(p, RID)["warning"]
    assert "went on from run r0" in w and "not in the files the agent said" not in w


def test_nothing_to_undo_has_no_warning(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, ["mine.py"])
    out = undo(p, RID)
    assert "warning" not in out and "nothing_to_undo" in out


def test_when_everything_came_after_the_run_nothing_is_done_or_recorded(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, [])
    (repo / "after.txt").write_text("another session's\n", encoding="utf-8")
    (repo / "later.txt").write_text("another session's edit\n", encoding="utf-8")
    out = undo(p, RID, apply=True)
    assert out["applied"] is False and out["left_alone"] == ["after.txt", "later.txt"]
    assert "after.txt, later.txt" in out["nothing_to_undo"] and "ccx verify" in out["nothing_to_undo"]
    assert "NOT UNDONE" not in out["nothing_to_undo"] and ledger.load_run(p, RID).get("verdict") is None
    assert "warning" not in out and "verdict" not in out and "moved_to" not in out
    assert not (repo / ".ccx").exists() and not (run_dir / "undone.json").exists()
    assert (repo / "after.txt").read_text(encoding="utf-8") == "another session's\n"
    assert (repo / "later.txt").read_text(encoding="utf-8") == "another session's edit\n"


def test_a_file_the_run_changed_and_someone_edited_later_is_left_whole(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "new_mine.py"])
    (repo / "mine.py").write_text("by agent\nmore, later\n", encoding="utf-8")
    (repo / "new_mine.py").write_text("agent new, edited later\n", encoding="utf-8")
    out = undo(p, RID, apply=True)
    assert out["restore"] == [] and out["left_alone"] == ["mine.py"] and out["move_aside"] == ["new_mine.py"]
    assert "NOT UNDONE: these files were also changed by this run" in out["warning"]
    assert json.loads((run_dir / "undone.json").read_text(encoding="utf-8"))["not_undone"] == ["mine.py"]
    assert (repo / "mine.py").read_text(encoding="utf-8") == "by agent\nmore, later\n"
    moved = repo / ".ccx" / "undo" / RID / "new_mine.py"       # an untracked file from the run goes with later edits
    assert moved.read_text(encoding="utf-8") == "agent new, edited later\n"


def test_a_path_made_again_untracked_after_the_run_is_not_checked_out(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    _git(repo, "rm", "-q", "other.txt")                         # the run removed it from the index too
    end(repo, p, run_dir, ["other.txt"])
    (repo / "other.txt").write_text("another session's new file\n", encoding="utf-8")
    out = undo(p, RID, apply=True)
    assert out["left_alone"] == ["other.txt"] and out["applied"] is False
    assert (repo / "other.txt").read_text(encoding="utf-8") == "another session's new file\n"


def later_link(repo, p, finished=True):
    """A review fix round / resume of run RID: the chain's snapshot, its own end record."""
    first = json.loads((p.runs / RID / "undo.json").read_text(encoding="utf-8"))
    snap = {k: v for k, v in first.items() if k != "after"}
    snap["chain_from"] = RID
    d = p.runs / "r833-fix"
    d.mkdir(parents=True)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    (repo / "mine.py").write_text("by the fix round\n", encoding="utf-8")
    (repo / "fix_new.py").write_text("fix round new\n", encoding="utf-8")
    if finished:
        mark_run_end(d, repo)
    os.utime(p.runs / RID / "undo.json")                # a newer file time (sync, restore) does not make it the last


@pytest.mark.parametrize("undone", [RID, "r833-fix"])
def test_a_fix_rounds_work_is_not_after_the_run(env, undone):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, [])
    later_link(repo, p)
    (repo / "after.txt").write_text("after the chain\n", encoding="utf-8")
    dry = undo(p, undone)
    assert (dry["restore"], dry["move_aside"], dry["left_alone"]) == (["mine.py"], ["fix_new.py"], ["after.txt"])


def test_a_later_link_without_an_end_record_means_nothing_can_be_told(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, [])
    later_link(repo, p, finished=False)                        # killed: what it wrote has no end record
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"]) == (["mine.py"], ["fix_new.py"]) and "left_alone" not in dry
    assert "no usable end-of-run record" in dry["warning"]


def test_wrong_is_recorded_even_when_no_file_can_be_undone(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    (repo / "mine.py").write_text("by agent, then edited\n", encoding="utf-8")
    out = undo(p, RID, apply=True, wrong=True)
    assert out["applied"] is False and out["verdict"] == "recorded as wrong (undo --wrong)"
    assert "No file was changed, but the run is recorded as wrong" in out["nothing_to_undo"]
    assert "NOT UNDONE" in out["nothing_to_undo"] and "mine.py" in out["nothing_to_undo"]
    verdict = ledger.load_run(p, RID)["verdict"]
    assert verdict["ok"] is False and not verdict.get("soft")
    assert (repo / "mine.py").read_text(encoding="utf-8") == "by agent, then edited\n"
    assert not (run_dir / "undone.json").exists() and not (repo / ".ccx").exists()
    again = undo(p, RID, apply=True, wrong=True)                       # a verdict that is there stays
    assert "verdict" not in again and "already has a verdict" in again["nothing_to_undo"]


def test_when_git_lost_the_end_tree_the_warning_says_what_still_is_told(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, [])
    snap = json.loads((run_dir / "undo.json").read_text(encoding="utf-8"))
    snap["after"]["tree"] = "0" * 40                                    # as after a gc
    (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    (repo / "later.txt").write_text("edit after the run\n", encoding="utf-8")
    (repo / "after.txt").write_text("after\n", encoding="utf-8")
    dry = undo(p, RID)
    assert (dry["restore"], dry["move_aside"], dry["left_alone"]) == (["later.txt"], [], ["after.txt"])
    w = dry["warning"]
    assert "git no longer has the tree the run left" in w and "LEFT AS THEY ARE, new since" in w
    assert OLD_WARNING not in w and "no usable end-of-run record" not in w


def test_a_file_set_back_to_an_earlier_links_content_is_a_later_change(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, [])
    later_link(repo, p)                                                 # leaves "by the fix round"
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")      # someone sets the first run's content again
    for undone in (RID, "r833-fix"):
        assert undo(p, undone)["left_alone"] == ["mine.py"], undone


def test_files_renamed_after_the_run_are_left_under_their_new_names(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["new_mine.py"])
    (repo / "new_mine.py").rename(repo / "renamed.py")
    (repo / "later.txt").rename(repo / "moved.txt")
    out = undo(p, RID, apply=True)
    assert (out["restore"], out["move_aside"], out["left_alone"]) == (["later.txt"], [], ["moved.txt", "renamed.py"])
    assert (repo / "renamed.py").exists() and (repo / "moved.txt").exists()
    assert (repo / "later.txt").read_text(encoding="utf-8") == "orig\n"      # gone after the run: restored


def test_piece_undo_leaves_later_files_too(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "other.txt").write_text("by agent\n", encoding="utf-8")
    mark_run_end(run_dir, repo)
    ledger.write_record(run_dir, {"run_id": RID, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
                                  "pieces": [{"id": "a", "paths": ["mine.py", "later.txt", "other.txt"]}]})
    (repo / "later.txt").write_text("edit after\n", encoding="utf-8")
    (repo / "other.txt").write_text("edited again after\n", encoding="utf-8")
    out = undo(p, RID, apply=True, piece="a")
    assert out["restore"] == ["mine.py"] and out["left_alone"] == ["later.txt", "other.txt"]
    assert "that change is still in them" in out["warning"] and not (run_dir / "undone.json").exists()
    assert (repo / "later.txt").read_text(encoding="utf-8") == "edit after\n"
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"


def test_a_later_run_that_did_not_join_the_chain_is_undone_first(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    (repo / "cache.bin").write_text("left by running the tests\n", encoding="utf-8")  # a resume now starts afresh
    d = p.runs / "r833-next"
    d.mkdir(parents=True)
    start(repo, d)
    (repo / "mine.py").write_text("by the follow-up\n", encoding="utf-8")
    mark_run_end(d, repo)
    ledger.write_record(d, {"run_id": "r833-next", "to": "codex", "attempts": [], "ts": time.time(),
                            "state": "finished", "result": {"status": "done", "files_changed": ["mine.py"]}})
    first = undo(p, RID)                                    # the follow-up is a run of its own: its change is later
    assert first["restore"] == [] and "mine.py" in first["left_alone"] and "NOT UNDONE" in first["nothing_to_undo"]
    undo(p, "r833-next", apply=True)
    undo(p, RID, apply=True)
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"


def test_two_later_runs_are_named_newest_first_and_an_unrelated_one_is_not(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, [])
    for name, before, text in (("r833-b", RID, "b\n"), ("r833-c", "r833-b", "c\n"), ("r833-z", "other", "z\n")):
        d = p.runs / name
        d.mkdir(parents=True)
        snap = undo_snapshot(repo)
        snap["chain_broken"] = f"the tree changed after run {before} ended (a commit or an edit)"
        (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
        (repo / ("other.txt" if name == "r833-z" else "mine.py")).write_text(text, encoding="utf-8")
        mark_run_end(d, repo)
    msg = undo(p, RID)["nothing_to_undo"]
    assert "run(s) r833-b, r833-c went on from this one" in msg and "r833-z" not in msg
    assert msg.index("ccx undo r833-c --apply") < msg.index("ccx undo r833-b --apply") < msg.index(
        f"ccx undo {RID} --apply")


# ---- end to end, fake codex: another session writes while the run is going and after it ended ----------------
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402


class TestSharedFolderEndToEnd(Env):
    def test_foreign_files_are_named_and_a_changed_tracked_file_is_backed_up(self):
        for args in (("init", "-q"), ("config", "user.email", "t@e.invalid"), ("config", "user.name", "t")):
            _git(self.work, *args)
        for n in ("mine.py", "other_tracked.txt"):
            (self.work / n).write_text("orig\n", encoding="utf-8")
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", "init")
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "run", "--from", "claude", "--to", "codex",
                                 "--tier", "T2", "--mode", "write", "edit"], cwd=self.work, text=True, encoding="utf-8",
                                env={**self.env, "FAKE_STATUS": "hang", "FAKE_HANG_S": "5",
                                     "FAKE_WRITE": "mine.py=by agent"},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(2.5)
        (self.work / "other_session.json").write_text("{}", encoding="utf-8")          # during the run
        stdout, _ = proc.communicate(timeout=120)
        run_id = json.loads(stdout)["run_id"]
        (self.work / "other_tracked.txt").write_text("another session edit\n", encoding="utf-8")   # after it ended
        r = self.ccx("undo", run_id)
        dry = json.loads(r.stdout)
        assert dry["left_alone"] == ["other_tracked.txt"] and "other_session.json" in dry["move_aside"]
        assert "tracked files changed since the run ended" in dry["warning"]
        assert "other_tracked.txt" in dry["warning"] and "other_session.json" in dry["warning"]
        r = self.ccx("undo", run_id, "--apply")
        out = json.loads(r.stdout)
        trash = Path(out["moved_to"])
        assert (self.work / "other_tracked.txt").read_text(encoding="utf-8") == "another session edit\n"   # left
        assert (trash / "other_session.json").exists()                            # written during the run: as before
        assert (self.work / "mine.py").read_text(encoding="utf-8") == "orig\n"


    def test_a_resume_after_a_tool_cache_is_named_with_the_order_that_takes_it_all_back(self):
        for args in (("init", "-q"), ("config", "user.email", "t@e.invalid"), ("config", "user.name", "t")):
            _git(self.work, *args)
        for n in ("mine.py", "helpers.py"):
            (self.work / n).write_text("orig\n", encoding="utf-8")
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", "init")
        self.env.pop("PYTHONDONTWRITEBYTECODE", None)       # as on a machine that writes caches
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off",
                     "edit", env={"FAKE_WRITE": "mine.py=by agent;new_a.py=first"})
        first = json.loads(r.stdout)["run_id"]
        (self.work / "cache.bin").write_text("left by running the tests", encoding="utf-8")    # not ignored
        r = self.ccx("resume", first, "more", "--review", "off",
                     env={"FAKE_WRITE": "mine.py=again;helpers.py=by the resume;resume_new.py=x"})
        second = json.loads(r.stdout)["run_id"]
        out = json.loads(self.ccx("undo", first, "--apply").stdout)
        self.assertIn(f"run(s) {second} went on from this one", out["warning"])
        for n in ("helpers.py", "mine.py", "resume_new.py"):
            self.assertIn(n, out["warning"].split("changed there: ")[1].split(")")[0])
        self.assertLess(out["warning"].index(f"ccx undo {second} --apply"),
                        out["warning"].index(f"ccx undo {first} --apply"))
        self.ccx("undo", second, "--apply")                 # the order the answer gave
        self.ccx("undo", first, "--apply")
        now = {f.name: f.read_text(encoding="utf-8") for f in self.work.iterdir()
               if f.is_file() and not f.name.startswith(".")}
        self.assertEqual(now, {"mine.py": "orig\n", "helpers.py": "orig\n", "cache.bin": "left by running the tests"})

    def test_apply_exits_2_and_changes_nothing_when_a_tracked_path_is_a_folder(self):
        for args in (("init", "-q"), ("config", "user.email", "t@e.invalid"), ("config", "user.name", "t")):
            _git(self.work, *args)
        (self.work / "thing").write_text("orig\n", encoding="utf-8")
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", "init")
        out = json.loads(self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "edit",
                                  env={"FAKE_WRITE": "mine.py=by agent"}).stdout)
        run_id = out["run_id"]
        (self.work / "thing").unlink()
        (self.work / "thing").mkdir()
        (self.work / "thing" / "inner.txt").write_text("untracked inside\n", encoding="utf-8")
        r = self.ccx("undo", run_id, "--apply")
        assert r.returncode == 2, r.stdout + r.stderr
        got = json.loads(r.stdout)
        assert got["applied"] is False and "thing" in got["refused"]
        assert (self.work / "thing" / "inner.txt").read_text(encoding="utf-8") == "untracked inside\n"
        assert (self.work / "mine.py").read_text(encoding="utf-8") == "by agent"
        assert not (self.hub / "ccx" / "runs" / run_id / "undone.json").exists()
        assert self.ccx("undo", run_id).returncode == 0                                  # the preview still exits 0
