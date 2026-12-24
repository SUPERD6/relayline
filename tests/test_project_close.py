"""`ccx project close` puts a project that is over away in one step and `ccx project reopen` gives it back
(ccx/closing.py, docs/tidy.md): it looks first, refuses while something runs or is unfinished, and loses nothing."""
import hashlib
import json
import os
import subprocess
import sys
import time
from unittest import mock

import pytest

from ccx import archive, closing, ledger, project, queue, tidy, workspace
from ccx.config import Paths
from test_guardrails_1500 import _write_handoff, git, work_repo
from test_tidy import DAY, REPO, printed, report, text


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "codex"))
    root = work_repo(tmp_path)
    project.init(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the project", "--allow-empty")
    return root, Paths(tmp_path / "hub")


def read(root, *files):
    f = root / ".ccx" / "handoff.seen.json"
    had = json.loads(text(f)) if f.exists() else {}
    f.write_text(json.dumps({**had, "claude": [*had.get("claude", []), *(x.name for x in files)]}), encoding="utf-8")


def worktree(root, rid: str):
    wt = workspace.worktree_path(root, rid)
    git(root, "worktree", "add", "-q", "-b", f"ccx/{rid}", str(wt), "HEAD")
    return wt


def chat(p, root, rid: str, sid: str):
    """A finished run of the project whose conversation Claude Code keeps."""
    printed(p, root, rid, days=1, to="claude", session_id=sid, attempts=[{"agent": "claude", "session_id": sid}])
    f = archive.claude_home() / "projects" / "the-project" / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('{"type":"user"}\n', encoding="utf-8")
    with open(p.ledger, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"run_id": rid, "ts": time.time() - DAY, "to": "claude", "cwd": str(root), "usage4": {},
                             "sessions": [sid]}) + "\n")
    return f


def everything(*folders) -> dict:
    return {str(f): hashlib.sha256(f.read_bytes()).hexdigest() for d in folders for f in sorted(d.rglob("*")) if f.is_file()}


def group(out: dict, name: str) -> dict:
    return next((g for g in out["groups"] if g["id"] == name), {})


def test_the_list_says_what_goes_and_changes_nothing(proj):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(4)]
    read(root, *hs)
    report(root, "a.log", days=0)
    d = printed(p, root, "r-1", days=0)
    wt = worktree(root, "r-2")
    printed(p, wt, "r-2", days=1)
    (root / ".ccx" / "undo" / "r-1").mkdir(parents=True)
    (root / ".ccx" / "undo" / "r-1" / "x").write_bytes(b"12345")
    (root / "mine.py").write_text("x\n", encoding="utf-8")
    before = everything(root, p.hub, wt)
    out = closing.preview(root, p)
    assert everything(root, p.hub, wt) == before
    assert out["schema"] == "ccx.tidy.v1" and out["mode"] == "preview" and out["unfinished"] == []
    assert [(g["id"], g["count"], g["action"]) for g in out["groups"]] == [
        ("handoffs", 3, "pack"), ("reports", 1, "pack"), ("run_output", 2, "pack"), ("worktrees", 1, "clear"),
        ("runs", 2, "keep"), ("undo", 1, "keep")]
    assert group(out, "undo")["bytes"] == 5 and group(out, "worktrees")["bytes"] > 0
    assert group(out, "run_output")["bytes"] > (d / "events.0.log").stat().st_size
    # right after what it is, before the lists: clearing a worktree is the one step nobody can take back
    assert list(out)[3] == "cannot_be_taken_back" and out["cannot_be_taken_back"]["runs"] == ["r-2"]
    assert "ccx undo" in out["cannot_be_taken_back"]["text"]
    assert any("not committed" in r for r in out["reminders"]) and any("no remote" in r for r in out["reminders"])
    assert {(c["tool"], c["whose"], c["action"]) for c in out["chats"]} == {
        ("claude", "you", "by_hand"), ("codex", "you", "by_hand"), ("antigravity", "you", "by_hand")}
    left = closing.preview(root, p, worktrees=False)
    assert "cannot_be_taken_back" not in left and group(left, "worktrees")["action"] == "keep"


