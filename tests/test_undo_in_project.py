"""`ccx undo` of a run whose work was accepted takes it out of the project: one new commit that takes back what that merge
brought and nothing else, or nothing at all, said with the reason. Real git, the real command line, a fake sub-agent, folders
with a space and Chinese in their names."""
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import automerge, landed, listwake, nod, queue as wq, standby, takeout, ui, waitlist  # noqa: E402
from ccx.config import Paths, load_config, paths  # noqa: E402
from test_accept_later_runs import queued  # noqa: E402
from test_accept_lock_1212 import wait_for  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_autonomy import L2, git, repo_with_run  # noqa: E402
from test_undo_landed import DO, held, now_of, refused, undo  # noqa: E402

TEN = "".join(f"{i}\n" for i in range(10))
COMMIT = "; import subprocess as s; s.run(['git','add','-A']); s.run(['git','-c','user.name=t','-c','user.email=t@t','commit','-qm','x'])"


def files(proj):  # noqa: F811
    return {f.name: f.read_bytes() for f in proj.work.iterdir() if f.is_file()}


def put(proj, do=DO, task="change a", **kw):  # noqa: F811
    proj.git("config", "user.name", "t"), proj.git("config", "user.email", "t@t")
    rec = proj.give(do, task, **kw)
    proj.accept(rec["run_id"])
    return rec["run_id"]


def taken(proj, run, *args):  # noqa: F811
    """`ccx undo RUN --apply` that takes it out: one commit on top, the history as it was -> its answer."""
    head, copy = proj.git("rev-parse", "HEAD"), Path(json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["cwd"])
    was, look = files(proj), undo(proj, run)[1]
    there = {f.name: f.read_bytes() for f in copy.iterdir() if f.is_file()} if copy.is_dir() else None
    assert look["applied"] is False and f"`ccx undo {run} --apply` takes it out" in look["in_project"] and files(proj) == was, look
    code, out = undo(proj, run, "--apply", *args)
    assert (code, out["applied"], out["taken_out_of"]) == (0, True, "work") and out["files"] == look["files"], out
    assert proj.git("rev-parse", "HEAD^@") == head and out["commit"] == proj.git("rev-parse", "HEAD")
    assert proj.git("status", "--porcelain", "--untracked-files=no") == "" and "No check was run" in out["note"]
    assert there is None or {f.name: f.read_bytes() for f in copy.iterdir() if f.is_file()} == there
    return out


def test_put_in_and_taken_out(proj):  # noqa: F811
    was, tree = files(proj), proj.git("rev-parse", "HEAD^{tree}")
    run = put(proj)
    with pytest.raises(LookupError, match="--apply` takes it out"):                    # the page sends to the terminal
        ui.undo_preview(Paths(proj.hub), run)
    out = taken(proj, run, "--wrong")
    assert files(proj) == was and proj.git("rev-parse", "HEAD^{tree}") == tree
    assert proj.items()["q1"]["status"] == "failed" and "q1" not in proj.ccx("q", "accept", "--all-ready").stdout
    assert "recorded as wrong" in out["verdict"] and run in proj.git("log", "-1", "--format=%B")
    assert json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["verdict"]["ok"] is False
    assert "taken out again with commit " + out["commit"][:12] in now_of(proj, "a.txt")
    said = proj.ccx("show", run, "--full").stdout
    assert "taken out of work by" in said and "taken back by" not in said, said
    assert "taken out again with commit" in refused(proj, run)["in_project"]
    assert proj.git("log", "--format=%an <%ae>", "-1") == "t <t@t>"


def test_the_branch_is_deleted_after_it_was_merged_on(proj):  # noqa: F811
    """What is checked out has the commit that took it out, so it is said as before."""
    run = put(proj)
    out = taken(proj, run)
    proj.git("switch", "-qc", "later"), proj.git("branch", "-qD", "work")
    assert "taken out again with commit " + out["commit"][:12] in now_of(proj, "a.txt")
    assert "taken out again with commit " + out["commit"][:12] in refused(proj, run)["in_project"]


def test_merged_work_survives_cleanup_of_the_automatic_copy(proj):  # noqa: F811
    """A project-only undo still has the recorded merge. No missing copy is created."""
    was = files(proj)
    run = put(proj)
    copy = Path(json.loads((proj.runs / run / "run.json").read_text(encoding="utf-8"))["cwd"])
    proj.git("worktree", "remove", str(copy))
    assert not copy.exists()
    taken(proj, run)
    assert not copy.exists() and files(proj) == was


def test_the_folder_of_the_project_was_renamed(proj):  # noqa: F811
    """Both still say what the records have, before and after it was taken out, and when it was put in again."""
    run = put(proj)
    old, moved = proj.work, proj.work.with_name("moved")
    taken_before = False
    for out in (None, "taken out again with commit ", None):
        if out:
            commit = taken(proj, run)["commit"]
            out += commit[:12]
        elif taken_before:
            proj.git("revert", "--no-edit", commit)
            proj.accept(run)
        taken_before = True
        old.rename(moved)
        proj.work = moved
        said, (_, answer) = now_of(proj, "a.txt"), undo(proj, run, "--apply")
        assert "was put into work" in said and (out or "") in said and ("taken out again" in said) is bool(out)
        assert not answer["applied"] and "was put into work" in answer["in_project"] and (out or "") in answer["in_project"], answer
        assert not old.exists(), (out, list(old.rglob("*")))
        moved.rename(old)
        proj.work = old


