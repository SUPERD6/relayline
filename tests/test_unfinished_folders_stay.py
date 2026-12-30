"""No way of putting a project's old files away (`ccx project prune --apply`, `tidy.auto`, `ccx project close --apply`)
removes a working folder with work nobody took over yet, with commits that are not pushed, or that another program made."""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from ccx import closing, guardrails, ledger, project, queue, workspace
from test_guardrails_1500 import git
from test_project_close import chat, proj, record, worktree  # noqa: F401
from test_tidy import REPO
from test_tidy_auto import ON

WAYS = ("prune", "auto", "close")


def put_away(root, p, way: str, **env) -> dict:
    if way == "auto":
        assert guardrails.tidy_now(p, root, ON)["state"] == "done"
        return {}
    words = ["prune", "--apply"] if way == "prune" else ["close", "--apply", "--anyway"]
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", *words, "--cwd", str(root)], cwd=root,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub), **env}, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def commit(wt, name: str) -> None:
    (wt / name).write_text("work\n", encoding="utf-8")
    git(wt, "add", name)
    git(wt, "commit", "-qm", name)


def files(d) -> dict:
    return {str(f): f.read_bytes() for f in sorted(d.rglob("*")) if f.is_file() and ".git" not in f.name}


@pytest.mark.parametrize("way", WAYS)
def test_only_the_folder_nobody_needs_goes(proj, way):  # noqa: F811
    root, p = proj
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "exclude").write_text(".env\n", encoding="utf-8")
    stay = {n: worktree(root, n) for n in ("r-open", "r-commits", "r-piece", "r-cut", "r-ignored")}
    (stay["r-ignored"] / ".env").write_text("KEY=only here\n", encoding="utf-8")            # git does not even mention it
    done, taken = worktree(root, "r-done"), worktree(root, "r-taken")
    (stay["r-open"] / "new.py").write_text("work\n", encoding="utf-8")                      # finished, nobody took it over
    commit(stay["r-commits"], "committed.py")
    for n in ("r-open", "r-commits", "r-piece", "r-ignored", "r-done", "r-taken"):
        record(p, root if n == "r-piece" else {**stay, "r-done": done, "r-taken": taken}[n], n)
    piece = queue.add(root, "paint", "blue")                    # a piece that is done, and nobody said yes to it
    queue.update(root, piece["id"], status="done", worktree=str(stay["r-piece"]), branch="ccx/r-piece", run="r-piece")
    record(p, stay["r-cut"], "r-cut", state="interrupted")      # cut off before it wrote anything
    commit(taken, "taken.py")
    git(root, "merge", "-q", "ccx/r-taken")
    # what other programs make: nothing in them that is not merged, so only whose they are keeps them
    main = git(root, "branch", "--show-current").strip()
    theirs = {"claude": root / ".claude" / "worktrees" / "calm-fox", "codex": root.parent / "home" / "worktrees" / "ab12" / root.name,
              "named-like-ours": root.parent / "spaces" / "one", "in-our-place": root.parent / ".ccx-worktrees" / root.name / "two"}
    for n, d in theirs.items():
        git(root, "worktree", "add", "-q", *(["--detach"] if n == "codex" else
                                             ["-b", "ccx/three" if n == "named-like-ours" else f"{n}-branch"]), str(d), main)
    everything = {**stay, **theirs}
    before = {n: files(d) for n, d in everything.items()}
    put_away(root, p, way)
    assert {n: files(d) for n, d in everything.items() if d.exists()} == before
    assert [d.exists() for d in (done, taken)] == [way == "auto"] * 2      # by itself it takes no folder at all
    if way == "close":
        said = closing.preview(root, p)
        assert {os.path.basename(w["path"]) for w in said["worktrees_you_decide"]["list"]} == {d.name for d in theirs.values()}
        assert {"r-commits", "r-open", "r-cut", "r-ignored", piece["id"]} <= {u["id"].removeprefix("ccx/") for u in said["unfinished"]}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("branch", ["main", "trunk"])
