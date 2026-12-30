"""#1077: the L2 merge brings in the commit it just made, and only if that commit holds what the check and review
saw. The window between the last comparison and `git commit` is closed by comparing the committed tree. Fake
CLIs only (none needed here), git in temp folders."""
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, git, record_of, repo_with_run, resume_of  # noqa: E402,F401

from ccx import automerge, autonomy, events, jobcost, landing, ledger, notin, oslock, verdicts  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.workspace import full_tree, undo_snapshot  # noqa: E402


def write_during(monkeypatch, wt, before_step, action):
    """Run `action()` once, right before the worktree's first git call that starts with `before_step`."""
    real, done = autonomy._git, []

    def wrapper(cwd, *args, **kw):
        # not the throwaway-index calls of `_numstat` (they carry an env)
        if not done and not kw.get("env") and Path(cwd) == wt and tuple(args[:len(before_step)]) == before_step:
            done.append(1)
            action()
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", wrapper)
    return done


def test_a_write_between_the_comparison_and_the_commit_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("add", "-A"), lambda: (wt / "late.py").write_text("z = 1\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any("提交的内容和检查过的不一致" in x and "what was committed is not what the check" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before                       # the target branch did not move
    tip = git(wt, "rev-parse", "HEAD")
    assert tip[:12] in " ".join(out["why_not"])                           # the commit stays, and it is named
    assert "late.py" in git(wt, "show", "--name-only", "--format=", tip)  # nothing rolled back or deleted
    assert not (repo / "late.py").exists()


def changed_record(run_id, **fields):
    (paths().runs / run_id / "run.json").write_text(json.dumps({**record_of(run_id), **fields}), encoding="utf-8")


@pytest.mark.parametrize("meanwhile, why", [
    (lambda i: verdicts.verify(paths(), i, False, "it is wrong"), "you rejected this run"),
    (lambda i: changed_record(i, review={"verdict": "issues", "issues": ["[must] a.py:1"]}), "the independent review did not pass"),
    (lambda i: changed_record(i, dismissed={"ts": 1}), "it was put aside"),
    (lambda i: changed_record(i, checked_tree="0" * 40), "it was checked again"),
    (lambda i: (paths().runs / i / "stop.request").write_text("", encoding="utf-8"), "a stop was requested"),
    (lambda i: (paths().runs / i / "run.json").unlink(), "cannot be read"),
], ids=["rejected", "problems found", "put aside", "checked again", "stopped", "gone"])
def test_what_is_said_against_the_run_while_it_is_committed_counts(tmp_path, monkeypatch, meanwhile, why):
    """A commit hook can take minutes."""
    repo, run_id = repo_with_run(tmp_path)
    wt, before = Path(record_of(run_id)["cwd"]), git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("commit",), lambda: meanwhile(run_id))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any(why in x for x in out["why_not"]), out
    tip = git(wt, "rev-parse", "HEAD")
    assert tip != before and tip[:12] in out["why_not"][-1]                  # the work is on its branch still
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("when", ["before", "while it is committed", "while the project is looked at"])
@pytest.mark.parametrize("judged", [True, False], ids=["judged right", "not judged"])
def test_work_that_the_person_put_aside_is_not_merged_by_itself(tmp_path, monkeypatch, judged, when):
    """The button on the page. A run judged right keeps its yes: `left_out` says that its change is not wanted."""
    repo, run_id = repo_with_run(tmp_path)
    p, wt, before = paths(), Path(record_of(run_id)["cwd"]), git(repo, "rev-parse", "HEAD")
    changed_record(run_id, mode="write")
    (p.runs / run_id / "events.jsonl").write_text("", encoding="utf-8")
    if judged:
        verdicts.verify(p, run_id, True, "looks right")

    def aside():
        assert verdicts.dismiss(p, run_id, "not after all")["left_out" if judged else "dismissed"]
    if when == "before":
        aside()
        done = True
    elif when == "while it is committed":
        done = write_during(monkeypatch, wt, ("commit",), aside)
    else:
        real, done = autonomy.merges_of, []
        monkeypatch.setattr(autonomy, "merges_of", lambda *a: (done.append(1), aside(), real(*a))[2])
    out = automerge.merge(p, run_id, L2, apply=True)
    assert done and not out["merged"] and not out["can_merge"], out
    assert any("it was put aside" in x and f"ccx q accept {run_id}" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""
    assert (record_of(run_id).get("verdict") or {}).get("ok") is (True if judged else None)


@pytest.mark.parametrize("since", ["nothing", "a yes", "another folder"])
def test_work_put_aside_and_gone_on_with_is_not_merged_by_itself(tmp_path, since):
    repo, run_id = repo_with_run(tmp_path)
    p, before = paths(), git(repo, "rev-parse", "HEAD")
    cwd = record_of(run_id)["cwd"]
    ledger.write_record(p.runs / "earlier", {"run_id": "earlier", "mode": "write", "state": "finished", "ok": True, "ts": 1,
                                             "cwd": cwd if since != "another folder" else str(repo), "dismissed": {"ts": 2}})
    changed_record(run_id, mode="write", resumed_from="earlier", resume_chain=1)
    if since == "a yes":
        verdicts.verify(p, run_id, True, "that is good")
    out = automerge.merge(p, run_id, L2, apply=True)
    said = any("run earlier, whose work it goes on with, was put aside" in x for x in out["why_not"])
    assert said == (since == "nothing"), out                              # (no review saw all of the job here, which is said too)
    assert git(repo, "rev-parse", "HEAD") == before


def test_nor_when_the_one_put_aside_changed_nothing(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    p, cwd = paths(), record_of(run_id)["cwd"]
    same = {"mode": "write", "state": "finished", "ok": True, "cwd": cwd, "result": {"status": "done"}}
    ledger.write_record(p.runs / "earlier", {**same, "run_id": "earlier", "ts": 1})
    ledger.write_record(p.runs / "between", {**same, "run_id": "between", "ts": 2, "resumed_from": "earlier", "resume_chain": 1, "dismissed": {"ts": 3}})
    changed_record(run_id, mode="write", resumed_from="between", resume_chain=2)
    for rid in ("between", run_id):
        (p.runs / rid / "undo.json").write_text(json.dumps({"began": "h t", "ended": "h t"}), encoding="utf-8")
    out = automerge.merge(p, run_id, L2, apply=True)
    assert not out["merged"] and any("run between, whose work it goes on with, was put aside" in x for x in out["why_not"]), out


def test_a_yes_said_again_tells_that_it_stays_out(tmp_path):
    _, run_id = repo_with_run(tmp_path)
    p = paths()
    changed_record(run_id, mode="write")
    (p.runs / run_id / "events.jsonl").write_text("", encoding="utf-8")
    assert "note" not in verdicts.verify(p, run_id, True, "looks right")
    verdicts.dismiss(p, run_id, "not after all")
    assert f"ccx q accept {run_id}" in verdicts.verify(p, run_id, True, "it is right")["note"] and record_of(run_id)["left_out"]


def test_a_verdict_and_the_merge_wait_for_each_other(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    before = git(repo, "rev-parse", "HEAD")
    with ledger.verdict_lock(paths(), run_id):
        out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and "somebody is giving a verdict" in out["why_not"][0], out
    assert git(repo, "rev-parse", "HEAD") == before
    real, told = autonomy.merge_branch, []

    def slow(*a, **k):
        try:
            verdicts.verify(paths(), run_id, False, "too late")
        except ValueError as e:
            told.append(str(e))
        return real(*a, **k)
    monkeypatch.setattr(autonomy, "merge_branch", slow)
    keep = autonomy.keep_merge                                               # nor before it is written down that it is in
    monkeypatch.setattr(autonomy, "keep_merge", lambda *a: (slow_word(), keep(*a)))

    def slow_word():
        with pytest.raises(ValueError, match="retry"):
            verdicts.verify(paths(), run_id, False, "too late")
        told.append("")
    assert automerge.merge(paths(), run_id, L2, apply=True)["merged"]
    assert "retry" in told[0] and len(told) == 2                             # the person hears that it was not written
    verdicts.verify(paths(), run_id, False, "it is wrong")                    # and can say it once the merge is done


def continued_work(tmp_path):
    repo, first = repo_with_run(tmp_path)
    p = paths()
    changed_record(first, mode="write", verdict={"ok": True, "ts": 1})
    (p.runs / first / "events.jsonl").touch()
    last = resume_of(first, "20261025-000100-more", mode="write", resume_chain=1)["run_id"]
    assert notin.waits(p.runs / first, record_of(first)) == repo
    return repo, first, last


def fork_of(first, **fields):
    rid = resume_of(first, "20261025-000030-fork", mode="write", resume_chain=1)["run_id"]
    changed_record(rid, **fields)
    return rid


def test_an_ordinary_resume_cannot_publish_after_the_last_look(tmp_path, monkeypatch):
    """Stop at the one-time approval, before creating a run or starting an agent."""
    from ccx import delegate
    from ccx.request import Request

    repo, first, last = continued_work(tmp_path)
    changed_record(first, to="claude", session_id="fake")
    p, real, reached = paths(), autonomy.project_moved, []

    class AtApproval(Exception):
        pass

    def stop(*args):
        with pytest.raises(landing.Busy):
            with landing.copy_lock(p, Path(record_of(first)["cwd"])):
                pytest.fail("unlocked during approval")
        reached.append("approval")
        raise AtApproval

    def start():
        req = Request("claude", "more", cwd=repo, resume_run=first, before_start=stop)
        delegate.run(req, p)

    monkeypatch.setattr(delegate, "execute", lambda *a, **kw: pytest.fail("no execution"))
    monkeypatch.setattr(delegate, "take_session", lambda *a, **kw: lambda: None)
    for name in ("_before_anything", "_agent_is_there", "check_listed", "check_left", "require_space"):
        monkeypatch.setattr(delegate, name, lambda *a, **kw: None)
    monkeypatch.setattr(delegate.firstchange, "free", lambda *a: None)
    monkeypatch.setattr(delegate.folders, "before_a_yes", lambda *a: None)

    def during_check(*args):
        with pytest.raises(delegate.SessionBusy, match="retry"):
            start()
        reached.append("busy")
        return real(*args)

    monkeypatch.setattr(autonomy, "project_moved", during_check)
    out = automerge.merge(p, last, L2, apply=True)
    assert out["merged"] and reached == ["busy"], out
    with pytest.raises(AtApproval):
        start()
    assert reached == ["busy", "approval"]
    with landing.copy_lock(p, Path(record_of(first)["cwd"])):
        pass  # the aborted approval released the copy


def test_a_hub_that_takes_no_locks_still_lets_work_go_on(tmp_path, monkeypatch):
    """#1216: no automatic merge can run there, so nothing is to be waited for."""
    from ccx import delegate
    from ccx.request import Request

    repo, first, last = continued_work(tmp_path)
    changed_record(first, to="claude", session_id="fake")
    p, head = paths(), git(repo, "rev-parse", "HEAD")

    class AtApproval(Exception):
        pass

    def stop(*args):
        raise AtApproval

    for name in ("_before_anything", "_agent_is_there", "check_listed", "check_left", "require_space"):
        monkeypatch.setattr(delegate, name, lambda *a, **kw: None)
    monkeypatch.setattr(delegate, "take_session", lambda *a, **kw: lambda: None)
    monkeypatch.setattr(delegate.firstchange, "free", lambda *a: None)
    monkeypatch.setattr(delegate.folders, "before_a_yes", lambda *a: None)
    real = oslock.take

    def no_locks(path, wait, held):
        if path.name.startswith("publish-"):
            raise oslock.Unlockable("no locks here")
        return real(path, wait, held)

    monkeypatch.setattr(oslock, "take", no_locks)
    with pytest.raises(AtApproval):
        delegate.run(Request("claude", "more", cwd=repo, resume_run=first, before_start=stop), p)
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and "cannot lock this copy" in str(out["why_not"]) and git(repo, "rev-parse", "HEAD") == head


def test_publication_in_the_same_copy_stops_a_merge_before_commit(tmp_path):
    repo, first, last = continued_work(tmp_path)
    wt, p = Path(record_of(first)["cwd"]), paths()
    before = git(wt, "rev-parse", "HEAD")
    with landing.copy_lock(p, wt):
        out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and "retry" in out["busy"]
    assert git(wt, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD") == before
    with landing.copy_lock(p, tmp_path / "elsewhere"):
        assert automerge.merge(p, last, L2, apply=True)["merged"]


@pytest.mark.parametrize("when", ["before", "last check"])
def test_a_running_fork_cannot_be_credited_with_the_merge(tmp_path, monkeypatch, when):
    repo, first, last = continued_work(tmp_path)
    p, head = paths(), git(repo, "rev-parse", "HEAD")
    fork = fork_of(first)

    def working():
        changed_record(fork, state="running", ok=False, attempts=[])

    if when == "before":
        working()
        assert not automerge.merge(p, last, L2)["can_merge"]
    else:
        real = autonomy.merges_of
        monkeypatch.setattr(autonomy, "merges_of", lambda *a: working() or real(*a))
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and any(fork in why and "retry" in why for why in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == head
    assert not any(notin.merged(p.runs / rid) for rid in (first, last, fork))
    assert not any(row.get("type") == "auto_merge" for row in ledger.rows(p))


@pytest.mark.parametrize("when", ["before", "last check"])
def test_an_unreadable_run_directory_cannot_hide_forks(tmp_path, monkeypatch, when):
    repo, first, last = continued_work(tmp_path)
    p, head = paths(), git(repo, "rev-parse", "HEAD")
    real, step = Path.iterdir, autonomy.merges_of
    blocked = when == "before"

    def directories(path):
        if blocked and path == p.runs:
            raise PermissionError("unreadable")
        return real(path)

    def meanwhile(*a):
        nonlocal blocked
        blocked = True
        return step(*a)

    monkeypatch.setattr(Path, "iterdir", directories)
    monkeypatch.setattr(autonomy, "merges_of", meanwhile)
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and not out["can_merge"] and git(repo, "rev-parse", "HEAD") == head
    assert not any(notin.merged(p.runs / rid) for rid in (first, last))


@pytest.mark.parametrize("case", ["same", "other copy", "other job", "read"])
def test_a_damaged_fork_is_checked_against_its_ledger_and_start(tmp_path, case):
    repo, first, last = continued_work(tmp_path)
    p, head = paths(), git(repo, "rev-parse", "HEAD")
    fork = fork_of(first, dismissed={"ts": 1})
    mode = "read" if case == "read" else "write"
    cwd = str(repo) if case == "other copy" else record_of(first)["cwd"]
    ledger.append_event(p, {"run_id": fork, "mode": mode, "cwd": cwd, "resume_chain": 1})
    events.append(p.runs / fork, "start", "line", {"mode": mode, "after": "separate" if case == "other job" else first})
    (p.runs / fork / "run.json").write_text("{", encoding="utf-8")
    dry = automerge.merge(p, last, L2)
    assert dry["can_merge"] == (case != "same"), dry
    if case == "same":
        out = automerge.merge(p, last, L2, apply=True)
        assert not out["merged"] and git(repo, "rev-parse", "HEAD") == head
        assert not any(row.get("type") == "auto_merge" for row in ledger.rows(p))


def test_a_damaged_run_that_nothing_else_tells_of_stops_the_merge(tmp_path):
    repo, _, last = continued_work(tmp_path)
    p, head = paths(), git(repo, "rev-parse", "HEAD")
    bare = p.runs / "20261025-000030-bare"
    bare.mkdir()                                     # a run that is only starting has no record yet: no reason to stop
    assert automerge.merge(p, last, L2)["can_merge"]
    (bare / "run.json").write_text("{", encoding="utf-8")
    dry, out = automerge.merge(p, last, L2), automerge.merge(p, last, L2, apply=True)
    assert not dry["can_merge"] and not out["merged"] and git(repo, "rev-parse", "HEAD") == head
    assert "cannot confirm the runs in this copy" in str(dry["why_not"]) and bare.name in str(dry["why_not"]), dry
    wt = record_of(last)["cwd"]                      # still said where the branch has a reason of its own
    git(wt, "checkout", "-qb", "side")
    git(wt, "commit", "-qm", "side", "--allow-empty")
    git(wt, "checkout", "-q", "-")
    git(wt, "merge", "-q", "--no-ff", "--no-edit", "side")
    why = [x for x in automerge.merge(p, last, L2)["why_not"] if "merge commit" in x]
    assert len(why) == 1 and bare.name in why[0], why


def test_a_run_whose_record_is_written_while_the_merge_looks_is_not_taken_for_a_damaged_one(tmp_path, monkeypatch):
    _, _, last = continued_work(tmp_path)
    p, real, looked = paths(), jobcost._load, []
    new = p.runs / "20261025-000030-new"
    new.mkdir()

    def load(p, name):
        found = real(p, name)
        if name == new.name and not looked:
            looked.append(found)
            (new / "run.json").write_text(json.dumps({"run_id": name, "state": "running", "mode": "write", "cwd": "/elsewhere"}),
                                          encoding="utf-8")
        return found
    monkeypatch.setattr(jobcost, "_load", load)
    assert automerge.merge(p, last, L2)["can_merge"]
    assert looked == [None]


@pytest.mark.parametrize("when", ["before", "during", "new fork"])
def test_a_dismissed_fork_that_changed_nothing_stops_the_merge(tmp_path, monkeypatch, when):
    repo, first, last = continued_work(tmp_path)
    p, before, real = paths(), git(repo, "rev-parse", "HEAD"), autonomy.merges_of
    fork = fork_of(first, kind="no_changes") if when != "new fork" else None
    if when == "before":
        assert verdicts.dismiss(p, fork)["dismissed"]
        assert not automerge.merge(p, last, L2)["can_merge"]

    def meanwhile(*args):
        if when != "before":
            assert verdicts.dismiss(p, fork or fork_of(first, kind="no_changes"))["dismissed"]
        return real(*args)

    monkeypatch.setattr(autonomy, "merges_of", meanwhile)
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and not out["can_merge"] and git(repo, "rev-parse", "HEAD") == before
    assert any((f"verify {fork} --dismiss" if fork else "runs in this copy changed") in why for why in out["why_not"])
    assert not any(row.get("type") == "auto_merge" for row in ledger.rows(p))


def test_a_fork_counts_under_lock_but_a_separate_answer_and_another_copy_do_not(tmp_path, monkeypatch):
    repo, first, last = continued_work(tmp_path)
    p, real = paths(), autonomy.project_moved
    fork = fork_of(first, kind="no_changes")
    side = resume_of(first, "20261025-000040-side", mode="write", resume_chain=0, dismissed={"ts": 1})["run_id"]
    answer = resume_of(side, "20261025-000045-more", mode="write", resume_chain=1, dismissed={"ts": 1})["run_id"]
    other = resume_of(first, "20261025-000050-away", mode="write", resume_chain=1)["run_id"]
    changed_record(other, cwd=str(repo), dismissed={"ts": 1})

    def during_check(*args):
        with pytest.raises(ValueError, match="retry"):
            verdicts.dismiss(p, fork)
        return real(*args)

    monkeypatch.setattr(autonomy, "project_moved", during_check)
    with ledger.verdict_lock(p, side), ledger.verdict_lock(p, answer), ledger.verdict_lock(p, other):
        out = automerge.merge(p, last, L2, apply=True)
    assert out["merged"], out
    assert not any(notin.merged(p.runs / rid) for rid in (side, answer, other, fork))
    assert [row["included_runs"] for row in ledger.rows(p) if row.get("type") == "auto_merge"] == [[first]]


def test_only_a_later_approval_can_override_a_dismissed_fork(tmp_path):
    _, first, last = continued_work(tmp_path)
    p = paths()
    fork = fork_of(first, dismissed={"ts": 22}, ts=20)
    changed_record(first, ts=1)
    changed_record(last, verdict={"ok": True, "ts": 30}, ts=15)
    assert notin.put_aside(automerge._decisions(p, last, record_of(last)))["run_id"] == fork
    changed_record(last, ts=25)
    assert notin.put_aside(automerge._decisions(p, last, record_of(last))) is None


def test_a_dismissal_of_the_original_before_the_last_check_stops_the_resume(tmp_path, monkeypatch):
    repo, first, last = continued_work(tmp_path)
    p, before, real = paths(), git(repo, "rev-parse", "HEAD"), autonomy.merges_of

    def meanwhile(*args):
        assert verdicts.dismiss(p, first)["left_out"]
        return real(*args)

    with monkeypatch.context() as m:
        m.setattr(autonomy, "merges_of", meanwhile)
        out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and any(f"verify {first} --dismiss" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before
    assert not any(notin.merged(p.runs / rid) or notin.last_try(p.runs / rid) for rid in (first, last))
    assert not any(row.get("type") == "auto_merge" for row in ledger.rows(p))
    verdicts.verify(p, last, True, "include the earlier work after all")
    assert automerge.merge(p, last, L2, apply=True)["merged"]
    again = verdicts.verify(p, first, True, "still good")
    assert f"already merged with run {last}" in again["note"] and "q accept" not in again["note"]


@pytest.mark.parametrize("turned_down", [None, "dismissed", "left_out"])
def test_a_yes_after_the_merge_says_that_the_work_is_in_already(tmp_path, capsys, turned_down):
    """The link was saved this time: the answer is the same as without it, also once the merge was taken back. Also for one that was
    dismissed first, before a yes to the later run took it along."""
    from ccx import cli
    from ccx.commands import delegation

    repo, first, last = continued_work(tmp_path)
    p = paths()
    if turned_down != "left_out":            # that is said of one that had been judged right
        changed_record(first, verdict=None)
    if turned_down:
        assert verdicts.dismiss(p, first)[turned_down]
        no = record_of(first)[turned_down]           # the clock of Windows may not have moved on by the yes, which has to be later
        changed_record(first, **{turned_down: {**no, "ts": no["ts"] - 1}})
        verdicts.verify(p, last, True, "include the earlier work after all")
    out = automerge.merge(p, last, L2, apply=True)
    assert out["merged"] and "warning" not in out and notin.merged(p.runs / first)

    def verify():
        capsys.readouterr()
        assert delegation._cmd_verify(cli.parse(["verify", first, "--ok", "1"])) == 0
        return json.loads(capsys.readouterr().out)

    said = verify()
    assert last in said.get("in_project", "") and "q accept" not in str(said), said
    assert notin.waits(p.runs / first, record_of(first)) is None     # and no list brings it up
    git(repo, "revert", "--no-edit", "-m", "1", out["head"])
    said = verify()
    assert "in_project" not in said and last in said["not_in_project"]["why"] and "q accept" not in str(said), said


@pytest.mark.parametrize("failure", ["read", "write"])
def test_a_failed_link_after_the_merge_does_not_lose_the_decision(tmp_path, monkeypatch, failure, capsys):
    from ccx import cli
    from ccx.commands import delegation

    repo, first, last = continued_work(tmp_path)
    p = paths()
    if failure == "write":
        changed_record(first, verdict=None, task_id=first)
        changed_record(last, task_id=first)  # ccx undo only takes out work of the same job
    read, write = notin.read_json, notin.atomic_json

    def unreadable(path):
        if path == p.runs / last / "merge.json":
            return None, "unreadable"
        return read(path)

    def unwritable(path, data):
        if path == p.runs / first / "merge.json":
            raise OSError("unwritable")
        return write(path, data)

    with monkeypatch.context() as m:
        if failure == "read":
            m.setattr(notin, "read_json", unreadable)
        else:
            m.setattr(notin, "atomic_json", unwritable)
        out = automerge.merge(p, last, L2, apply=True)
    assert out["merged"] and out["head"] == git(repo, "rev-parse", "HEAD")
    assert "already merged" in out["warning"] and first in out["warning"]
    assert not notin.merged(p.runs / first)
    row, = [x for x in ledger.rows(p) if x.get("type") == "auto_merge"]
    assert row["included_runs"] == [first] and row["run_id"] == last
    assert row == json.loads((p.runs / last / "merge.json").read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match=f"already merged with run {last}"):
        verdicts.dismiss(p, first)
    assert not notin.aside(record_of(first))
    assert not any(x.get("type") == "dismiss" for x in ledger.rows(p))
    assert notin.last_try(p.runs / last)["head"] == out["head"] and not notin.last_try(p.runs / first)
    # A later edit keeps merged_by_hand from recognising the old change. It is not part of this verdict.
    later = Path(record_of(first)["cwd"]) / "later.txt"
    later.write_text("new work", encoding="utf-8")
    capsys.readouterr()
    assert delegation._cmd_verify(cli.parse(["verify", first, "--ok", "1"])) == 0
    result = json.loads(capsys.readouterr().out)
    assert "not_in_project" not in result and "q accept" not in str(result)
    assert last in result["in_project"] and result["verdict"] is True
    assert not (repo / later.name).exists() and git(repo, "rev-parse", "HEAD") == out["head"]

    def verify_again():
        assert delegation._cmd_verify(cli.parse(["verify", first, "--ok", "1"])) == 0
        return json.loads(capsys.readouterr().out)

    if failure == "read":
        git(repo, "revert", "--no-edit", "-m", "1", out["head"])
    else:
        from ccx import landed
        undone = landed.undo(p, last, apply=True)
        assert undone["applied"] and undone["taken_out_of"] == row["into"], undone
    assert (repo / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    reverted = verify_again()
    assert "in_project" not in reverted and "q accept" not in str(reverted)
    assert last in reverted["not_in_project"]["why"] and "撤" in reverted["not_in_project"]["why"]
    git(repo, "revert", "--no-edit", "HEAD")
    assert "y0 = 0" in (repo / "a.py").read_text(encoding="utf-8")
    assert last in verify_again()["in_project"]
    if failure == "write":
        # An old ccx undo must not outweigh an exact restoration if git cannot simulate it.
        from ccx import stillthere
        real = stillthere.merge_tree

        def unavailable_once(*args):
            m.setattr(stillthere, "merge_tree", real)
            return None

        with monkeypatch.context() as m:
            m.setattr(stillthere, "merge_tree", unavailable_once)
            restored = verify_again()
        assert last in restored.get("in_project", ""), restored

        (repo / "a.py").write_text("x = 1\ny0 = 0\n", encoding="utf-8")
        git(repo, "commit", "-qam", "keep only part of the restored change")
        partial = verify_again()
        assert last in partial["project_status_unknown"]["why"] and "q accept" not in str(partial)
        git(repo, "revert", "--no-edit", "HEAD")

    git(repo, "checkout", "-qb", "other")
    git(repo, "revert", "--no-edit", "-m", "1", out["head"])
    assert last in verify_again()["in_project"]  # only the other branch lost the change

    # The merge is still in HEAD, but there is no longer a branch by the recorded name.
    git(repo, "branch", "-m", row["into"], "renamed")
    unclear = verify_again()
    assert "in_project" not in unclear and "not_in_project" not in unclear and "q accept" not in str(unclear)
    assert last in unclear["project_status_unknown"]["why"]
    assert later.read_text(encoding="utf-8") == "new work" and not (repo / later.name).exists()


@pytest.mark.parametrize("expanded", [False, True])
def test_a_renamed_addition_is_not_proof_of_a_reversal(tmp_path, monkeypatch, expanded):
    from ccx import queuerules

    repo, first, last = continued_work(tmp_path)
    wt = Path(record_of(last)["cwd"])
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")
    (wt / "new.py").write_text("value = 42\n", encoding="utf-8")
    changed_record(last, checked_tree=full_tree(wt))
    monkeypatch.setattr(notin, "merged_with", lambda *a: None)  # earlier run has just the ledger row
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"] and out["files"] == ["new.py"], out
    git(repo, "mv", "new.py", "renamed.py")
    if expanded:  # Git need not recognise a rename when much more was added at the same time.
        (repo / "renamed.py").write_text("value = 42\n" + "# more work\n" * 20, encoding="utf-8")
    git(repo, "commit", "-qam", "rename the new file")
    receipt = queuerules.record_run_verdict(record_of(first), p=paths())
    assert "not_in_project" not in receipt and "q accept" not in str(receipt), receipt
    assert last in receipt["project_status_unknown"]["why"]


def test_a_failed_second_diff_cannot_hide_moved_work(tmp_path, monkeypatch):
    from ccx import queuerules, stillthere

    repo, first, last = continued_work(tmp_path)
    monkeypatch.setattr(notin, "merged_with", lambda *a: None)
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"], out
    base = git(repo, "rev-parse", "HEAD^1")
    git(repo, "mv", "a.py", "moved.py")
    git(repo, "checkout", base, "--", "a.py")  # the old name still exists, so no rename in git's log
    git(repo, "commit", "-qm", "keep the merged version under another name")
    tip = git(repo, "rev-parse", "HEAD")
    assert git(repo, "rev-parse", "HEAD:moved.py") == git(repo, "rev-parse", "HEAD^:a.py")
    real, seen = stillthere.git, False

    def once(root, *args):
        nonlocal seen
        if "diff-tree" in args and args[-2:] == (base, tip):
            if seen:
                return 1, "could not repeat the comparison"
            seen = True
        return real(root, *args)

    monkeypatch.setattr(stillthere, "git", once)
    receipt = queuerules.record_run_verdict(record_of(first), p=paths())
    assert "not_in_project" not in receipt and "q accept" not in str(receipt), receipt
    assert last in receipt["project_status_unknown"]["why"]


def test_only_the_recorded_branch_back_at_the_first_parent_proves_a_reversal(tmp_path, monkeypatch):
    from ccx import queuerules

    repo, first, last = continued_work(tmp_path)
    monkeypatch.setattr(notin, "merged_with", lambda *a: None)
    out = automerge.merge(paths(), last, L2, apply=True)
    assert out["merged"], out
    base = git(repo, "rev-parse", "HEAD^1")
    git(repo, "checkout", "-qb", "other", base)
    assert last in queuerules.record_run_verdict(record_of(first), p=paths())["in_project"]
    git(repo, "commit", "--allow-empty", "-qm", "same tree, different history")
    git(repo, "update-ref", "refs/heads/work", "HEAD", out["head"])
    assert "project_status_unknown" in queuerules.record_run_verdict(record_of(first), p=paths())
    git(repo, "update-ref", "refs/heads/work", base, "HEAD")
    receipt = queuerules.record_run_verdict(record_of(first), p=paths())
    assert last in receipt.get("not_in_project", {}).get("why", ""), receipt
    assert "撤" in receipt["not_in_project"]["why"] and "q accept" not in str(receipt)


def test_a_merge_without_a_known_commit_cannot_confirm_an_earlier_run(tmp_path):
    from ccx import queuerules

    repo, first, last = continued_work(tmp_path)
    p = paths()
    ledger.append_event(p, {"type": "auto_merge", "run_id": last, "included_runs": [first], "repo": str(repo),
                            "into": "?", "head": None, "from": None, "off_target": True})
    receipt = queuerules.record_run_verdict(record_of(first), p=p)
    assert last in receipt["project_status_unknown"]["why"]
    assert "in_project" not in receipt and "q accept" not in str(receipt)


def test_old_links_still_count_but_unrelated_merge_rows_do_not(tmp_path):
    repo, first, last = continued_work(tmp_path)
    p = paths()
    old = {"type": "auto_merge", "repo": str(repo), "run_id": last, "head": git(repo, "rev-parse", "HEAD")}
    for extra in ({}, {"included_runs": first}, {"included_runs": ["another"]},
                  {"included_runs": [first], "repo": str(tmp_path)}, {"included_runs": [first], "type": "accept"}):
        ledger.append_event(p, {**old, **extra})
    assert verdicts.dismiss(p, first)["left_out"]
    autonomy.keep_merge(p, first, {**old, "with": last})
    with pytest.raises(ValueError, match=f"already merged with run {last}"):
        verdicts.dismiss(p, first)
    assert f"already merged with run {last}" in verdicts.verify(p, first, True)["note"]


@pytest.mark.parametrize("judged", [True, False])
def test_a_resume_holds_the_original_decision_until_the_merge_is_recorded(tmp_path, monkeypatch, judged):
    repo, first, last = continued_work(tmp_path)
    if not judged:
        changed_record(first, verdict=None)
    p, before = paths(), git(repo, "rev-parse", "HEAD")
    real, save, refused = autonomy.project_moved, autonomy.keep_merge, []

    def dismiss():
        try:
            verdicts.dismiss(p, first)
        except ValueError as e:
            refused.append(str(e))

    def during_check(*args):
        dismiss()
        return real(*args)

    def during_save(*args):
        dismiss()
        return save(*args)

    monkeypatch.setattr(autonomy, "project_moved", during_check)
    monkeypatch.setattr(autonomy, "keep_merge", during_save)
    out = automerge.merge(p, last, L2, apply=True)
    assert not notin.aside(record_of(first)) or git(repo, "rev-parse", "HEAD") == before
    assert out["merged"] and len(refused) == 2 and all("retry" in why for why in refused), (out, refused)
    with pytest.raises(ValueError, match=f"already merged with run {last}"):
        verdicts.dismiss(p, first)
    assert not notin.aside(record_of(first)) and not notin.waits(p.runs / first, record_of(first))
    assert [(x["run_id"], x["head"]) for x in ledger.rows(p) if x.get("type") == "auto_merge"] == [(last, out["head"])]
    assert notin.last_try(p.runs / last)["head"] == out["head"] and not notin.last_try(p.runs / first)


def test_another_copy_and_an_earlier_merge_are_not_claimed_by_the_resume(tmp_path):
    repo, first, middle = continued_work(tmp_path)
    last = resume_of(middle, "20261025-000200-next", mode="write", resume_chain=2)["run_id"]
    p = paths()
    changed_record(middle, cwd=str(repo), dismissed={"ts": 2})
    old = {"result": "by_hand", "at": git(repo, "rev-parse", "HEAD")}
    autonomy.keep_merge(p, first, old)
    with ledger.verdict_lock(p, middle):
        out = automerge.merge(p, last, L2, apply=True)
    assert out["merged"], out
    assert json.loads((p.runs / first / "merge.json").read_text(encoding="utf-8")) == old
    assert not notin.merged(p.runs / middle) and not notin.last_try(p.runs / middle)


def test_a_busy_earlier_decision_releases_the_locks_already_taken(tmp_path, monkeypatch):
    repo, first, middle = continued_work(tmp_path)
    last = resume_of(middle, "20261025-000000-aaaa", mode="write", resume_chain=2)["run_id"]
    p, before = paths(), git(repo, "rev-parse", "HEAD")
    lock, order = ledger.verdict_lock, []

    @contextmanager
    def busy(p, rid, *, required=False):
        order.append(rid)
        if rid == middle:
            raise oslock.Unlockable("busy")
        with lock(p, rid, required=required):
            yield

    with monkeypatch.context() as m:
        m.setattr(ledger, "verdict_lock", busy)
        out = automerge.merge(p, last, L2, apply=True)
    assert order == sorted([first, middle, last])
    assert not out["merged"] and middle in out["why_not"][0] and git(repo, "rev-parse", "HEAD") == before
    with lock(p, first, required=True), lock(p, last, required=True):
        assert not any(notin.merged(p.runs / rid) for rid in order)


def test_a_resume_that_loses_an_earlier_decision_during_the_commit_stops(tmp_path, monkeypatch):
    repo, first, last = continued_work(tmp_path)
    p, before, real = paths(), git(repo, "rev-parse", "HEAD"), autonomy.merges_of

    def meanwhile(*args):
        changed_record(first, cwd=str(repo))
        return real(*args)

    monkeypatch.setattr(autonomy, "merges_of", meanwhile)
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and not out["can_merge"] and git(repo, "rev-parse", "HEAD") == before
    assert not any(row.get("type") == "auto_merge" for row in ledger.rows(p))


def test_a_wrong_id_in_the_original_record_cannot_credit_an_unrelated_run(tmp_path):
    repo, first, last = continued_work(tmp_path)
    p, before = paths(), git(repo, "rev-parse", "HEAD")
    ledger.write_record(p.runs / "other", {"run_id": "other", "mode": "write", "cwd": str(repo)})
    ledger.write_record(p.runs / first, {**record_of(first), "run_id": "other"})
    out = automerge.merge(p, last, L2, apply=True)
    assert not out["merged"] and git(repo, "rev-parse", "HEAD") == before
    assert not notin.merged(p.runs / "other")


def test_a_write_after_the_add_stays_out_of_the_commit_and_the_merge_is_of_the_checked_content(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def edit():
        with (wt / "a.py").open("a", encoding="utf-8") as f:
            f.write("z = 1\n")
    done = write_during(monkeypatch, wt, ("commit",), edit)     # after `git add -A`: committed only if it was staged
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    # the edit came after the add, so the commit still holds the checked content: merged without it
    assert out["merged"], out
    assert "z = 1" not in git(repo, "show", "HEAD:a.py")
    assert git(repo, "rev-parse", "HEAD") != before


def test_a_failed_git_add_is_not_committed_or_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, seen = autonomy._git, []

    def failing(cwd, *args, **kw):
        if not kw.get("env") and Path(cwd) == wt and args[:2] == ("add", "-A"):
            seen.append(1)
            return 1, "fatal: unable to create index.lock"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", failing)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert seen, "the failure was not injected"
    assert not out["merged"] and not out["can_merge"], out
    assert any("could not commit the worktree" in x and "git add -A failed" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_only_untracked_files_are_committed_and_merged_even_when_git_hides_them(tmp_path):
    repo, run_id = repo_with_run(tmp_path, lines=0)
    wt = Path(record_of(run_id)["cwd"])
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")
    (wt / "new.py").write_text("n = 1\n" * 5, encoding="utf-8")
    from ccx.workspace import full_tree
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    import json
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    git(repo, "config", "status.showUntrackedFiles", "no")   # shared with the worktree through the common config
    assert git(wt, "status", "--porcelain") == ""             # what the old check looked at: nothing to commit
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out
    assert (repo / "new.py").read_text(encoding="utf-8") == "n = 1\n" * 5


def test_work_committed_already_is_merged_at_the_commit_that_was_checked(tmp_path, monkeypatch):
    """A commit that lands on the branch after the one being merged was picked is not carried along."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the checked content, committed")
    picked = git(wt, "rev-parse", "HEAD")
    real, injected = autonomy.committed_matches, []

    def late_commit(w, sha, checked, *left_out):
        ok = real(w, sha, checked, *left_out)
        injected.append(1)
        (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
        git(wt, "add", "later.py")
        git(wt, "commit", "-qm", "someone adds a commit right after")
        return ok

    monkeypatch.setattr(autonomy, "committed_matches", late_commit)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert injected, "the later commit was not injected"
    assert out["merged"], out
    assert not (repo / "later.py").exists()                                      # not merged
    assert git(repo, "rev-parse", "HEAD^2") == picked                              # the merge's second parent
    assert (wt / "later.py").exists() and git(wt, "rev-parse", "HEAD") != picked   # and it stays on the branch


def test_work_committed_already_but_changed_by_a_later_commit_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    git(wt, "commit", "-qam", "the checked content, committed")
    # a later commit before the merge is started: the first comparison already refuses it (#1054), and nothing moves
    (wt / "later.py").write_text("z = 1\n", encoding="utf-8")
    git(wt, "add", "later.py")
    git(wt, "commit", "-qm", "after the check")
    before = git(repo, "rev-parse", "HEAD")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"], out
    assert git(repo, "rev-parse", "HEAD") == before


def track_ccx_file(repo, run_id, wt):
    """A `.ccx/notes.md` tracked on the project's branch (`git add -f`) and in the worktree, with the run's
    fingerprint and start record taken again after it (the run is meant to have started from there)."""
    (repo / ".ccx").mkdir(exist_ok=True)
    (repo / ".ccx" / "notes.md").write_text("n\n", encoding="utf-8")
    git(repo, "add", "-f", ".ccx/notes.md")
    git(repo, "commit", "-qm", "tracked .ccx")
    git(wt, "merge", "-q", "--ff-only", git(repo, "rev-parse", "HEAD"))
    (paths().runs / run_id / "undo.json").write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")


@pytest.mark.parametrize("tracked", [False, True])
def test_a_ccx_folder_the_run_did_not_touch_does_not_stop_the_merge(tmp_path, tracked):
    """The whole-tree comparison takes a tracked `.ccx/` file as indexed, so an untouched one is no difference."""
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    if tracked:
        track_ccx_file(repo, run_id, wt)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert out["merged"], out


def test_a_write_to_a_tracked_ccx_file_in_the_window_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    track_ccx_file(repo, run_id, wt)
    before = git(repo, "rev-parse", "HEAD")
    done = write_during(monkeypatch, wt, ("add", "-A"),
                        lambda: (wt / ".ccx" / "notes.md").write_text("changed in the window\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    assert not out["merged"] and any("not what the check and review saw" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "show", "HEAD:.ccx/notes.md") == "n"


def test_a_new_ccx_file_in_the_window_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def write():
        (wt / ".ccx").mkdir(exist_ok=True)
        (wt / ".ccx" / "autonomy.toml").write_text('level = "L2"\n', encoding="utf-8")
    done = write_during(monkeypatch, wt, ("add", "-A"), write)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the write was not injected"
    assert not out["merged"] and any("not what the check and review saw" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and not (repo / ".ccx").exists()


def test_a_commit_that_fails_without_a_word_is_an_error_not_a_success(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before, tip = git(repo, "rev-parse", "HEAD"), git(wt, "rev-parse", "HEAD")
    real, seen = autonomy._git, []

    def silent(cwd, *args, **kw):
        if not kw.get("env") and Path(cwd) == wt and "commit" in args:
            seen.append(1)
            return 1, ""                   # a hook that prints nothing and exits 1
        return real(cwd, *args, **kw)

    monkeypatch.setattr(autonomy, "_git", silent)
    err = autonomy.commit_sha(wt, "x")[1]                # what `ccx q accept` calls
    assert seen and err and "git commit failed" in err, err
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert len(seen) == 2, "the commit was not stubbed in the merge"
    assert not out["merged"] and any("could not commit the worktree" in x and "git commit failed" in x
                                     for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before and git(wt, "rev-parse", "HEAD") == tip


def test_a_commit_that_came_and_went_on_the_branch_while_committing_is_not_merged(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    before = git(repo, "rev-parse", "HEAD")

    def other_commit():     # plumbing, so the staged files stay staged: an empty commit on top of HEAD
        git(wt, "update-ref", "HEAD", git(wt, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "someone else's"))
    done = write_during(monkeypatch, wt, ("commit",), other_commit)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert done, "the commit was not injected"
    assert not out["merged"] and any("the branch moved while the worktree was being committed" in x
                                     for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before


def test_a_commit_with_two_parents_is_not_merged(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    (repo / "later-on-target.txt").write_text("t\n", encoding="utf-8")      # on the target branch after the worktree
    git(repo, "add", "later-on-target.txt")
    git(repo, "commit", "-qm", "added to the target branch")
    before = git(repo, "rev-parse", "HEAD")
    git(wt, "merge", "-s", "ours", "--no-commit", "work")                 # an unfinished merge state in the worktree
    assert git(wt, "status", "--porcelain") == "M a.py"                    # status still shows only the one change
    rec = record_of(run_id)
    rec["checked_tree"] = full_tree(wt)
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    out = automerge.merge(paths(), run_id, L2, apply=True)
    assert not out["merged"] and not out["can_merge"], out
    assert any("parents" in x for x in out["why_not"]), out
    assert git(repo, "rev-parse", "HEAD") == before
    assert (repo / "later-on-target.txt").exists()


def test_the_next_step_after_a_mismatch_keeps_the_reminder_that_a_resume_does_not_review_it(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    wt = Path(record_of(run_id)["cwd"])
    done = write_during(monkeypatch, wt, ("add", "-A"), lambda: (wt / "late.py").write_text("z = 1\n", encoding="utf-8"))
    out = automerge.merge(paths(), run_id, L2, apply=True)
    why = " ".join(out["why_not"])
    assert done and "#1071" in why and "show " in why and " diff " in why and "commit hook" in why, out


def test_git_that_cannot_read_the_commit_is_not_reported_as_a_change(tmp_path, monkeypatch):
    repo, run_id = repo_with_run(tmp_path)
    real = autonomy.committed_matches                                # kept before the stand-in goes in
    monkeypatch.setattr(autonomy, "committed_matches", lambda *a: None)
    out = automerge.merge(paths(), run_id, L2, apply=True)
    why = " ".join(out["why_not"])
    assert not out["merged"] and "cannot tell what was committed" in why and "changed while" not in why, out
    assert " diff " not in why                                       # no diff to point at when nothing was read
    wt = Path(record_of(run_id)["cwd"])
    assert real(wt, "0" * 40, "x") is None                           # the real function: unreadable -> None