def test_the_middle_one_of_three(proj):  # noqa: F811
    proj.commit({"ten.txt": TEN})
    line = "t=open('ten.txt').read().splitlines(); t[{0}]='run {0}'; open('ten.txt','w').write('\\n'.join(t)+'\\n'); open('f{0}.txt','w').write('x')"
    put(proj, line.format(1), "one")
    two = put(proj, line.format(5), "two")
    proj.commit({"mine.txt": "mine", "ten.txt": (proj.work / "ten.txt").read_text().replace("9\n", "mine\n")})
    put(proj, line.format(8).replace("t[8]", "t[7]"), "three")
    was = files(proj)
    assert sorted(taken(proj, two)["files"]) == ["f5.txt", "ten.txt"]
    was.pop("f5.txt")
    was["ten.txt"] = was["ten.txt"].replace(b"run 5", b"5")
    assert files(proj) == was


@pytest.mark.parametrize("later", ["the same line", "a file it made", "a file it removed"])
def test_the_same_place_was_changed_since(proj, later):  # noqa: F811
    proj.commit({"gone.txt": "here\n"})
    run = put(proj, DO + "; import os; os.remove('gone.txt')")
    name = {"the same line": "a.txt", "a file it made": "new.txt", "a file it removed": "gone.txt"}[later]
    proj.commit({name: "mine\n"})
    out = refused(proj, run, "--wrong")
    assert "the same places were changed since" in out["in_project"] and name in out["in_project"] and out["take_out"]
    assert "no verdict was recorded" in out["next"]


def test_a_file_that_git_merges_in_a_way_of_its_own(proj):  # noqa: F811
    """`merge=union` never conflicts: it would leave the run's line in and say that it went well."""
    proj.commit({".gitattributes": "*.log merge=union\n", "话 1.log": "one\n"})
    run = put(proj, "open('话 1.log','a',encoding='utf-8').write('run\\n')")
    proj.commit({"话 1.log": "one\nrun\nmine\n"})
    out = refused(proj, run)
    assert "way of their own" in out["in_project"] and "1.log" in out["in_project"], out["in_project"]
    proj.commit({"话 1.log": "one\n"})
    assert "not there any more" in refused(proj, run)["in_project"]


def test_a_file_of_the_persons_that_git_does_not_look_after(proj):  # noqa: F811
    """The run removed a file; the person has one of that name since, ignored: it is not written over."""
    proj.commit({"local.cfg": "from git\n"})
    run = put(proj, "import os; os.remove('local.cfg'); open('b.txt','w').write('b')")
    for ignored in (False, True):
        if ignored:
            proj.commit({".gitignore": ".ccx/\nlocal.cfg\n"})
        (proj.work / "local.cfg").write_text("the person's own\n")
        before = proj.state()
        code, out = undo(proj, run, "--apply")
        assert code == 2 and "nothing was changed" in out["refused"] and "local.cfg" in out["refused"], out
        assert proj.state() == before and "taken_out" not in json.loads((proj.runs / run / "merge.json").read_text(encoding="utf-8"))
        (proj.work / "local.cfg").unlink()
    taken(proj, run)
    assert (proj.work / "local.cfg").read_text() == "from git\n"


def test_not_while_the_project_is_in_another_state(proj):  # noqa: F811
    run = put(proj)
    (proj.work / "a.txt").write_text("not committed\n")
    assert "not committed" in (said := refused(proj, run)["in_project"]) and "a.txt" in said
    proj.git("add", "a.txt")
    assert "not committed" in refused(proj, run)["in_project"]
    proj.git("checkout", "-q", "HEAD", "--", "a.txt")
    proj.git("checkout", "-qb", "other")
    assert "is on other now, not on work" in refused(proj, run)["in_project"]
    proj.git("checkout", "-q", "--detach", "work")
    assert "no branch" in refused(proj, run)["in_project"]
    proj.git("checkout", "-q", "work")
    (proj.work / ".git" / "MERGE_HEAD").write_text(proj.git("rev-parse", "other") + "\n")
    assert "merge or rebase is under way" in refused(proj, run)["in_project"]
    (proj.work / ".git" / "MERGE_HEAD").unlink()
    held(proj)
    out = refused(proj, run)
    assert "work is protected" in out["in_project"] and "git -C" in out["take_out"]
    held(proj, "main")
    taken(proj, run)


def test_a_rebase_under_way(proj):  # noqa: F811
    run = put(proj)
    proj.commit({"b.txt": "b"})
    subprocess.run(["git", "rebase", "-q", "--exec", "false", "HEAD~1"], cwd=proj.work, capture_output=True)
    assert (proj.work / ".git" / "rebase-merge").is_dir()
    assert "rebase is under way" in refused(proj, run)["in_project"]


