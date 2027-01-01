"""#1872: what `ccx undo` goes by outlives git's own clean-up: a copy of the folder before a write run, kept as a pack
with a .keep beside it, and (`[snapshots] end`) one from after it. Real git in temp folders, no agent."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import events, snapshots as sn, workspace as ws  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.transcript import long_path  # noqa: E402
from _own_procs import written  # noqa: E402
from test_ccx import Env  # noqa: E402

FAKE = b"TOKEN=not-a-real-one\n"


def git(repo, *args, data=None, ok=True):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, input=data,
                       capture_output=True)
    assert not ok or r.returncode == 0, (args, r.stderr)
    return r.stdout.decode("utf-8").strip()


def put(repo, name, data):
    f = Path(repo) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return f


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "proj 项目"
    d.mkdir()
    git(d, "init", "-q")
    for k, v in (("core.autocrlf", "false"), ("maintenance.auto", "false"), ("gc.auto", "0")):
        git(d, "config", k, v)
    put(d, "a.py", "v1\n"), put(d, "d/b.txt", "b\n")
    git(d, "add", "-A"), git(d, "commit", "-qm", "init")
    return d


@pytest.fixture
def p(tmp_path):
    return Paths(tmp_path / "hub")


class Run:
    """A write run as ccx/delegate.py goes about it, without the agent."""
    n = 0

    def __init__(self, p, repo, both=False, after=None):
        Run.n += 1
        self.p, self.repo, self.both = p, repo, both
        self.id = f"{time.strftime('%Y%m%d')}-000000-{Run.n:04x}"
        self.dir = p.runs / self.id
        self.dir.mkdir(parents=True)
        self.after = after and after.id
        snap = ws.chain_snapshot(p, {"run_id": self.id, "resumed_from": after.id}, repo, after.id) if after else ws.undo_snapshot(repo)
        (self.dir / "run.json").write_text(json.dumps({"run_id": self.id, "resumed_from": self.after, "mode": "write"}),
                                           encoding="utf-8")
        if snap:
            ws.keep_snapshot(self.dir, snap)
        self.first = sn.start(self.dir, repo, bool(snap))

    def end(self):
        ws.mark_run_end(self.dir, self.repo)
        said = sn.finish(self.p, self.dir, self.repo, self.both, self.first)
        rec = {"run_id": self.id, "ts": "2026-12-01T00:00:00", "cwd": str(self.repo), "mode": "write", "agent": "codex",
               "ok": True, "state": "finished", "resumed_from": self.after, "copies": said}
        (self.dir / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return said

    def last(self):
        return sn.copies(self.dir)[1]


def forty_days_later(repo):
    old = time.time() - 40 * 86400
    for top, _, files in os.walk(repo / ".git" / "objects"):
        for f in files:
            os.chmod(os.path.join(top, f), 0o644)
            os.utime(os.path.join(top, f), (old, old))
    git(repo, "reflog", "expire", "--expire=now", "--all")
    for args in (["gc", "-q"], ["gc", "-q", "--prune=now"], ["repack", "-adq"], ["prune", "--expire=now"], ["fsck"]):
        git(repo, *args)


def all_text(repo):
    """Everything git has in this repository, reachable or not."""
    ids = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)").splitlines()
    return b"".join(subprocess.run(["git", "cat-file", "blob", x.split()[0]], cwd=repo, capture_output=True).stdout
                    for x in ids if x.endswith("blob"))


def folder(repo):
    return {f.relative_to(repo).as_posix(): f.read_bytes() for f in repo.rglob("*")
            if f.is_file() and not {".git", ".ccx"} & set(f.relative_to(repo).parts)}


DIRTY = {"a.py": b"the person's edit, not committed\n", "中文 名字.txt": "内容\r\n第二行\r\n".encode(),
         "pic.png": bytes(range(256)) * 40, "/".join(["a long folder name"] * 9) + "/x.txt": b"deep\n"}


@pytest.mark.parametrize("born", [True, False], ids=["commits", "no commit yet"])
@pytest.mark.parametrize("killed", [False, True], ids=["finished", "killed"])
def test_undo_still_works_after_git_cleaned_up(tmp_path, p, repo, born, killed):
    if not born:
        ws.shutil.rmtree(repo / ".git", onerror=lambda f, x, _: (os.chmod(x, 0o600), f(x)))
        git(repo, "init", "-q")
        git(repo, "config", "core.autocrlf", "false")
    git(repo, "config", "core.longpaths", "true")
    # Python creates the deep paths and walks even the longer undo copies. Keep the plain
    # checkout path for Git and ccx, exactly as they receive it from the caller.
    files = long_path(repo, 260)
    for name, data in DIRTY.items():
        put(files, name, data)
    git(repo, "add", "-A")
    put(files, "a.py", DIRTY["a.py"] + b"and one more\n")
    before = folder(files)
    run = Run(p, repo)
    for name in [*DIRTY, "d/b.txt"]:
        put(files, name, b"the sub-agent was here\n")
    put(files, "new.py", "new\n")
    if not killed:
        assert run.end() == {}
    forty_days_later(repo)
    out = ws.undo(p, run.id, apply=True)
    assert "git_error" not in out, out
    assert folder(files) == before, out


def test_without_the_copy_git_takes_it_away(p, repo, monkeypatch):
    """The other side of the test above: it is the copy that does it."""
    put(repo, "a.py", DIRTY["a.py"])
    monkeypatch.setattr(sn, "_pack", lambda *a: None)
    run = Run(p, repo)
    put(repo, "a.py", "the sub-agent was here\n")
    forty_days_later(repo)
    assert "git_error" in ws.undo(p, run.id)


def test_a_file_git_does_not_track_is_in_the_copy_byte_for_byte(p, repo):
    git(repo, "config", "core.autocrlf", "true")
    files = {"notes 笔记.txt": b"one\r\ntwo\r\n", "mixed.txt": b"one\r\ntwo\n", "bin": bytes(range(256)), "lf.txt": b"x\ny\n"}
    for name, data in files.items():
        put(repo, name, data)
    first = Run(p, repo).first
    forty_days_later(repo)
    for name, data in files.items():
        got = [subprocess.run(["git", "cat-file", "blob", f"{t}:{name}"], cwd=repo, capture_output=True).stdout
               for t in (first["tree"], first["exact"])]
        assert data in got, name


@pytest.mark.parametrize("ignored", [False, True])
def test_what_looks_like_a_key_is_named_and_never_copied(p, repo, capsys, ignored):
    if ignored:
        put(repo, ".gitignore", ".env\n")
    run = None
    put(repo, ".env", FAKE), put(repo, "note.txt", "fine\n")
    run = Run(p, repo, both=True)
    assert [(x["path"], x["why"]) for x in run.first["not_saved"]] == [(".env", "secret_name")]
    assert "sha256" not in run.first["not_saved"][0]
    assert (".env" in capsys.readouterr().err) is not ignored
    assert FAKE not in all_text(repo) and b"fine\n" in all_text(repo)
    put(repo, ".env", FAKE + b"MORE=1\n")
    said = run.end()
    assert ".env (may hold a key)" in said["cannot_undo"]
    assert FAKE not in all_text(repo)
    git(repo, "hash-object", "-w", "--stdin", data=FAKE)
    assert FAKE in all_text(repo)                   # the look above would have found it


def test_one_that_git_has_already_is_copied(p, repo):
    put(repo, "server.pem", "old\n")
    git(repo, "add", "-A"), git(repo, "commit", "-qm", "pem")
    put(repo, "server.pem", "edited\n")
    run = Run(p, repo)
    put(repo, "server.pem", "the sub-agent was here\n")
    assert run.end() == {}
    forty_days_later(repo)
    ws.undo(p, run.id, apply=True)
    assert (repo / "server.pem").read_text() == "edited\n"


def test_a_big_file_is_named_with_its_fingerprint(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "BIG_BYTES", 1000)
    put(repo, "big.bin", b"x" * 1001), put(repo, "ok.bin", b"y" * 1000)
    run = Run(p, repo)
    row, = run.first["not_saved"]
    assert (row["path"], row["why"], row["size"], len(row["sha256"])) == ("big.bin", "too_big", 1001, 64)
    assert git(repo, "ls-tree", "-r", "--name-only", run.first["tree"]).splitlines() == ["a.py", "d/b.txt", "ok.bin"]
    assert run.end() == {}                          # nobody touched it: nothing to say


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a file its owner cannot read")
def test_a_file_that_cannot_be_read_costs_only_itself(p, repo):
    put(repo, "locked", "x\n").chmod(0)
    put(repo, "ok", "y\n")
    first = Run(p, repo).first
    assert [(x["path"], x["why"]) for x in first["not_saved"]] == [("locked", "locked")]
    assert "ok" in git(repo, "ls-tree", "--name-only", first["tree"]).splitlines()


def test_a_repository_inside_is_only_named(p, repo):
    (repo / "inner").mkdir()
    git(repo / "inner", "init", "-q"), put(repo, "inner/x", "x\n")
    git(repo / "inner", "add", "x"), git(repo / "inner", "commit", "-qm", "x")
    first = Run(p, repo).first
    assert [(x["path"], x["why"]) for x in first["not_saved"]] == [("inner/", "own_repo")] and first["tree"]


def test_a_folder_that_is_too_large_still_keeps_what_undo_goes_by(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "FILES_MAX", 2)
    put(repo, "a.py", DIRTY["a.py"]), put(repo, "one more", "x\n")
    run = Run(p, repo)
    assert run.first["tree"] is None and "3 files" in run.first["no_tree"]
    put(repo, "a.py", "the sub-agent was here\n")
    forty_days_later(repo)
    ws.undo(p, run.id, apply=True)
    assert (repo / "a.py").read_bytes() == DIRTY["a.py"]


def test_the_same_content_is_not_kept_twice(p, repo):
    big = os.urandom(3 << 20)
    put(repo, "data.bin", big)
    for n in range(6):
        run = Run(p, repo, both=True)
        put(repo, "a.py", f"v{n}\n")
        run.end()
    assert sum(f.stat().st_size for f in (repo / ".git/objects/pack").glob("*.pack")) < 1.1 * len(big)
    assert git(repo, "count-objects").startswith("0 ") or "data.bin" not in git(repo, "ls-files")


def test_nothing_of_it_shows_or_is_pushed(p, repo, tmp_path):
    put(repo, "private.txt", "only here\n")
    Run(p, repo, both=True).end()
    git(tmp_path, "init", "-q", "--bare", "there")
    git(repo, "push", "-q", "--mirror", str(tmp_path / "there"))
    assert b"only here\n" in all_text(repo) and b"only here\n" not in all_text(tmp_path / "there")
    assert len(git(repo, "log", "--all", "--format=%H").splitlines()) == 1
    assert "private.txt" in git(repo, "status", "--porcelain")


def packs(repo):
    return sorted((repo / ".git/objects/pack").glob("*.pack"))


def test_many_packs_become_one_and_nothing_is_lost(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "PACKS_MAX", 6)
    foreign = repo / ".git/objects/pack/pack-1234.keep"
    foreign.parent.mkdir(exist_ok=True)
    foreign.write_text("somebody else's\n")
    kept = []
    for n in range(10):
        put(repo, "notes.txt", f"note {n}\n" * 50)
        run = Run(p, repo, both=True)
        put(repo, "a.py", f"v{n}\n" * 50)
        run.end()
        kept += [run.first["tree"], run.last()["tree"]]
    assert len(packs(repo)) <= 7 and foreign.exists()
    assert not list((repo / ".git/objects").glob("tmp_objdir*"))
    assert {f.stem for f in packs(repo)} == {f.stem for f in sn._ours(foreign.parent)}
    forty_days_later(repo)
    for t in kept:
        git(repo, "rev-list", "--objects", t)       # every file of it is there


def test_a_pack_the_projects_own_commits_are_in_is_not_lost_by_merging(p, repo, monkeypatch):
    """git does not store a file again that a pack of ours holds: a later commit of the person may have it only there."""
    monkeypatch.setattr(sn, "PACKS_MAX", 3)
    put(repo, "new.txt", "written before the run\n")
    Run(p, repo)
    git(repo, "add", "new.txt"), git(repo, "commit", "-qm", "the person commits it")
    for n in range(5):
        put(repo, "other.txt", f"{n}\n")
        Run(p, repo).end()
    git(repo, "gc", "-q", "--prune=now")
    git(repo, "fsck", "--full")
    assert git(repo, "show", "HEAD:new.txt") == "written before the run"
    for f in sn._ours(repo / ".git/objects/pack"):  # the way the docs give: git keeps what the project uses
        f.unlink()
    forty_days_later(repo)
    assert git(repo, "show", "HEAD:new.txt") == "written before the run" and b"4\n" not in all_text(repo)


def test_a_pack_that_gits_own_list_names_is_not_merged_away(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "PACKS_MAX", 2)
    put(repo, "x", "0\n"), Run(p, repo)
    git(repo, "multi-pack-index", "write")
    named = packs(repo)
    for n in range(4):
        put(repo, "x", f"{n + 1}\n"), Run(p, repo).end()
    assert named[0] in packs(repo)
    git(repo, "multi-pack-index", "verify"), git(repo, "fsck")


def test_a_merge_that_fails_leaves_the_packs_alone(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "PACKS_MAX", 2)
    monkeypatch.setattr(sn, "_in", lambda g, f, real=sn._in: real(g, f) if "tmp_objdir" not in str(f) else set())
    for n in range(5):
        put(repo, "x", f"{n}\n"), Run(p, repo).end()
    assert len(packs(repo)) == 5 and len(sn._ours(repo / ".git/objects/pack")) == 5


def test_a_copy_that_failed_is_said_and_the_run_goes_on(p, repo, monkeypatch):
    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(sn, "_pack", full)
    put(repo, "a.py", DIRTY["a.py"])
    run = Run(p, repo, both=True)
    assert "No space left" in run.first["error"]
    assert "two weeks" in run.end()["undo_not_kept"]
    assert not list((repo / ".git/objects").glob("tmp_objdir*"))
    assert not list((repo / ".git/objects/pack").glob("*.keep"))


def test_two_at_once(p, repo):
    """Two runs that copy the same folder at the same moment, many times over."""
    from concurrent.futures import ThreadPoolExecutor
    for n in range(4):
        put(repo, "x", f"{n}\n")
        with ThreadPoolExecutor(4) as pool:
            runs = list(pool.map(lambda _: sn._copy(sn.Store(repo), [], "r start"), range(4)))
        for r in runs:
            git(repo, "rev-list", "--objects", r["tree"])
    forty_days_later(repo)
    git(repo, "rev-list", "--objects", runs[0]["tree"])


def test_the_second_copy_is_off_unless_asked_for(p, repo):
    run = Run(p, repo)
    put(repo, "a.py", "x\n")
    assert run.end() == {} and run.last() is None


def test_the_second_copy_says_what_changed(p, repo):
    put(repo, "own.txt", "untracked\n"), put(repo, "ä b.txt", "x\n")
    run = Run(p, repo, both=True)
    put(repo, "own.txt", "changed\n"), put(repo, "new 新.py", "n\n"), (repo / "d/b.txt").unlink()
    assert run.end() == {}
    rec = run.last()
    assert (rec["when"], rec["store"], rec["in_copy"]) == ("end", "repo", False)
    assert rec["files_changed"] == ["d/b.txt", "new 新.py", "own.txt"]
    assert rec["commit"] == run.first["commit"] and not [k for k in rec if k.startswith(("merged", "own_"))]


def commit(repo, name, text="x\n"):
    put(repo, name, text)
    git(repo, "add", name), git(repo, "commit", "-qm", f"about {name}")
    return git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("how", ["merge", "ff", "rebase", "cherry-pick", "reset", "pull"])
def test_commits_from_elsewhere_are_told_apart(p, repo, how):
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    git(repo, "checkout", "-qb", "work")
    run = Run(p, repo, both=True)
    own = None if how == "ff" else commit(repo, "mine.py")
    git(repo, "worktree", "add", "-q", "../other", main)
    theirs = commit(repo.parent / "other", "theirs.py")
    git(repo, *{"merge": ["merge", "-q", "--no-edit", main], "ff": ["merge", "-q", "--ff-only", main], "rebase": ["rebase", "-q", main],
                "cherry-pick": ["cherry-pick", main], "reset": ["reset", "-q", "--keep", main],
                "pull": ["pull", "-q", "--no-rebase", "--no-edit", ".", main]}[how])
    later = commit(repo, "later.py")
    run.end()
    c = run.last()
    assert "theirs.py" in c["merged_files"] and "later.py" not in c["merged_files"] and later in c["own_commits"]
    assert theirs not in c["own_commits"] and (theirs in c["merged_in"] or how == "cherry-pick")
    if how in ("merge", "pull", "cherry-pick"):
        assert set(c["own_commits"]) == {own, later} and c["merged_files"] == ["theirs.py"]


def test_commits_of_the_run_itself(p, repo):
    before = commit(repo, "before.py")
    run = Run(p, repo, both=True)
    first = commit(repo, "one.py")
    put(repo, "one.py", "better\n"), git(repo, "commit", "-q", "--amend", "-am", "one, better")
    run.end()
    c = run.last()
    assert set(c["own_commits"]) == {git(repo, "rev-parse", "HEAD"), first} and "merged_files" not in c
    assert before not in c["own_commits"]


def test_an_amended_commit_of_somebody_else_is_not_the_runs(p, repo):
    commit(repo, "before.py")
    run = Run(p, repo, both=True)
    put(repo, "before.py", "better\n"), git(repo, "commit", "-q", "--amend", "-am", "before, better")
    run.end()
    c = run.last()
    assert c["own_commits"] == [] and c["merged_in"] == [git(repo, "rev-parse", "HEAD")] and "before.py" in c["merged_files"]


def test_the_same_when_the_run_signs_what_git_notes(p, repo, monkeypatch):
    """ccx/outside.py: git then leaves out whether a commit was amended or picked from elsewhere."""
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    git(repo, "checkout", "-qb", "work"), git(repo, "worktree", "add", "-q", "../other", main)
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2026-01-01T00:00:00Z")
    commit(repo, "before.py")
    theirs = commit(repo.parent / "other", "theirs.py")
    monkeypatch.delenv("GIT_AUTHOR_DATE")
    run = Run(p, repo, both=True)
    monkeypatch.setenv("GIT_REFLOG_ACTION", "ccx-run-20270101-000000-1111")
    put(repo, "before.py", "better\n"), git(repo, "commit", "-q", "--amend", "-am", "before, better")
    amended = git(repo, "rev-parse", "HEAD")
    git(repo, "cherry-pick", theirs)
    picked, first = git(repo, "rev-parse", "HEAD"), commit(repo, "one.py")
    put(repo, "one.py", "better\n"), git(repo, "commit", "-q", "--amend", "-am", "one, better")
    run.end()
    c = run.last()
    assert set(c["own_commits"]) == {first, git(repo, "rev-parse", "HEAD")}
    assert set(c["merged_in"]) == {amended, picked} and {"before.py", "theirs.py"} <= set(c["merged_files"])


def test_a_commit_just_before_the_run_is_not_its_own(p, repo):
    """In the same second even: the log is counted, no clock is read."""
    git(repo, "checkout", "-q", "--detach")
    before = commit(repo, "before.py")
    git(repo, "reset", "-q", "--keep", "HEAD~1")
    run = Run(p, repo, both=True)
    git(repo, "merge", "-q", "--ff-only", before)
    run.end()
    assert run.last()["own_commits"] == [] and run.last()["merged_in"] == [before]


def test_without_the_log_nothing_is_claimed(p, repo):
    run = Run(p, repo, both=True)
    commit(repo, "one.py"), git(repo, "reflog", "expire", "--expire=now", "--all")
    run.end()
    assert "merged_unknown" in run.last() and "own_commits" not in run.last()


def test_a_run_whose_ccx_died_gets_its_second_copy_later(p, repo):
    from ccx.settings import set_setting
    set_setting(p, "snapshots.end", "true")
    run = Run(p, repo)
    put(repo, "a.py", "half done\n")
    rec = {"run_id": run.id, "cwd": str(repo), "mode": "write", "state": "running", "to": "codex", "attempts": [],
           "ccx_pid": 2 ** 22 + 1, "host": socket.gethostname()}
    (run.dir / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    long_ago = time.time() - 86400
    os.utime(run.dir / "run.json", (long_ago, long_ago))
    assert sn.sweep(p) == [run.id]
    assert run.last()["when"] == "late" and run.last()["files_changed"] == ["a.py"]


def test_in_the_middle_of_a_merge_the_files_are_as_they_were(p, repo):
    """`git stash create` refuses there; that was taken for a clean tree, and undo then went back to HEAD."""
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    git(repo, "checkout", "-qb", "side"), put(repo, "a.py", "side\n"), git(repo, "commit", "-qam", "side")
    git(repo, "checkout", "-q", main), put(repo, "a.py", "main\n"), git(repo, "commit", "-qam", "main")
    git(repo, "merge", "-q", "side", ok=False)
    put(repo, "d/b.txt", "the person's edit\n")
    before = folder(repo)
    run = Run(p, repo)
    put(repo, "a.py", "resolved\n"), put(repo, "d/b.txt", "x\n")
    run.end()
    forty_days_later(repo)
    ws.undo(p, run.id, apply=True)
    assert folder(repo) == before


def test_no_undo_is_promised_when_git_cannot_say_how_it_was(p, repo, monkeypatch):
    monkeypatch.setattr(ws, "_dirty_commit", lambda *a: None)
    real = ws._git
    monkeypatch.setattr(ws, "_git", lambda cwd, *a, **k: (1, "") if a[:1] == ("stash",) else real(cwd, *a, **k))
    run = Run(p, repo)
    assert not (run.dir / "undo.json").exists()
    assert "cannot put them back" in sn.finish(p, run.dir, repo, False)["undo_not_kept"]


def test_the_person_is_told_of_the_size_once(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "TELL_BYTES", 10)
    put(repo, "x", "x\n")
    assert ".keep files" in Run(p, repo).end()["copies_size"]
    put(repo, "x", "y\n")
    assert Run(p, repo).end() == {}


@pytest.mark.parametrize("both", [False, True], ids=["as shipped", "with the second copy"])
def test_what_the_person_did_after_the_run_is_left_alone_however_late(p, repo, both):
    put(repo, "a.py", DIRTY["a.py"]), put(repo, "c.py", "c\n"), git(repo, "add", "c.py")
    run = Run(p, repo, both=both)
    put(repo, "d/b.txt", "the sub-agent was here\n")
    assert run.end() == {}
    put(repo, "a.py", "weeks later\n"), commit(repo, "a.py", "weeks later\n"), put(repo, "c.py", "later too\n")
    forty_days_later(repo)
    out = ws.undo(p, run.id, apply=True)
    assert (repo / "d/b.txt").read_bytes() == b"b\n", out
    assert ((repo / "a.py").read_bytes(), (repo / "c.py").read_bytes()) == (b"weeks later\n", b"later too\n"), out


def test_when_the_end_cannot_be_kept_it_is_said(p, repo, monkeypatch):
    put(repo, "a.py", DIRTY["a.py"])
    run = Run(p, repo)
    put(repo, "a.py", "the sub-agent was here\n")

    def full(*a):
        raise sn.Failed("no room")
    monkeypatch.setattr(sn, "_pack", full)
    assert "no room" in run.end()["undo_soon"]


@pytest.mark.parametrize("when", ["before", "by the run"])
def test_a_key_that_was_staged_is_not_kept_for_good(p, repo, when):
    put(repo, "a.py", DIRTY["a.py"])
    if when == "before":
        put(repo, ".env", FAKE), git(repo, "add", ".env")
    run = Run(p, repo)
    put(repo, "a.py", "the sub-agent was here\n")
    if when != "before":
        put(repo, ".env", FAKE), git(repo, "add", ".env")
    said = run.end()
    assert ".env" in said["undo_soon"] and (".env" in said.get("undo_not_kept", "")) == (when == "before"), said
    assert [r["path"] for r in run.first["not_saved"]] == ([".env"] if when == "before" else [])
    assert ws.undo(p, run.id)["restore"]                 # as before for the two weeks git keeps it by itself
    git(repo, "rm", "-q", "--cached", ".env")
    forty_days_later(repo)
    assert FAKE not in all_text(repo)
    assert git(repo, "show", f"{run.first['tree']}:a.py") + "\n" == DIRTY["a.py"].decode()


def test_an_undo_names_only_what_it_does_not_put_back(p, repo):
    put(repo, ".env", FAKE), put(repo, ".env.local", FAKE)
    git(repo, "add", "-f", ".env")
    run = Run(p, repo)
    put(repo, ".env", "changed\n"), put(repo, ".env.local", "changed\n")
    assert "cannot_undo" in run.end()
    said = ws.undo(p, run.id, apply=True)
    assert (repo / ".env").read_bytes() == FAKE and (repo / ".env.local").read_text() == "changed\n"
    assert ".env.local (" in said["cannot_undo"] and ".env (" not in said["cannot_undo"]


    again = ws.undo(p, run.id)                           # .env was put back: another time on it, the same content
    assert ".env.local (" in again["nothing_to_undo"] and ".env (" not in again["nothing_to_undo"], again


@pytest.mark.parametrize("ignored", [False, True])       # not ignored: the second run is taken along (#890)
def test_an_undo_names_a_key_file_that_came_between_two_runs(p, repo, ignored):
    put(repo, ".gitignore", ".env\n" if ignored else "x\n"), git(repo, "add", ".gitignore"), git(repo, "commit", "-qm", "i")
    first = Run(p, repo)
    put(repo, "a.py", "the first run\n"), first.end()
    put(repo, ".env", FAKE)                              # by the person
    second = Run(p, repo, after=first)
    put(repo, ".env", "changed\n"), put(repo, "a.py", "the second run\n"), second.end()
    said = ws.undo(p, first.id)
    assert said["restore"] == ["a.py"] and ".env (" in said["cannot_undo"], said


@pytest.mark.parametrize("then", ["edits it", "deletes it"])
def test_an_undo_does_not_name_a_key_file_that_the_first_run_made(p, repo, then):
    first = Run(p, repo)
    f = put(repo, ".env.test", FAKE)
    first.end()
    second = Run(p, repo, after=first)
    f.unlink() if then == "deletes it" else put(repo, ".env.test", "changed\n")
    second.end()
    said = ws.undo(p, first.id, apply=True)
    assert not {"cannot_undo", "not_checked"} & said.keys() and not f.exists(), said
    assert "there is nothing to undo" in ws.undo(p, second.id)["nothing_to_undo"]


def test_an_ignored_key_file_that_came_and_went(p, repo):
    put(repo, ".gitignore", ".env\n"), git(repo, "add", ".gitignore"), git(repo, "commit", "-qm", "i")
    first = Run(p, repo)
    f = put(repo, ".env", FAKE)
    first.end()
    second = Run(p, repo, after=first)
    f.unlink(), second.end()
    said = ws.undo(p, first.id)                          # by the run or by the person: nobody can tell
    assert "cannot_undo" not in said and ".env" in said["not_checked"], said


def test_an_undo_is_refused_where_the_rest_was_changed_later(p, repo):
    put(repo, ".env", FAKE)
    run = Run(p, repo)
    put(repo, ".env", "changed\n"), put(repo, "a.py", "by the run\n"), run.end()
    put(repo, "a.py", "by the person\n")
    said = ws.undo(p, run.id)
    assert not said["restore"] and said["changed_since"] == ["a.py"] and "a.py" in said["apply_blocked"], said


def test_an_undo_says_that_the_first_copy_was_not_made(p, repo):
    with mock.patch.object(sn, "_copy", side_effect=sn.Failed("no room")):
        run = Run(p, repo)
    put(repo, "a.py", "by the run\n"), run.end()
    assert "no room" in ws.undo(p, run.id)["not_checked"]


def test_a_file_that_was_not_in_git_can_be_fetched_from_the_copy(p, repo):
    git(repo, "config", "core.autocrlf", "true")
    before = {"notes 笔记.txt": b"one\r\ntwo\r\n", "lf.txt": b"x\n", "mixed.txt": b"one\r\ntwo\n", "same.txt": b"s\n"}
    for name, data in before.items():
        put(repo, name, data)
    run = Run(p, repo)
    for name in list(before)[:3]:
        put(repo, name, "the sub-agent was here\n")
    run.end(), forty_days_later(repo)
    for name in list(before)[:3]:                        # by hand, as docs/features.md says
        has = git(repo, "ls-tree", "--name-only", "-z", run.first["exact"], "--", name)
        git(repo, "-c", "core.autocrlf=false", "restore", f"--source={run.first['exact' if has else 'tree']}", "--", name)
    assert {n: (repo / n).read_bytes() for n in before} == before
    assert git(repo, "status", "--porcelain", "-uno") == ""


def test_a_file_that_was_not_in_git_is_put_back_weeks_later(p, repo):
    git(repo, "config", "core.autocrlf", "true")
    before = {"notes 笔记.txt": b"one\r\ntwo\r\n", "lf.txt": b"x\n", "mixed.txt": b"one\r\ntwo\n", "same.txt": b"s\n"}
    for name, data in before.items():
        put(repo, name, data)
    run = Run(p, repo)
    for name in list(before)[:3]:
        put(repo, name, "the sub-agent was here\n")
    run.end(), forty_days_later(repo)
    assert sorted(ws.undo(p, run.id, apply=True)["untracked"]) == sorted(list(before)[:3])
    assert {n: (repo / n).read_bytes() for n in before} == before


def test_each_run_of_a_chain_speaks_for_itself(p, repo):
    for name in ("one.txt", "two.txt", "gone.txt"):
        put(repo, name, "first\n")
    put(repo, ".env", FAKE)
    one = Run(p, repo)
    put(repo, "one.txt", "second\n"), put(repo, ".env", "changed\n"), (repo / "gone.txt").unlink()
    said = one.end()
    assert ".env" in said["cannot_undo"]
    two = Run(p, repo, after=one)
    assert json.loads((two.dir / "undo.json").read_text(encoding="utf-8"))["chain_from"] == one.id
    put(repo, "two.txt", "second\n")
    last = two.end()
    assert last["earlier_runs"] == {one.id: said}
    assert "cannot_undo" not in last
    three = Run(p, repo, after=two)
    put(repo, "one.txt", "third\n")
    final = three.end()
    assert list(final["earlier_runs"]) == [one.id]              # the second had nothing to say
    assert git(repo, "show", f"{one.first['tree']}:one.txt") == "first"
    assert git(repo, "show", f"{three.first['tree']}:one.txt") == "second"


def test_after_a_run_that_was_cut_off_nothing_is_blamed_on_the_next_one(p, repo):
    for name in ("one.txt", "gone.txt"):
        put(repo, name, "first\n")
    put(repo, ".env", FAKE)
    zero = Run(p, repo)
    put(repo, ".env", "changed\n")
    zeroth = zero.end()
    cut = Run(p, repo, after=zero)
    put(repo, "one.txt", "second\n"), (repo / "gone.txt").unlink()
    last = Run(p, repo, after=cut)
    assert json.loads((last.dir / "undo.json").read_text(encoding="utf-8"))["chain_from"] == zero.id
    said = last.end()
    assert list(said) == ["earlier_runs"] and list(said["earlier_runs"]) == [zero.id, cut.id]
    assert said["earlier_runs"][zero.id] == zeroth
    assert cut.first["tree"] in said["earlier_runs"][cut.id]["not_checked"]


def test_what_was_said_is_kept_when_the_chain_is_broken(p, repo):
    put(repo, ".env", FAKE)
    one = Run(p, repo)
    put(repo, ".env", "changed\n")
    said = one.end()
    put(repo, "a.py", "the person, between the two\n")
    two = Run(p, repo, after=one)
    assert "chain_from" not in json.loads((two.dir / "undo.json").read_text(encoding="utf-8"))
    assert two.end() == {"earlier_runs": {one.id: said}}


def test_an_earlier_record_that_is_gone_costs_only_itself(p, repo):
    one = Run(p, repo)
    one.end()
    two = Run(p, repo, after=one)
    last = Run(p, repo, after=two)
    (one.dir / "run.json").unlink()
    said = last.end()["earlier_runs"]
    assert list(said) == [one.id, two.id] and "cannot be read" in said[one.id]["not_checked"]


def test_the_last_of_very_many_is_checked_too(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "BIG_BYTES", 10)
    for i in range(events.LIST_MAX + 5):
        put(repo, f"data/{i:04}.bin", "more than ten bytes\n")
    run = Run(p, repo)
    put(repo, f"data/{events.LIST_MAX + 4:04}.bin", "the sub-agent was here\n")
    assert f"{events.LIST_MAX + 4:04}.bin" in run.end()["cannot_undo"]
    said = sn.finish(p, run.dir, repo, False)             # by the record alone: it has room for 200
    assert ": 5 more" in said["not_checked"] and "copies_unknown" not in said


def test_no_undo_is_not_called_one_when_the_folder_was_not_copied_either(p, repo):
    git(repo, "config", "filter.gone.clean", "no-such-program-here"), git(repo, "config", "filter.gone.required", "true")
    put(repo, "a.bin", "v1\n"), git(repo, "add", "a.bin"), git(repo, "commit", "-qm", "a")
    put(repo, ".gitattributes", "*.bin filter=gone\n"), put(repo, "a.bin", "v2\n")
    said = Run(p, repo).end()
    assert "cannot put them back" in said["undo_not_kept"] and "still" not in " ".join(said.values()), said


def test_a_change_in_a_repository_inside_is_named(p, repo):
    for name in ("inner", "other"):
        git(repo, "init", "-q", name), put(repo, f"{name}/x.txt", "x\n")
    run = Run(p, repo)
    put(repo, "inner/x.txt", "the sub-agent was here\n")
    said = run.end()["cannot_undo"]
    assert "inner/" in said and "other/" not in said


def test_a_repository_inside_that_is_too_large_to_look_at_is_said(p, repo, monkeypatch):
    git(repo, "init", "-q", "inner"), put(repo, "inner/x.txt", "x\n")
    monkeypatch.setattr(sn, "INNER_MAX", 1)
    assert "inner/" in Run(p, repo).end()["not_checked"]


def test_a_folder_that_was_not_copied_whole_is_said(p, repo, monkeypatch):
    put(repo, ".env", FAKE), put(repo, "n.txt", "n\n")
    monkeypatch.setattr(sn, "FILES_MAX", 1)
    run = Run(p, repo)
    put(repo, ".env", "changed\n")
    said = run.end()
    assert "over 1" in said["no_folder_copy"] and ".env" in said["cannot_undo"]


def test_the_receipt_knows_what_the_record_could_not_take(p, repo, monkeypatch):
    def full(*a, **k):
        raise OSError("no room")
    monkeypatch.setattr(events, "append", full)
    assert "no room" in Run(p, repo).end()["not_written_down"]
    monkeypatch.setattr(sn, "_copy", full)
    assert "no room" in Run(p, repo).end()["undo_not_kept"]


def test_a_copy_that_failed_does_not_hide_that_there_is_no_undo(p, repo, monkeypatch):
    def full(*a, **k):
        raise OSError("no room")
    monkeypatch.setattr(sn, "_copy", full), monkeypatch.setattr(ws, "undo_snapshot", lambda *a: None)
    assert "cannot put them back" in Run(p, repo).end()["undo_not_kept"]


def test_a_limit_on_the_size_of_packs_does_not_split_a_copy(p, repo):
    git(repo, "config", "pack.packSizeLimit", "1m")
    for i in range(3):
        put(repo, f"{i}.bin", os.urandom(900_000))
    first = Run(p, repo).first
    assert len(packs(repo)) == 1
    forty_days_later(repo)
    assert len(git(repo, "ls-tree", "-r", "--name-only", first["tree"]).splitlines()) == 5


def test_what_a_filter_keeps_out_of_git_stays_out(p, repo):
    git(repo, "config", "filter.hide.clean", "sed s/TOKEN=.*/hidden/")
    put(repo, ".gitattributes", "*.yml filter=hide\n"), put(repo, "prod.yml", FAKE)
    first = Run(p, repo).first
    assert git(repo, "show", f"{first['tree']}:prod.yml") == "hidden" and FAKE not in all_text(repo)


def test_without_a_log_of_head_nobody_is_said_to_have_made_a_commit(p, repo):
    git(repo, "config", "core.logAllRefUpdates", "false")
    ws.shutil.rmtree(repo / ".git" / "logs")
    run = Run(p, repo, both=True)
    commit(repo, "new.py")
    run.end()
    assert run.last()["merged_unknown"] and "merged_in" not in run.last()


def test_a_pack_whose_list_was_deleted_is_found_again(p, repo, monkeypatch):
    monkeypatch.setattr(sn, "PACKS_MAX", 2)
    put(repo, "only here.txt", "x\n")
    first = Run(p, repo).first
    keep, = packs(repo)
    os.chmod(keep.with_suffix(".idx"), 0o644), keep.with_suffix(".idx").unlink()
    os.utime(keep.with_suffix(".keep"), (time.time() - 7200,) * 2)
    for i in range(3):
        put(repo, "a.py", f"{i}\n"), Run(p, repo).end()
    assert git(repo, "show", f"{first['tree']}:only here.txt") == "x"


def test_a_folder_without_git_is_as_before(p, tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    run = Run(p, d)
    assert run.first is None and sn.finish(p, run.dir, d, True) == {}


def test_a_record_of_another_format_is_not_read(p, repo):
    run = Run(p, repo, both=True)
    f = run.dir / events.NAME
    was = f.read_bytes().replace(b'"fmt":1', b'"fmt":2')
    f.write_bytes(was)
    assert list(run.end()) == ["not_written_down"] and f.read_bytes() == was


def test_a_record_that_cannot_be_written_is_said(p, repo, monkeypatch, capsys):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(events, "append", full)
    Run(p, repo)
    assert "No space left" in capsys.readouterr().err


class TestThroughCcx(Env):
    """The whole way, with a fake Codex that edits files."""

    def go(self, *args, **env):
        git(self.work, "init", "-q")
        put(self.work, "a.py", "v1\n"), git(self.work, "add", "-A"), git(self.work, "commit", "-qm", "init")
        put(self.work, "a.py", DIRTY["a.py"]), put(self.work, ".env", FAKE)
        r = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "write", *args, "change it", env=env)
        out = json.loads(r.stdout)
        return out, Paths(self.hub).runs / out["run_id"]

    def test_a_write_run_keeps_the_copy_from_before_it(self):
        out, run_dir = self.go(FAKE_WRITE="a.py=the sub-agent was here")
        first, last = sn.copies(run_dir)
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        head = json.loads((run_dir / events.NAME).read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((head["run"], head["job"], last), (out["run_id"], run["task_id"], None))
        self.assertEqual(events.trouble(run_dir), None)
        self.assertNotIn(b"change it", (run_dir / events.NAME).read_bytes())
        self.assertNotIn("copies", out)
        self.assertNotIn(FAKE, all_text(self.work))
        self.assertEqual([x["path"] for x in first["not_saved"]], [".env"])

    def test_with_the_second_copy_and_a_file_that_cannot_be_put_back(self):
        self.ccx("config", "set", "snapshots.end", "true")
        out, run_dir = self.go(FAKE_WRITE=".env=changed")
        last = sn.copies(run_dir)[1]
        self.assertTrue(last["tree"] and "error" not in last, last)
        self.assertIn(".env", out["copies"]["cannot_undo"])


@pytest.mark.parametrize("how", ["too long", "ctrl-c"])
def test_a_git_that_is_given_up_is_ended_with_all_it_started(repo, tmp_path, monkeypatch, how):
    pid = tmp_path / "pid"
    slow = f"alias.slow=!echo $$ > '{pid.as_posix()}' && sleep 60"
    g = sn.Git(sn.Store(repo), 5 if how == "too long" else 60)
    if how == "ctrl-c":
        real = subprocess.Popen.communicate

        def stopped(proc, data=None, timeout=None):
            if timeout == 5:                        # the wait after the kill
                return real(proc, data, timeout=timeout)
            until = time.monotonic() + 30
            while not written(pid) and time.monotonic() < until:
                time.sleep(0.05)
            raise KeyboardInterrupt
        monkeypatch.setattr(subprocess.Popen, "communicate", stopped)
    with pytest.raises(sn.Failed if how == "too long" else KeyboardInterrupt):
        g.run("-c", slow, "slow")
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):
            until = time.monotonic() + 10               # dead at once, but init may take a moment to collect it
            while time.monotonic() < until:
                os.kill(int(pid.read_text()), 0)
                time.sleep(0.05)