def test_closed_and_opened_again_is_as_before(proj):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(4)]
    read(root, *hs)
    a = report(root, "deep/a.log", days=0)
    d = printed(p, root, "r-1", days=0)
    talk = chat(p, root, "r-3", "11111111-2222-3333-4444-555555555555")
    (root / "mine.py").write_text("x\n", encoding="utf-8")
    keep = everything(root / ".ccx" / "handoffs", root / ".ccx" / "reports", d)
    mine = everything(root)
    out = closing.close(root, p)
    assert out["mode"] == "applied" and "errors" not in out, out
    assert (out["handoffs"], out["reports"], out["run_output"], out["chats"]) == (3, 1, 2, {"archived": 1})
    assert not a.exists() and not hs[0].exists() and hs[3].exists() and not talk.exists()
    assert not (d / "events.0.log").exists() and (d / "run.json").exists() and (root / "mine.py").exists()
    assert out["bring_back"] == "ccx project reopen"
    back = closing.reopen(root, p)
    assert back["mode"] == "reopened" and back["files"] == 7 and back["run_output"] == 2 and back["chats"] == {"restored": 1}     # 7: three handoffs with their items
    assert talk.exists() and everything(root / ".ccx" / "handoffs", root / ".ccx" / "reports", d).items() >= keep.items()
    now = everything(root)
    assert all(now.get(f) == h for f, h in mine.items() if ".ccx" not in f)
    with pytest.raises(ValueError, match="was not closed"):
        closing.reopen(root, p)
    again = closing.close(root, p)                  # what came back a moment ago goes again: the person said so
    assert (again["handoffs"], again["reports"], again["run_output"]) == (3, 1, 2)


@pytest.mark.parametrize("anyway", [False, True])
def test_not_while_a_run_is_at_work(proj, anyway):
    root, p = proj
    a = report(root, "a.log")
    (p.runs / "r-1").mkdir(parents=True)
    ledger.write_record(p.runs / "r-1", {"run_id": "r-1", "state": "running", "to": "codex", "cwd": str(root), "ts": time.time(),
                                         "ccx_pid": os.getpid(), "attempts": []})
    out = closing.close(root, p, anyway=anyway)
    assert (out["mode"], out["why"]) == ("refused", "running") and a.exists() and closing.marks(p) == {}
    assert out["next"].startswith("runs are at work: `ccx stop r-1`")


def test_what_is_unfinished_is_named_and_stays(proj):
    root, p = proj
    unread = _write_handoff(root, "claude", "codex", "## Next\n- nobody read this\n", 1)     # the newest one: named all the same
    wt = worktree(root, "r-9")
    (wt / "new.py").write_text("x\n", encoding="utf-8")
    queue.add(root, "paint the door", "blue")
    (p.runs / "r-1").mkdir(parents=True)
    ledger.write_record(p.runs / "r-1", {"run_id": "r-1", "state": "running", "to": "codex", "cwd": str(root), "ts": time.time() - DAY,
                                         "ccx_pid": 2 ** 30, "attempts": []})
    a = report(root, "a.log")
    out = closing.close(root, p)
    assert (out["mode"], out["why"]) == ("refused", "unfinished") and a.exists() and closing.marks(p) == {}
    assert out["unfinished_by_kind"] == {"run": 1, "queue": 1, "worktree": 1, "handoff": 1}, out["unfinished"]
    assert all(u["text"] and u["next"] for u in out["unfinished"]) and "--anyway" in out["next"]
    out = closing.close(root, p, anyway=True)
    assert out["mode"] == "applied" and out["unfinished_total"] == 4 and not a.exists()
    assert unread.exists() and (wt / "new.py").exists() and queue.load(root)["items"]


def test_worktrees_are_cleared_only_when_merged_and_wanted(proj):
    root, p = proj
    wt = worktree(root, "r-2")
    printed(p, wt, "r-2", days=1)
    assert closing.close(root, p, worktrees=False)["worktrees_cleared"] == 0 and wt.exists()
    assert closing.close(root, p)["worktrees_cleared"] == 1 and not wt.exists()
    assert git(root, "branch", "--list", "ccx/r-2").strip()