def test_somebody_elses_merge_on_top_is_not_touched(proj):  # noqa: F811
    run = put(proj)
    proj.git("checkout", "-qb", "theirs", "HEAD~1"), proj.commit({"theirs.txt": "t"})
    proj.git("checkout", "-q", "work"), proj.git("merge", "-q", "--no-edit", "theirs")
    taken(proj, run)
    assert (proj.work / "theirs.txt").exists() and not (proj.work / "new.txt").exists()


def test_the_branch_was_written_anew(proj):  # noqa: F811
    run = put(proj)
    proj.git("rebase", "-q", "--force-rebase", "HEAD~1")
    assert "does not have this merge any more" in refused(proj, run)["in_project"]


def test_an_accept_at_the_same_time(proj):  # noqa: F811
    from ccx.landing import landing
    run = put(proj)
    before = proj.state()
    with landing(Paths(proj.hub), proj.work, "an accept"):
        code, out = undo(proj, run, "--apply")
    assert code == 2 and out["busy"] and proj.state() == before


def test_the_queue_after_it_and_put_in_again(proj):  # noqa: F811
    one = queued(proj)["run_id"]
    proj.ccx("q", "done", "q1", "--ok", "1")
    proj.accept("q1")
    assert proj.ccx("q", "add", "--to", "codex", "--mode", "write", "--dep", "q1", "after it").returncode == 0
    assert proj.items()["q1"]["merged"]
    out = taken(proj, one)
    assert not proj.items()["q1"].get("merged") and "queue_not_updated" not in out
    head = proj.git("rev-parse", "HEAD")

    def not_in():
        assert proj.git("rev-parse", "HEAD") == head and not proj.items()["q1"].get("merged")
        assert proj.items()["q3"]["status"] == "todo"
    for how in (("verify", one, "--ok", "1"), ("q", "done", "q1", "--ok", "1"), ("q", "run", "--max", "2")):
        proj.ccx(*how)
        not_in()
    for asked in ("q1", one):
        said = proj.accept(asked, code=2)["refused"][0]["why"]
        assert f"git revert {out['commit'][:12]}" in said and "taken out of work again" in said
        not_in()
    proj.ccx("q", "done", "q2", "--ok", "0")
    assert "taken out of work again" in proj.ccx("q", "accept", "--all-ready").stdout
    not_in()
    proj.git("revert", "--no-edit", out["commit"])                                       # wanted after all
    proj.accept("q1", code=None)
    assert proj.items()["q1"]["merged"] and (proj.work / "a.txt").read_text() != "one\n"
    assert "was put into work (" in now_of(proj, "a.txt", one)
    taken(proj, one)
    assert (proj.work / "a.txt").read_text() == "one\n" and not proj.items()["q1"].get("merged")
    assert "taken out again with commit " + proj.git("rev-parse", "HEAD")[:12] in refused(proj, one)["in_project"]
    assert proj.ccx("q", "done", "q1", "--ok", "0").returncode == 0                        # not wanted: nothing asks for it again
    assert "q1" not in proj.ccx("q", "accept", "--all-ready").stdout


@pytest.mark.parametrize("cut_off", [False, True])
def test_what_waits_on_it_is_named(proj, cut_off):  # noqa: F811
    one = queued(proj)["run_id"]
    proj.ccx("q", "done", "q1", "--ok", "1")
    proj.accept("q1")
    proj.ccx("q", "add", "--to", "codex", "--mode", "write", "--dep", "q1", "after it")
    proj.run_it("open('later.txt','w').write('x')", "q", "run", "--max", "1")
    assert proj.items()["q3"]["status"] in ("done", "unverified"), proj.items()["q3"]
    if cut_off:                                             # the list goes on with it, once there is what it was built on again
        wq.put(proj.work, lambda q: [{"ev": "update", "id": "q3", "status": "todo", "verified_run": None}])
    proj.ccx("q", "add", "--to", "codex", "--mode", "write", "--dep", "q1", "not begun")
    assert taken(proj, one)["built_on_it"] == ["q3"]


