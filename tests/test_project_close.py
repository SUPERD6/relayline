"""`ccx project close` puts a project that is over away in one step and `ccx project reopen` gives it back
(ccx/closing.py, docs/tidy.md): it looks first, refuses while something runs or is unfinished, and loses nothing."""
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import archive, closing, guardrails, ledger, oslock, owed, packs, project, queue, recover, runners, tidy, workspace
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
    hub = root.parent / "hub"
    if not (Paths(hub=hub).runs / rid).exists():
        record(Paths(hub=hub), wt, rid)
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


def record(p, cwd, rid: str, **more):
    """A run with a record and nothing else."""
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    ledger.write_record(d, {"run_id": rid, "state": "done", "to": "codex", "cwd": str(cwd), "ts": time.time(), "attempts": [], **more})
    return d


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
    assert left["next"] == "ccx project close --apply --no-worktrees"   # what was looked at is what is offered
    assert closing.preview(root, p, cwd=root.parent)["next"] == f'ccx project close --apply --cwd "{root}"'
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
    assert back["mode"] == "reopened" and back["files"] == 7 and back["run_output"] == 2 and back["chats"] == {"restored": 1}    # 7: 3 with items
    assert talk.exists() and everything(root / ".ccx" / "handoffs", root / ".ccx" / "reports", d).items() >= keep.items()
    now = everything(root)
    assert all(now.get(f) == h for f, h in mine.items() if ".ccx" not in f)
    with pytest.raises(ValueError, match="was not closed"):
        closing.reopen(root, p)
    again = closing.close(root, p)                  # what came back a moment ago goes again: the person said so
    assert (again["handoffs"], again["reports"], again["run_output"]) == (3, 1, 2)
    for f in (d / "raw-output.zip", p.runs / "r-3" / "raw-output.zip"):
        os.utime(f, (1, 1))                         # the pack of the first time still fits and is used again: an old one
    assert closing.reopen(root, p)["run_output"] == 2 and (d / "events.0.log").exists()


@pytest.mark.parametrize("anyway", [False, True])
def test_not_while_a_run_is_at_work(proj, anyway):
    root, p = proj
    a = report(root, "a.log")
    record(p, root, "r-1", state="running", ccx_pid=os.getpid())
    out = closing.close(root, p, anyway=anyway)
    assert (out["mode"], out["why"]) == ("refused", "running") and a.exists() and closing.marks(p) == {}
    assert out["next"].startswith("runs are at work (1): `ccx stop r-1`")


def test_what_is_unfinished_is_named_and_stays(proj):
    root, p = proj
    unread = _write_handoff(root, "claude", "codex", "## Next\n- nobody read this\n", 1)     # the newest one: named all the same
    wt = worktree(root, "r-9")
    (wt / "new.py").write_text("x\n", encoding="utf-8")
    queue.add(root, "paint the door", "blue")
    record(p, root, "r-1", state="running", ts=time.time() - DAY, ccx_pid=2 ** 30)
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
    later = workspace.worktree_path(root, "later")                      # work goes on, in a worktree beside it: listed again
    record(p, later, "later", state="running", ts=time.time() + 5, ccx_pid=os.getpid())
    assert root.name in listed()[0]
    record(p, later, "later", state="done", ts=time.time() + 5)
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


def left_behind(p, cwd, rid: str, child, **more):
    """A run whose ccx is gone while its sub-agent still works, after someone else noticed (`ccx stats` sweeps)."""
    rid = time.strftime("%Y%m%d") + rid
    d = record(p, cwd, rid, state="running", ts=time.time() - 100, ccx_pid=2 ** 30, host=socket.gethostname(), pid=child.pid,
               pid_start=runners.proc_start(child.pid), child="sleep", **more)
    recover.sweep(p)
    assert ledger.read_record(d / "run.json")["state"] == "interrupted"
    return rid


@pytest.mark.skipif(os.name == "nt", reason="a process group of its own is made the POSIX way here")
def test_a_sub_agent_that_outlived_its_ccx_is_at_work(proj):
    root, p = proj
    a, wt = report(root, "a.log"), worktree(root, "r-9")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        rid = left_behind(p, wt, "-r9", child)
        out = closing.close(root, p, anyway=True)
        assert (out["mode"], out["why"]) == ("refused", "running") and a.exists() and wt.exists()
        assert out["next"].startswith(f"runs are at work (1): `ccx stop {rid}`")
        assert guardrails.prune_project(root, p, apply=True, prune_worktrees=True)["worktrees"]["removed"] == [] and wt.exists()
    finally:
        child.kill()
        child.wait()
    out = closing.preview(root, p)
    assert [(u["kind"], u["id"]) for u in out["unfinished"]] == [("run", rid)] and "cut off" in out["unfinished"][0]["text"]
    record(p, root, "next", resumed_from=rid)                           # somebody went on with it: no longer open
    assert closing.preview(root, p)["unfinished"] == []


@pytest.mark.parametrize("how", ["dismissed", "verdict"])
def test_a_cut_off_run_keeps_what_it_needs_until_someone_says_it_is_over(proj, how):
    root, p = proj
    wt, sid = worktree(root, "r-2"), "11111111-2222-3333-4444-555555555555"
    (wt / "sub").mkdir()
    talk = chat(p, wt, "r-1", sid)                                      # finished; r-2 went on in its conversation
    cut = dict(state="interrupted", resumed_from="r-1", attempts=[{"agent": "claude", "session_id": sid}], to="claude")
    record(p, wt / "sub", "r-2", **cut)
    out = closing.preview(root, p)
    assert [(u["kind"], u["id"]) for u in out["unfinished"]] == [("run", "r-2")] and "cannot_be_taken_back" not in out
    assert "ccx verify r-2 --dismiss" in out["unfinished"][0]["next"]
    out = closing.close(root, p, anyway=True)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 0 and wt.exists() and talk.exists()
    record(p, wt / "sub", "r-2", **cut, **{how: {"ok": False, "note": ""}})
    out = closing.close(root, p)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 1 and not talk.exists()


STOPPED = {"asks": {"kind": "ok", "ok": True, "result": {"status": "blocked", "open_questions": ["blue or red?"]}},
           "login": {"kind": "error", "auth_problem": True}, "midway": {"kind": "error", "stopped_midway": {"why": "it went away"}},
           **{k: {"kind": k} for k in ("quota", "capacity", "max_usd", "over_budget", "timeout", "env", "model", "auth")}}


def stopped(p, wt, rid: str, how: str, **more):
    return record(p, wt, rid, **{"state": "finished", "ok": False, "mode": "write", **STOPPED[how], **more})


def held(root, p) -> tuple[list, list]:
    """(what a closing calls unfinished, why `ccx project prune` keeps worktrees)"""
    kept = guardrails.prune_project(root, p, prune_worktrees=True, leave=closing.needed(root, p)[0])["worktrees"]["kept"]
    return [u["id"] for u in closing.preview(root, p)["unfinished"]], [w["reason"] for w in kept]


@pytest.mark.parametrize("how", STOPPED)
def test_a_run_that_waits_keeps_its_worktree(proj, how):
    root, p = proj
    wt = worktree(root, "r-1")
    stopped(p, wt, "r-1", how)
    said, = closing.preview(root, p)["unfinished"]
    assert said["kind"] == "run" and ("answer" if how == "asks" else "before it was done") in said["text"]
    words = {"asks": "--brief-file FILE (FILE: your answer)", "env": '--env-fixed "go on"'}.get(how, '"go on"')
    assert f"then ccx resume r-1 {words}; or" in said["next"]
    assert held(root, p) == (["r-1"], ["unfinished"])