def test_commits_that_are_not_pushed_keep_their_folder(proj, way, branch):  # noqa: F811
    root, p = proj
    here, far = git(root, "branch", "--show-current").strip(), root.parent / "far.git"
    subprocess.run(["git", "init", "-q", "--bare", str(far)], check=True)
    git(root, "remote", "add", "origin", str(far))
    git(root, "push", "-q", "origin", f"{here}:refs/heads/{branch}")        # `trunk`: a name ccx does not look for
    pushed, wt = worktree(root, "r-1"), worktree(root, "r-2")
    git(root, "worktree", "add", "-q", "-b", "mine", str(root.parent / "mine"))
    for d in (wt, root.parent / "mine"):
        commit(d, f"{d.name}.py")
    git(root, "merge", "-q", "ccx/r-2")                                      # merged here, and nowhere else yet
    git(root, "merge", "-q", "-m", "both", "mine")
    put_away(root, p, way)
    assert (wt / "r-2.py").exists() and (root.parent / "mine" / "mine.py").exists() and pushed.exists() is (way == "auto")
    left = closing.preview(root, p)
    assert ("not pushed" if branch == "trunk" else "not merged") in next(u["text"] for u in left["unfinished"] if u["id"] == "ccx/r-2")
    assert all(w["state"] != "merged" for w in left["worktrees_you_decide"]["list"])
    git(root, "push", "-q", "origin", f"{here}:refs/heads/{branch}")
    git(root, "fetch", "-q", "origin")
    left = closing.preview(root, p)
    assert left["unfinished"] == [] and left["worktrees_you_decide"]["list"][0]["state"] == "merged"
    assert closing.close(root, p)["worktrees_cleared"] == (2 if way == "auto" else 1) and not wt.exists()


def piece(root, wt, state: str = "done") -> None:
    it = queue.add(root, "paint", "blue")
    queue.update(root, it["id"], status=state, worktree=str(wt), branch=f"ccx/{wt.name}", run=wt.name)


@pytest.mark.parametrize("way", ["prune", "close"])
def test_the_queue_of_every_project_in_the_repository_counts(proj, way):  # noqa: F811
    """A project in a folder of the repository, and a lead at work in a worktree: their pieces have worktrees here too."""
    root, p = proj
    sub = root / "tools"
    sub.mkdir()
    project.init(sub)
    git(root, "add", "-A", "-f", "tools")
    git(root, "commit", "-qm", "tools")
    of_sub, of_root, lead = worktree(root, "r-sub"), worktree(root, "r-root"), worktree(root, "r-lead")
    of_lead, free = worktree(lead, "r-its"), worktree(root, "r-free")
    piece(sub, of_sub)
    piece(root, of_root)
    piece(lead, of_lead)
    for wt in (of_sub, of_root, of_lead):
        record(p, wt, wt.name, label="q:q1", parent_run="q-1")      # its record names no subfolder: all say q1, each of its own
    record(p, free, free.name)
    listed = closing.preview(sub, p)["worktrees_you_decide"]["list"]
    assert {os.path.basename(w["path"]): w["state"] == "merged" for w in listed} == {
        "r-sub": False, "r-root": False, "r-its": False, "r-lead": False, "r-free": True}    # r-lead: its queue is only there
    put_away(root, p, way)
    assert [d.exists() for d in (of_sub, of_root, of_lead, free)] == [True, True, True, False]
    queue.update(root, "q1", verdict=True)                          # accepted: its own goes, of the others it cannot tell
    put_away(root, p, way)
    assert [d.exists() for d in (of_sub, of_root, of_lead)] == [True, False, True]


@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_piece_whose_run_was_never_written_back_keeps_its_folder(proj, way):  # noqa: F811
    root, p = proj
    a, b = worktree(root, "r-1"), worktree(root, "r-2")
    for wt in (a, b):
        it = queue.add(root, "paint", "blue")
        queue.update(root, it["id"], status="doing", live=wt.name)          # `ccx q run` died before it could say more
        record(p, wt, wt.name, label=f"q:{it['id']}", parent_run="q-1")
    with open(queue.journal(root), "a", encoding="utf-8") as f:
        f.write('{"ev": "update", "id": "q2", "status": "do\\n')            # half a line: the disk was full
    put_away(root, p, way)
    assert a.exists() and b.exists()


