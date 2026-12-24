"""`ccx undo` of a run whose work is in the project already: it does not say that it was taken back, touches nothing, and says
where the work is, with the command that takes it out. Real git, the real command line, a fake sub-agent."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import queue as wq, ui  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import everything  # noqa: E402

DO = "open('a.txt','w').write('two\\n'); open('new.txt','w').write('n')"


def undo(proj, run, *args):
    r = proj.ccx("undo", run, *args)
    return r.returncode, json.loads(r.stdout)


def refused(proj, run, *args):
    """An --apply that must change nothing: not the project, the copy or the run's records -> what it says."""
    def now():
        cwd = Path(json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["cwd"])
        return (proj.state(), everything(cwd) if cwd.is_dir() else None,
                {f.name: f.read_bytes() for f in (proj.runs / run).iterdir() if f.is_file()})
    before = now()
    code, look = undo(proj, run)
    assert code == 0 and "refused" not in look and look["in_project"], look
    code, out = undo(proj, run, "--apply", *args)
    assert (code, out["applied"]) == (2, False) and out["in_project"] in out["refused"], out
    assert now() == before and not (proj.runs / run / "undone.json").exists()
    return out


def test_put_in_and_then_undone(proj):  # noqa: F811
    proj.git("config", "user.name", "t"), proj.git("config", "user.email", "t@t")
    at = everything(proj.work)
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    merge = proj.git("rev-parse", "HEAD")
    out = refused(proj, run, "--wrong")
    assert (out["into"], out["merge"]) == ("work", merge) and f"ccx verify {run} --ok 0" in out["next"]
    assert "verdict" not in out and json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["verdict"]["ok"] is True
    with pytest.raises(LookupError, match="put into work"):
        ui.undo_preview(Paths(proj.hub), run)
    line = next(x for x in out["take_out"].splitlines() if x.startswith("git ") and " revert " in x)   # what it gives to paste does it
    r = subprocess.run(line, shell=True, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert {k: v for k, v in everything(proj.work).items() if not k.startswith(".git")} == {
        k: v for k, v in at.items() if not k.startswith(".git")}
    out = refused(proj, run)
    assert "not there any more" in out["in_project"] and "take_out" not in out


def test_the_merge_was_reset_away(proj):  # noqa: F811
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    proj.git("reset", "-q", "--hard", "HEAD^1")
    out = refused(proj, run)
    assert "does not have this merge any more" in out["in_project"] and "take_out" not in out


def test_a_later_run_took_it_along(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    proj.accept(two)
    three = proj.give("open('c.txt','w').write('c')", "and c", after=two)
    out = refused(proj, one)
    assert f"with run {two}" in out["in_project"] and f"the work of run {two} too" in out["in_project"] and out["take_out"]
    code, out = undo(proj, three["run_id"], "--apply")                     # not in the project: taken back as ever
    assert code == 0 and out["applied"] and not (Path(three["cwd"]) / "c.txt").exists(), out
    assert (Path(three["cwd"]) / "b.txt").exists() and (proj.work / "b.txt").exists()


def test_taken_back_before_a_later_run_was_put_in(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    assert undo(proj, one, "--apply")[1]["applied"]
    two = proj.give("open('b.txt','w').write('b')", "b instead", after=one)["run_id"]
    proj.accept(two)
    assert "in_project" not in undo(proj, one)[1] and "in_project" in undo(proj, two)[1]


@pytest.mark.parametrize("how", ["merge", "squash", "changed since", "copy gone"])
def test_merged_by_hand(proj, how):  # noqa: F811
    rec = proj.give(DO, "change a")
    proj.git("add", "a.txt", "new.txt", cwd=rec["cwd"])
    proj.git("commit", "-qm", "theirs", cwd=rec["cwd"])
    proj.git("merge", "-q", *(["--squash"] if how == "squash" else ["--no-ff"]), f"ccx/{rec['run_id']}")
    if how == "squash":
        proj.git("commit", "-qm", "squashed")
    if how != "merge":
        proj.commit({"mine.txt": "x"} if how == "squash" else {"a.txt": "three\n"})
    if how == "copy gone":
        shutil.rmtree(rec["cwd"])
    out = refused(proj, rec["run_id"])
    assert "has the changes of run" in out["in_project"] and "log --graph" in out["in_project"] and "take_out" not in out


@pytest.mark.parametrize("bad", ["merge.json", "events.jsonl", "both"])
def test_a_record_of_it_is_lost(proj, bad):  # noqa: F811
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    proj.commit({"a.txt": "three\n", "new.txt": "m"})
    for name in ("merge.json", "events.jsonl") if bad == "both" else (bad,):
        (proj.runs / run / name).unlink()
    out = refused(proj, run)
    assert ("take_out" in out) == (bad != "both"), out
    assert next(iter(proj.items().values()))["merged"]
    (proj.runs / run / "merge.json").write_text("{", encoding="utf-8")
    refused(proj, run)


def test_not_in_the_project_is_undone_as_ever(proj):  # noqa: F811
    rec = proj.give(DO, "change a")
    proj.commit({"mine.txt": "x"})
    proj.git("merge", "-q", "work", cwd=rec["cwd"])                 # the copy took in what the project had since
    code, out = undo(proj, rec["run_id"], "--apply")
    assert code == 0 and out["applied"] and "in_project" not in out, out
    rec, r = proj.run_it(DO, "run", "--to", "codex", "--mode", "write", "--no-escalate", "--review", "off", "in the project itself")
    assert rec and rec["ok"] and (proj.work / "new.txt").exists(), r.stdout + r.stderr
    proj.commit({"mine.txt": "y"})                                  # its work and theirs, in one commit
    assert undo(proj, rec["run_id"], "--apply")[1]["applied"] and (proj.work / "a.txt").read_text() == "one\n"


def test_an_accept_under_way(proj):  # noqa: F811
    from ccx.landing import landing
    run = proj.give(DO, "change a")["run_id"]
    with landing(Paths(proj.hub), proj.work, "an accept"):
        code, out = undo(proj, run, "--apply")
    assert code == 2 and out["busy"] and out["next"].startswith(f"`ccx undo {run} --apply` again"), out
    assert undo(proj, run, "--apply")[1]["applied"]


def now_of(proj, name):
    (job,) = json.loads(proj.ccx("show", str(proj.work / name)).stdout)["jobs"]
    return job["now"]


def test_show_file_when_a_record_of_the_job_is_damaged(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    proj.accept(two)
    (proj.runs / two / "run.json").write_text("{", encoding="utf-8")
    assert "was put into work" in now_of(proj, "a.txt")
    assert f"with run {two}" in refused(proj, one)["in_project"]
    for name in "merge.json", "events.jsonl":
        (proj.runs / two / name).unlink()
    wq.journal(proj.work).unlink(), wq._file(proj.work).unlink(missing_ok=True)
    assert "cannot tell whether" in (said := now_of(proj, "a.txt")) and two in said


def test_show_file_says_that_it_is_not_wanted(proj):  # noqa: F811
    run = proj.give(DO, "change a")["run_id"]
    assert "not put into the project by ccx" in now_of(proj, "a.txt")
    assert proj.ccx("verify", run, "--ok", "1").returncode == 0
    assert json.loads(proj.ccx("verify", run, "--dismiss").stdout)["left_out"]
    assert "not to be wanted" in now_of(proj, "a.txt")


def test_a_grant_and_a_sub_agent(proj):  # noqa: F811
    from ccx import grant_actions
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    before = proj.state()
    out, code = grant_actions._undo(Paths(proj.hub), "no-such-grant", {
        "kind": "undo", "project": "", "payload": {"run_id": run, "wrong": True, "piece": None}})
    assert code == 2 and "put into work" in out["refused"] and proj.state() == before       # before any grant is looked at