def test_until_someone_goes_on_with_it_or_settles_it(proj):
    root, p = proj
    wt = worktree(root, "r-1")
    stopped(p, wt, "r-1", "quota")
    out = closing.close(root, p, anyway=True)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 0 and wt.exists()
    for more, still in [({"kind": "ok", "ok": True}, []), ({"kind": "ok", "ok": True, "mode": "read"}, ["r-1"]),     # that one only looked
                        ({"kind": "refused"}, ["r-1"]), ({"kind": "never_began"}, ["r-1"]),            # its AI never began
                        ({"kind": "user_stopped"}, ["r-1"]), ({"kind": "user_stopped", "attempts": [{"agent": "codex"}]}, []),
                        ({"kind": "timeout"}, ["r-2"])]:                # and that one waits now
        record(p, wt, "r-2", **{"state": "finished", "mode": "write", "resumed_from": "r-1", **more})
        assert held(root, p) == (still, ["unfinished"] * bool(still)), more
        if more["kind"] in ("refused", "never_began", "user_stopped", "timeout"):          # what goes on from that one goes on from r-1 too
            record(p, wt, "r-3", state="finished", kind="ok", ok=True, mode="write", resumed_from="r-2")
            assert held(root, p) == ([], []), more
            shutil.rmtree(p.runs / "r-3")
    record(p, wt, "r-2", state="finished", kind="ok", ok=True, mode="read", resumed_from="r-1")
    record(p, wt, "r-3", state="finished", kind="ok", ok=True, mode="write", resumed_from="r-2")          # by way of the look
    assert held(root, p) == ([], [])
    shutil.rmtree(p.runs / "r-3")
    assert held(root, p) == (["r-1"], ["unfinished"])
    assert cli(p, "verify", "r-1", "--dismiss").returncode == 0         # as it says
    assert closing.close(root, p)["worktrees_cleared"] == 1 and not wt.exists()


@pytest.mark.parametrize("more", [{"label": "review:r-0"}, {"label": "q:q1"}, {"label": "ask", "ephemeral": True}, {"verdict": {"ok": False}},
                                  {"dismissed": {"note": "x"}}, {"kind": "needs_write", "mode": "read"}, {"kind": "user_stopped"},
                                  {"resumed_from": "r-0", "resume_chain": 0}], ids=str)
def test_what_nobody_goes_on_with_keeps_nothing(proj, more):
    """A review another one did, a piece (its queue speaks for it), a question asked once, one that is settled or was stopped."""
    root, p = proj
    stopped(p, worktree(root, "r-1"), "r-1", "quota", **more)
    assert closing.preview(root, p)["unfinished"] == []


@pytest.mark.parametrize("mode, still", [("read", []), ("write", ["r-1"])])
def test_a_look_goes_on_with_a_look_that_never_began(proj, mode, still):
    root, p = proj
    stopped(p, worktree(root, "r-1"), "r-1", "env", mode=mode)
    record(p, root, "r-2", state="finished", kind="ok", ok=True, mode="read", resumed_from="r-1")
    assert held(root, p)[0] == still


def test_another_ai_that_carried_its_conversation_on_went_on_with_it(proj):
    """`ccx run --carry-on`, the command `ccx show` gives after a crash: that run says only which conversation it took."""
    root, p = proj
    wt = worktree(root, "r-1")
    stopped(p, wt, "r-1", "midway")
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    p.ledger.write_text(json.dumps({"run_id": "r-1", "ts": 1.0, "to": "codex", "usage4": {}, "sessions": ["s-1"]}) + "\n", encoding="utf-8")
    record(p, wt, "r-2", state="finished", kind="ok", ok=True, mode="write", route={"carried_on": {"session": "s-1"}})
    assert held(root, p) == ([], [])
    p.ledger.unlink()
    p.ledger.mkdir()                                                    # cannot be read: it still waits, and nothing breaks
    assert {r.run_id: r.open for r in guardrails.runs_places(p)} == {"r-1": True, "r-2": False}


def test_one_whose_folder_is_gone_already_cannot_be_gone_on_with(proj):
    root, p = proj
    wt = worktree(root, "r-1")
    stopped(p, wt, "r-1", "quota")
    git(root, "worktree", "remove", str(wt))
    assert closing.preview(root, p)["unfinished"] == []


def no_review_yet(p, cwd, rid: str, **more):
    """A finished run whose review waits until another company can work again (`review.late`)."""
    d = record(p, cwd, rid, state="finished", ok=True, kind="ok", review={"verdict": "not-run", "owed": True}, **more)
    owed.write(p, rid, {"run_id": rid, "cwd": str(cwd)})
    return d


def waiting(proj, **more):
    """One in a worktree, merged, with a conversation; its folder in the hub, the worktree and the conversation."""
    root, p = proj
    wt, sid = worktree(root, "r-1"), "11111111-2222-3333-4444-555555555555"
    talk = chat(p, wt, "r-1", sid)
    d = no_review_yet(p, wt, "r-1", to="claude", attempts=[{"agent": "claude", "session_id": sid}], **more)
    return d, wt, talk


def change(d, **more):
    ledger.write_record(d, {**ledger.read_record(d / "run.json"), **more})


@pytest.mark.parametrize("how", ["dismissed", "rejected", "reviewed"])
def test_work_that_waits_for_its_review_is_unfinished_and_keeps_what_the_fix_needs(proj, how):
    root, p = proj
    d, wt, talk = waiting(proj)
    before = everything(p.runs, p.state)
    out = closing.preview(root, p)
    assert [(u["kind"], u["id"]) for u in out["unfinished"]] == [("run", "r-1")] and "cannot_be_taken_back" not in out
    assert "review" in out["unfinished"][0]["text"]
    assert out["unfinished"][0]["next"] == ("ccx owed --run r-1; or, when it does not matter any more: "
                                            "ccx verify r-1 --dismiss")
    assert everything(p.runs, p.state) == before
    assert closing.close(root, p)["why"] == "unfinished" and talk.exists()
    out = closing.close(root, p, anyway=True)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 0 and wt.exists() and talk.exists()
    assert out["unfinished_total"] == 1
    if how == "reviewed":
        change(d, review={"verdict": "pass"})
    else:
        r = cli(p, "verify", "r-1", *(["--dismiss"] if how == "dismissed" else ["--ok", "0"]))
        assert r.returncode == 0, r.stderr
    out = closing.close(root, p)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 1 and not talk.exists()


def test_one_accepted_before_its_review_is_told_a_way_on_that_works(proj):
    root, p = proj
    d, wt, _ = waiting(proj)
    assert cli(p, "verify", "r-1", "--ok", "1").returncode == 0
    assert cli(p, "verify", "r-1", "--dismiss").returncode != 0         # so that is not what it says
    said = closing.preview(root, p)["unfinished"][0]["next"]
    assert said.startswith("ccx owed --run r-1; ") and "--anyway" in said and "--dismiss" not in said
    change(d, review={"verdict": "not-run", "owed": True, "not_kept": "no room"})      # no review can be made any more
    said = closing.preview(root, p)["unfinished"][0]["next"]
    assert "look at the change yourself" in said and "--anyway" in said and "ccx owed --run" not in said
    assert closing.close(root, p, anyway=True)["mode"] == "applied" and wt.exists()


def test_it_goes_by_the_record_when_the_file_of_the_debt_is_gone(proj):
    root, p = proj
    d, wt, _ = waiting(proj)
    owed.drop(p, "r-1")
    assert closing.close(root, p)["why"] == "unfinished"
    kept = guardrails.prune_project(root, p, apply=True, prune_worktrees=True)["worktrees"]["kept"]
    assert [w["reason"] for w in kept] == ["review_owed"] and wt.exists()


def test_changes_in_a_worktree_that_waits_for_a_review_are_named_too(proj):
    root, p = proj
    _, wt, _ = waiting(proj)
    (wt / "more.txt").write_text("x", encoding="utf-8")
    said = closing.preview(root, p)["unfinished"]
    assert [u["kind"] for u in said] == ["run", "worktree"] and "not committed" in said[1]["text"]