def test_what_waited_in_its_copy_does_not_go_on_by_itself(proj):  # noqa: F811
    """A later round that met a usage limit would do more of what was just taken out, hours later, with nobody there."""
    p, one = Paths(proj.hub), put(proj)
    proj.git("branch", "from-before", "HEAD^")
    other = proj.give("open('c.txt','w').write('c')", "something else")["run_id"]
    reads = proj.run_it("", "run", "--after", one, "--to", "codex", "--mode", "read", "--review", "off", "look at it")[0]["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    waitlist.write(p, {"runs": {i: {"at": 4e9} for i in (two, reads, other)}, "lists": {}})

    def goes_on():
        now, on = time.time(), set()
        for i in (two, other):
            rec = json.loads((proj.runs / i / "run.json").read_text(encoding="utf-8"))
            if (why := standby._not_any_more(p, load_config(p), rec, now, now)) is None:
                on.add(i)
            else:
                assert f"run {one}, which it goes on from, was taken out of work again" in why and f'`ccx resume {i} "go on"`' in why, why
        return on
    assert goes_on() == {two, other}
    out = taken(proj, one)
    assert out["will_not_go_on"] == [two] and goes_on() == {other}
    proj.git("switch", "-q", "from-before")                        # what is checked out has nothing to do with it
    assert goes_on() == {other}
    proj.git("switch", "-q", "work")
    assert "will_not_go_on" not in taken(proj, put(proj, "open('e.txt','w').write('e')", "one more")), "not by this one"
    proj.git("revert", "--no-edit", out["commit"])
    assert goes_on() == {two, other}, "it is there again"


@pytest.mark.parametrize("of", ["q1", "q3", "part"])
def test_a_list_that_waits_does_not_go_on_from_it_by_itself(proj, of):  # noqa: F811
    """A queue with the person's yes, its last piece cut off by a usage limit after it had begun from the work of `q1`."""
    p, one = Paths(proj.hub), queued(proj)["run_id"]
    proj.ccx("q", "done", "q1", "--ok", "1")
    proj.accept("q1")
    if of == "q3":                                                  # it waits on a piece that was split, q1 is a part of that
        proj.ccx("q", "add", "--to", "codex", "--mode", "write", "the whole")
        wq.put(proj.work, lambda q: [{"ev": "update", "id": "q3", "status": "done"}, {"ev": "update", "id": "q1", "parent": "q3", "depth": 1}])
    last = json.loads(proj.ccx("q", "add", "--to", "codex", "--mode", "write", "--dep", "q3" if of == "q3" else "q1", "after it").stdout)["id"]
    if of == "part":                                                # the piece that waits was split itself: its parts name nothing
        whole, title = proj.items()[last], {"title": "a part", "brief": "a part", "deps": []}
        one_part, last = wq.add_split(proj.work, whole, [title, {**title, "deps": [0]}])
    proj.run_it("open('later.txt','w').write('x')", "q", "run", "--max", "1")
    wq.put(proj.work, lambda q: [{"ev": "update", "id": last, "status": "todo", "resume": "limit", "verdict": None, "verified_run": None}])
    proj.ccx("q", "nod")

    def goes_on():
        now, key = time.time(), listwake.key(proj.work)
        e = {"root": str(proj.work), "at": now - 1, "since": now - 60, "why": "limit", "n": 0}
        one = listwake._due(p, load_config(p), key, e, now, lambda root: lambda: False)
        return bool(one) and nod.due(p, proj.work, load_config(p))["ids"] == [last]
    assert proj.items()[last]["run"] and goes_on(), nod.due(p, proj.work, load_config(p))
    assert taken(proj, one)["built_on_it"] == [*([one_part] if of == "part" else []), last] and not goes_on()
    proj.ccx("q", "run", "--max", "1")
    assert proj.items()[last]["status"] == "todo", "nor when a person starts the list"
    row = next(x for x in proj.ccx("q", "ls").stdout.splitlines() if x.startswith(last))
    assert re.search(rf" after (q\d,)*{'q3' if of == 'q3' else 'q1'}\b", row), row
    assert [w["on"] for w in wq.waiting(wq.load(proj.work)) if w["id"] == last] == [["q1"]]
    proj.git("revert", "--no-edit", "HEAD")
    proj.accept("q1", code=None)
    assert goes_on(), "it is there again"


def test_the_parts_say_what_they_wait_for_when_it_was_wrong(proj):  # noqa: F811
    one = queued(proj)["run_id"]
    proj.ccx("q", "done", "q1", "--ok", "1")
    proj.accept("q1")
    proj.ccx("q", "add", "--to", "codex", "--mode", "write", "--dep", "q1", "after it")
    part, = wq.add_split(proj.work, proj.items()["q3"], [{"title": "a part", "brief": "a part", "deps": []}])
    taken(proj, one, "--wrong")
    assert json.loads(proj.ccx("q", "run").stdout)["dep_blocked"] == {part: ["q1"]}


@pytest.mark.parametrize("nod_first", [True, False])
def test_what_is_next_in_a_round_does_not_start_when_it_is_taken_out_meanwhile(proj, tmp_path, nod_first):  # noqa: F811
    """`--lanes` settles on the pieces of a round before the first of them starts."""
    one = queued(proj)["run_id"]
    proj.ccx("q", "done", "q1", "--ok", "1")
    proj.accept("q1")
    for title in ("first", "second"):
        proj.ccx("q", "add", "--to", "codex", "--mode", "read", "--dep", "q1", title)
    if nod_first:
        proj.ccx("q", "nod")
    at, go = tmp_path / "at", tmp_path / "go"
    do = f"import time; open({str(at)!r}, 'w').close()\nfor _ in range(600):\n    if os.path.exists({str(go)!r}): break\n    time.sleep(.1)"
    with ThreadPoolExecutor(1) as ex:
        ran = ex.submit(proj.run_it, do, "q", "run", "--lanes", "1")
        try:
            assert wait_for(at.exists)
            taken(proj, one)
        finally:
            go.touch()
        out = ran.result()[0]
    assert [proj.items()[i]["status"] for i in ("q3", "q4")] == ["done", "todo"], out
    assert "it waits for q1 again" in json.dumps(out)


def test_one_job_of_several_runs_goes_out_as_one(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = put(proj, "open('b.txt','w').write('b')", "and b", after=one)
    three = proj.give("open('c.txt','w').write('c')", "and c", after=two)
    out = taken(proj, one)
    assert out["with"] == [two] and (proj.work / "a.txt").read_text() == "one\n" and not (proj.work / "b.txt").exists()
    assert (Path(three["cwd"]) / "c.txt").exists()
    assert "taken out again" in refused(proj, two)["in_project"]
    assert undo(proj, three["run_id"], "--apply")[1]["applied"] and not (Path(three["cwd"]) / "c.txt").exists()


@pytest.mark.parametrize("before", [False, True])
def test_a_yes_to_the_other_run_that_went_out_with_it(proj, before):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = put(proj, "open('b.txt','w').write('b')", "and b", after=one)
    if before:
        proj.ccx("verify", one, "--ok", "1")
    out = taken(proj, two, "--wrong")
    if before:
        assert "taken out again" in refused(proj, one)["in_project"]
        return
    said = json.loads(proj.ccx("verify", one, "--ok", "1").stdout)
    assert "in_project" not in said and not (proj.runs / one / "merge.json").exists(), said
    assert out["commit"][:12] in proj.accept(one, code=2)["refused"][0]["why"]


def test_both_accepted_and_one_merge_brought_them(proj):  # noqa: F811
    one = proj.give(DO, "change a")["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    for i in (one, two):
        proj.ccx("verify", i, "--ok", "1")
    proj.accept(one, code=None), proj.accept(two, code=None)
    taken(proj, one)
    assert not (proj.work / "b.txt").exists() and not any(it.get("merged") for it in proj.items().values())
    for i in proj.items():
        proj.ccx("q", "done", i, "--ok", "1")
    assert not any(it.get("merged") for it in proj.items().values())


@pytest.mark.parametrize("first", ["the later", "the earlier"])
def test_put_in_one_after_the_other(proj, first):  # noqa: F811
    """Two runs of one copy, each accepted by itself: each merge brought its own, and what is said of one is not said of the other."""
    one = put(proj, DO + COMMIT)
    two = put(proj, "open('b.txt','w').write('b')" + COMMIT, "and b", after=one)
    gone, stays, mine = (two, one, "a.txt") if first == "the later" else (one, two, "b.txt")
    assert "with" not in taken(proj, gone)
    assert (proj.work / "a.txt").read_text() == ("two\n" if gone == two else "one\n") and (proj.work / "b.txt").exists() == (gone == one)
    assert {it["run"]: bool(it.get("merged")) for it in proj.items().values()} == {gone: False, stays: True}
    assert "was put into work (" in now_of(proj, mine, stays) and "already accepted" in proj.accept(stays, code=2)["refused"][0]["why"]
    taken(proj, stays)
    assert (proj.work / "a.txt").read_text() == "one\n" and not (proj.work / "b.txt").exists()


def test_a_later_run_that_was_not_put_in(proj):  # noqa: F811
    """`ccx undo` of it takes the earlier one back too in the copy; out of the project goes only what was asked for by name."""
    one = put(proj, DO + COMMIT)
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)
    out = refused(proj, two["run_id"], "--wrong")
    assert "itself was not put there" in out["in_project"] and f"`ccx undo {one} --apply`" in out["in_project"]
    gone = taken(proj, one)
    said = proj.accept(two["run_id"], code=2)["refused"][0]["why"]
    assert f"run {one}, which it goes on from, was taken out" in said and gone["commit"][:12] in said
    assert f"`ccx verify {two['run_id']} --ok 0`" in said                                 # the queue has q1 as `one` still
    code, out = undo(proj, two["run_id"], "--apply")                                     # nothing of it is in the project now
    assert code == 0 and out["applied"] and not (Path(two["cwd"]) / "b.txt").exists(), out


@pytest.mark.parametrize("how", ["mine\n", "one\n"])
def test_had_back_and_changed_since(proj, how):  # noqa: F811
    """`one`: a part of it was taken out again by hand, the new file is still there."""
    run = put(proj)
    proj.git("revert", "--no-edit", taken(proj, run)["commit"])
    proj.commit({"a.txt": how})
    assert "was put into work (" in now_of(proj, "a.txt") and "taken out" not in proj.accept(run, code=2)["refused"][0]["why"]
    if how == "one\n":
        assert taken(proj, run)["files"] == ["new.txt"]
        return
    assert "the same places were changed since" in refused(proj, run)["in_project"]


def test_a_part_of_it_is_all_that_is_wanted(proj):  # noqa: F811
    """The person had one file back and says that this is it: a second yes counts, and what waits on the piece goes on."""
    for title in ("change a", "beside it"):
        proj.ccx("q", "add", "--to", "codex", "--mode", "write", title)
    proj.run_it(DO, "q", "run", "--max", "2")
    one = proj.items()["q1"]["run"]
    proj.ccx("q", "done", "q1", "--ok", "1"), proj.accept("q1")
    out = taken(proj, one)["commit"]
    for _ in range(3):
        proj.ccx("q", "done", "q1", "--ok", "1")
    assert not proj.items()["q1"].get("merged") and wq.awaiting_merge(proj.items()["q1"])      # all of it is out: a yes is no merge
    proj.git("checkout", f"{out}^1", "--", "new.txt"), proj.commit({})
    for _ in range(2):
        proj.ccx("q", "done", "q1", "--ok", "1")
    assert wq.accepted(proj.items()["q1"]), proj.items()["q1"]
    assert taken(proj, one)["files"] == ["new.txt"]                                              # and that part goes out too
    assert wq.awaiting_merge(proj.items()["q1"]), proj.items()["q1"]


@pytest.mark.parametrize("changed", [None, "a.txt", "new.txt"])
def test_only_one_file_had_back(proj, changed):  # noqa: F811
    run = put(proj)
    out = taken(proj, run)["commit"]
    proj.git("checkout", f"{out}^1", "--", "new.txt")
    proj.commit({}), proj.commit({changed: "mine\n"} if changed else {})
    assert "taken out again" not in now_of(proj, "a.txt")
    if changed:
        assert "taken out again" not in refused(proj, run)["in_project"]
    else:
        proj.ccx("verify", run, "--ok", "1")
        assert not proj.items()["q1"].get("merged")                                     # not all of it is there
        assert taken(proj, run)["files"] == ["new.txt"]


def test_changed_since_and_not_had_back(proj):  # noqa: F811
    run = put(proj)
    taken(proj, run)
    proj.commit({"a.txt": "mine\n"})
    assert "taken out again" in now_of(proj, "a.txt") and "taken out again" in refused(proj, run)["in_project"]


@pytest.mark.parametrize("side", ["the same line", "another line"])
def test_a_branch_from_before_it_was_taken_out_comes_in(proj, side):  # noqa: F811
    """The side branch has the work, since it began when the project had it: nobody put it back."""
    proj.commit({"b.txt": "1\n2\n3\n4\n5\n6\n7\n8\n9\n"})
    run = put(proj, "s = open('b.txt').read(); open('b.txt','w').write(s.replace('9', 'nine')); open('new.txt','w').write('n')")
    proj.git("checkout", "-qb", "side")
    proj.commit({"b.txt": (proj.work / "b.txt").read_text().replace(*(("nine", "side") if side == "the same line" else ("1", "one")))})
    proj.git("checkout", "-q", "work")
    taken(proj, run)
    if side == "the same line":
        proj.git("merge", "-q", "-s", "ours", "--no-commit", "side")
    else:
        proj.git("merge", "-q", "--no-edit", "side")
        assert (proj.work / "b.txt").read_text().endswith("8\n9\n")
    proj.commit({"b.txt": (proj.work / "b.txt").read_text().replace("9", "mine")})
    assert "taken out again" in now_of(proj, "b.txt") and "taken out again" in refused(proj, run)["in_project"]


def test_another_job_in_the_same_merge(proj):  # noqa: F811
    rec = proj.give(DO, "change a")
    f = proj.runs / rec["run_id"] / "run.json"
    two = put(proj, "open('b.txt','w').write('b')", "and b", after=rec["run_id"])
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "task_id": "another"}), encoding="utf-8")
    out = refused(proj, two)
    assert "the work of another job too" in out["in_project"] and rec["run_id"] in out["in_project"]


