"""`ccx q accept <run id>`: a run nobody queued goes into the project the way a piece does, and says no without writing
anything. Real git, the real command line, a fake sub-agent, temp folders (one with a space and Chinese in its name)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import queue as wq  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_lock_1212 import gated_check, wait_for  # noqa: E402
from test_folders_no_git import AGENT, Home  # noqa: E402


class Project(Home):
    def git(self, *args, cwd=None):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd or self.work,
                           capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout.strip()

    def commit(self, files, cwd=None):
        for name, text in files.items():
            (Path(cwd or self.work) / name).write_text(text, encoding="utf-8")
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-qm", "mine", "--allow-empty", cwd=cwd)

    def give(self, do, task, *args, after=None):
        """A write run in a worktree of its own, or one that goes on from `after` -> its record."""
        cmd = ("resume", after) if after else ("run", "--to", "codex", "--mode", "write", "--worktree", "--no-escalate")
        rec, r = self.run_it(do, *cmd, "--review", "off", *args, task)
        assert rec and rec["ok"], r.stdout + r.stderr
        return json.loads((self.runs / rec["run_id"] / "run.json").read_text(encoding="utf-8"))

    def accept(self, *args, code=0):
        r = self.ccx("q", "accept", *args)
        assert code is None or r.returncode == code, r.stdout + r.stderr
        return json.loads(r.stdout)

    def state(self):
        """What an accept could change in the project."""
        return (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.rows(),
                {f.name: f.read_bytes() for f in self.work.iterdir() if f.is_file()})

    def rows(self):
        f = wq._file(self.work)
        return f.read_bytes() if f.exists() else b""

    def items(self):
        return wq.load(self.work)["items"]


@pytest.fixture
def proj(tmp_path):
    e = Project()
    e.setUp()
    e.work = e.work.parent / "项目 a"
    e.work.mkdir()
    e.called, e.agent = tmp_path / "called", tmp_path / "agent.py"
    e.agent.write_text(AGENT, encoding="utf-8")
    e.git("init", "-q", "-b", "work")
    e.git("config", "maintenance.auto", "false")        # left running after a commit it makes and removes files in .git while a
    e.git("config", "gc.auto", "0")                     # test reads the whole folder (git 2.56, #2032)
    e.commit({"a.txt": "one\n", ".gitignore": ".ccx/\n"})
    yield e
    e.tearDown()


def test_a_run_that_goes_on_after_it_landed_has_a_row_of_its_own(proj):
    """#2322: what is asked for is the run that went on; the row of the first one stays done."""
    from ccx import ui
    first = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    row = proj.accept(first)["accepted"][0]["id"]
    new = proj.give("open('a.txt','w').write('three\\n')", "more", after=first)["run_id"]
    assert "newer_run" not in wq.judged(Paths(proj.hub), wq.load(proj.work))["items"][row]
    tasks = [t for pr in ui.collect(Paths(proj.hub), quota_wait=False)["projects"] for t in pr["tasks"]]
    assert [pc["status"] for t in tasks for pc in t["pieces"] if pc.get("qid") == row] == ["done"]
    assert proj.accept(new)["accepted"] and (proj.work / "a.txt").read_text(encoding="utf-8") == "three\n"


def test_a_run_nobody_queued_lands(proj):
    run = proj.give("open('a.txt','w').write('two\\n'); open('new.txt','w').write('n')", "change a")["run_id"]
    before = proj.state()
    look = proj.accept(run, "--dry-run")
    assert [s["run"] for s in look["plan"]] == [run] and proj.state() == before, "a look writes nothing"
    out = proj.accept(run)
    assert out["accepted"][0]["run"] == run and out["into"] == "work", out
    assert (proj.work / "a.txt").read_text() == "two\n" and (proj.work / "new.txt").exists()
    (row,) = proj.items().values()
    assert row["run"] == run and row["merged"] == proj.git("rev-parse", "HEAD") and row["verdict"] is True
    assert proj.accept(run, code=2)["refused"][0]["why"].startswith("already accepted")
    assert len(proj.items()) == 1