def test_problems_a_later_review_found_are_unfinished_until_someone_says_what_becomes_of_it(proj):
    root, p = proj
    d, wt, talk = waiting(proj, verdict={"ok": True, "ts": 1})
    change(d, review={"verdict": "issues", "issues": ["wrong"], "late": True, "at": 2}, fix_round_not_started="accepted")
    out = closing.preview(root, p)
    assert [(u["kind"], u["id"]) for u in out["unfinished"]] == [("run", "r-1")] and "found problems" in out["unfinished"][0]["text"]
    kept = guardrails.prune_project(root, p, prune_worktrees=True, leave=closing.needed(root, p)[0])["worktrees"]["kept"]
    assert [w["reason"] for w in kept] == ["unfinished"]
    assert closing.close(root, p, anyway=True)["worktrees_cleared"] == 0 and talk.exists()
    assert cli(p, "verify", "r-1", "--ok", "1", "--note", "seen").returncode == 0
    assert closing.close(root, p)["worktrees_cleared"] == 1 and not wt.exists()


@pytest.mark.parametrize("later", [{"ok": False, "kind": "quota"}, {"ok": True, "kind": "ok", "mode": "read"},
                                   {"ok": True, "kind": "ok"}], ids=["failed", "only looked", "nobody said yes"])
def test_problems_are_not_settled_by_a_run_that_went_on(proj, later):
    root, p = proj
    d, wt, _ = waiting(proj, verdict={"ok": True, "ts": 1})
    change(d, review={"verdict": "issues", "issues": ["wrong"], "late": True, "at": 2}, fix_round_not_started="accepted")
    record(p, wt, "r-2", state="finished", resumed_from="r-1", **later)
    assert {u["id"] for u in closing.preview(root, p)["unfinished"]} == {"r-1", *(["r-2"] if later["kind"] == "quota" else [])}
    kept = guardrails.prune_project(root, p, prune_worktrees=True, leave=closing.needed(root, p)[0])["worktrees"]["kept"]
    assert [w["reason"] for w in kept] == ["unfinished"]


def test_a_late_review_that_is_being_made_is_at_work(proj):
    """Also between its result and the start of the fix, when the record owes nothing any more."""
    root, p = proj
    d, wt, _ = waiting(proj)
    change(d, review={"verdict": "issues", "issues": ["wrong"], "late": True, "at": 2})
    owed.write(p, "r-1", {"run_id": "r-1", "cwd": str(wt), "making": {"ccx_pid": os.getpid(), "host": socket.gethostname()}})
    assert workspace.canonical(wt) in closing.needed(root, p)[0]
    out = closing.close(root, p, anyway=True)
    assert out["why"] == "running" and "ccx stop r-1" in out["next"] and wt.exists()
    kept = guardrails.prune_project(root, p, apply=True, prune_worktrees=True)["worktrees"]["kept"]
    assert [w["reason"] for w in kept] == ["active_run"]
    owed.write(p, "r-1", {"run_id": "r-1", "cwd": str(wt), "making": {"ccx_pid": "x"}})                # a damaged file
    assert closing.close(root, p, anyway=True)["mode"] == "applied"


def test_an_odd_record_of_a_review_stops_nothing(proj):
    root, p = proj
    for i, odd in enumerate([{"review": "x"}, {"review": {"late": True, "verdict": "issues", "at": "x"}, "fix_round_not_started": "y",
                              "verdict": {"ok": True, "ts": 1}}, {"review": {"verdict": "not-run", "owed": True}, "verdict": "x"}]):
        record(p, root, f"odd-{i}", state="finished", ok=True, kind="ok", **odd)
    assert [u["id"] for u in closing.preview(root, p)["unfinished"]] == ["odd-2"]


def test_waiting_for_a_review_and_for_a_yes_are_two_things(proj):
    """Either one alone keeps a worktree."""
    root, p = proj
    a, b = worktree(root, "r-1"), worktree(root, "r-2")
    d = no_review_yet(p, a, "r-1", verdict={"ok": True})                # a yes, no review
    it = queue.add(root, "paint", "blue")
    record(p, b, "r-2", state="finished", ok=True, kind="ok", label=f"q:{it['id']}", review={"verdict": "pass"})
    queue.update(root, it["id"], status="review", worktree=str(b), branch="ccx/r-2", run="r-2")        # a review, no yes

    def kept():
        leave = closing.needed(root, p)[0]
        got = guardrails.prune_project(root, p, prune_worktrees=True, leave=leave)["worktrees"]["kept"]
        return {Path(w["path"]).name: w["reason"] for w in got}
    assert kept() == {"r-1": "review_owed", "r-2": "unfinished"}
    change(d, review={"verdict": "pass"})
    assert kept() == {"r-2": "unfinished"}


def test_a_dead_run_nobody_swept_is_named_once(proj):
    root, p = proj
    wt = worktree(root, "r-2")
    dead = dict(state="running", ts=time.time() - DAY, ccx_pid=2 ** 30)
    record(p, wt, "r-2", **dead)
    assert [u["kind"] for u in closing.preview(root, p)["unfinished"]] == ["run"]
    record(p, wt, "r-2", **dead, dismissed={"note": ""})
    assert closing.preview(root, p)["unfinished"] == []


def test_a_run_given_up_while_its_ccx_still_works_is_at_work(proj):
    root, p = proj
    record(p, root, "r-1", state="abandoned", ccx_pid=os.getpid())
    assert closing.close(root, p, anyway=True)["mode"] == "refused"
    record(p, root, "r-1", state="abandoned", ccx_pid=2 ** 30)
    assert closing.close(root, p)["mode"] == "applied"


def test_a_run_of_another_machine_counts_while_it_gives_signs_of_life(proj):
    root, p = proj
    d = record(p, root, "r-1", state="running", host="another-machine")
    (d / "beat").write_text("x", encoding="utf-8")
    assert closing.close(root, p, anyway=True)["mode"] == "refused"
    os.utime(d / "beat", (1, 1))
    assert closing.close(root, p, anyway=True)["mode"] == "applied"


def test_a_run_that_begins_while_it_looks_is_noticed(proj):
    root, p = proj
    a, look = report(root, "a.log"), closing._look

    def meanwhile(*args):
        out = look(*args)
        record(p, root, "r-1", state="running", ccx_pid=os.getpid())
        return out
    with mock.patch.object(closing, "_look", meanwhile):
        assert closing.close(root, p)["mode"] == "refused"
    record(p, root, "r-1")
    (p.runs / "r-2").mkdir()                                            # a folder, and no record yet
    out = closing.close(root, p)
    assert out["mode"] == "refused" and "just starting (r-2)" in out["next"] and a.exists()
    (p.runs / "r-2" / "run.json").write_text("{", encoding="utf-8")     # one, and it cannot be read
    assert "r-2" in closing.close(root, p)["next"]
    for at in (time.time() + 9 * DAY, 1):                               # a clock put back; left over from long ago
        os.utime(p.runs / "r-2", (at, at))
        assert closing._starting(p) == []
    assert closing.close(root, p)["mode"] == "applied"


def test_only_one_at_a_time(proj):
    root, p = proj
    a, seen = report(root, "a.log"), []
    prune = guardrails.prune_project

    def meanwhile(*args, **kw):
        if kw.get("apply"):
            for f in (closing.reopen, closing.close):
                with pytest.raises(oslock.Busy):
                    f(root, p)
                seen.append(f)
            assert closing.marks(p)                                     # there before anything goes
        return prune(*args, **kw)
    with mock.patch.object(guardrails, "prune_project", meanwhile):
        assert closing.close(root, p)["mode"] == "applied"
    assert len(seen) == 2 and closing.reopen(root, p)["mode"] == "reopened" and a.exists()


def test_the_later_of_two_versions_comes_back(proj):
    root, p = proj
    a = report(root, "a.log")
    a.write_text("old", encoding="utf-8")
    with mock.patch.object(tidy.time, "strftime", return_value="20261224-101010"):      # two in one second
        first = closing.close(root, p)["pack"]["name"]
        report(root, "a.log").write_text("new", encoding="utf-8")
        second = closing.close(root, p)["pack"]["name"]
    assert (first, second) == ("tidy-20261224-101010.zip", "tidy-20261224-101010-2.zip")
    for name in (first, second):                                        # and a file system that tells whole seconds
        os.utime(tidy.folder(root) / name, (int(time.time()) + 1,) * 2)
    assert [x["name"] for x in tidy.packs_of(root, 9)["packs"]] == [second, first]
    assert closing.reopen(root, p)["mode"] == "reopened" and text(a) == "new"