@pytest.mark.parametrize("way", ["prune", "close"])
@pytest.mark.parametrize("line", ["[]", '{"ev": "add"}'])
def test_a_queue_nobody_can_read_keeps_every_worktree(proj, way, line):  # noqa: F811
    root, p = proj
    wt = worktree(root, "r-1")
    git(root, "worktree", "add", "-q", "-b", "mine", str(root.parent / "mine"))
    piece(root, wt)
    with open(queue.journal(root), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    out = put_away(root, p, way)
    assert wt.exists() and "cannot be read" in json.dumps(out)
    assert [w["state"] for w in out["worktrees_you_decide"]["list"]] == ["unfinished"]
    assert closing.preview(root, p)["groups"][3]["count"] == 0


@pytest.mark.parametrize("way", ["prune", "close"])
@pytest.mark.parametrize("names", [("GIT_DIR", "GIT_WORK_TREE"), ("GIT_WORK_TREE",), ("GIT_DIR",), ("GIT_INDEX_FILE",)])
def test_a_repository_named_in_the_environment_is_not_the_one_looked_at(proj, way, names):  # noqa: F811
    root, p = proj
    here = {"GIT_DIR": root / ".git", "GIT_WORK_TREE": root, "GIT_INDEX_FILE": root / ".git" / "index"}
    git(root, "config", "core.excludesFile", str(root.parent / "ignore"))
    (root.parent / "ignore").write_text(".env\n", encoding="utf-8")
    a, b, c, mine = worktree(root, "r-1"), worktree(root, "r-2"), worktree(root, "r-3"), root.parent / "mine"
    git(root, "worktree", "add", "-q", "-b", "mine", str(mine))
    commit(a, "work.py")
    for d in (b, mine):
        (d / ".env").write_text("KEY=only here\n", encoding="utf-8")
    (c / "new.py").write_text("work\n", encoding="utf-8")
    out = put_away(root, p, way, **{n: str(here[n]) for n in names})
    assert (a / "work.py").exists() and (b / ".env").exists() and (c / "new.py").exists()
    assert [w["state"] for w in out["worktrees_you_decide"]["list"]] == ["ignored_files"]


def test_nor_by_the_page_of_a_project(proj, monkeypatch):  # noqa: F811
    root, p = proj
    (root / ".git" / "info" / "exclude").write_text(".env\n", encoding="utf-8")
    wt = worktree(root, "r-1")
    (wt / ".env").write_text("KEY=only here\n", encoding="utf-8")
    monkeypatch.setenv("GIT_WORK_TREE", str(root))
    guardrails.prune_project(root, p, apply=True)                   # as ccx/workbench_stream.py calls it, not the command
    assert (wt / ".env").exists()


@pytest.fixture
def two(proj):  # noqa: F811
    """A project, and another one in a folder of the same repository."""
    root, p = proj
    sub = root / "tools"
    sub.mkdir()
    project.init(sub)
    git(root, "add", "-A", "-f", "tools")
    git(root, "commit", "-qm", "tools")
    return root, sub, p


def done(at, root, p, rid: str, **more):
    """A piece that is done in the queue of `at`, and its worktree, with nothing in it that is not merged."""
    wt, it = worktree(root, rid), queue.add(at, "paint", "blue")
    queue.update(at, it["id"], status="done", worktree=str(wt), branch=f"ccx/{rid}", run=rid)
    record(p, wt, rid, label=f"q:{it['id']}", parent_run="q-1", **more)
    return wt


def verify(root, p, rid: str, ok: str) -> None:
    said = subprocess.run([sys.executable, str(REPO / "ccx.py"), "verify", rid, "--ok", ok, "--note", "looked at"], cwd=root,
                          capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)}, timeout=60)
    assert said.returncode == 0, said.stdout + said.stderr