def test_only_a_piece_of_it(proj):  # noqa: F811
    run = put(proj)
    before = proj.state()
    code, out = undo(proj, run, "--piece", "a.txt:1", "--apply")
    assert code == 2 and "the whole of it or nothing" in out["refused"] and proj.state() == before


def test_hooks_and_signing(proj):  # noqa: F811
    run = put(proj)
    for name in ("pre-commit", "commit-msg", "pre-merge-commit"):
        h = proj.work / ".git" / "hooks" / name
        h.parent.mkdir(exist_ok=True)
        h.write_text("#!/bin/sh\nexit 1\n", newline="\n"), h.chmod(0o755)
    proj.git("config", "commit.gpgsign", "true"), proj.git("config", "gpg.format", "openpgp"), proj.git("config", "gpg.program", "no-such-program")
    before = proj.state()
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "could not make the commit" in out["refused"] and proj.state() == before
    proj.git("config", "commit.gpgsign", "false")
    h = proj.work / ".git" / "hooks" / "post-merge"
    h.write_text("#!/bin/sh\ntouch .git/ran\nexit 1\n", newline="\n"), h.chmod(0o755)
    taken(proj, run)
    assert (proj.work / ".git" / "ran").exists()


@pytest.mark.parametrize("cut", ["before it is on", "just after"])
def test_cut_off(proj, monkeypatch, cut):  # noqa: F811
    """Killed on the way: the project has all of it or none, and the next `ccx undo` tells which and ends it."""
    run, p, git = put(proj), Paths(proj.hub), takeout._git

    def killed(root, *args):
        if args[0] != "merge":
            return git(root, *args)
        if cut == "just after":
            git(root, *args)
        raise KeyboardInterrupt
    before = files(proj)
    monkeypatch.setattr(takeout, "_git", killed)
    with pytest.raises(KeyboardInterrupt):
        landed.undo(p, run, True)
    monkeypatch.undo()
    assert next(iter(proj.items().values()))["merged"]
    if cut == "before it is on":
        assert files(proj) == before and "was put into work (" in now_of(proj, "a.txt")
        taken(proj, run)
    else:
        assert not (proj.work / "new.txt").exists() and "taken out again" in now_of(proj, "a.txt")
        said = proj.accept(run, code=2)["refused"][0]["why"]
        assert "taken out of work again" in said and "still has it as accepted" in said
        code, out = undo(proj, run, "--apply")
        assert code == 2 and "taken out again" in out["refused"], out
        undo(proj, run, "--apply")
    assert not next(iter(proj.items().values())).get("merged")
    rows = [json.loads(x) for x in (proj.runs / run / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["kind"] for r in rows if r.get("kind")].count("undo") == 1


def test_somebody_commits_just_then(proj, monkeypatch):  # noqa: F811
    run, git = put(proj), takeout._git

    def beaten(root, *args):
        if args[0] == "merge":
            proj.commit({"mine.txt": "mine"})
        return git(root, *args)
    monkeypatch.setattr(takeout, "_git", beaten)
    out = landed.undo(Paths(proj.hub), run, True)
    assert out["applied"] is False and "nothing was changed" in out["refused"] and (proj.work / "new.txt").exists()
    assert "taken_out" not in json.loads((proj.runs / run / "merge.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("cut, only_new", [(False, False), (True, False), (False, True), (True, True)])
def test_git_stops_on_the_way(proj, monkeypatch, cut, only_new):  # noqa: F811
    """A full disk, a file that cannot be written, a kill: some files are changed on disk, the branch is not."""
    proj.commit({"my file.txt": "m", "gone 1.txt": "g"})
    run, git = put(proj, DO + "; import os; os.remove('gone 1.txt'); open('my file.txt','w').write('x')"), takeout._git

    def stops(root, *args):
        if args[0] != "merge":
            return git(root, *args)
        (proj.work / "gone 1.txt").write_text("g")
        if not only_new:
            (proj.work / "a.txt").write_text("one\n"), (proj.work / "my file.txt").write_text("m")
        if cut:
            raise KeyboardInterrupt
        return 1, "error: unable to write file new.txt"
    monkeypatch.setattr(takeout, "_git", stops)
    if cut:
        with pytest.raises(KeyboardInterrupt):
            landed.undo(Paths(proj.hub), run, True)
    else:
        out = landed.undo(Paths(proj.hub), run, True)
        assert "nothing was changed" not in out["refused"] and "gone" in out["refused"] and "unable to write" in out["refused"]
    monkeypatch.undo()
    said = refused(proj, run)["in_project"]
    assert "was cut off while git wrote the files" in said and "gone" in said and ("a.txt" in said) != only_new
    proj.git("add", "gone 1.txt")                                       # as far as git's own list too
    assert "was cut off while git wrote the files" in refused(proj, run)["in_project"]
    for name in ("gone 1.txt", *(() if only_new else ("a.txt", "my file.txt"))):
        proj.git("restore", "--source=HEAD", "--staged", "--worktree", "--", name)
    taken(proj, run)


def test_cut_off_and_the_persons_own_file_there(proj, monkeypatch):  # noqa: F811
    """It is not taken for something that git left."""
    proj.commit({"local.cfg": "from git\n"})
    run, git = put(proj, "import os; os.remove('local.cfg')"), takeout._git
    (proj.work / "local.cfg").write_text("the person's own\n")

    def killed(root, *args):
        if args[0] == "merge":
            raise KeyboardInterrupt
        return git(root, *args)
    monkeypatch.setattr(takeout, "_git", killed)
    with pytest.raises(KeyboardInterrupt):
        landed.undo(Paths(proj.hub), run, True)
    monkeypatch.undo()
    assert "cut off" not in str(undo(proj, run)[1])
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "nothing was changed" in out["refused"] and (proj.work / "local.cfg").read_text() == "the person's own\n"


def test_a_file_that_cannot_be_deleted(proj, monkeypatch):  # noqa: F811
    run, git = put(proj), takeout._git

    def held_open(root, *args):
        out = git(root, *args)
        if args[0] == "merge":
            (proj.work / "new.txt").write_text("n")
        return out
    monkeypatch.setattr(takeout, "_git", held_open)
    out = landed.undo(Paths(proj.hub), run, True)
    assert out["applied"] and "new.txt" in out["left_on_disk"] and "a.txt" not in out["left_on_disk"]


@pytest.mark.parametrize("when", ["before it looks again", "after"])
def test_the_project_is_switched_just_then(proj, monkeypatch, when):  # noqa: F811
    run, git = put(proj), takeout._git
    proj.git("branch", "other", "HEAD~1")
    at = "commit-tree" if when == "before it looks again" else "merge"

    def switched(root, *args):
        if at in args:
            proj.git("checkout", "-q", "other")
        return git(root, *args)
    monkeypatch.setattr(takeout, "_git", switched)
    was = proj.git("rev-parse", "work"), proj.git("rev-parse", "other")
    out = landed.undo(Paths(proj.hub), run, True)
    assert out["applied"] is False and proj.git("rev-parse", "work") == was[0] and proj.items()["q1"]["merged"]
    if when == "after":
        assert "switched to other just then" in out["refused"] and "nothing was changed" not in out["refused"]
        proj.git("reset", "-q", "--keep", "ORIG_HEAD")
    assert proj.git("rev-parse", "other") == was[1]


def test_a_project_in_a_folder_of_a_bigger_repository(proj):  # noqa: F811
    top, proj.work = proj.work, proj.work / "部分"
    proj.work.mkdir()
    proj.commit({"a.txt": "one\n", "c.txt": "c"})
    (proj.work / ".ccx").mkdir(), (proj.work / ".ccx" / "context.md").write_text("# sub\n")
    run = proj.give("import os; f = '部分/a.txt' if os.path.isdir('部分') else 'a.txt'; open(f,'w').write('two\\n')", "change a")["run_id"]
    proj.accept(run)
    (row,) = proj.items().values()
    assert row["merged"] and (proj.work / "a.txt").read_text() == "two\n"
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"] and (proj.work / "a.txt").read_text() == "one\n", out
    assert not next(iter(proj.items().values())).get("merged")
    proj.git("revert", "--no-edit", out["commit"])
    proj.commit({"a.txt": "mine\n"})
    assert "taken out" not in proj.accept(run, code=None).get("refused", [{"why": ""}])[0]["why"]
    assert not (top / ".ccx" / "queue.jsonl").exists()


def test_an_accept_that_was_cut_off(proj):  # noqa: F811
    from ccx import unfinished
    run = put(proj)
    prev, two = proj.git("rev-parse", "HEAD"), put(proj, "open('b.txt','w').write('b')", "b")
    sha = proj.git("rev-parse", "HEAD^2")
    wq.put(proj.work, lambda q: [{"ev": "update", "id": "q2", "merged": None, "verdict": None}])
    unfinished.begin(Paths(proj.hub), proj.work, {
        "id": "q2", "run": two, "branch": f"ccx/{two}", "into": "work", "ref": "refs/heads/work", "prev": prev, "sha": sha,
        "check": None, "what": "accept", "root": str(proj.work)})
    assert "was cut off and is to be settled first" in refused(proj, run)["in_project"]


def test_merged_by_hand_and_then_accepted(proj):  # noqa: F811
    rec = proj.give(DO, "change a")
    run = rec["run_id"]
    proj.commit({}, cwd=rec["cwd"])
    proj.git("merge", "-q", "--no-ff", "--no-edit", f"ccx/{run}")
    proj.commit({"mine.txt": "mine"})
    head = proj.git("rev-parse", "HEAD")
    proj.accept(run, code=None)
    out = refused(proj, run)
    assert "cannot tell by which merge" in out["in_project"] and proj.git("rev-parse", "HEAD") == head


def test_a_sub_agent_does_not(proj):  # noqa: F811
    run = put(proj)
    before = proj.state()
    r = proj.ccx("undo", run, "--apply", env={"CCX_DEPTH": "1", "CCX_PARENT_RUN": run})
    assert r.returncode != 0 and proj.state() == before, r.stdout + r.stderr


def test_asked_twice(proj):  # noqa: F811
    run = put(proj)
    taken(proj, run)
    before = proj.state()
    code, out = undo(proj, run, "--apply")
    assert code == 2 and proj.state() == before


def test_a_submodule(proj, tmp_path):  # noqa: F811
    sub = tmp_path / "sub"
    sub.mkdir()
    proj.git("init", "-q", cwd=sub), proj.commit({"s.txt": "s"}, cwd=sub)
    run = put(proj, DO + f"; import subprocess as s; s.run(['git','clone','-q',{str(sub)!r},'lib'])" + COMMIT.replace("; import subprocess as s", ""))
    assert proj.git("ls-tree", "HEAD", "lib").startswith("160000")
    assert "submodule" in refused(proj, run)["in_project"]


def test_autonomy_merge_put_it_in(tmp_path):
    repo, run = repo_with_run(tmp_path)
    assert automerge.merge(paths(), run, L2, apply=True)["merged"]
    was = git(repo, "rev-parse", "HEAD^1^{tree}")
    out = landed.undo(paths(), run, True)
    assert out["applied"] and git(repo, "rev-parse", "HEAD^{tree}") == was, out
    no = automerge.merge(paths(), run, L2, apply=True)
    assert not no["merged"] and f"git revert {out['commit'][:12]}" in str(no["why_not"]), no