def test_a_conflict_leaves_the_project_and_can_be_settled(proj):
    rec = proj.give("open('a.txt','w').write('theirs\\n')", "change a")
    run, wt = rec["run_id"], rec["cwd"]
    proj.commit({"a.txt": "mine\n"})
    files = proj.state()[3], proj.git("rev-parse", "HEAD")
    out = proj.accept(run, code=2)
    assert out["conflict"][0]["conflicts"] == ["a.txt"], out
    assert (proj.state()[3], proj.git("rev-parse", "HEAD")) == files and proj.git("status", "--porcelain") == ""
    assert run in proj.ccx("q", "ls").stdout or "q accept q1" in proj.ccx("q", "ls").stdout
    subprocess.run(["git", "merge", "-q", "work"], cwd=wt, capture_output=True)
    proj.commit({"a.txt": "mine and theirs\n"}, cwd=wt)
    assert proj.accept(run)["accepted"]
    assert (proj.work / "a.txt").read_text() == "mine and theirs\n" and len(proj.items()) == 1


def test_what_is_not_committed_and_a_file_of_the_same_name_are_the_persons(proj):
    run = proj.give("open('a.txt','w').write('two\\n'); open('new.txt','w').write('theirs')", "change a")["run_id"]
    (proj.work / "a.txt").write_text("not committed\n")
    before = proj.state()
    assert "uncommitted" in proj.accept(run, code=2)["refused"][0]["why"] and proj.state() == before
    proj.git("checkout", "-q", "a.txt")
    (proj.work / "new.txt").write_text("mine")
    proj.accept(run, code=2)
    assert (proj.work / "new.txt").read_text() == "mine" and (proj.work / "a.txt").read_text() == "one\n"
    (proj.work / "new.txt").unlink()
    assert proj.accept(run)["accepted"]


def test_the_runs_own_check_runs_on_the_merged_code(proj):
    check = f'"{sys.executable}" -c "import os,sys; sys.exit(os.path.exists(\'bad.txt\'))"'
    run = proj.give("open('a.txt','w').write('two\\n')", "change a", "--check", check)["run_id"]
    proj.commit({"bad.txt": "x"})
    head = proj.git("rev-parse", "HEAD")
    out = proj.accept(run, code=2)
    assert out["rolled_back"] and proj.git("rev-parse", "HEAD") == head and (proj.work / "a.txt").read_text() == "one\n"
    (row,) = proj.items().values()
    assert "check" not in row, "the project's own file does not say which command runs"
    proj.git("rm", "-q", "bad.txt"), proj.git("commit", "-qm", "gone")
    assert proj.accept(run)["accepted"][0]["check"]["passed"]


def test_one_worktree_is_one_row(proj):
    a = proj.give("open('a.txt','w').write('two\\n')", "change a")
    proj.commit({"a.txt": "mine\n"})
    proj.accept(a["run_id"], code=2)
    subprocess.run(["git", "merge", "-q", "work"], cwd=a["cwd"], capture_output=True)
    proj.commit({"a.txt": "both\n"}, cwd=a["cwd"])
    b = proj.give("open('b.txt','w').write('b')", "and b", after=a["run_id"])
    assert b["cwd"] == a["cwd"]
    before = proj.state()
    for asked in (a["run_id"], "q1", "--all-ready"):       # the later run is in the same files, and nobody looked at it
        said = proj.ccx("q", "accept", asked)
        assert proj.state() == before, said.stdout
        assert asked == "--all-ready" or b["run_id"] in said.stdout, said.stdout
    out = proj.accept(b["run_id"])
    assert out["accepted"][0]["run"] == b["run_id"]
    assert (proj.work / "b.txt").exists() and (proj.work / "a.txt").read_text() == "both\n"
    assert [i["run"] for i in proj.items().values()] == [b["run_id"]]