@pytest.mark.parametrize("after_the_yes", [False, True])
@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_piece_judged_wrong_keeps_its_folder_until_it_is_given_up(proj, way, after_the_yes):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "20261224-101010-aaaa")
    if after_the_yes:                                               # accepted, then judged wrong; its repair waits for a word
        queue.update(root, "q1", verdict=False, verdict_run=wt.name, merged=True)
        assert "judged wrong" in str(closing.preview(root, p)["unfinished"])
        put_away(root, p, way)
        assert wt.exists()
        return
    verify(root, p, wt.name, "0")
    assert "rejected" in str(closing.preview(root, p)["unfinished"])
    put_away(root, p, way)
    assert wt.exists()                                              # ccx said to go on with that run: there
    queue.update(root, "q1", status="failed", verdict=False)        # as `ccx q done q1 --ok 0` writes it
    put_away(root, p, way)
    assert not wt.exists()


@pytest.mark.parametrize("said, ok", [("yes", True), ("yes", False), ("given up", True), ("no to the one before", True)])
@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_later_run_nobody_said_yes_to_keeps_the_folder(proj, way, said, ok):  # noqa: F811
    """`ccx resume` of a run whose piece is finished: the queue does not hear of it."""
    root, p = proj
    a, b, c = (f"20261224-1{n}1010-aaaa" for n in range(3))
    wt = done(root, root, p, a)
    queue.update(root, "q1", verdict=said != "given up", verdict_run=a, **({"status": "failed"} if said == "given up" else {}))

    def run(rid, up, ok=True):
        record(p, wt, rid, label="q:q1", resumed_from=up, state="finished", ok=ok, kind="ok" if ok else "partial",
               result={"status": "done" if ok else "partial"}, attempts=[{"agent": "codex", "kind": "ok"}])
        with open(p.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": rid, "label": "q:q1", "cwd": str(wt), "ts": time.time(), "to": "codex"}) + "\n")
    if said == "no to the one before":
        run(b, a)
        verify(root, p, b, "0")
    run(c, b if said == "no to the one before" else a, ok)
    left = closing.preview(root, p)["unfinished"]
    assert [(u["kind"], u["id"]) for u in left] == [("run", c)]
    if said == "no to the one before":
        assert f"ccx verify {c} --ok 1" in left[0]["next"]
        assert queue.load(root)["items"]["q1"]["verdict_run"] == b
    put_away(root, p, way)
    assert wt.exists()
    verify(root, p, c, "1")
    assert closing.preview(root, p)["unfinished"] == []
    put_away(root, p, way)
    assert not wt.exists()


@pytest.mark.parametrize("last, waits", [({}, "c"), ({"verdict": {"ok": True}}, ""), ({"verdict": {"ok": False}}, "c"),
                                         ({"dismissed": {"note": "a leftover"}}, "b"), ({"resume_chain": 0}, "b"),
                                         ({"resume_chain": 0, "verdict": {"ok": True}}, "b"),
                                         ({"verdict": {"ok": True, "soft": True}}, "c"),
                                         ({"label": "polish"}, "c"), ({"label": "polish", "verdict": {"ok": True}}, "")])
def test_a_run_waits_until_one_that_took_over_its_work_has_a_yes(proj, last, waits):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", verdict=True, verdict_run="r-a")
    record(p, wt, "r-b", label="q:q1", resumed_from="r-a", resume_chain=1)
    record(p, wt, "r-c", resumed_from="r-b", **{"label": "q:q1", "resume_chain": 2, **last})
    assert "".join(u["id"].removeprefix("r-") for u in closing.preview(root, p)["unfinished"]) == waits
    put_away(root, p, "prune")
    assert wt.exists() is bool(waits)


@pytest.mark.parametrize("middle, last, waits", [
    ({"dismissed": {"note": "cut off"}}, {}, "c"), ({"resume_chain": 0}, {}, "c"), (None, {}, "c"), ({}, {"continued": True}, "bc"),
    ({}, {"mode": "read"}, "b"), ({}, {"mode": "read", "label": "q:q1", "verdict": {"ok": True}}, "b"),
    ({"dismissed": {"note": "x"}}, {"mode": "read", "label": "q:q1"}, ""), ({"dismissed": {"note": "x"}}, {"mode": "read"}, ""),
    ({"dismissed": {"note": "x"}}, {"in": "pkg"}, "c"), ({"verdict": {"ok": False}}, {"verdict": {"ok": True}}, ""),
    ({"verdict": {"ok": False}}, {"dismissed": {"note": "x"}}, "b")])
def test_it_is_the_folder_that_counts_not_what_a_later_run_is_called_or_came_from(proj, middle, last, waits):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", verdict=True, verdict_run="r-a")
    if middle is not None:                      # (None: its record is gone)
        record(p, wt, "r-b", label="polish", resumed_from="r-a", **{"resume_chain": 1, "mode": "write", **middle})
    more = {"label": "polish", "resume_chain": 2, "mode": "write", **last}
    record(p, wt / more.pop("in", ""), "r-c", resumed_from="r-b", **more)
    left = [u for u in closing.preview(root, p)["unfinished"]]
    assert "".join(sorted(u["id"].removeprefix("r-") for u in left)) == waits and all("worktree of q1" in u["text"] for u in left)
    put_away(root, p, "prune")
    assert wt.exists() is bool(waits)


def test_a_later_run_in_a_folder_of_two_pieces_names_both(proj):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    q2 = queue.add(root, "walls", "white")["id"]
    queue.update(root, q2, status="done", verdict=True, verdict_run="r-b", run="r-b", worktree=str(wt))
    queue.update(root, "q1", verdict=True, verdict_run="r-a")
    record(p, wt, "r-b", label=f"q:{q2}")
    record(p, wt, "r-c", label="polish", mode="write", verdict={"ok": False})
    left, = closing.preview(root, p)["unfinished"]
    assert f"worktree of q1 and {q2}, judged wrong" in left["text"] and "q done PIECE --ok 0  (for each)" in left["next"]
    queue.update(root, q2, status="failed", verdict=False)
    put_away(root, p, "prune")
    assert wt.exists()
    queue.update(root, "q1", status="failed", verdict=False)
    put_away(root, p, "prune")
    assert not wt.exists()


@pytest.mark.parametrize("last, waits", [({}, ["r-d"]), ({"verdict": {"ok": True}}, []), ({"dismissed": {"note": "x"}}, ["r-b"]),
                                         ({"mode": "read", "verdict": {"ok": True}}, ["r-b"])])
@pytest.mark.parametrize("between", [{"mode": "read"}, {"kind": "refused"}], ids=["look", "never began"])
def test_a_repair_that_went_on_from_a_look_took_over_what_was_looked_at(proj, last, waits, between):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", verdict=True, verdict_run="r-a")
    record(p, wt, "r-b", label="polish", resumed_from="r-a", resume_chain=1, mode="write", verdict={"ok": False})
    record(p, wt, "r-c1", label="polish", resumed_from="r-b", resume_chain=2, mode="read")
    record(p, wt, "r-c2", label="polish", resumed_from="r-c1", resume_chain=3, **between)
    record(p, wt, "r-d", label="polish", resumed_from="r-c2", **{"resume_chain": 4, "mode": "write", **last})
    assert [u["id"] for u in closing.preview(root, p)["unfinished"]] == waits
    put_away(root, p, "prune")
    assert wt.exists() is bool(waits)


@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_queue_deleted_from_the_project_still_says_what_is_not_finished(proj, way):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", status="blocked", why="asks something")
    shutil.rmtree(queue.qdir(root))                                 # ccx has a copy of its own (ccx/queuecopy.py)
    assert [u["id"] for u in closing.preview(root, p)["unfinished"]] == ["q1"]
    put_away(root, p, way)
    assert wt.exists()


@pytest.mark.parametrize("damaged", [False, True])
def test_a_review_in_a_worktree_is_no_record_of_the_run_it_was_made_for(two, damaged):
    root, sub, p = two
    wt = done(sub, root, p, "r-a")                                  # of another project, and not accepted there
    record(p, wt, "r-rev", mode="read", label="review:r-a", verdict={"ok": True})
    (p.runs / "r-a" / "run.json").write_text("{", encoding="utf-8") if damaged else shutil.rmtree(p.runs / "r-a")
    assert wt in closing.needed(root, p)[0]
    put_away(root, p, "prune" if damaged else "close")              # (close waits: a run may be just starting)
    assert wt.exists()


@pytest.mark.parametrize("looked", [False, True])
@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_project_moved_with_its_worktrees_keeps_what_is_not_finished(proj, way, looked):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", status="blocked", why="asks something")
    new = root.parent / "elsewhere"
    new.mkdir()
    for x in (root, wt.parent.parent):
        x.rename(new / x.name)
    moved, there = new / root.name, new / wt.relative_to(root.parent)
    git(moved, "worktree", "repair", str(there))
    if looked:
        record(p, there, "r-look", mode="read")
    assert workspace.made_by_ccx(there) and [i["status"] for i in queue.load(moved)["items"].values()] == ["blocked"]
    put_away(moved, p, way)
    assert there.exists()


@pytest.mark.parametrize("where", ["sibling", "by_name", "inside"])
@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_project_moved_with_worktrees_that_lie_behind_a_link(proj, way, where, monkeypatch):  # noqa: F811
    root, p = proj
    store = root.parent / "store"
    store.mkdir()
    beside = root.parent / ".ccx-worktrees"
    link = {"sibling": beside, "by_name": beside / root.name, "inside": root / ".ccx" / "worktrees"}[where]
    link.parent.mkdir(exist_ok=True)
    try:
        link.symlink_to(os.path.relpath(store, link.parent), target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    if where == "inside":
        monkeypatch.setattr(workspace.worktree_path, "__defaults__", ("inside",))
    wt = done(root, root, p, "r-a")
    assert store in wt.parents and not workspace.made_by_ccx(wt)
    queue.update(root, "q1", status="blocked", why="asks something")
    new = root.parent / "elsewhere"
    new.mkdir()
    for x in (root, store, root.parent / ".ccx-worktrees"):
        if os.path.lexists(x):
            x.rename(new / x.name)
    there = new / wt.relative_to(root.parent)
    git(new / root.name, "worktree", "repair", str(there))
    put_away(new / root.name, p, way)
    assert there.exists()


def test_what_only_the_file_in_the_project_says_is_a_question_and_accepts_nothing(proj):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-a")
    queue.update(root, "q1", status="blocked", why="asks something")
    with open(queue.qdir(root) / "queue.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ev": "update", "id": "q1", "status": "done", "verdict": True, "verdict_run": "r-b", "ts": time.time()}) + "\n")
    assert queue.runs_named(root) == {("q1", "r-a")}
    left = closing.preview(root, p)["unfinished"]
    assert [(u["kind"], u["id"]) for u in left] == [("queue", "q1"), ("decision", "q1")] and left[1]["next"] == "ccx q confirm"
    put_away(root, p, "prune")
    assert wt.exists()