@pytest.mark.parametrize("whole", [True, False])
def test_an_older_copy_never_stands_in_for_a_newer_one_that_failed(proj, whole):
    root, p = proj
    a = report(root, "a.log", "old")
    closing.close(root, p)
    report(root, "a.log", "new")
    name = closing.close(root, p)["pack"]["name"]
    real, write = tidy.bring_back, packs._write_back

    def in_use(root_, runs, what):
        if what == name:
            raise PermissionError("in use")
        return real(root_, runs, what)
    with mock.patch.object(tidy, "bring_back", in_use) if whole else mock.patch.object(packs, "_write_back", side_effect=OSError(28, "full")):
        out = closing.reopen(root, p)
    assert out["mode"] == "partly" and not a.exists() and any("so not opened" in e["error"] for e in out["errors"]), out
    assert packs._write_back is write and closing.reopen(root, p)["mode"] == "reopened" and text(a) == "new"


def test_what_cannot_come_back_is_named(proj):
    root, p = proj
    a, d = report(root, "a.log"), printed(p, root, "r-1")
    sid = "11111111-2222-3333-4444-555555555555"
    talk = chat(p, root, "r-3", sid)
    closing.close(root, p)
    report(root, "a.log").write_text("mine", encoding="utf-8")
    (d / "events.0.log").write_text("mine", encoding="utf-8")
    archive._archive_path(talk).unlink()
    out = closing.reopen(root, p)
    assert out["mode"] == "partly" and closing.marks(p)
    said = json.dumps(out["errors"])
    assert out["errors_total"] == 3 and "a.log" in said and "events.0.log" in said and sid in said, out["errors"]
    assert text(a) == "mine" and text(d / "events.0.log") == "mine"


def test_a_conversation_moved_and_not_written_down_comes_back(proj):
    root, p = proj
    talk = chat(p, root, "r-3", "11111111-2222-3333-4444-555555555555")
    with mock.patch.object(archive, "_record", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        closing.close(root, p)
    assert not talk.exists()
    assert closing.reopen(root, p)["mode"] == "reopened" and talk.exists()


def test_conversations_that_cannot_be_archived_are_named(proj):
    root, p = proj
    chat(p, root, "r-3", "11111111-2222-3333-4444-555555555555")
    with mock.patch.object(archive, "archive", side_effect=TimeoutError("another ccx is archiving")):
        out = closing.close(root, p)
    assert out["mode"] == "applied" and "another ccx" in json.dumps(out["errors"])
    failed = {"archived": 0, "failed": [{"run_id": "r-3", "action": "no luck"}]}
    with mock.patch.object(archive, "archive", return_value=failed):
        assert closing.close(root, p)["errors"] == [{"run_id": "r-3", "error": "no luck"}]


def test_a_conversation_its_tool_has_deleted_is_no_error(proj):
    root, p = proj
    chat(p, root, "r-3", "11111111-2222-3333-4444-555555555555").unlink()
    assert "errors" not in closing.close(root, p)
    assert closing.reopen(root, p)["mode"] == "reopened"


def test_the_worktree_of_an_unfinished_piece_stays(proj):
    root, p = proj
    wt = worktree(root, "r-2")
    talk = chat(p, wt, "r-2", "11111111-2222-3333-4444-555555555555")
    it = queue.add(root, "paint", "blue")
    queue.update(root, it["id"], status="blocked", worktree=str(wt), branch="ccx/r-2", run="r-2")
    out = closing.close(root, p, anyway=True)
    assert out["mode"] == "applied" and out["worktrees_cleared"] == 0 and wt.exists() and talk.exists()
    queue.update(root, it["id"], status="done", verdict=None)           # done, and nobody accepted it yet
    assert "not merged" in closing.preview(root, p)["unfinished"][0]["text"]
    assert "ccx q done" in closing.preview(root, p)["unfinished"][0]["next"]
    queue.update(root, it["id"], status="failed", verdict=False)        # `ccx q done ID --ok 0`: given up
    assert closing.preview(root, p)["unfinished"] == []
    queue.update(root, it["id"], status="done", verdict=True)
    assert closing.close(root, p)["worktrees_cleared"] == 1 and not wt.exists()


def test_a_question_nobody_answered_is_named(proj):
    root, p = proj
    it = queue.add(root, "paint", "blue")
    queue.update(root, it["id"], status="dep_blocked", questions=[{"text": "which blue?"}])
    assert [(u["kind"], u["text"]) for u in closing.preview(root, p)["unfinished"]] == [("decision", "asks: which blue?")]


def test_closed_twice_and_opened_once_gives_back_both_and_no_older_pack(proj):
    root, p = proj
    old = report(root, "old.log")
    guardrails.prune_project(root, p, apply=True)                       # put away on some other day
    assert not old.exists()
    for f in tidy.folder(root).glob("tidy-*.zip"):
        os.utime(f, (time.time() - DAY,) * 2)
    first, one = chat(p, root, "r-1", "11111111-2222-3333-4444-555555555555"), p.runs / "r-1" / "events.0.log"
    assert closing.close(root, p)["mode"] == "applied"
    second, two = chat(p, root, "r-2", "21111111-2222-3333-4444-555555555555"), p.runs / "r-2" / "events.0.log"
    assert closing.close(root, p)["mode"] == "applied"
    assert not any(f.exists() for f in (first, second, one, two))
    out = closing.reopen(root, p)
    assert out["mode"] == "reopened" and all(f.exists() for f in (first, second, one, two)) and not old.exists(), out


def test_the_persons_own_conversations_are_counted_apart(proj):
    root, p = proj
    d = archive.claude_home() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root.resolve()))
    d.mkdir(parents=True)
    sid = "11111111-2222-3333-4444-555555555555"
    chat(p, root, "r-1", sid)
    for name in (sid, "the-person"):
        (d / f"{name}.jsonl").write_text(json.dumps({"cwd": str(root)}) + "\n", encoding="utf-8")
    assert [(c["whose"], c["count"]) for c in closing.preview(root, p)["chats"] if c["tool"] == "claude"] == [("ccx", 1), ("you", 1)]


def test_an_unreadable_queue_is_not_taken_for_an_empty_one(proj):
    root, p = proj
    queue.add(root, "paint", "blue")
    with mock.patch.object(queue, "load", side_effect=ValueError("damaged")):
        out = closing.close(root, p)
    assert out["mode"] == "refused" and "cannot be read: damaged" in out["unfinished"][0]["text"]


def test_work_in_a_worktree_on_another_branch_is_named(proj):
    root, p = proj
    wt = worktree(root, "r-9")
    git(wt, "checkout", "-q", "-b", "mywork")
    assert closing.preview(root, p)["unfinished"] == []                 # nothing in it: it stays, and is nobody's work
    (wt / "new.py").write_text("x\n", encoding="utf-8")
    assert "not committed" in closing.preview(root, p)["unfinished"][0]["text"]
    git(wt, "add", "new.py")
    git(wt, "commit", "-qm", "mine")
    assert "not merged" in closing.preview(root, p)["unfinished"][0]["text"]
    shutil.rmtree(wt)                                                   # its folder is gone: nothing to look after
    assert closing.preview(root, p)["unfinished"] == []