def test_files_in_git_stay(proj):
    root, p = proj
    a, b = report(root, "a.log"), report(root, "b.log")
    git(root, "add", "-f", str(a))
    assert closing.close(root, p)["reports"] == 1 and a.exists() and not b.exists()


def test_one_cut_off_is_taken_back_too(proj):
    root, p = proj
    a, d = report(root, "a.log"), printed(p, root, "r-1")
    with mock.patch.object(archive, "archive", side_effect=KeyboardInterrupt), \
            mock.patch.object(archive, "finished_runs", return_value=["r-1"]), pytest.raises(KeyboardInterrupt):
        closing.close(root, p)
    assert not a.exists()
    assert closing.reopen(root, p)["mode"] == "reopened" and a.exists() and (d / "events.0.log").exists()


def test_a_damaged_pack_keeps_the_project_closed_until_someone_says_anyway(proj):
    root, p = proj
    report(root, "a.log")
    pack = closing.close(root, p)["pack"]
    f = tidy.folder(root) / pack["name"]
    f.write_bytes(f.read_bytes()[:-9])
    out = closing.reopen(root, p)
    assert out["mode"] == "partly" and out["errors"][0]["name"] == pack["name"] and closing.marks(p)
    assert closing.reopen(root, p, anyway=True)["mode"] == "reopened" and not closing.marks(p)


def test_only_snapshots_ccx_made_are_counted(proj):
    root, p = proj
    d = root / ".git" / "objects" / "pack"
    d.mkdir(parents=True, exist_ok=True)
    for name, first in (("pack-1", "ccx-snapshot 1 r-1 start\n"), ("pack-2", "someone else\n"), ("pack-3", "")):
        (d / f"{name}.keep").write_text(first, encoding="utf-8")
        (d / f"{name}.pack").write_bytes(b"1234567")
    g = group(closing.preview(root, p), "snapshots")
    assert (g["count"], g["bytes"], g["action"]) == (1, 7, "keep") and str(d) in g["why"]


def cli(p, *args):
    return subprocess.run([sys.executable, str(REPO / "ccx.py"), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "CCX_HUB": str(p.hub)}, timeout=60)


def test_the_commands_and_the_list_of_projects(proj):
    root, p = proj
    a = report(root, "a.log")
    assert cli(p, "projects", "scan", "--root", str(root.parent)).returncode == 0

    def listed(*more):
        out = json.loads(cli(p, "projects", *more).stdout)
        return [r["name"] for r in out["projects"]], out
    assert root.name in listed()[0] and listed("--closed")[0] == []
    r = cli(p, "project", "close", "--cwd", str(root))
    assert r.returncode == 0 and json.loads(r.stdout)["mode"] == "preview" and a.exists(), r.stderr
    r = cli(p, "project", "close", "--apply", "--cwd", str(root))
    assert r.returncode == 0 and json.loads(r.stdout)["mode"] == "applied" and not a.exists(), r.stderr
    names, out = listed()
    assert root.name not in names and out["closed"] == 1 and listed("--closed")[0] == [root.name]
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(p.ledger, "a", encoding="utf-8") as fh:                   # work goes on there: listed again by itself
        fh.write(json.dumps({"run_id": "later", "ts": time.time() + 5, "to": "codex", "cwd": str(root / "src"), "usage4": {}}) + "\n")
    assert root.name in listed()[0]
    b = report(root, "b.log")                                           # and closed again: over again, both come back
    mark = closing.marks(p)
    with mock.patch.object(closing.time, "time", return_value=time.time() + 60):
        assert closing.close(root, p)["reports"] == 1 and closing.marks(p) != mark
    assert root.name not in listed()[0]
    r = cli(p, "project", "reopen", "--cwd", str(root))
    assert r.returncode == 0 and a.exists() and b.exists() and closing.marks(p) == {}, r.stderr
    _write_handoff(root, "claude", "codex", "## Next\n- unread\n", 1)
    r = cli(p, "project", "close", "--apply", "--cwd", str(root))
    assert r.returncode == 1 and json.loads(r.stdout)["mode"] == "refused"