def test_a_no_after_a_yes_counts(proj):
    run = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    proj.commit({"a.txt": "mine\n"})
    proj.accept(run, code=2)
    assert proj.ccx("verify", run, "--ok", "1").returncode == 0
    assert proj.ccx("verify", run, "--ok", "0", "--reason", "wrong").returncode == 0
    proj.git("revert", "--no-edit", "HEAD")
    proj.accept("--all-ready", code=2)
    assert (proj.work / "a.txt").read_text() == "one\n"
    assert "rejected" in proj.accept(run, code=2)["refused"][0]["why"]


def test_the_project_it_was_given_from(proj):
    other = proj.work.parent / "linked"
    proj.git("worktree", "add", "-q", "-b", "side", str(other))
    run = proj.give("open('a.txt','w').write('two\\n')", "change a", "--cwd", str(other))["run_id"]
    before = proj.state()
    why = proj.accept(run, code=2)["refused"][0]["why"]
    assert os.path.realpath(other) in why and proj.state() == before
    out = proj.accept(run, "--cwd", str(other))
    assert out["into"] == "side" and (other / "a.txt").read_text() == "two\n" and proj.state() == before


@pytest.fixture
def somebody():
    """The id of a process that is alive and did not start this ccx: a run of this test's own process would be the one that
    the command comes from (ccx/onlyperson.py)."""
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    yield p.pid
    p.communicate(b"\n", timeout=20)


@pytest.mark.parametrize("kind", ["read", "in place", "unknown", "running"])
def test_what_is_nothing_to_land_leaves_no_row(proj, somebody, kind):
    if kind == "read":
        run = proj.run_it("", "run", "--to", "codex", "--mode", "read", "--review", "off", "look")[0]["run_id"]
    elif kind == "in place":
        run = proj.run_it("open('b.txt','w').write('b')", "run", "--to", "codex", "--mode", "write", "--review", "off", "b")[0]["run_id"]
        proj.git("add", "-A"), proj.git("commit", "-qm", "b")
    elif kind == "running":
        rec = proj.give("open('a.txt','w').write('two\\n')", "change a")
        run = rec["run_id"]
        (proj.runs / run / "run.json").write_text(json.dumps(
            {**rec, "state": "running", "ccx_pid": somebody, "ccx_start": None, "ok": None}), encoding="utf-8")
    else:
        run = "20200101-000000-abcd"
    before = proj.state()
    said = proj.accept(run, code=2)["refused"]
    assert isinstance(said, list) and said, kind
    assert proj.state() == before


def test_a_run_at_work_in_the_copy_or_in_the_project_stops_it(proj, somebody):
    rec = proj.give("open('a.txt','w').write('two\\n')", "change a")
    for where in (rec["cwd"], str(proj.work)):
        d = proj.runs / "20991231-000000-beef"
        d.mkdir(exist_ok=True)
        from ccx.runners import proc_start
        (d / "run.json").write_text(json.dumps({"run_id": d.name, "state": "running", "mode": "write", "cwd": where,
                                                "ccx_pid": somebody, "ccx_start": proc_start(somebody)}), encoding="utf-8")
        before = proj.state()
        assert d.name in json.dumps(proj.accept(rec["run_id"], code=2)["refused"]) and proj.state() == before


def test_two_versions_of_one_task_judged_right_do_not_land_by_themselves(proj):
    runs = [proj.give(f"open('a.txt','w').write('{i}\\n')", f"change a, version {i}")["run_id"] for i in (1, 2)]
    for run in runs:
        proj.ccx("verify", run, "--ok", "1")
    assert (proj.work / "a.txt").read_text() == "one\n" and not proj.rows()
    assert proj.accept(runs[1])["accepted"] and (proj.work / "a.txt").read_text() == "2\n"
    assert proj.accept(runs[0], code=2)["conflict"]


def test_three_jobs_and_an_edit_of_the_persons_own_lose_nothing(proj):
    one = proj.give("open('one.txt','w').write('1')", "first job")["run_id"]
    proj.commit({"a.txt": "mine\n"})
    two = proj.give("open('two.txt','w').write('2')", "second job")["run_id"]
    three = proj.give("open('three.txt','w').write('3')", "third job")["run_id"]
    assert [x["run"] for x in proj.accept(one, two, three)["accepted"]] == [one, two, three]
    assert (proj.work / "a.txt").read_text() == "mine\n"
    assert all((proj.work / f"{n}.txt").exists() for n in ("one", "two", "three"))