def test_worktrees_ccx_did_not_make_are_listed_for_the_person_and_stay(proj):
    root, p = proj
    named, away, busy, ours = worktree(root, "r-1"), root.parent / "away", worktree(root, "r-3"), worktree(root, "r-4")
    git(named, "checkout", "-q", "-b", "mine")
    git(busy, "checkout", "-q", "-b", "mine-too")
    (busy / "new.py").write_text("x\n" * 9000, encoding="utf-8")
    git(root, "worktree", "add", "-q", "-b", "side", str(away), "HEAD")
    (away / "extra").write_text("x\n" * 90, encoding="utf-8")
    git(away, "add", "extra")
    git(away, "commit", "-qm", "work")
    r = cli(p, "project", "prune", "--apply", "--cwd", str(root))
    said = json.loads(r.stdout)["worktrees_you_decide"]
    assert {Path(w["path"]).name: w["state"] for w in said["list"]} == {
        "r-1": "merged", "r-3": "dirty_working_tree", "away": "unmerged_commits"}
    assert said["count"] == 3 and said["by_state"]["merged"]["count"] == 1 and said["bytes"] > 18000
    assert [Path(w["path"]).name for w in said["list"]] == ["r-1", "r-3", "away"]       # what can go first, then the biggest
    assert not ours.exists() and all(w.keys() == {"path", "branch", "bytes", "state"} for w in said["list"])   # and no command
    (named / ".git-ignored").write_text("x", encoding="utf-8")
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "exclude").write_text(".git-ignored\n", encoding="utf-8")
    out = closing.close(root, p, anyway=True)
    assert out["worktrees_you_decide"]["by_state"].keys() == {"ignored_files", "dirty_working_tree", "unmerged_commits"}
    assert all(d.exists() for d in (named, away, busy))
    (named / ".git-ignored").unlink()
    assert closing.preview(root, p)["worktrees_you_decide"]["by_state"]["merged"]["count"] == 1


def _link_folder(link, store):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(store), str(link))
    else:
        link.symlink_to(os.path.relpath(store, link.parent), target_is_directory=True)


def _linked_inside_worktree(root):
    store = root.parent / "store"
    store.mkdir()
    _link_folder(root / ".ccx" / "worktrees", store)
    wt = workspace.worktree_path(root, "r-a", "inside")
    assert wt == store / "r-a"
    git(root, "worktree", "add", "-q", "-b", "ccx/r-a", str(wt), "HEAD")
    return wt


@pytest.mark.parametrize("state, reason", [("running", "running"), ("interrupted", "unfinished")])
def test_close_refuses_unfinished_work_behind_an_inside_link(proj, state, reason):
    root, p = proj
    wt = _linked_inside_worktree(root)
    record(p, wt, "r-a", state=state, ccx_pid=os.getpid() if state == "running" else None)
    out = closing.close(root, p, anyway=state == "running")
    assert out["mode"] == "refused" and out["why"] == reason
    assert [u["id"] for u in out["unfinished"] if u["kind"] == "run"] == ["r-a"]
    if state == "running":
        assert "ccx stop r-a" in out["next"]
    assert wt.is_dir() and not closing.marks(p)


def test_close_names_runs_lost_behind_an_inside_link(proj):
    root, p = proj
    wt = _linked_inside_worktree(root)
    record(p, wt, "r-a")
    record(p, wt / "src", "r-again")
    out = closing.preview(root, p)
    assert out["cannot_be_taken_back"]["runs"] == ["r-a", "r-again"]
    assert wt.is_dir()


def _conversation_and_logs(p, cwd, rid, sid):
    talk = chat(p, cwd, rid, sid)
    return {f: f.read_bytes() for f in (talk, p.runs / rid / "events.0.log", p.runs / rid / "stderr.0.log")}


def test_inside_link_lost_run_is_named_even_if_its_request_folder_changed(proj, monkeypatch):
    root, p = proj
    monkeypatch.chdir(root)
    wt = _linked_inside_worktree(root)
    src = root / "src"
    src.mkdir()
    before = _conversation_and_logs(p, wt, "r-a", "11111111-2222-3333-4444-555555555555")
    change(p.runs / "r-a", asked_in=str(src))
    src.rename(root.parent / "original")
    elsewhere = root.parent / "elsewhere"
    elsewhere.mkdir()
    _link_folder(src, elsewhere)
    preview = cli(p, "project", "close", "--cwd", str(root))
    assert preview.returncode == 0, preview.stdout + preview.stderr
    plan = json.loads(preview.stdout)
    assert group(plan, "runs")["count"] == group(plan, "run_output")["count"] == 0
    assert group(plan, "worktrees")["count"] == 1 and wt.is_dir()
    applied = cli(p, "project", "close", "--apply", "--cwd", str(root))
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert json.loads(applied.stdout)["worktrees_cleared"] == 1 and not wt.exists()
    assert all(f.read_bytes() == data for f, data in before.items())
    assert plan["cannot_be_taken_back"]["runs"] == ["r-a"]


def test_inside_link_counts_only_its_worktrees(proj):
    root, _ = proj
    wt = _linked_inside_worktree(root)
    other = wt.parent / "independent"
    other.mkdir()
    project.init(other)
    assert not guardrails.belongs(other / "src", root)
    git(other, "init", "-q")
    git(other, "commit", "--allow-empty", "-qm", "other")
    foreign = wt.parent / "r-foreign"
    git(other, "worktree", "add", "-q", "--detach", str(foreign))
    assert not guardrails.belongs(foreign, root)
    nested = wt / "nested"
    nested.mkdir()
    project.init(nested)
    assert not guardrails.belongs(nested / "src", root)
    assert not guardrails.belongs(wt.parent, root)
    assert not guardrails.belongs(root.parent / "store-other" / "r-a", root)
    assert guardrails.belongs(wt.parent / "r-gone", root, asked_in=str(root))
    assert not guardrails.belongs(wt.parent / "r-gone", root)
    assert not guardrails.belongs(wt.parent / "r-gone", root, asked_in=str(other))
    assert not guardrails.belongs(wt.parent / "r-gone", root, asked_in=str(root / ".." / "other"))


def test_inside_link_when_git_dir_is_separate(proj):
    root, _ = proj
    git(root, "init", "-q", "--separate-git-dir", str(root.parent / "gd"))
    wt = _linked_inside_worktree(root)
    assert guardrails.belongs(wt, root)


@pytest.mark.parametrize("has_git", [True, False])
def test_inside_link_to_another_project_does_not_take_its_runs(proj, monkeypatch, has_git):
    root, p = proj
    if not has_git:
        root = root.parent / "plain"
        project.init(root)
    monkeypatch.chdir(root)
    other = root.parent / "other"
    src = other / "src"
    src.mkdir(parents=True)
    project.init(other)
    _link_folder(root / ".ccx" / "worktrees", other)
    record(p, src, "r-live", state="running", ccx_pid=os.getpid())
    before = _conversation_and_logs(p, src, "r-other", "11111111-2222-3333-4444-555555555555")
    assert not guardrails.prune_project(root, p, keep_output_days=0)["run_output"]["candidates"]
    out = cli(p, "project", "close", "--apply", "--cwd", str(root))
    assert out.returncode == 0 and json.loads(out.stdout)["mode"] == "applied", out.stdout + out.stderr
    assert all(f.read_bytes() == data for f, data in before.items())


def test_inside_link_in_a_shared_store_uses_each_runs_origin(proj, monkeypatch):
    root, p = proj
    monkeypatch.chdir(root)
    other, store = root.parent / "other", root.parent / "store"
    project.init(other)
    plain = store / "src"
    plain.mkdir(parents=True)
    for repo in (root, other):
        _link_folder(repo / ".ccx" / "worktrees", store)
    record(p, plain, "r-plain-live", state="running", ccx_pid=os.getpid())
    git(other, "init", "-q")
    git(other, "commit", "-qm", "other", "--allow-empty")
    foreign = store / "r-foreign"
    git(other, "worktree", "add", "-q", "--detach", str(foreign))
    record(p, foreign, "r-foreign", state="running", ccx_pid=os.getpid())
    gone = store / "r-gone"
    record(p, gone, "r-gone-elsewhere", asked_in=str(other), state="running", ccx_pid=os.getpid())
    before = {}
    for i, (rid, cwd, asked) in enumerate([("r-plain", plain, None), ("r-other", gone, other), ("r-unknown", gone, None)]):
        before.update(_conversation_and_logs(p, cwd, rid, f"11111111-2222-3333-4444-{i:012d}"))
        if asked:
            change(p.runs / rid, asked_in=str(asked))
    own = printed(p, gone, "r-own", asked_in=str(root / "src"))
    assert group(closing.preview(root, p), "runs")["count"] == 1
    candidates = guardrails.prune_project(root, p, keep_output_days=0)["run_output"]["candidates"]
    assert [r["run_id"] for r in candidates] == ["r-own"]
    out = cli(p, "project", "close", "--apply", "--cwd", str(root))
    assert out.returncode == 0, out.stdout + out.stderr
    assert all(f.read_bytes() == data for f, data in before.items())
    assert not (own / "events.0.log").exists() and json.loads(out.stdout)["run_output"] == 1
    record(p, gone, "later", asked_in=str(other), ts=time.time() + 5)
    assert closing.closed(p, [{"path": str(root)}])
    record(p, gone, "later", asked_in=str(root), ts=time.time() + 5)
    assert not closing.closed(p, [{"path": str(root)}])


