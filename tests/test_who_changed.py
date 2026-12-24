"""`ccx show FILE`: which jobs changed this file, and a "maybe" where somebody else can have done it. Real git, the real
command line, a fake sub-agent (which always says that it changed a.py), temp folders with a space and Chinese in the name."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import whochanged as who  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import home  # noqa: E402,F401

HERE = ("run", "--to", "codex", "--mode", "write", "--no-escalate", "--review", "off")


def put(name, text):
    return f"open({name!r}, 'w', encoding='utf-8').write({text!r})\n"


def git(*args):
    return f"import subprocess; subprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@x', *{list(args)!r}], check=True)\n"


def show(p, name, cwd=None):
    r = subprocess.run([sys.executable, str(Path(who.__file__).parents[1] / "ccx.py"), "show", str(name)], cwd=cwd or p.work,
                       env=p.env, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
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
    for run in (one, two, three):               # as before ccx kept copies: by the undo record of the run before it
        (proj.runs / run / "events.jsonl").unlink()
    assert runs(show(proj, "a.txt")) == [([three, one], True)]
    assert runs(show(proj, "b.txt")) == [([two], True)]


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


def test_a_folder_without_git(home):
    run = home.run_it("open('a.py','w').write('changed'); open('sub/new 新.txt','w').write('n')")[0]["run_id"]
    for name in ("a.py", "sub/new 新.txt"):
        out = show(home, name)
        assert runs(out) == [([run], False)] and out["file"] == name and out["project"] == str(home.work.resolve()), out
    assert not show(home, "sub/中文 名.txt")["jobs"] and "git log" not in show(home, "a.py")["note"]
    assert runs(show(home, "new 新.txt", cwd=home.work / "sub")) == [([run], False)]


def test_names(proj):
    (proj.work / "深 层").mkdir()
    proj.commit({"深 层/[a]*.txt": "1\n"})
    run = proj.give("import shutil; shutil.rmtree('深 层')", "clear up")["run_id"]
    assert runs(show(proj, "深 层/[a]*.txt")) == [([run], True)]
    assert runs(show(proj, "[a]*.txt", cwd=proj.work / "深 层")) == [([run], True)]
    shutil.rmtree(proj.work / "深 层")
    assert runs(show(proj, "深 层/[a]*.txt")) == [([run], True)], "the file and its folder are gone"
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
    assert "ignores this file" in show(proj, ".ccx/x")["note"]


def test_another_project_is_not_looked_at(proj, tmp_path):
    proj.give(put("a.txt", "2\n"), "change a")
    other = tmp_path / "other"
    other.mkdir()
    proj.git("init", "-q", cwd=other)
    (other / "a.txt").write_text("x")
    out = show(proj, "a.txt", cwd=other)
    assert not out["jobs"] and "not_checked" not in out