@pytest.mark.parametrize("give_up", [False, True])
def test_what_ccx_says_to_do_about_a_later_run_ends_the_wait(proj, give_up):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "20261224-101010-aaaa")
    queue.update(root, "q1", verdict=True, verdict_run=wt.name)
    b, c = "20261224-111010-aaaa", "20261224-121010-aaaa"
    record(p, wt, b, label="polish", resumed_from=wt.name, state="finished", ok=True, kind="ok")
    said = closing.preview(root, p)["unfinished"][0]["next"]
    assert f"ccx verify {b} --ok 1" in said and f"ccx verify {b} --dismiss" in said and "q done" not in said
    verify(root, p, b, "0")
    left = {u["id"]: u for u in closing.preview(root, p)["unfinished"]}         # (the piece was rejected with it)
    assert set(left) == {"q1", b} and "judged wrong" in left[b]["text"]
    assert left[b]["next"].startswith(f"ccx resume {b}") and left[b]["next"].endswith("ccx q done q1 --ok 0")
    if give_up:
        said = subprocess.run([sys.executable, str(REPO / "ccx.py"), "q", "done", "q1", "--ok", "0"], cwd=root, timeout=60,
                              capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)})
        assert said.returncode == 0, said.stdout + said.stderr
        assert closing.preview(root, p)["unfinished"] == []
        put_away(root, p, "prune")
        assert not wt.exists()
        return
    record(p, wt, c, label="polish", resumed_from=b, state="finished", ok=True, kind="ok")
    assert {u["id"] for u in closing.preview(root, p)["unfinished"]} == {"q1", c}
    verify(root, p, c, "1")
    assert closing.preview(root, p)["unfinished"] == []