@pytest.mark.parametrize("layout", ["git-link", "list-failed", "unknown", "missing-marker",
                                    "points-to-main", "points-to-other", "other-origin", "missing-other-origin"])
def test_inside_link_live_run_never_allows_close_on_missing_git_evidence(proj, layout, monkeypatch, capsys):
    from ccx.cli import main

    root, p = proj
    monkeypatch.chdir(root)
    gd = root.parent / "gd"
    if layout == "git-link":
        (root / ".git").rename(gd)
        _link_folder(root / ".git", gd)
    elif layout == "list-failed":
        git(root, "init", "-q", "--separate-git-dir", str(gd))
    wt = _linked_inside_worktree(root)
    a = report(root, "a.log")
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(2)]
    read(root, *hs)
    before = {f: f.read_bytes() for f in (a, *hs)}
    record(p, wt, "r-a", state="running", ccx_pid=os.getpid())
    if layout == "list-failed":
        real = guardrails._git

        def silent(cwd, *args):
            if args[:2] == ("worktree", "list"):
                return subprocess.CompletedProcess([], 128, "", "boom")
            return real(cwd, *args)
        monkeypatch.setattr(guardrails, "_git", silent)
    elif layout in ("unknown", "points-to-main", "points-to-other"):
        target = "missing"
        if layout == "points-to-main":
            change(p.runs / "r-a", asked_in=str(root))
            target = (root / ".git").as_posix()
        if layout == "points-to-other":
            other = root.parent / "other"
            git(root, "init", "-q", str(other))
            target = (other / ".git").as_posix()
        with (wt / ".git").open("r+b") as f:  # Git may set the hidden attribute on Windows
            f.write(os.fsencode(f"gitdir: {target}\n"))
            f.truncate()
        if layout != "unknown":
            assert Path(git(wt, "rev-parse", "--git-common-dir")) == Path(target)
            assert wt in guardrails.checkouts(root)
    elif layout == "missing-marker":
        (wt / ".git").rename(wt / "missing-marker")
    elif layout in ("other-origin", "missing-other-origin"):
        other = root.parent / "other"
        project.init(other)
        change(p.runs / "r-a", asked_in=str(other))
        if layout == "missing-other-origin":
            wt.rename(root.parent / "temporarily-away")
            assert not wt.exists() and wt in guardrails.checkouts(root)
    rc = main(["project", "close", "--apply", "--anyway", "--cwd", str(root)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["mode"] == "refused" and out["why"] == "running", out
    assert "r-a" in out["next"]
    if layout not in ("git-link", "list-failed"):
        assert "try again" in out["next"] and "ccx stop" not in out["next"]
    else:
        assert "ccx stop r-a" in out["next"]
    assert not closing.marks(p) and all(f.read_bytes() == data for f, data in before.items())


def test_inside_link_run_ownership_across_shared_and_missing_paths(proj):
    root, p = proj
    wt = _linked_inside_worktree(root)
    sub, peer, outside = root / "tools", root / "peer", root.parent / "outside"
    for folder in (sub, peer, outside):
        project.init(folder)
    for rid, asked in (("top", root), ("sub", sub / "src"), ("outside", outside), ("bad", "relative")):
        record(p, wt, rid, asked_in=str(asked), state="running", ccx_pid=os.getpid())
    record(p, wt, "legacy", state="running", ccx_pid=os.getpid())
    record(p, wt.parent / "unregistered", "gone", asked_in=str(outside), state="running", ccx_pid=os.getpid())

    def owners(folder):
        here, uncertain = closing._runs(folder, p)
        return {r["run_id"] for r in here}, set(uncertain)

    assert owners(root) == ({"top", "legacy"}, {"outside", "bad"})
    assert owners(sub) == ({"sub"}, set())
    assert owners(peer) == (set(), set())
    with mock.patch.object(guardrails, "checkouts", return_value=[root]):  # contradicts the intact backlink
        assert owners(root) == (set(), {"top", "legacy", "outside", "bad"})
        assert owners(sub) == (set(), {"sub"})
    wt.rename(root.parent / "temporarily-away")
    assert owners(root) == ({"top"}, {"legacy", "outside", "bad"})
    assert owners(sub) == ({"sub"}, set())
    assert owners(peer) == (set(), set())
    with mock.patch.object(guardrails, "checkouts", return_value=[]):  # no answer is not a negative answer
        assert owners(root) == (set(), {"top", "legacy", "outside", "bad", "gone"})
        assert owners(sub) == (set(), {"sub"})
        assert owners(peer) == (set(), set())


@pytest.mark.parametrize("beside", [False, True], ids=["external", "sibling"])
def test_inside_link_at_repo_top_counts_a_run_only_for_the_requesting_subproject(proj, monkeypatch, beside):
    from ccx import delegate
    from ccx.request import Request

    root, p = proj
    monkeypatch.chdir(root)
    sub, peer, store = root / "tools", root / "peer", root.parent / "store"
    if beside:
        store = root.parent / workspace.SIBLING_WORKTREE_DIR / root.name
    for folder in (sub, peer):
        project.init(folder)
    src = sub / "src"
    src.mkdir()
    store.mkdir(parents=True)
    _link_folder(root / ".ccx" / "worktrees", store)
    req = Request("codex", "test", cwd=src, worktree=True)
    with mock.patch.object(workspace, "load_config", return_value={"worktree": {"location": "inside", "fetch": False}}):
        wt = workspace.make_worktree(src, "r-sub")
    origin = delegate._given_out_in(p, req, wt, None)
    assert wt == store / "r-sub" and origin == {"asked_in": str(src)}
    record(p, wt, "r-sub", state="running", ccx_pid=os.getpid(), **origin)
    before = _conversation_and_logs(p, wt, "r-prior", "11111111-2222-3333-4444-555555555555")
    change(p.runs / "r-prior", **origin)
    a = report(sub, "a.log")
    busy = cli(p, "project", "close", "--apply", "--anyway", "--cwd", str(src))
    assert busy.returncode == 1, busy.stdout + busy.stderr
    assert "ccx stop r-sub" in json.loads(busy.stdout)["next"] and not closing.marks(p) and a.exists()
    for folder in (peer, root):
        closed = cli(p, "project", "close", "--apply", "--cwd", str(folder))
        assert closed.returncode == 0 and json.loads(closed.stdout)["mode"] == "applied", closed.stdout + closed.stderr
        assert wt.is_dir() and a.exists() and all(f.read_bytes() == data for f, data in before.items())
    record(p, wt, "r-sub", **origin)
    done = cli(p, "project", "close", "--apply", "--cwd", str(sub))
    assert done.returncode == 0 and json.loads(done.stdout)["run_output"] == 1, done.stdout + done.stderr
    assert wt.is_dir() and not a.exists() and all(not f.exists() for f in before)


def test_a_project_inside_is_left_alone(proj):
    root, p = proj
    inner = root / "other"
    inner.mkdir()
    project.init(inner)
    theirs = [printed(p, cwd, f"r-in{i}", days=0) for i, cwd in enumerate(
        (inner / "src", root / workspace.SIBLING_WORKTREE_DIR / "other" / "r-in1", inner / ".ccx" / "worktrees" / "r-in2"))]
    own = printed(p, root / "src", "r-own", days=0)
    record(p, inner, "r-now", state="running", ccx_pid=os.getpid())
    out = closing.close(root, p)
    assert out["mode"] == "applied" and out["run_output"] == 1 and not (own / "events.0.log").exists()
    assert all((d / "events.0.log").exists() for d in theirs)
    record(p, inner, "r-now", ts=time.time() + 5)                       # work in the inner one is not work here
    assert closing.closed(p, [{"path": str(root)}])


@pytest.mark.parametrize("where", [".claude/worktrees/x", ".ccx/worktrees/x"])
def test_a_worktree_inside_with_its_own_copy_of_the_context_is_no_other_project(proj, where):
    root, p = proj
    wt = root / where
    git(root, "worktree", "add", "-q", "-b", "side", str(wt), "HEAD")
    assert (wt / ".ccx" / "context.md").exists()
    record(p, wt, "r-1", state="running", ccx_pid=os.getpid())
    assert closing.close(root, p, anyway=True)["mode"] == "refused"
    d = printed(p, wt, "r-1", days=40)
    assert guardrails.prune_project(root, p, apply=True, run_output=True)["run_output"]["packed"] and not (d / "events.0.log").exists()


def test_a_handoff_in_git_stays_and_so_do_other_marks(proj):
    root, p = proj
    hs = [_write_handoff(root, "codex", "claude", f"## Next\n- {i}\n", i + 1) for i in range(3)]
    read(root, *hs)
    git(root, "add", "-f", str(hs[0]))
    closing._set_mark(p, root.parent / "another", {"at": 5.0, "since": 5.0, "runs": ["x"], "chats": []})
    assert closing.close(root, p)["handoffs"] == 1 and hs[0].exists() and not hs[1].exists()
    assert closing.marks(p)[closing._key(root.parent / "another")]["runs"] == ["x"]
    closing.reopen(root, p)
    assert list(closing.marks(p)) == [closing._key(root.parent / "another")]


def test_a_damaged_list_of_closed_projects_breaks_nothing(proj):
    root, p = proj
    a, f = report(root, "a.log"), closing._marks_file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"path": str(root), "last_active": 0}]
    odd = {"at": time.time(), "since": "x", "runs": [1, {"a": 1}, "r-1"], "chats": 5}
    for what in ("{", "[]", json.dumps({closing._key(root): 3}), json.dumps({closing._key(root): {"at": "x"}}),
                 json.dumps({closing._key(root): {"at": 1e300}})):
        f.write_text(what, encoding="utf-8")
        assert closing.closed(p, rows) == {}, what
    f.write_text(json.dumps({closing._key(root): odd}), encoding="utf-8")
    assert list(closing.closed(p, rows)) == [str(root)] and closing.marks(p)[closing._key(root)]["runs"] == ["r-1"]
    rows[0]["last_active"] = time.time() + 600                          # the last scan saw newer files
    assert closing.closed(p, rows) == {}
    assert closing.close(root, p)["mode"] == "applied" and closing.reopen(root, p)["mode"] == "reopened" and a.exists()
    f.unlink(missing_ok=True)
    f.mkdir()                                                           # it cannot be read at all
    assert closing.closed(p, rows) == {}


