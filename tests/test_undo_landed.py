"""`ccx undo` of a run whose work is in the project already: where it cannot take it out of there (test_undo_in_project.py has
that), it does not say that it was taken back, touches nothing, and says where the work is, with the commands that take it out. Real git, the real command line, a fake sub-agent."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import landed, queue as wq, ui  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.grants import content_hash  # noqa: E402
from test_accept_later_runs import queued  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import everything  # noqa: E402

DO = "open('a.txt','w').write('two\\n'); open('new.txt','w').write('n')"


def undo(proj, run, *args):
    r = proj.ccx("undo", run, *args)
    return r.returncode, json.loads(r.stdout)


def held(proj, branch="work"):
    """The branch is protected: `ccx undo` takes nothing out of it, and gives the commands."""
    f = Paths(proj.hub).user_tiers
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'[autonomy]\nprotected = ["{branch}"]\n', encoding="utf-8")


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
    held(proj)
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
    assert "put into the project into work by" in proj.ccx("show", one, "--full").stdout
    three = proj.give("open('c.txt','w').write('c')", "and c", after=two)
    held(proj)
    out = refused(proj, one)
    assert f"with run {two}" in out["in_project"] and f"with the work of {two} (" in out["in_project"] and out["take_out"]
    code, out = undo(proj, three["run_id"], "--apply")                     # not in the project: taken back as ever
    assert code == 0 and out["applied"] and not (Path(three["cwd"]) / "c.txt").exists(), out
    assert (Path(three["cwd"]) / "b.txt").exists() and (proj.work / "b.txt").exists()


def test_taken_back_before_a_later_run_was_put_in(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    assert undo(proj, one, "--apply")[1]["applied"]
    two = proj.give("open('b.txt','w').write('b')", "b instead", after=one)["run_id"]
    proj.accept(two)
    assert "in_project" not in undo(proj, one)[1] and "in_project" in undo(proj, two)[1]


@pytest.mark.parametrize("how, left", [("merge", ["a.txt", "new.txt"]), ("squash", ["a.txt", "new.txt"]), ("changed since", ["new.txt"]),
                                       ("copied", ["a.txt"]), ("not committed", ["a.txt", "new.txt"]), ("reverted", None), ("no end", None)])
def test_put_in_by_hand(proj, how, left):  # noqa: F811
    """No record says it: the copy is put back, and the answer says that the project is not, and what it still has."""
    proj.git("config", "user.name", "t"), proj.git("config", "user.email", "t@t")
    rec = proj.give(DO, "change a")
    run, copy = rec["run_id"], Path(rec["cwd"])
    if how == "copied":
        proj.commit({"a.txt": "two\n"})
    elif how == "not committed":
        [shutil.copy(copy / x, proj.work / x) for x in ("a.txt", "new.txt")]
    else:
        proj.git("add", "a.txt", "new.txt", cwd=copy), proj.git("commit", "-qm", "theirs", cwd=copy)
        proj.git("merge", "-q", "--squash" if how == "squash" else "--no-ff", f"ccx/{run}")
    if how == "squash":
        proj.git("commit", "-qm", "squashed")
    if how == "changed since":
        proj.commit({"a.txt": "three\n"})
    if how == "reverted":
        proj.git("revert", "--no-edit", "-m", "1", "HEAD")
    if how == "no end":
        f = proj.runs / run / "undo.json"
        f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k not in ("after", "end_blobs")}))
    before = proj.state()
    if how in ("copied", "not committed"):              # the page says the same, and so does a grant
        said = ui.undo_preview(Paths(proj.hub), run)
        assert "only_its_copy" in said and all(x in said.get("still_in_project_note", "") for x in left or ())
        page = ui.undo_preview(Paths(proj.hub), run, full=True)
        assert content_hash({}, page) == content_hash({}, landed.preview(Paths(proj.hub), run, wrong=False))
    for args in ((), ("--apply",)):
        code, out = undo(proj, run, *args)
        assert code == 0 and "in_project" not in out and str(copy.name) in out["only_its_copy"], out
        assert out.get("still_in_project") == left and ("they stay" in out.get("still_in_project_note", "")) == bool(left)
    assert (out["applied"] or how == "no end") and proj.state() == before, out
    assert how == "no end" or "taken back in its own copy" in now_of(proj, "a.txt")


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


def now_of(proj, name, run=None):
    (job,) = [x for x in json.loads(proj.ccx("show", str(proj.work / name)).stdout)["jobs"] if not run or run in x["runs"]]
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


def test_what_the_merge_brought_besides_is_named(proj):  # noqa: F811
    rec = proj.give(DO, "change a")
    one = rec["run_id"]
    proj.commit({"a.txt": "two and a half\n"}, cwd=rec["cwd"])                          # the lead's own, in the copy
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    proj.accept(two)
    held(proj)
    out = refused(proj, two)
    assert f"with the work of {one}" in out["in_project"] and "2 commit(s)" in out["in_project"], out


def test_the_whole_chain_is_compared_with_the_project(proj):  # noqa: F811
    one = proj.give(DO, "change a")
    proj.give("open('a.txt','w').write('three\\n'); open('b.txt','w').write('b')", "and more", after=one["run_id"])
    for x in ("a.txt", "b.txt", "new.txt"):
        shutil.copy(Path(one["cwd"]) / x, proj.work / x)
    out = undo(proj, one["run_id"], "--apply")[1]
    assert out["applied"] and out["still_in_project"] == ["a.txt", "b.txt", "new.txt"], out


def test_more_files_than_are_named(proj):  # noqa: F811
    rec = proj.give("[open(f'f{i}.txt','w').write('x') for i in range(25)]", "many")
    for i in range(25):
        shutil.copy(Path(rec["cwd"]) / f"f{i}.txt", proj.work)
    out = undo(proj, rec["run_id"])[1]
    assert len(out["still_in_project"]) == 20 and out["still_in_project_note"].endswith("and 5 more")


@pytest.mark.parametrize("undone", [False, True])
def test_a_piece_done_again_and_put_in(proj, undone):  # noqa: F811
    """The merge is written down with the first run of the piece."""
    one = queued(proj)["run_id"]
    assert proj.ccx("verify", one, "--ok", "0").returncode == 0
    if undone:
        assert undo(proj, one, "--apply")[1]["applied"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    assert proj.ccx("verify", two, "--ok", "1").returncode == 0
    proj.accept("q1")
    assert not (proj.runs / two / "merge.json").exists() and (proj.work / "b.txt").exists()
    held(proj)
    assert refused(proj, two)["merge"] == proj.git("rev-parse", "HEAD")
    if undone:
        assert "taken back" in now_of(proj, "a.txt", one) and "in_project" not in undo(proj, one)[1]
    else:
        assert "was put into work" in now_of(proj, "a.txt", one) and refused(proj, one)["take_out"]


def test_what_only_puts_back_is_not_in_the_project(proj):  # noqa: F811
    rec = proj.give("open('a.txt','w').write('two\\n')", "change a")
    (Path(rec["cwd"]) / "mine.txt").write_text("the lead's")                            # breaks the chain
    two = proj.give("open('a.txt','w').write('one\\n'); open('c.txt','w').write('c')", "not a, c", after=rec["run_id"])["run_id"]
    code, out = undo(proj, two, "--apply")
    assert code == 0 and out["applied"] and not (Path(rec["cwd"]) / "c.txt").exists(), out


@pytest.mark.parametrize("who", ["the run", "nobody"])
def test_puts_back_what_was_committed_in_the_copy(proj, who):  # noqa: F811
    rec = proj.give("open('a.txt','w').write('two\\n')", "change a")
    proj.git("commit", "-qam", "theirs", cwd=rec["cwd"])
    commit = "; import subprocess as s; s.run(['git','-c','user.name=t','-c','user.email=t@t','commit','-qam','back'])" if who == "the run" else ""
    two = proj.give("open('a.txt','w').write('one\\n')" + commit, "not a", after=rec["run_id"])["run_id"]
    assert not {"in_project", "still_in_project"} & set(undo(proj, two)[1])               # the project had a.txt like that all along
    code, out = undo(proj, two, "--apply")
    assert code == 0 and out["applied"] and "still_in_project" not in out, out


@pytest.mark.parametrize("end", [True, False])
def test_the_copy_took_in_a_commit_that_shares_a_file_with_it(proj, end):  # noqa: F811
    rec = proj.give(DO, "change a")
    proj.commit({"new.txt": "n", "mine.txt": "x"})                                      # one of its two files is like that there
    (Path(rec["cwd"]) / "new.txt").unlink()
    proj.git("merge", "-q", "work", cwd=rec["cwd"])                                      # a fast-forward: the project's own commit
    if not end:
        f = proj.runs / rec["run_id"] / "undo.json"
        f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k not in ("after", "end_blobs")}))
    out = undo(proj, rec["run_id"])[1]
    assert "in_project" not in out and out.get("still_in_project") == (["new.txt"] if end else None), out


@pytest.mark.skipif(sys.platform == "win32", reason="no executable bit there")
def test_only_the_mode_of_a_file(proj):  # noqa: F811
    run = proj.give("import os; os.chmod('a.txt', 0o755)", "make a executable")["run_id"]
    assert not {"in_project", "still_in_project"} & set(undo(proj, run)[1])
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"], out


def test_an_earlier_run_that_it_takes_back_too_was_put_in(proj):  # noqa: F811
    commit = "; import subprocess as s; s.run(['git','add','-A']); s.run(['git','-c','user.name=t','-c','user.email=t@t','commit','-qm','a'])"
    one = proj.give(DO + commit, "change a and commit")["run_id"]
    proj.accept(one)
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    held(proj)
    said = refused(proj, two)["in_project"]
    assert f"the work of run {one}, which an undo of run {two} takes back too, was put into work" in said


def test_a_later_run_that_only_its_merge_record_tells_of(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('a.txt','w').write('three\\n')", "a again", after=one)["run_id"]
    proj.accept(two)
    for name in ("run.json", "undo.json"):
        (proj.runs / two / name).write_text("{", encoding="utf-8")
    assert f"with run {two}" in undo(proj, one)[1]["in_project"]


def test_took_over_what_the_project_had_since(proj):  # noqa: F811
    import os
    was = dict(os.environ, GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")
    rec = proj.give("open('z.txt','w').write('z')", "z")
    proj.commit({"mine.txt": "x"})
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--amend", "--no-edit"], cwd=proj.work, env=was, check=True)
    two = proj.give("import subprocess as s; s.run(['git','merge','-q','work']); " + DO, "merge, then a", after=rec["run_id"])["run_id"]
    code, out = undo(proj, two, "--apply")
    assert code == 0 and out["applied"], out


def test_a_receipt_without_a_snapshot_cannot_take_out_an_unprotected_merge(proj):  # noqa: F811
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    (proj.runs / run / "undo.json").unlink()
    out = refused(proj, run)
    assert "snapshot" in out["in_project"] and "take_out" not in out
    (proj.runs / run / "events.jsonl").unlink()
    (proj.runs / run / "merge.json").write_text("{", encoding="utf-8")
    out = refused(proj, run)
    assert "Cannot verify" in out["in_project"] and "take_out" not in out


def test_its_own_snapshot_is_lost(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    proj.accept(two)
    (proj.runs / two / "undo.json").write_text("{", encoding="utf-8")
    assert "was put into work" in now_of(proj, "a.txt")
    held(proj)
    refused(proj, one), refused(proj, two)


def test_taken_back_and_done_again(proj):  # noqa: F811
    rec = proj.give(DO, "change a")
    one = rec["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    assert undo(proj, two, "--apply")[1]["applied"]                                     # both: one chain
    three = proj.give("open('c.txt','w').write('c')", "c instead", after=two)["run_id"]
    proj.accept(three)
    assert "in_project" not in undo(proj, one)[1] and "taken back" in now_of(proj, "a.txt")


def test_a_later_run_that_was_only_a_try(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "a try", after=one)["run_id"]
    assert json.loads(proj.ccx("verify", two, "--dismiss").stdout)["dismissed"]
    assert "not put into the project by ccx" in now_of(proj, "a.txt") and "not to be wanted" in now_of(proj, "b.txt")


def test_an_accept_that_could_not_take_its_merge_back(proj):  # noqa: F811
    run = proj.give(DO, "change a")["run_id"]
    proj.accept(run)
    head = proj.git("rev-parse", "HEAD")
    (proj.runs / run / "merge.json").unlink()
    f = proj.runs / run / "events.jsonl"
    f.write_text(f.read_text(encoding="utf-8").replace('"result":"merged"', '"result":"rollback_failed"').replace(
        '"result": "merged"', '"result": "rollback_failed"'), encoding="utf-8")
    wq.journal(proj.work).unlink(), wq._file(proj.work).unlink(missing_ok=True)
    assert head and "could not take it back" in refused(proj, run)["in_project"]