@pytest.mark.parametrize("set_aside", [False, True])
def test_one_cut_off_waits_again_when_what_went_on_from_it_is_set_aside(proj, set_aside):  # noqa: F811
    root, p = proj
    wt = worktree(root, "r-a")
    record(p, wt, "r-a", state="interrupted")
    record(p, wt, "r-b", resumed_from="r-a", resume_chain=1, **({"dismissed": {"note": "never began"}} if set_aside else {}))
    assert [u["id"] for u in closing.preview(root, p)["unfinished"]] == ["r-a"] * set_aside
    put_away(root, p, "prune")
    assert wt.exists() is set_aside


def test_what_ends_the_wait_for_a_later_run(proj):  # noqa: F811
    root, p = proj
    a, b, new = "20261224-101010-aaaa", "20261224-111010-aaaa", "20261224-121010-aaaa"
    wt = done(root, root, p, a)
    queue.update(root, "q1", verdict=True, verdict_run=a)
    chat(p, wt, b, "s-1")
    rec = {**ledger.read_record(p.runs / b / "run.json"), "label": "q:q1", "resumed_from": a}
    ledger.write_record(p.runs / b, rec)
    record(p, root, new, label="q:q2", resumed_from=b, continued=True)          # another piece, in the same conversation
    left = closing.preview(root, p)
    assert [u["id"] for u in left["unfinished"]] == [b] and next(c for c in left["chats"] if c["whose"] == "you")["count"] == 0
    assert not [c for c in left["chats"] if c["whose"] == "ccx"]                 # its conversation is needed to go on with it
    ledger.write_record(p.runs / b, {**rec, "dismissed": {"note": "a test"}})
    left = closing.preview(root, p)
    assert left["unfinished"] == [] and [c["count"] for c in left["chats"] if c["whose"] == "ccx"] == [1]
    record(p, root, a, label="q:q1")
    ledger.write_record(p.runs / b, {**rec, "cwd": str(root)})                  # not in a worktree: there is none to keep
    assert closing.preview(root, p)["unfinished"] == []


