"""ccx undo with non-ASCII file names (#651): git's default core.quotepath C-quotes them in name lists."""
import json
import subprocess
from pathlib import Path

from ccx.config import Paths
from ccx.workspace import undo, undo_snapshot


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _setup(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "core.quotepath", "true")
    (repo / "中文.txt").write_text("old\n", encoding="utf-8")
    (repo / "keep.txt").write_text("keep\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    (repo / "旧未跟踪.txt").write_text("was here\n", encoding="utf-8")
    hub = tmp_path / "hub"
    p = Paths(hub=hub)
    snap = undo_snapshot(repo)
    run_dir = p.runs / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    return repo, p


def test_undo_restores_and_moves_aside_non_ascii_names(tmp_path):
    repo, p = _setup(tmp_path)
    (repo / "中文.txt").write_text("new\n", encoding="utf-8")
    (repo / "新文件.txt").write_text("created\n", encoding="utf-8")
    out = undo(p, "r1", apply=True)
    assert out["applied"] is True
    assert out["restore"] == ["中文.txt"]
    assert out["move_aside"] == ["新文件.txt"]
    assert (repo / "中文.txt").read_text(encoding="utf-8") == "old\n"
    assert not (repo / "新文件.txt").exists()
    assert (Path(out["moved_to"]).resolve() / "新文件.txt").read_text(encoding="utf-8") == "created\n"
    assert (repo / "旧未跟踪.txt").exists()          # untracked before the run: not touched
    assert (p.runs / "r1" / "undone.json").exists()
    events = [json.loads(x) for x in p.ledger.read_text(encoding="utf-8").splitlines() if x]
    assert any(e.get("type") == "undo" and e.get("run_id") == "r1" for e in events)


def test_undo_accepts_a_snapshot_written_with_quoted_names(tmp_path):
    repo, p = _setup(tmp_path)
    f = p.runs / "r1" / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8"))
    snap["untracked"] = ['"\\346\\227\\247\\346\\234\\252\\350\\267\\237\\350\\270\\252.txt"']   # as old ccx stored it
    f.write_text(json.dumps(snap), encoding="utf-8")
    out = undo(p, "r1", apply=False)
    assert out["move_aside"] == []


def test_undo_accepts_a_snapshot_holding_real_names(tmp_path):
    """Compatibility guard: a snapshot that stores real (unquoted) names is read the same way."""
    repo, p = _setup(tmp_path)
    f = p.runs / "r1" / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8"))
    snap["untracked"] = ["旧未跟踪.txt"]
    f.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    out = undo(p, "r1", apply=False)
    assert out["move_aside"] == []
