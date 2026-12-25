"""Several runs of one work, an older version of a queue's piece, and work merged by hand: `ccx q accept` takes the run it
was given or says why not, and what was judged right stays in every list until it is in. Real git, a fake sub-agent."""
import json
import os
import re
import subprocess

import pytest

from test_accept_run import proj  # noqa: F401 (the fixture)
from test_accept_told import TWO, page, verify, waits

from ccx import needsyou, queue as wq
from ccx.config import Paths

B = "open('b.txt','w').write('b')"


def listed(e, run):
    """Does this run still wait, as the page, `ccx now` and the count at a session's start say? They must agree."""
    row = next((i for i, it in e.items().items() if it.get("run") == run), None)
    now = [x.split(" · next:")[0] for x in e.ccx("now").stdout.splitlines()]
    said = {"page": any(pc["act"] and pc["run_id"] == run for pc in page(e)),
            "now": any(f"run {run} " in x or row and f"queue {row} " in x for x in now),
            "count": run in needsyou.waiting_runs(Paths(e.hub))}
    assert len(set(said.values())) == 1, (said, now)
    return said["page"]


def why(out):
    return out["refused"][0]["why"]


def names(out, piece):
    """Does this answer name the piece? A word of its own: the folder in it may be tmpb5r024q1 (#2015)."""
    text = json.dumps(out, ensure_ascii=False).replace("\\n", "\n").replace("\\t", "\n")
    return re.search(rf"(?<![a-z0-9_]){piece}(?![a-z0-9_])", text) is not None


