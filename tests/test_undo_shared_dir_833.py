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


def test_late_files_are_named_with_their_consequence_and_tracked_ones_are_backed_up(env):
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
    assert "tracked files changed since the run ended, --apply puts them back to their content from before the run" in w
    assert "later.txt" in w
    assert "not in the files the agent said it changed" in w and "during.json" in w and "other.txt" in w
    assert "cannot be told apart" in w
    assert "mine.py" not in w and "new_mine.py" not in w                         # the run's own: not flagged
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out["moved_to"] == str(trash) and out["backed_up"] == ["later.txt"]
    assert (trash / "later.txt").read_text(encoding="utf-8") == "edit after the run\n"   # what was overwritten
    assert (repo / "later.txt").read_text(encoding="utf-8") == "orig\n"
    assert (trash / "after.txt").read_text(encoding="utf-8") == "after the run\n"
    assert not (repo / "after.txt").exists() and not (repo / "during.json").exists()
    assert (repo / "mine.py").read_text(encoding="utf-8") == "orig\n"             # scope and result as before


def test_nothing_foreign_means_the_old_preview_and_result(env):
    repo, p, run_dir = env
    start(repo, run_dir)
    (repo / "mine.py").write_text("by agent\n", encoding="utf-8")
    (repo / "new_mine.py").write_text("agent new\n", encoding="utf-8")
    end(repo, p, run_dir, ["mine.py", "new_mine.py"])
    dry = undo(p, RID)
    assert dry == {"run_id": RID, "restore": ["mine.py"], "move_aside": ["new_mine.py"], "applied": False,
                   "warning": OLD_WARNING}
    out = undo(p, RID, apply=True)
    trash = repo / ".ccx" / "undo" / RID
    assert out == {"run_id": RID, "restore": ["mine.py"], "move_aside": ["new_mine.py"], "applied": True,
                   "warning": OLD_WARNING, "moved_to": str(trash), "verdict": out["verdict"]}
    assert sorted(x.name for x in trash.rglob("*") if x.is_file()) == ["new_mine.py"]   # no backup was made


def test_a_failed_backup_leaves_that_file_alone_and_says_so(env, monkeypatch):
    repo, p, run_dir = env
    start(repo, run_dir)
    end(repo, p, run_dir, [])
    (repo / "later.txt").write_text("edit after the run\n", encoding="utf-8")
    (repo / "other.txt").write_text("another edit\n", encoding="utf-8")
    real = shutil.copy2

    def flaky(src, dst, **kw):
        if Path(src).name == "later.txt":
            raise OSError("disk full")
        return real(src, dst, **kw)
    monkeypatch.setattr(shutil, "copy2", flaky)
    out = undo(p, RID, apply=True)
    assert out["not_restored"] == ["later.txt"] and out["backed_up"] == ["other.txt"]
    assert "NOT put back" in out["warning"] and "later.txt" in out["warning"]
    assert (repo / "later.txt").read_text(encoding="utf-8") == "edit after the run\n"   # still there, not lost
    assert (repo / "other.txt").read_text(encoding="utf-8") == "orig\n"
    assert (repo / ".ccx" / "undo" / RID / "other.txt").read_text(encoding="utf-8") == "another edit\n"


def test_a_run_without_an_end_record_backs_up_every_tracked_file_it_puts_back(env):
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
    assert "late00.txt" in w and "late07.txt" in w and "late08.txt" not in w.split("not in the files")[0]
    assert "(+4 more, 12 in all)" in w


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
