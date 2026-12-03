"""#833: in a folder other sessions write to, `ccx undo` says which files are not (provably) the run's own work and what
--apply does to them, and keeps a copy of a tracked file's current content before putting it back where that content is
not the run's own result. Scope and result of undo are unchanged. Real git in a temp folder; the end-to-end test uses
the fake codex."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import ledger
from ccx.config import Paths
from ccx.workspace import mark_run_end, undo, undo_snapshot

OLD_WARNING = "also reverts any edits you made to these files after the run"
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


def test_late_files_are_named_and_every_tracked_file_put_back_is_copied_first(env):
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
    assert (dry["restore"], dry["move_aside"]) == (["later.txt", "mine.py", "other.txt"],
                                                   ["after.txt", "during.json", "new_mine.py"])
    w = dry["warning"]
    assert w.startswith(OLD_WARNING)
    assert "new since the run ended, --apply moves them aside" in w and "after.txt" in w
    assert "tracked files changed since the run ended (not this run's work): later.txt;" in w
    assert "not in the files the agent said it changed" in w and "during.json" in w and "other.txt" in w
    assert "--apply first copies the 3 tracked file(s) it puts back that exist now" in w
    assert "check the lists" not in w and "cannot be told apart" not in w
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out["moved_to"] == str(trash) and out["backed_up"] == ["later.txt", "mine.py", "other.txt"]
    assert (trash / "later.txt").read_text(encoding="utf-8") == "edit after the run\n"   # what was overwritten
    assert (trash / "other.txt").read_text(encoding="utf-8") == "another session, during\n"   # a during-run edit too
    assert (trash / "mine.py").read_text(encoding="utf-8") == "by agent\n"
    assert (repo / "later.txt").read_text(encoding="utf-8") == "orig\n"
    assert (trash / "after.txt").read_text(encoding="utf-8") == "after the run\n"
    assert not (repo / "after.txt").exists() and not (repo / "during.json").exists()
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"             # scope and result as before


def test_only_new_files_means_the_old_preview_and_result(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["new_mine.py"])
    dry = undo(p, RID)
    assert dry == {"run_id": RID, "restore": [], "move_aside": ["new_mine.py"], "applied": False, "warning": OLD_WARNING}
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out == {"run_id": RID, "restore": [], "move_aside": ["new_mine.py"], "applied": True,
                   "warning": OLD_WARNING, "moved_to": str(trash), "verdict": out["verdict"]}


def test_the_run_s_own_tracked_edit_is_copied_too_and_only_the_warning_and_backed_up_differ(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py"])
    dry = undo(p, RID)
    assert {k: v for k, v in dry.items() if k != "warning"} == {
        "run_id": RID, "restore": ["mine.py"], "move_aside": [], "applied": False}      # the preview copies nothing
    assert dry["warning"].startswith(OLD_WARNING + ". --apply first copies the 1 tracked file(s)")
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
    assert "moves them aside" not in w and "inner.txt" not in w and "copies the" not in w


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
    assert "out of the repository" in out["refused"] and "as a new file" in out["refused"]
    assert "out of the repository" in dry["warning"] and "moved aside as a new file" in dry["warning"]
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
    moved = repo / ".ccx" / "undo" / RID / "other_folder" / "inner.txt"        # a new file: moved aside as usual
    assert moved.read_text(encoding="utf-8") == "untracked inside\n" and (run_dir / "undone.json").exists()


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
    end(repo, p, run_dir, [])
    (repo / "later.txt").write_text("edit after the run\n", encoding="utf-8")
    (repo / "other.txt").write_text("another edit\n", encoding="utf-8")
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
    start(repo, run_dir)
    end(repo, p, run_dir, [])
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
    end(repo, p, run_dir, [])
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
    end(repo, p, run_dir, [])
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
    assert "no end-of-run record" in dry["warning"] and "tracked files changed since" not in dry["warning"]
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
    w = undo(p, RID)["warning"]
    assert "late00.txt" in w and "late07.txt" in w and "late08.txt" not in w
    assert "(+4 more, 12 in all)" in w


def test_an_absolute_path_the_agent_named_counts_and_a_listed_file_is_not_repeated(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    end(repo, p, run_dir, [str(repo / "mine.py")])        # named by its full path
    (repo / "after.txt").write_text("after\n", encoding="utf-8")
    w = undo(p, RID)["warning"]
    assert "not in the files the agent said" not in w     # mine.py is named; after.txt is already in the late list
    assert "new since the run ended, --apply moves them aside into .ccx/undo/r833/: after.txt" in w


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
        assert "other_tracked.txt" in dry["restore"] and "other_session.json" in dry["move_aside"]
        assert "tracked files changed since the run ended" in dry["warning"]
        assert "other_tracked.txt" in dry["warning"] and "other_session.json" in dry["warning"]
        r = self.ccx("undo", run_id, "--apply")
        out = json.loads(r.stdout)
        trash = Path(out["moved_to"])
        assert (trash / "other_tracked.txt").read_text(encoding="utf-8") == "another session edit\n"
        assert (trash / "other_session.json").exists()
        assert (self.work / "other_tracked.txt").read_text(encoding="utf-8") == "orig\n"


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
