"""`ccx show FILE`: which jobs changed this file, and a "maybe" where somebody else can have done it. Real git, the real
command line, a fake sub-agent (which always says that it changed a.py), temp folders with a space and Chinese in the name."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import notin, whochanged as who  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import home  # noqa: E402,F401

HERE = ("run", "--to", "codex", "--mode", "write", "--no-escalate", "--review", "off")


def put(name, text):
    return f"open({name!r}, 'w', encoding='utf-8').write({text!r})\n"


def git(*args):
    return f"import subprocess; subprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@x', *{list(args)!r}], check=True)\n"


def show(p, name, cwd=None, code=0):
    r = subprocess.run([sys.executable, str(Path(who.__file__).parents[1] / "ccx.py"), "show", str(name)], cwd=cwd or p.work,
                       env=p.env, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == code, r.stdout + r.stderr
    return json.loads(r.stdout)


def runs(out):
    return [(j["runs"], j["changed"] == "yes") for j in out["jobs"]]


def settings(p, text):
    f = Paths(p.hub).user_tiers
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def forget(p, run, *keys):
    """As a run of an older ccx whose trees git has cleaned up since."""
    (p.runs / run / "events.jsonl").unlink()
    f = p.runs / run / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8"))
    snap["base"] = snap["after"]["tree"] = "0123456789" * 4
    f.write_text(json.dumps(snap), encoding="utf-8")


def test_only_the_jobs_that_changed_it(proj):
    one = proj.give(put("a.txt", "two\n"), "first task\nmore of it")
    two = proj.give(put("b.txt", "b\n"), "another task")["run_id"]
    proj.run_it("", "run", "--to", "codex", "--mode", "write", "--worktree", "--no-escalate", "--review", "off", "a look")
    out = show(proj, "a.txt")
    assert runs(out) == [([one["run_id"]], True)], out
    job = out["jobs"][0]
    assert job["task"] == "first task" and job["by"][0].startswith("codex") and "copy of its own" in job["now"], job
    assert "not_checked" not in out and "why_maybe" not in job
    assert runs(show(proj, "b.txt")) == [([two], True)], "a file that was only ever in the copy"
    assert show(proj, Path(one["cwd"]) / "a.txt")["jobs"] == out["jobs"], "asked from inside a copy"
    proj.accept(one["run_id"])
    assert "put into work" in show(proj, "a.txt")["jobs"][0]["now"]
    proj.commit({"a.txt": "mine\n"})
    assert runs(show(proj, "a.txt")) == [([one["run_id"]], True)], "the person's own commit is nobody's job"


def test_a_job_that_goes_on_names_the_run_that_did_it(proj):
    one = proj.give(put("a.txt", "two\n"), "change a")["run_id"]
    two = proj.give(put("b.txt", "b\n"), "and b", after=one)["run_id"]
    three = proj.give(put("a.txt", "three\n"), "a again", after=two)["run_id"]
    assert runs(show(proj, "a.txt")) == [([three, one], True)]
    assert runs(show(proj, "b.txt")) == [([two], True)]
    assert show(proj, "b.txt")["jobs"][0]["task"] == "change a", "what the whole job was asked"
    for run in (one, two, three):               # as before ccx kept copies: by the undo record of the run before it
        (proj.runs / run / "events.jsonl").unlink()
    assert runs(show(proj, "a.txt")) == [([three, one], True)]
    assert runs(show(proj, "b.txt")) == [([two], True)]
    proj.accept(three)
    assert "put into work" in show(proj, "b.txt")["jobs"][0]["now"], "a later run took it along"


def test_an_edit_between_two_runs_is_not_said_to_be_the_second_ones(proj):
    rec = proj.give(put("n.txt", "n\n"), "make n")
    one = rec["run_id"]
    (Path(rec["cwd"]) / "n.txt").write_text("by hand\n")
    snap = json.loads(was := (undo := proj.runs / one / "undo.json").read_text(encoding="utf-8"))
    del snap["end_blobs"], snap["end_ts"]                                       # as an earlier ccx wrote it: it cannot be seen that somebody was at it
    undo.write_text(json.dumps(snap), encoding="utf-8")
    two = proj.give(put("a.txt", "two\n"), "and a", after=one)["run_id"]
    undo.write_text(was, encoding="utf-8")
    assert runs(show(proj, "n.txt")) == [([one], True)]
    (proj.runs / two / "events.jsonl").unlink()
    first, second = (who._Run(proj.runs / x, {}, notin.snapshot(proj.runs / x)).read() for x in (one, two))
    asked = who._Asked("n.txt")
    asked.want(*first.trees(), *second.trees())
    asked.ask(proj.work)
    assert second.changed(asked, "n.txt", first) == (True, [who.BETWEEN]), "no copy from right before it"


def test_an_edit_between_two_runs_is_known_to_be_nobodys(proj):
    rec = proj.give(put("n.txt", "n\n"), "make n")
    (Path(rec["cwd"]) / "n.txt").write_text("by hand\n")
    two = proj.give(put("a.txt", "two\n"), "and a", after=rec["run_id"])["run_id"]
    assert runs(show(proj, "n.txt")) == [([rec["run_id"]], True)]
    (proj.runs / two / "events.jsonl").unlink()
    second = who._Run(proj.runs / two, {}, notin.snapshot(proj.runs / two)).read()
    asked = who._Asked("n.txt")
    asked.want(*second.trees())
    asked.ask(proj.work)
    assert second.changed(asked, "n.txt", None) == (False, []), "it was as it found it"


def test_in_the_project_folder_itself_it_is_a_maybe(proj):
    rec, r = proj.run_it(put("a.txt", "two\n"), *HERE, "change a")
    assert rec["ok"], r.stderr
    (job,) = show(proj, "a.txt")["jobs"]
    assert job["changed"] == who.MAYBE and job["why_maybe"] == [who.SHARED] and "now" not in job
    assert proj.undo(rec["run_id"]) and "taken back" in show(proj, "a.txt")["jobs"][0]["now"]


@pytest.mark.parametrize("both", [False, True])
def test_what_others_committed_is_not_said_to_be_its_own(proj, both):
    settings(proj, f"[snapshots]\nend = {str(both).lower()}\n")
    proj.git("checkout", "-qb", "other")
    proj.commit({"a.txt": "of another\n", "c.txt": "of another\n"})
    proj.git("checkout", "-q", "work")
    run = proj.give(git("merge", "-q", "--no-edit", "other") + put("b.txt", "b\n"), "take other in")["run_id"]
    for name in ("a.txt", "c.txt"):
        out = show(proj, name)
        assert runs(out) == [([run], False)] and out["jobs"][0]["why_maybe"] == [who.COMMITS], out
    assert runs(show(proj, "b.txt")) == [([run], True)], "no commit has it"


@pytest.mark.parametrize("both", [False, True])
@pytest.mark.parametrize("conflict", [False, True])
def test_a_merge_left_open(proj, both, conflict):
    settings(proj, f"[snapshots]\nend = {str(both).lower()}\n")
    proj.git("checkout", "-qb", "other")
    proj.commit({"a.txt": "of another\n", "c.txt": "of another\n"})
    proj.git("checkout", "-q", "work")
    if conflict:
        proj.commit({"a.txt": "mine\n"})
    # Even --no-commit needs a committer. Check that the merge actually started in both cases.
    do = ("import subprocess\n"
          "p = subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', "
          "'merge', '-q', '--no-commit', '--no-ff', 'other'])\n"
          f"assert p.returncode == {int(conflict)}, p.returncode\n")
    rec = proj.give(do, "take it in")
    copy = rec["cwd"]
    assert proj.git("rev-parse", "--verify", "MERGE_HEAD", cwd=copy) == proj.git("rev-parse", "other")
    assert bool(proj.git("ls-files", "--unmerged", cwd=copy)) is conflict
    for name in ("a.txt", "c.txt"):
        out = show(proj, name)
        assert runs(out) == [([rec["run_id"]], False)] and who.MERGING in out["jobs"][0]["why_maybe"], out


def test_its_own_commit(proj):
    do = put("a.txt", "two\n") + git("commit", "-qam", "mine")
    one = proj.give(do, "change a and commit")["run_id"]
    assert runs(show(proj, "a.txt")) == [([one], False)], "whose commit it was is not written down"
    settings(proj, "[snapshots]\nend = true\n")
    two = proj.give(do, "the same, both copies kept")["run_id"]
    assert runs(show(proj, "a.txt")) == [([two], True), ([one], False)]


def test_files_git_does_not_track(proj):
    (proj.work / "mine.txt").write_text("mine\n")
    (proj.work / "gone.txt").write_text("mine\n")
    (proj.work / ".env").write_text("K=not-a-real-one\n")
    proj.run_it("", *HERE, "a look")
    one = proj.run_it(put("mine.txt", "changed\n") + "import os; os.remove('gone.txt')\n", *HERE, "change them")[0]["run_id"]
    two = proj.run_it(put(".env", "K=changed-it\n") + put("new.txt", "n"), *HERE, "change the key")[0]["run_id"]
    for name, run in (("mine.txt", one), ("gone.txt", one), (".env", two), ("new.txt", two)):
        assert runs(show(proj, name)) == [([run], False)], name
    for run in (d.name for d in proj.runs.iterdir()):
        (proj.runs / run / "events.jsonl").unlink()
    for name, run in (("mine.txt", one), ("gone.txt", one), (".env", two), ("new.txt", two)):
        assert runs(show(proj, name)) == [([run], False)], f"{name}, by the marks of an older ccx"


@pytest.mark.parametrize("both", [False, True])
def test_what_ccx_does_not_see(proj, both):
    settings(proj, f"[snapshots]\nend = {str(both).lower()}\n")
    proj.commit({".gitignore": ".env\n*.log\n"})
    (proj.work / ".env").write_text("K=not-a-real-one\n")
    (proj.work / ".ccx").mkdir(exist_ok=True)
    (proj.work / ".ccx" / "mine.md").write_text("mine\n")
    proj.run_it("", *HERE, "a look")
    proj.run_it(put("a.txt", "2\n"), *HERE, "change a")
    (proj.work / "sub" / ".ccx").mkdir(parents=True)
    (proj.work / "sub" / ".ccx" / "x").write_text("x")
    for name in (".env", ".ccx/mine.md", "sub/.ccx/x"):
        out = show(proj, name)
        assert not out["jobs"] and "not_checked" not in out and ("ignores" if name == ".env" else "its own folder") in out["note"], out


def test_a_file_git_ignores_that_is_gone(proj):
    proj.commit({".gitignore": ".env\n"})
    (proj.work / ".env").write_text("K=not-a-real-one\n")
    proj.run_it("import os; os.remove('.env')", *HERE, "clear up")
    assert "ignores this file" in show(proj, ".env", code=1)["note"]


def test_runs_from_a_folder_around_the_project(proj):
    around = proj.work.parent / "all"
    inner = around / "A"
    inner.mkdir(parents=True)
    proj.git("init", "-q", "-b", "work", cwd=inner)
    proj.commit({"a.txt": "1\n", "a.py": "1\n"}, cwd=inner)
    home_, proj.work = proj.work, around
    run = proj.run_it("open('A/a.txt','w').write('2')", *HERE, "change it")[0]["run_id"]
    proj.work = home_
    assert show(proj, "a.txt", cwd=inner)["not_checked"]["runs"] == [run]


def test_a_worktree_of_the_persons_own_that_is_gone(proj):
    wt = proj.work.parent / "wt"
    proj.git("worktree", "add", "-q", str(wt))
    home_, proj.work = proj.work, wt
    run = proj.run_it(put("a.txt", "2\n"), *HERE, "change it")[0]["run_id"]
    proj.work = home_
    assert runs(show(proj, "a.txt")) == [([run], False)]
    proj.git("worktree", "remove", "--force", str(wt))
    assert runs(show(proj, "a.txt")) == [([run], False)] and not show(proj, ".gitignore")["jobs"]


def test_a_worktree_that_is_gone_with_all_its_commits(proj):
    wt = proj.work.parent / "wt"
    proj.git("worktree", "add", "-q", "-b", "side", str(wt))
    (wt / "b.txt").write_text("only on that branch\n")
    proj.git("add", "b.txt", cwd=wt)
    proj.git("commit", "-q", "-m", "b", cwd=wt)
    home_, proj.work = proj.work, wt
    run = proj.run_it(put("a.txt", "2\n"), *HERE, "change it")[0]["run_id"]
    proj.work = home_
    proj.git("worktree", "remove", "--force", str(wt))
    proj.git("branch", "-q", "-D", "side")
    proj.git("reflog", "expire", "--expire=now", "--all")
    proj.git("gc", "-q", "--prune=now")
    out = show(proj, "a.txt")
    named = [r for job in out["jobs"] for r in job["runs"]] + out.get("not_checked", {}).get("runs", [])
    assert [run] == [r if isinstance(r, str) else r["run_id"] for r in named], "a tree of it is still here"


def test_a_copy_made_from_a_worktree_of_the_persons_own(proj):
    wt = proj.work.parent / "wt"
    proj.git("worktree", "add", "-q", str(wt))
    main, proj.work = proj.work, wt
    run = proj.give(put("a.txt", "2\n"), "change it")["run_id"]
    proj.work = main
    for cwd in (main, wt):
        assert runs(show(proj, "a.txt", cwd=cwd)) == [([run], True)], cwd
    proj.git("worktree", "remove", "--force", str(wt))
    assert runs(show(proj, "a.txt")) == [([run], True)]


def test_a_project_that_was_moved_or_is_gone(proj):
    run = proj.give(put("a.txt", "2\n"), "change it")["run_id"]
    moved = proj.work.with_name("moved")
    proj.work.rename(moved)
    assert runs(show(proj, "a.txt", cwd=moved)) == [([run], True)]
    assert show(proj, proj.work / "a.txt", cwd=moved, code=1)["not_checked"]["runs"] == [run]
    moved.rename(proj.work)


def test_worktrees_of_a_repository_without_a_folder(proj):
    bare = proj.work.parent / "bare.git"
    proj.git("clone", "-q", "--bare", str(proj.work), str(bare))
    one, two = proj.work.parent / "w1", proj.work.parent / "w2"
    for wt in (one, two):
        proj.git("worktree", "add", "-q", "-b", wt.name, str(wt), cwd=bare)
    main, proj.work = proj.work, one
    run = proj.run_it(put("a.txt", "2\n"), *HERE, "change it")[0]["run_id"]
    proj.work = main
    assert runs(show(proj, "a.txt", cwd=two)) == [([run], False)]
    f = proj.runs / run / "run.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps({**rec, "state": "running", "ccx_pid": os.getpid(), "ccx_start": None, "ts": time.time()}))
    out = show(proj, "a.txt", cwd=two)
    assert out["still_running"]["runs"] == [run] and "not_checked" not in out


def test_a_folder_that_was_put_in_git_later(home):
    one = home.run_it("open('a.py','w').write('x')")[0]["run_id"]
    for args in (("init", "-q"), ("add", "a.py"), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1")):
        subprocess.run(["git", *args], cwd=home.work, check=True)
    settings(home, '[worktree]\nlocation = "inside"\n')
    rec = home.run_it("open('a.py','w').write('y')", *HERE, "--worktree", "again")[0]
    for cwd in (home.work, rec["worktree"]):
        assert runs(show(home, "a.py", cwd=cwd)) == [([rec["run_id"]], True), ([one], False)]


def test_one_damaged_record_hides_nothing_else(proj):
    good = proj.give(put("a.txt", "good\n"), "change a")["run_id"]
    bad = [proj.give(put("a.txt", f"{i}\n"), f"change a, {i}")["run_id"] for i in range(3)]
    for run, new in zip(bad, ({"store": 7}, {"after": {"untracked": 5, "tree": "ab" * 20}}, {"untracked": 3, "base": [1]})):
        f = proj.runs / run / "undo.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **new}), encoding="utf-8")
    (proj.runs / bad[2] / "events.jsonl").unlink()
    out = show(proj, "a.txt")
    assert ([good], True) in runs(out)
    told = {r for ids, _ in runs(out) for r in ids} | set(out["not_checked"]["runs"])
    assert told == {good, *bad}, out
    f = proj.runs / good / "run.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "ts": 1e300, "resumed_from": [1]}), encoding="utf-8")
    assert ([good], True) in runs(show(proj, "a.txt")), "its time and title are not worth an answer"
    (proj.runs / bad[0] / "run.json").write_text("{")
    (proj.runs / bad[0] / "undo.json").write_text("{")
    assert "1 runs have no readable record" in show(proj, "a.txt")["note"]


def test_a_run_whose_copies_are_gone_is_named(proj):
    (proj.work / "a.py").write_text("1\n")
    proj.commit({"a.py": "1\n"})
    run = proj.give(put("a.py", "2\n"), "change a")["run_id"]
    forget(proj, run)
    out = show(proj, "a.py")
    assert out["jobs"][0]["why_maybe"][0] == who.WORD and out["jobs"][0]["changed"] == who.MAYBE
    out = show(proj, "a.txt")
    assert not out["jobs"] and out["not_checked"]["runs"] == [run] and "no job that ccx ran" in out["note"]


def test_a_run_that_was_cut_off_is_not_left_out(proj):
    run = proj.give(put("a.txt", "2\n"), "change a")["run_id"]
    f = proj.runs / run / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps({k: v for k, v in snap.items() if k != "after"}), encoding="utf-8")
    assert show(proj, "a.txt")["not_checked"]["runs"] == [run]
    out = show(proj, "only-in-the-copy.txt", code=1)
    assert out["not_checked"]["runs"] == [run] and "no such file now" in out["note"], out
    f = f.with_name("run.json")
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "state": "running", "ccx_pid": os.getpid(),
                             "ccx_start": None, "ts": time.time()}), encoding="utf-8")
    assert "still_running" in show(proj, "only-in-the-copy.txt", code=1)


def test_a_key_file_and_runs_that_go_on(proj):
    """No copy is kept of it: told by the marks."""
    def last():
        return [j["runs"] for j in show(proj, "k/.env")["jobs"]]
    (proj.work / "k").mkdir()
    (proj.work / "k" / ".env").write_text("K=not-a-real-one\n")
    one = proj.run_it(put("k/.env", "K=other\n"), *HERE, "change it")[0]["run_id"]
    two = proj.run_it(put("a.txt", "2\n"), "resume", one, "leave it")[0]["run_id"]
    assert last() == [[one]]
    three = proj.run_it(put("k/.env", "K=not-a-real-one\n"), "resume", two, "as it was")[0]["run_id"]
    assert last() == [[three, one]], "the way back is a change as well"
    four = proj.run_it(put("a.txt", "4\n"), "resume", three, "leave it")[0]["run_id"]
    assert json.loads((proj.runs / four / "undo.json").read_text(encoding="utf-8"))["chain_from"] == one
    assert last() == [[three, one]]


def test_a_folder_without_git_or_copies(home):
    settings(home, "")
    run = home.run_it("open('a.py','w').write('x'); open('sub/b.py','w').write('x')")[0]["run_id"]
    assert runs(show(home, "a.py")) == [([run], False)], "the agent says so"
    for where in (home.work, home.work / "sub"):
        assert show(home, home.work / "sub" / "b.py", cwd=where)["not_checked"]["runs"] == [run]


def test_a_folder_without_git(home):
    run = home.run_it("open('a.py','w').write('changed'); open('sub/new 新.txt','w').write('n')")[0]["run_id"]
    for name in ("a.py", "sub/new 新.txt"):
        out = show(home, name)
        assert runs(out) == [([run], False)] and out["file"] == name and out["project"] == str(home.work.resolve()), out
    assert not show(home, "sub/中文 名.txt")["jobs"] and "git log" not in show(home, "a.py")["note"]
    assert runs(show(home, "new 新.txt", cwd=home.work / "sub")) == [([run], False)]


def test_a_folder_without_git_and_a_run_that_goes_on(home):
    one = home.run_it("open('a.py','w').write('changed')")[0]["run_id"]
    two = home.run_it("open('b.py','w').write('n'); open('out.log','w').write('n')", "resume", one, "and b")[0]["run_id"]
    assert runs(show(home, "a.py")) == [([one], False)]
    assert runs(show(home, "b.py")) == [([two], False)]
    back = home.run_it("open('a.py','w').write('print(1)\\n')", "resume", two, "a as it was")[0]["run_id"]
    assert runs(show(home, "a.py")) == [([back, one], False)], "the way back is a change as well"
    (home.work / ".gitignore").write_text("*.log\n")
    for name in ("out.log", "node_modules/x.js"):
        (home.work / name).parent.mkdir(exist_ok=True)
        (home.work / name).write_text("x")
        out = show(home, name)
        assert not out["jobs"] and "ignores this file" in out["note"], out


def test_names(proj):
    odd = "[a].txt" if os.name == "nt" else "[a]*.txt"                       # Windows takes no * in a name
    (proj.work / "深 层").mkdir()
    proj.commit({f"深 层/{odd}": "1\n"})
    run = proj.give("import shutil; shutil.rmtree('深 层')", "clear up")["run_id"]
    assert runs(show(proj, f"深 层/{odd}")) == [([run], True)]
    assert runs(show(proj, odd, cwd=proj.work / "深 层")) == [([run], True)]
    shutil.rmtree(proj.work / "深 层")
    assert runs(show(proj, f"深 层/{odd}")) == [([run], True)], "the file and its folder are gone"
    proj.commit({"Makefile": "x\n"})
    make = proj.give("import os; os.remove('Makefile')", "no make")["run_id"]
    (proj.work / "Makefile").unlink()
    assert runs(show(proj, "Makefile")) == [([make], True)], "gone, and its name could be the id of a run"
    assert not show(proj, "a.txt")["jobs"]
    proj.git("config", "core.ignorecase", "true")
    proj.commit({"B.txt": "1\n"})
    run = proj.give(put("B.txt", "2\n"), "change B")["run_id"]
    assert runs(show(proj, "b.TXT")) == [([run], True)], "typed as the disk takes it"


def test_what_is_asked_wrong(proj):
    run = proj.give(put("a.txt", "2\n"), "change a")["run_id"]
    assert show(proj, run)["run_id"] == run
    r = proj.ccx("show", "no-such-run")
    assert r.returncode and "no ccx run" in r.stdout + r.stderr
    r = proj.ccx("show", "nothing.txt")
    assert r.returncode and "no file of that name" in r.stdout + r.stderr
    (proj.work / "sub").mkdir()
    r = proj.ccx("show", "sub")
    assert r.returncode and "is a folder" in r.stdout + r.stderr
    (proj.work / ".ccx").mkdir(exist_ok=True)
    (proj.work / ".ccx" / "x").write_text("")
    assert "its own folder" in show(proj, ".ccx/x")["note"]
    with mock.patch.object(Path, "is_dir", lambda f: False), pytest.raises(ValueError, match="there is no"):
        who._place(Path("/no/such/disk.txt"))


@pytest.mark.parametrize("undo", [True, False])
def test_a_project_nobody_may_enter_is_no_reason_to_stop(proj, monkeypatch, undo):
    run = proj.give(put("a.txt", "2\n"), "change a")["run_id"]
    shut = proj.work.parent / "shut"
    there = proj.runs / "20260101-000000-0000"
    there.mkdir()
    (there / "run.json").write_text(json.dumps({"run_id": there.name, "mode": "write", "cwd": str(shut), "state": "finished"}))
    if undo:
        (there / "undo.json").write_text(json.dumps({"repo": str(shut), "base": "ab" * 20, "head": "ab" * 20}))
    (proj.runs / "locked").mkdir()
    real = os.stat

    def stat(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and str(path).startswith((str(shut), str(proj.runs / "locked" / "run.json"))):
            raise PermissionError(13, "no", str(path))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(os, "stat", stat)
    out = who.history(Paths(proj.hub), str(proj.work / "a.txt"))
    assert runs(out) == [([run], True)] and "not_checked" not in out
    assert "1 runs have no readable record" in out["note"]


def test_a_project_that_began_empty_and_is_gone_is_another_one(proj):
    new = proj.work.parent / "new"
    new.mkdir()
    proj.git("init", "-q", cwd=new)
    main, proj.work = proj.work, new
    assert proj.run_it(put("a.txt", "from nothing\n"), *HERE, "write it")[0]["ok"]
    proj.work = main
    shutil.rmtree(new, onerror=lambda f, path, e: (os.chmod(path, 0o700), f(path)))        # read-only on Windows
    out = show(proj, "a.txt")
    assert not out["jobs"] and "not_checked" not in out, "every repository has the empty tree"


def test_another_project_is_not_looked_at(proj, tmp_path):
    proj.give(put("a.txt", "2\n"), "change a")
    other = tmp_path / "other"
    other.mkdir()
    proj.git("init", "-q", cwd=other)
    (other / "a.txt").write_text("x")
    out = show(proj, "a.txt", cwd=other)
    assert not out["jobs"] and "not_checked" not in out