def test_what_git_does_not_answer_is_said_in_the_list(proj):
    root, p = proj
    report(root, "a.log")
    real = guardrails._git

    def silent(cwd, *args):
        return subprocess.CompletedProcess([], 128, "", "boom") if args[0] in ("ls-files", "worktree") else real(cwd, *args)
    with mock.patch.object(guardrails, "_git", silent):
        assert closing.preview(root, p)["errors_total"] >= 1


def test_the_command_can_leave_worktrees_and_never_takes_the_one_it_is_in(proj):
    root, p = proj
    wt = worktree(root, "r-2")
    record(p, wt, "r-2")
    r = cli(p, "project", "close", "--apply", "--no-worktrees", "--cwd", str(root))
    assert r.returncode == 0 and json.loads(r.stdout)["worktrees_cleared"] == 0 and wt.exists(), r.stderr
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", "close", "--apply", "--anyway", "--cwd", str(root)], cwd=wt,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)}, timeout=60)
    assert json.loads(r.stdout)["mode"] == "applied" and wt.exists(), r.stderr


# ------------------------------------------------------------------ the commands it prints are typed as they are
def test_a_command_printed_elsewhere_means_this_project(proj):
    root, p = proj
    wt = worktree(root, "r-1")                                  # its own copy of the project's context file: a project to ccx
    assert (wt / ".ccx" / "context.md").exists() and project.find_root(wt) == wt
    queue.add(root, "paint", "blue")
    for at, where in ((wt, f' --cwd "{root}"'), (root.parent, f' --cwd "{root}"'), (root, ""), (root / ".ccx", "")):
        out = closing.preview(root, p, cwd=at)
        assert out["next"] == f"ccx project close --apply --anyway{where}  (what is unfinished stays where it is)"
        assert out["unfinished"][0]["next"] == (f"ccx q ls{where}; or, when it does not matter any more: "
                                                f"ccx q done q1 --ok 0{where}")
    assert closing.close(root, p, anyway=True, cwd=root.parent)["bring_back"] == f'ccx project reopen --cwd "{root}"'


@pytest.mark.skipif(os.name == "nt", reason="these are no names there, or no command is printed")
@pytest.mark.parametrize("name", ["a $HOME b", "it's", 'say "x"', "`id`", "$(id)", "wow!", "back\\slash", "plain name"])
def test_a_path_is_printed_as_every_shell_reads_it(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    r = subprocess.run(["bash", "-c", f"cd {guardrails.as_typed(d)} && pwd -P"], capture_output=True, text=True)
    assert r.stdout.rstrip("\n") == str(d.resolve())


def test_on_windows_no_command_is_better_than_one_for_another_folder(proj, monkeypatch):
    root, p = proj
    windows = mock.Mock(wraps=os)
    windows.name = "nt"
    monkeypatch.setattr(guardrails, "os", windows)
    assert guardrails.as_typed("C:\\Users\\a b\\x") == '"C:\\Users\\a b\\x"'
    for s in ("C:\\50% off", "C:\\$x", "C:\\a`b", "D:\\", "C:\\a&b", "C:\\a^b", "C:\\\u201cx\u201d"):
        assert guardrails.as_typed(s) is None, s
    monkeypatch.setattr(guardrails, "as_typed", lambda _: None)
    assert closing.preview(root, p, cwd=root.parent)["next"] == f"ccx project close --apply  (typed in {root})"


# ------------------------------------------------------------------ what lies in a worktree, and who needs it
def theirs(root, p) -> dict:
    return {Path(w["path"]).name: w["state"] for w in guardrails.not_ccxs(root, leave=closing.needed(root, p)[0])}


def test_a_worktree_a_run_needs_gets_no_command(proj):
    root, p = proj
    for n in ("free", "busy", "cut", "over", "went-on", "piece", "no-review"):
        git(root, "worktree", "add", "-q", "-b", n, str(root.parent / n))
    record(p, root.parent / "busy" / "sub", "r-1", state="abandoned", ccx_pid=os.getpid())
    record(p, root.parent / "cut", "r-2", state="interrupted")
    record(p, root.parent / "over", "r-3", state="interrupted", dismissed=True)
    record(p, root.parent / "went-on", "r-4", state="interrupted")
    record(p, root.parent / "went-on", "r-5", resumed_from="r-4")
    no_review_yet(p, root.parent / "no-review", "r-6")
    it = queue.add(root, "paint", "blue")
    queue.update(root, it["id"], status="done", worktree=str(root.parent / "piece"), branch="piece")
    want = {"free": "merged", "busy": "unfinished", "cut": "unfinished", "over": "merged",
            "went-on": "merged", "piece": "unfinished", "no-review": "unfinished"}
    assert theirs(root, p) == want
    r = cli(p, "project", "prune", "--cwd", str(root))
    assert {Path(w["path"]).name: w["state"] for w in json.loads(r.stdout)["worktrees_you_decide"]["list"]} == want


def test_those_ccx_made_for_another_checkout_are_not_listed(proj):
    root, p = proj
    worktree(root, "r-1")
    git(root, "worktree", "add", "-q", "-b", "side", str(root.parent / "side"))
    of_side = worktree(root.parent / "side", "r-2")
    assert theirs(root, p) == {"side": "merged"} and of_side.exists()
    assert theirs(root.parent / "side", p) == {}                # the main checkout is no worktree to clear, nor is it itself


def test_the_worktrees_of_a_project_in_a_folder_of_the_repository_are_listed(proj):
    root, p = proj
    sub = root / "tools"
    sub.mkdir()
    project.init(sub)
    wt = worktree(root, "r-1")
    out = closing.close(sub, p)
    assert out["mode"] == "applied" and wt.exists() and out["worktrees_you_decide"]["list"][0]["path"] == str(wt)


def test_locked_the_current_one_and_one_with_a_submodule_stay(proj):
    root, p = proj
    other = root.parent / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    git(other, "commit", "-qm", "x", "--allow-empty")
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "part")
    git(root, "commit", "-qm", "a part")
    git(root, "worktree", "add", "-q", "-b", "mine", str(root.parent / "mine"))
    ours = worktree(root, "r-1")
    assert theirs(root, p) == {"mine": "has_submodules"}
    out = closing.preview(root, p)
    assert ["submodule" in u["text"] for u in out["unfinished"]] == [True] and "errors" not in out
    git(root, "rm", "-qf", "part")
    git(root, "commit", "-qm", "no part")
    locked, here = worktree(root, "r-2"), worktree(root, "r-3")
    git(root, "worktree", "lock", str(locked))
    out = closing.close(root, p, anyway=True, cwd=here)
    assert [d.exists() for d in (ours, locked, here)] == [True] * 3 and out["worktrees_cleared"] == 0
    assert {u["id"]: u["text"].split(": ")[-1] for u in out["unfinished"]} == {
        "ccx/r-1": closing._WORK_LEFT["has_submodules"], "ccx/r-2": "it is locked", "ccx/r-3": "this session works in it"}