def queued(e):
    """A piece of the queue, done in a worktree -> its run's record."""
    for title in ("change a", "beside it"):                 # two that write at once each get a worktree
        assert e.ccx("q", "add", "--to", "codex", "--mode", "write", title).returncode == 0
    r = e.run_it(TWO, "q", "run", "--max", "2")[1]
    it = e.items()["q1"]
    assert it.get("run") and it.get("worktree"), r.stdout + r.stderr
    return json.loads((e.runs / it["run"] / "run.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("now", ["another run", "nothing yet"])
def test_an_older_version_of_a_piece_is_not_the_piece(proj, now):  # noqa: F811
    """The row q1 came to mean something else (done anew in a new worktree, or the queue begun anew)."""
    old = queued(proj)["run_id"]
    fields = {"run": None, "worktree": None, "status": "todo", "verdict": None}
    if now == "another run":
        new = proj.give(B, "do it anew")
        verify(proj, new["run_id"], "--ok", "1")
        fields = {"run": new["run_id"], "worktree": new["cwd"], "status": "done", "branch": f"ccx/{new['run_id']}"}
    wq.put(proj.work, lambda q: [{"ev": "update", "id": "q1", **fields}])
    before = proj.state()
    out = proj.accept(old, code=2)
    assert out["refused"][0]["id"] == old and "q1" in why(out) and (fields["run"] or "still to be done") in why(out)
    assert proj.state() == before
    if fields["run"]:
        assert proj.accept("q1")["accepted"][0]["run"] == fields["run"] and not (proj.work / "a.txt").read_text() == "two\n"


def test_the_run_of_a_piece_is_the_piece(proj):  # noqa: F811
    run = queued(proj)["run_id"]
    assert proj.accept(run)["accepted"][0] | {"check": None} and proj.items()["q1"]["merged"]
    assert (proj.work / "a.txt").read_text() == "two\n" and list(proj.items()) == ["q1", "q2"]


def test_before_there_is_a_row_the_run_is_called_by_its_id(proj):  # noqa: F811
    rec = proj.give(TWO, "change a")
    run = rec["run_id"]
    out = proj.accept(run, "--dry-run")
    assert out["next"] == f"ccx q accept {run}" and out["plan"][0]["id"] == run and not proj.items()
    proj.git("switch", "-q", "-c", "elsewhere", cwd=rec["cwd"])
    out = proj.accept(run, code=2)
    assert f"ccx verify {run} --ok 1" in why(out) and not names(out, "q1") and not proj.items()


def test_an_unjudged_run_dismissed_after_a_conflict_is_settled(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    proj.commit({"a.txt": "mine\n"})
    proj.accept(run, code=2)
    assert listed(proj, run)
    verify(proj, run, "--dismiss")
    assert not listed(proj, run)
    out = json.loads(proj.ccx("q", "accept", "--all-ready").stdout)
    assert not out.get("refused") and not out.get("left_unverified"), out


def go_on(e, after, do=B):
    rec, r = e.run_it(do, "resume", after, "--review", "off", "go on")
    assert rec, r.stdout + r.stderr
    return rec["run_id"]


@pytest.mark.parametrize("later", ["changed nothing", "taken back", "wrong, then taken back"])
def test_a_later_run_that_left_nothing_does_not_hold_a_good_one(proj, later):  # noqa: F811
    rec = proj.give(TWO, "change a")
    a = rec["run_id"]
    verify(proj, a, "--ok", "1")
    proj.commit({}, cwd=rec["cwd"])                         # so that `ccx undo` of the later run is about that run alone
    b = go_on(proj, a, "" if later == "changed nothing" else B)
    if later.startswith("wrong"):
        verify(proj, b, "--ok", "0", "--reason", "wrong")
        assert listed(proj, a)
        assert f"ccx undo {b} --apply" in why(proj.accept(a, code=2))
    if later != "changed nothing":
        assert proj.ccx("undo", b, "--apply").returncode == 0
    assert listed(proj, a)
    assert proj.accept(a)["accepted"][0]["run"] == a
    assert (proj.work / "a.txt").read_text() == "two\n" and not (proj.work / "b.txt").exists()
    assert not listed(proj, a)


def test_undo_of_the_later_run_takes_both_back(proj):  # noqa: F811
    """With nothing committed in between the two are one chain for `ccx undo`: nothing of the first is left to accept."""
    a = proj.give(TWO, "change a")["run_id"]
    verify(proj, a, "--ok", "1")
    b = go_on(proj, a)
    verify(proj, b, "--ok", "0", "--reason", "wrong")
    assert listed(proj, a)
    assert f"ccx resume {b}" in why(proj.accept(a, code=2)) and "--apply" not in why(proj.accept(a, code=2))
    assert proj.ccx("undo", b, "--apply").returncode == 0
    assert not listed(proj, a)
    before = proj.state()
    assert f"together with run {b}" in why(proj.accept(a, code=2)) and proj.state() == before
    c = go_on(proj, a, TWO)                                 # begun after that undo: work of its own
    assert proj.accept(c)["accepted"] and (proj.work / "a.txt").read_text() == "two\n"


def test_the_row_goes_back_to_the_run_before(proj):  # noqa: F811
    """The later run was tried first and had a conflict, so the row names it; then it was judged wrong and taken back."""
    rec = proj.give(TWO, "change a")
    a = rec["run_id"]
    verify(proj, a, "--ok", "1")
    proj.commit({}, cwd=rec["cwd"])
    b = go_on(proj, a, "open('c.txt','w').write('b')")
    proj.commit({"c.txt": "mine\n"})
    proj.accept(b, code=2)
    assert proj.items()["q1"]["run"] == b
    verify(proj, b, "--ok", "0", "--reason", "wrong")
    assert listed(proj, a)
    proj.git("revert", "--no-edit", "HEAD", cwd=rec["cwd"])         # accept had committed it there
    assert proj.ccx("undo", b, "--apply").returncode == 0
    assert listed(proj, a)
    assert proj.accept(a)["accepted"][0]["run"] == a and [i["run"] for i in proj.items().values()] == [a]
    assert (proj.work / "a.txt").read_text() == "two\n" and (proj.work / "c.txt").read_text() == "mine\n"


def test_a_resume_that_stopped_before_it_changed_anything(proj):  # noqa: F811
    """Nothing committed in between: what the resume says it changed is the whole chain's, the first run's work too."""
    a = proj.give(TWO + "\nopen('新 的.txt','w').write('n')", "change a")["run_id"]
    verify(proj, a, "--ok", "1")
    b = go_on(proj, a, "")
    assert listed(proj, a)
    verify(proj, b, "--ok", "0", "--reason", "wrong")
    assert listed(proj, a)
    assert proj.accept(a)["accepted"][0]["run"] == a and (proj.work / "a.txt").read_text() == "two\n"


@pytest.mark.parametrize("name", ["a.txt", "new.txt"])
@pytest.mark.parametrize("back", ["to an older run", "to the start"])
def test_a_later_run_that_put_files_back_did_change_something(proj, name, back):  # noqa: F811
    def put(text):
        return f"open('{name}','w').write('{text}\\n')"
    if back == "to an older run":
        one = proj.give(put("two"), "change it")["run_id"]
        good = go_on(proj, one, put("three"))
        verify(proj, good, "--ok", "1")
        last = go_on(proj, one, put("two"))                 # from the first run again: its files are the first one's
    else:
        good = proj.give(put("two"), "change it")["run_id"]
        verify(proj, good, "--ok", "1")
        last = go_on(proj, good, put("one") if name == "a.txt" else "os.remove('new.txt')")
    before = proj.state()
    assert last in why(proj.accept(good, code=2)) and proj.state() == before
    verify(proj, last, "--ok", "0", "--reason", "wrong")
    assert last in why(proj.accept(good, code=2)) and proj.state() == before


@pytest.mark.skipif(os.name != "posix", reason="files have no such bit there")
@pytest.mark.parametrize("then", ["0o755", "0o644", "same"])
def test_the_bit_that_makes_a_new_file_runnable_counts(proj, then):  # noqa: F811
    good = proj.give("open('new.sh','w').write('ls')" + ("" if then == "0o755" else "; os.chmod('new.sh', 0o755)"),
                     "add it")["run_id"]
    verify(proj, good, "--ok", "1")
    last = go_on(proj, good, "" if then == "same" else f"os.chmod('new.sh', {then})")
    if then == "same":
        assert proj.accept(good)["accepted"]
    else:
        assert last in why(proj.accept(good, code=2))


def test_a_file_only_taken_out_of_git_later_is_a_change(proj):  # noqa: F811
    """It stays on the disk and is ignored, so nothing shows it, but the merge would delete it from the project."""
    proj.commit({"debug.log": "x\n"})
    good = proj.give("open('.gitignore','a').write('debug.log\\n')", "ignore the log")["run_id"]
    verify(proj, good, "--ok", "1")
    last = go_on(proj, good, "import subprocess; subprocess.run(['git', 'rm', '-q', '--cached', 'debug.log'], check=True)")
    assert last in why(proj.accept(good, code=2)) and (proj.work / "debug.log").exists()


def test_what_the_person_did_in_the_copy_is_not_the_later_runs(proj):  # noqa: F811
    """A resume that changed nothing; then a conflict, which the person settles in the copy as accept says to."""
    rec = proj.give(TWO, "change a")
    a = rec["run_id"]
    verify(proj, a, "--ok", "1")
    go_on(proj, a, "")
    proj.commit({"a.txt": "mine\n"})
    proj.accept(a, code=2)
    subprocess.run(["git", "merge", "-q", "work"], cwd=rec["cwd"], capture_output=True)
    proj.commit({"a.txt": "both\n"}, cwd=rec["cwd"])
    assert listed(proj, a)
    assert proj.accept(a)["accepted"] and (proj.work / "a.txt").read_text() == "both\n"


def test_an_edit_of_the_persons_own_and_a_later_run_taken_back(proj):  # noqa: F811
    rec = proj.give(TWO, "change a")
    a = rec["run_id"]
    verify(proj, a, "--ok", "1")
    proj.commit({"mine.txt": "mine\n"}, cwd=rec["cwd"])
    b = go_on(proj, a)
    verify(proj, b, "--ok", "0", "--reason", "wrong")
    assert proj.ccx("undo", b, "--apply").returncode == 0
    assert proj.accept(a)["accepted"] and (proj.work / "mine.txt").exists() and not (proj.work / "b.txt").exists()


def test_a_question_about_a_good_run_does_not_stand_for_it(proj):  # noqa: F811
    a = proj.give(TWO, "change a")["run_id"]
    verify(proj, a, "--ok", "1")
    rec, r = proj.run_it("", "run", "--after", a, "--to", "codex", "--mode", "read", "--review", "off", "is it fast?")
    assert rec, r.stdout + r.stderr
    proj.ccx("verify", rec["run_id"], "--ok", "1")
    assert listed(proj, a) and proj.accept(a)["accepted"]


def test_a_later_run_that_was_dismissed(proj):  # noqa: F811
    a = proj.give(TWO, "change a")["run_id"]
    verify(proj, a, "--ok", "1")
    b = go_on(proj, a)
    verify(proj, b, "--dismiss")
    assert listed(proj, a) and not listed(proj, b)
    assert b in why(proj.accept(a, code=2))                 # its change is still in the same files


def test_merged_by_hand_and_the_worktree_removed(proj):  # noqa: F811
    rec = proj.give(TWO, "change a")
    run = rec["run_id"]
    verify(proj, run, "--ok", "1")
    proj.commit({"a.txt": "mine\n"})
    proj.accept(run, code=2)
    proj.commit({"a.txt": "two, by hand\n"})
    proj.git("worktree", "remove", "--force", rec["cwd"]), proj.git("branch", "-D", f"ccx/{run}")
    said = why(proj.accept("q1", code=2))
    assert "`ccx q done q1 --ok 1`" in said and "worktree is gone" in said
    assert proj.ccx("q", "done", "q1", "--ok", "1").returncode == 0
    assert not listed(proj, run)


def step(e, do, n):
    d = e.work / ".ccx" / "tasks" / "t1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.json").write_text(json.dumps({"id": "t1", "title": "t", "steps": [{"n": 1, "title": "one", "status": "todo"}]}))
    return e.give(do, f"version {n}", "--task", "t1", "--step", "1")["run_id"]


def test_two_versions_of_one_step(proj):  # noqa: F811
    one, two = step(proj, TWO, 1), step(proj, B, 2)
    verify(proj, one, "--ok", "1")
    verify(proj, two, "--ok", "0", "--reason", "wrong")
    assert listed(proj, one) and not listed(proj, two)
    verify(proj, two, "--ok", "1")
    assert listed(proj, one) and listed(proj, two)          # another version does not carry the first one's work: both
    assert proj.accept(two)["accepted"]                     # stay until they are in or left out
    verify(proj, one, "--dismiss")
    assert not listed(proj, one) and not listed(proj, two)


@pytest.mark.parametrize("squash", [False, True])
def test_settled_with_q_done_after_a_merge_by_hand(proj, squash):  # noqa: F811
    rec = proj.give(TWO, "change a")
    run = rec["run_id"]
    proj.commit({"a.txt": "mine\n"})
    proj.accept(run, code=2)
    verify(proj, run, "--ok", "1")
    proj.commit({"a.txt": "one\n"})
    if squash:
        proj.commit({"a.txt": "two\n"})
        proj.ccx("q", "done", "q1", "--ok", "1")            # git cannot show it: said twice, it is the person's word
    else:                                                   # accept has committed the copy's work already
        proj.git("merge", "-q", "--no-edit", f"ccx/{run}")
    r = proj.ccx("q", "done", "q1", "--ok", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not listed(proj, run)
    assert json.loads((proj.runs / run / "merge.json").read_text())["result"] == "by_hand"


def test_done_in_part_is_judged_before_it_is_accepted(proj):  # noqa: F811
    run = proj.give(TWO, "change a")["run_id"]
    f = proj.runs / run / "run.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["result"]["status"] = "partial"
    f.write_text(json.dumps(rec), encoding="utf-8")
    (piece,) = [x for x in page(proj) if x["act"]]
    assert [b["label"] for b in piece["act"]["buttons"]] == ["b_ok", "b_bad", "b_see_change"]
    verify(proj, run, "--ok", "1")
    assert waits(proj)[run][0] == "b_q_merge"
    assert proj.accept(run)["accepted"]