def test_a_key_file_is_named_and_stays_out(proj):
    run = proj.give("open('a.txt','w').write('2'); open('.env','w').write('TOKEN=x')", "change a")["run_id"]
    out = proj.accept(run)
    assert ".env" in json.dumps(out["accepted"]) and not (proj.work / ".env").exists()


def test_with_a_queue_beside_it_the_other_pieces_are_as_they_were(proj):
    assert proj.ccx("q", "add", "something else", "--brief", "do something else").returncode == 0
    proj.ccx("q", "budget", "5")
    run = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    assert proj.accept(run)["accepted"]
    q = wq.load(proj.work)
    assert [i["status"] for i in q["items"].values()] == ["todo", "done"]
    assert wq.spent(q) == 0 and wq.cost_open(q) == 0 and [i["id"] for i in wq.ready(q)] == ["q1"]


def test_the_queue_cannot_be_written(proj):
    run = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    wq._file(proj.work).parent.mkdir(parents=True, exist_ok=True)
    wq._file(proj.work).mkdir()
    r = proj.ccx("q", "accept", run)
    assert r.returncode and (proj.work / "a.txt").read_text() == "one\n", r.stdout


def held(e, run):
    """`ccx q accept <run>` in its own process, inside the joint check -> (process, the file that lets the check end)."""
    gate, check = gated_check(e.work.parent, 0, "a")
    p = subprocess.Popen([sys.executable, str(e.ccx_entrypoint), "q", "accept", run, "--check", check], cwd=e.work, env=e.env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    assert wait_for(lambda: Path(f"{gate}.held").exists() or p.poll() is not None)
    assert p.poll() is None, p.communicate()
    return p, gate


def test_cut_off_in_the_middle_it_goes_on_from_there(proj):
    run = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    p, gate = held(proj, run)
    p.kill()                                               # the process this test started
    p.communicate(timeout=60)
    gate.write_text("go")
    merge = proj.git("rev-parse", "HEAD")
    ok = f'"{sys.executable}" -c "pass"'
    assert wait_for(lambda: "busy" not in proj.ccx("q", "accept", run, "--check", ok).stdout)
    (row,) = proj.items().values()
    assert row["merged"] == merge == proj.git("rev-parse", "HEAD") and row["run"] == run


def test_a_queue_at_work_meanwhile_does_not_start_it_again(proj):
    proj.ccx("q", "budget", "5")
    run = proj.give("open('a.txt','w').write('two\\n')", "change a")["run_id"]
    before = len(list(proj.runs.iterdir()))
    p, gate = held(proj, run)
    try:
        r = proj.ccx("q", "run", "--once")
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        gate.write_text("go")
        out = p.communicate(timeout=60)[0]
    assert json.loads(out)["accepted"], out
    q = wq.load(proj.work)
    assert len(q["items"]) == 1 and wq.spent(q) == 0 and len(list(proj.runs.iterdir())) == before


def test_what_was_changed_in_the_copy_after_the_run_is_named(proj):
    """It comes in: it may have been put right by hand."""
    rec = proj.give("open('a.txt','w').write('two\n'); open('new.txt','w').write('n')".replace("\n", "\\n"), "change a")
    rec = proj.give("open('b.txt','w').write('b')", "and b", after=rec["run_id"])                      # it is the last round there that counts
    run, wt = rec["run_id"], Path(rec["cwd"])
    assert "changed_after" not in proj.accept(run, "--dry-run")["plan"][0]
    (wt / "new.txt").write_text("N")
    assert "new.txt" in proj.accept(run, "--dry-run")["plan"][0]["changed_after"]
    out = proj.accept(run)
    assert "new.txt" in out["accepted"][0]["changed_after"] and (proj.work / "new.txt").read_text() == "N", out