def test_a_piece_that_was_rejected_is_unfinished(proj):
    root, p = proj
    it = queue.add(root, "paint", "blue")
    queue.update(root, it["id"], status="done", verdict=True, rejected=True)
    assert "was rejected" in closing.preview(root, p)["unfinished"][0]["text"]


def test_without_worktrees_git_is_not_asked_about_each(proj):
    root, p = proj
    git(root, "worktree", "add", "-q", "-b", "mine", str(root.parent / "mine"))
    with mock.patch.object(guardrails, "_work_in", side_effect=AssertionError("asked")):
        assert "worktrees_you_decide" not in closing.preview(root, p, worktrees=False)


def test_an_odd_record_of_any_project_stops_nothing(proj):
    root, p = proj
    git(root, "worktree", "add", "-q", "-b", "mine", str(root.parent / "mine"))
    record(p, root, "r-1", resumed_from=["r-0"])
    record(p, root.parent, "r-2", resumed_from={"a": 1})
    record(p, 5, "r-3")
    (p.runs / "r-3" / "run.json").write_text('{"run_id": "r-3", "cwd": 5}', encoding="utf-8")
    assert theirs(root, p) == {"mine": "merged"} and closing.close(root, p)["mode"] == "applied"


def test_one_inside_another_gets_no_command_for_the_outer(proj):
    root, p = proj
    mine = root.parent / "mine"
    git(root, "worktree", "add", "-q", "-b", "mine", str(mine))
    git(root, "worktree", "add", "-q", "-b", "inner", str(mine / "node_modules" / "inner"))
    assert theirs(root, p) == {"mine": "has_nested_worktree", "inner": "merged"}


@pytest.mark.parametrize("how", ["submodule", "separate"])
def test_ccxs_own_are_known_where_the_git_folder_lies_elsewhere(proj, how):
    root, p = proj
    other = root.parent / "other"
    subprocess.run(["git", "init", "-q", *(["--separate-git-dir", str(root.parent / "gd")] if how == "separate" else []), str(other)], check=True)
    git(other, "commit", "-qm", "x", "--allow-empty")
    if how == "submodule":
        git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "part")
        other = root / "part"
    project.init(other)
    wt = worktree(other, "r-1")
    assert theirs(other, p) == {}
    assert [w["path"] for w in guardrails.prune_project(other, p)["worktrees"]["candidates"]] == [str(wt)]


def test_the_way_back_of_a_pack_names_the_project_when_typed_elsewhere(proj):
    root, p = proj
    report(root, "a.log")
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", "prune", "--apply", "--cwd", str(root)], cwd=root.parent,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)}, timeout=60)
    assert json.loads(r.stdout)["pack"]["bring_back"].endswith(f' --cwd "{root}"')
    report(root, "b.log", days=0)
    assert closing.close(root, p, cwd=root)["pack"]["bring_back"].endswith(".zip")


@pytest.mark.parametrize("command", ["prune", "close", "reopen"])
def test_the_folder_named_is_the_one_whatever_a_git_hook_set(proj, command):
    root, p = proj
    a, other = report(root, "a.log"), root.parent / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    wt = worktree(root, "r-1")
    env = {**os.environ, "CCX_HUB": str(p.hub), "GIT_DIR": git(wt, "rev-parse", "--absolute-git-dir").strip()}
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", command, *(["--apply"] if command != "reopen" else []),
                        "--cwd", str(other)], capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    assert r.returncode != 0 and "no project here" in r.stdout and a.exists() and wt.exists()


def test_a_run_in_a_circle_of_links_stops_nothing(proj, monkeypatch):
    root, p = proj
    record(p, root.parent / "loop", "r-loop", state="running")
    free, real = worktree(root, "r-free"), workspace.canonical

    def canonical(path):                # as Python 3.12 and older answer for a link to itself
        if Path(path).name == "loop":
            raise RuntimeError("Symlink loop")
        return real(path)
    monkeypatch.setattr(workspace, "canonical", canonical)
    out = guardrails.prune_project(root, p, apply=True, leave=closing.needed(root, p)[0])
    assert [w["path"] for w in out["worktrees"]["removed"]] == [str(real(free))] and closing.preview(root, p)["project"]


@pytest.mark.parametrize("later", [False, True])
def test_reopen_says_so_when_the_list_of_closed_projects_was_damaged(proj, later):  # noqa: F811
    root, p = proj
    report(root, "a.log")
    closing.close(root, p)
    listed = p.state / "closed-projects.json"
    listed.write_text("{", encoding="utf-8")
    if later:                                       # another project was closed since: the damaged one is kept beside it
        closing._set_mark(p, root.parent / "other", {"at": time.time(), "since": time.time(), "runs": [], "chats": []})
        (listed,) = p.state.glob("closed-projects.json.bad-*")
    with pytest.raises(ValueError, match="damaged") as e:
        closing.reopen(root, p)
    said = str(e.value)
    assert str(listed) in said and "was not closed" not in said and "--restore NAME" in said
    assert "for all your projects" in said
    from_elsewhere = cli(p, "project", "reopen", "--cwd", str(root))
    assert from_elsewhere.returncode and f"project prune --cwd {guardrails.as_typed(root)}`" in json.loads(from_elsewhere.stdout)["error"]
    (name,) = [x["name"] for x in tidy.packs_of(root, 5)["packs"]]
    assert tidy.bring_back(root, p.runs, name)["restored"] == [".ccx/reports/a.log"]
    closing.close(root, p)                          # closed once more: what the first time put away is not known here
    assert "before that too" in closing.reopen(root, p)["note"] and (root / ".ccx" / "reports" / "a.log").exists()
    for f in p.state.glob("closed-projects.json.bad-*"):
        f.unlink()
    closing.close(root, p)
    assert "note" not in closing.reopen(root, p)