@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_run_that_is_only_mentioned_is_not_a_run_of_this_queue(two, way):
    root, sub, p = two
    queue.add(sub, "first", "it")
    theirs = done(sub, root, p, "20261224-101010-ab12")             # q2 there; no q2 here
    it = queue.add(root, "review", f"Look at what run {theirs.name} (tools) did")
    queue.update(root, it["id"], status="done", verdict=True, summary=f"{theirs.name} is fine")
    put_away(root, p, way)
    assert theirs.exists()


@pytest.mark.parametrize("way", ["prune", "close"])
def test_a_piece_whose_first_line_is_damaged_keeps_its_folder(proj, way):  # noqa: F811
    root, p = proj
    wt = done(root, root, p, "r-1")
    first, *rest = queue.journal(root).read_text(encoding="utf-8").splitlines()
    queue.journal(root).write_text("\n".join([first[:40], *rest, ""]), encoding="utf-8")
    put_away(root, p, way)
    assert wt.exists()


@pytest.mark.parametrize("what", ["gone", "damaged", "not written yet"])
def test_a_worktree_whose_run_has_no_record_stays(two, what):
    root, sub, p = two
    wt = done(sub, root, p, "r-1")
    if what == "damaged":
        (p.runs / "r-1" / "run.json").write_text("{to", encoding="utf-8")
    else:
        shutil.rmtree(p.runs / "r-1")
        if what == "not written yet":
            (p.runs / "r-1").mkdir()
    other = root / "other"                                          # its queue knows nothing of this run
    other.mkdir()
    project.init(other)
    assert [w["state"] for w in closing.preview(other, p)["worktrees_you_decide"]["list"]] == ["unfinished"]
    for way in ("prune", "close") if what == "gone" else ("prune",):        # (close waits: a run may be just starting)
        put_away(root, p, way)
        assert wt.exists()
