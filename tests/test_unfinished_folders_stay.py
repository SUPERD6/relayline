"""No way of putting a project's old files away (`ccx project prune --apply`, `tidy.auto`, `ccx project close --apply`)
removes a working folder with work nobody took over yet, with commits that are not pushed, or that another program made."""
import os
import subprocess
import sys

import pytest

from ccx import closing, guardrails, queue
from test_guardrails_1500 import git
from test_project_close import proj, record, worktree  # noqa: F401
from test_tidy import REPO
from test_tidy_auto import ON

WAYS = ("prune", "auto", "close")


def put_away(root, p, way: str) -> None:
    if way == "auto":
        assert guardrails.tidy_now(p, root, ON)["state"] == "done"
        return
    words = ["prune", "--apply"] if way == "prune" else ["close", "--apply", "--anyway"]
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "project", *words, "--cwd", str(root)], cwd=root,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CCX_HUB": str(p.hub)}, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def commit(wt, name: str) -> None:
    (wt / name).write_text("work\n", encoding="utf-8")
    git(wt, "add", name)
    git(wt, "commit", "-qm", name)


def files(d) -> dict:
    return {str(f): f.read_bytes() for f in sorted(d.rglob("*")) if f.is_file() and ".git" not in f.name}


@pytest.mark.parametrize("way", WAYS)
def test_only_the_folder_nobody_needs_goes(proj, way):  # noqa: F811
    root, p = proj
    stay = {n: worktree(root, n) for n in ("r-open", "r-commits", "r-piece", "r-cut")}
    done, taken = worktree(root, "r-done"), worktree(root, "r-taken")
    (stay["r-open"] / "new.py").write_text("work\n", encoding="utf-8")                      # finished, nobody took it over
    commit(stay["r-commits"], "committed.py")
    for n in ("r-open", "r-commits", "r-piece", "r-done", "r-taken"):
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
        assert {"r-commits", "r-open", "r-cut", piece["id"]} <= {u["id"].removeprefix("ccx/") for u in said["unfinished"]}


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
    assert all("next" not in w for w in left["worktrees_you_decide"]["list"])
    git(root, "push", "-q", "origin", f"{here}:refs/heads/{branch}")
    git(root, "fetch", "-q", "origin")
    left = closing.preview(root, p)
    assert left["unfinished"] == [] and "next" in left["worktrees_you_decide"]["list"][0]
    assert closing.close(root, p)["worktrees_cleared"] == (2 if way == "auto" else 1) and not wt.exists()

