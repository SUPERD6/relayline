"""#890: a resume that cannot join its predecessor's chain only because untracked files appeared in between (a tool
cache that is not ignored, such as `__pycache__/`, or another session's new file) records `chain_gap` in its undo.json,
and `ccx undo <first run>` then undoes that resume together with the first run. The chain test itself, the resume's own
review and `ccx undo <resume>` stay as they were. Real git in a temp folder, a temp hub; the end-to-end test uses the
fake codex and real `py_compile` for the cache."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import ledger, ui, workspace
from ccx.config import Paths
from ccx.workspace import chain_snapshot, mark_run_end, undo, undo_snapshot

FIRST, SECOND, THIRD, FOURTH = ("20261209-1000%02d-r890%s" % (n, c) for n, c in ((1, "a"), (2, "b"), (3, "c"), (4, "d")))


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def text(path):
    return Path(path).read_text(encoding="utf-8")


def put(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "maintenance.auto", "false")    # left running after a commit it makes and removes files in .git while
    _git(repo, "config", "gc.auto", "0")                 # test_undo_posix_1491.py lists the whole folder (git 2.56, #2032)
    for n in ("mine.py", "helpers.py", "other.txt"):
        put(repo / n, "orig\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo, Paths(hub=tmp_path / "hub")


def run(repo, p, rid, work, prev=None, finish=True, verdict=None, said=()):
    """One write run as delegate makes it: the snapshot (chain_snapshot for a resume), the work, the end record."""
    d = p.runs / rid
    d.mkdir(parents=True)
    rec = {"run_id": rid, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
           "result": {"status": "done", "files_changed": list(said)}, **({"resumed_from": prev} if prev else {})}
    if verdict is not None:
        rec["verdict"] = verdict
    snap = chain_snapshot(p, rec, repo, prev) if prev else undo_snapshot(repo)
    (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
    work()
    if finish:
        mark_run_end(d, repo)
    ledger.write_record(d, rec)
    return json.loads((d / "undo.json").read_text(encoding="utf-8"))


def first_run(repo, p):
    def work():
        put(repo / "mine.py", "one\n")
        put(repo / "new_a.py", "first new\n")
    return run(repo, p, FIRST, work)


def cache(repo, name="__pycache__/mine.cpython-311.pyc"):
    put(repo / name, "bytecode\n")


def resume(repo, p, rid, prev, finish=True, **kw):
    def work():
        put(repo / "mine.py", f"by {rid[-1]}\n")
        put(repo / "helpers.py", f"by the resume {rid[-1]}\n")
        put(repo / f"resume_{rid[-1]}.py", "resume new\n")
    return run(repo, p, rid, work, prev=prev, finish=finish, **kw)


def after_cache(env):
    """The scenario: a run, a tool cache that is not ignored, a resume that therefore breaks away from the chain."""
    repo, p = env
    first_run(repo, p)
    cache(repo)
    snap = resume(repo, p, SECOND, FIRST)
    return repo, p, snap


# ---- the record --------------------------------------------------------------------------------------------------
def test_the_resume_stays_broken_and_records_what_was_added(env):
    repo, p, snap = after_cache(env)
    assert snap["chain_broken"] and "chain_from" not in snap
    assert snap["chain_gap"] == {"after": FIRST, "added": ["__pycache__/mine.cpython-311.pyc"]}


def edit_tracked(repo):
    put(repo / "other.txt", "the lead's edit\n")


def stage_new(repo):
    put(repo / "staged.py", "x\n")
    _git(repo, "add", "staged.py")


def commit(repo):
    put(repo / "other.txt", "committed\n")
    _git(repo, "commit", "-qam", "lead")


def delete_untracked(repo):
    (repo / "new_a.py").unlink()


@pytest.mark.parametrize("change", [edit_tracked, stage_new, commit, delete_untracked])
def test_any_other_change_in_between_records_no_gap_and_undo_keeps_todays_answer(env, change):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    change(repo)
    snap = resume(repo, p, SECOND, FIRST)
    assert snap["chain_broken"] and "chain_gap" not in snap
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "went on from this one" in json.dumps(dry)


def test_a_new_name_that_meets_a_path_the_chain_tracked_is_no_gap(env):
    repo, p = env

    def work():
        _git(repo, "rm", "-q", "helpers.py")
    run(repo, p, FIRST, work)
    put(repo / "HELPERS.py", "somebody else's new file\n")        # case differs only: one file on some systems
    snap = resume(repo, p, SECOND, FIRST)
    assert snap["chain_broken"] and "chain_gap" not in snap


def test_a_resume_whose_predecessor_has_no_end_record_records_no_gap(env):
    repo, p = env
    run(repo, p, FIRST, lambda: put(repo / "mine.py", "one\n"), finish=False)       # killed
    cache(repo)
    assert "chain_gap" not in resume(repo, p, SECOND, FIRST)


def test_a_resume_that_did_join_the_chain_carries_no_gap_of_its_own(env):
    repo, p, snap = after_cache(env)
    third = resume(repo, p, THIRD, SECOND)                              # nothing in between: joins SECOND's chain
    assert third["chain_from"] == SECOND and "chain_gap" not in third


# ---- undoing the first run ------------------------------------------------------------------------------------------
def test_undoing_the_first_run_takes_the_resume_along_and_leaves_the_cache(env):
    repo, p, _ = after_cache(env)
    dry = undo(p, FIRST)
    assert dry["also_undone"] == [SECOND] and "left_alone" not in dry and dry["applied"] is False
    assert dry["restore"] == ["helpers.py", "mine.py"] and dry["move_aside"] == ["new_a.py", "resume_b.py"]
    assert "mine.cpython-311.pyc" in dry["warning"] and "left as they are" in dry["warning"]
    out = undo(p, FIRST, apply=True)
    assert out["applied"] is True and out["also_undone"] == [SECOND]
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"
    assert not (repo / "new_a.py").exists() and not (repo / "resume_b.py").exists()
    assert text(repo / "__pycache__" / "mine.cpython-311.pyc") == "bytecode\n"          # in between: as it was
    assert (repo / ".ccx" / "undo" / FIRST / "resume_b.py").exists()
    for rid in (FIRST, SECOND):                                          # the resume is recorded as undone too
        done = json.loads((p.runs / rid / "undone.json").read_text(encoding="utf-8"))
        assert done["wrong"] is False
    assert json.loads((p.runs / SECOND / "undone.json").read_text(encoding="utf-8"))["undone_with"] == FIRST


def test_undoing_the_resume_afterwards_changes_nothing(env):
    repo, p, _ = after_cache(env)
    undo(p, FIRST, apply=True)
    again = undo(p, SECOND, apply=True)
    assert again["restore"] == [] and again["move_aside"] == [] and again["applied"] is False
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"


def test_the_old_two_step_order_still_takes_everything_back(env):
    repo, p, _ = after_cache(env)
    out = undo(p, SECOND, apply=True)                                    # the resume alone: as before
    assert "also_undone" not in out
    undo(p, FIRST, apply=True)
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"
    assert not (repo / "new_a.py").exists() and not (repo / "resume_b.py").exists()


def test_wrong_is_recorded_for_the_run_asked_about_only(env):
    repo, p, _ = after_cache(env)
    out = undo(p, FIRST, apply=True, wrong=True)
    assert "only %s is recorded as wrong" % FIRST in out["wrong_scope"]
    assert json.loads((p.runs / FIRST / "undone.json").read_text(encoding="utf-8"))["wrong"] is True
    assert json.loads((p.runs / SECOND / "undone.json").read_text(encoding="utf-8"))["wrong"] is False
    assert not (p.runs / SECOND / "run.json").read_text(encoding="utf-8").count('"verdict"')


def test_a_file_changed_after_the_resume_ended_is_left_whole(env):
    repo, p, _ = after_cache(env)
    put(repo / "mine.py", "the lead, afterwards\n")
    out = undo(p, FIRST, apply=True)
    assert out["also_undone"] == [SECOND] and out["left_alone"] == ["mine.py"]
    assert text(repo / "mine.py") == "the lead, afterwards\n" and text(repo / "helpers.py") == "orig\n"


def test_a_file_another_session_put_down_in_between_is_not_touched_or_undone(env):
    repo, p = env
    first_run(repo, p)
    put(repo / "other_session.txt", "not ours\n")
    resume(repo, p, SECOND, FIRST)
    out = undo(p, FIRST, apply=True)
    assert out["also_undone"] == [SECOND] and "other_session.txt" in out["warning"]
    assert text(repo / "other_session.txt") == "not ours\n" and "other_session.txt" not in out["move_aside"]


def test_a_third_and_a_fourth_run_follow_one_another_to_a_fixed_point(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    cache(repo, "__pycache__/helpers.cpython-311.pyc")
    third = resume(repo, p, THIRD, SECOND)                              # a gap again, after the second
    assert third["chain_gap"]["after"] == SECOND
    fourth = resume(repo, p, FOURTH, THIRD)                             # joins the third's chain
    assert fourth["chain_from"] == THIRD
    dry = undo(p, FIRST)
    assert dry["also_undone"] == [SECOND, THIRD, FOURTH] and "left_alone" not in dry
    undo(p, FIRST, apply=True)
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"
    assert sorted(f.name for f in repo.iterdir() if f.name not in (".git", ".ccx")) == [
        "__pycache__", "helpers.py", "mine.py", "other.txt"]
    for rid in (FIRST, SECOND, THIRD, FOURTH):
        assert (p.runs / rid / "undone.json").exists()


def test_a_later_gap_whose_names_meet_this_runs_base_is_not_followed(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    cache(repo, "__pycache__/helpers.cpython-311.pyc")
    resume(repo, p, THIRD, SECOND)
    assert undo(p, FIRST)["also_undone"] == [SECOND, THIRD]
    f = p.runs / THIRD / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["chain_gap"]["added"].append("OTHER.txt")                       # a name the first run's base tracks (as other.txt)
    f.write_text(json.dumps(rec), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry                                      # the checkout of that base could hit it
    assert "went on from this one" in json.dumps(dry)                    # and the old answer, with the order, is back


def test_meets_tracked_looks_at_the_name_and_the_folders_above_and_below_it(env):
    repo, p = env
    put(repo / "pkg" / "mod.py", "x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "pkg")
    base = undo_snapshot(repo)["base"]
    meets = workspace._meets_tracked
    assert meets(repo, base, ["mine.py"]) and meets(repo, base, ["MINE.PY"])          # the name, folded
    assert meets(repo, base, ["mine.py/inner.txt"])                                  # below a tracked file
    assert meets(repo, base, ["pkg"])                                                # above a tracked file
    assert not meets(repo, base, ["pkg/other.py", "__pycache__/x.pyc", "new.py"])
    assert meets(repo, "0" * 40, ["new.py"])                                         # git cannot say: counts as meeting


# ---- not taken along ----------------------------------------------------------------------------------------------
def test_a_resume_with_a_verdict_from_the_lead_is_not_taken_along(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST, verdict={"ok": True, "ts": time.time(), "note": "looks right"})
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and dry["left_alone"] == [
        "__pycache__/mine.cpython-311.pyc", "helpers.py", "mine.py", "resume_b.py"]
    assert "went on from this one" in json.dumps(dry)


def test_a_soft_verdict_does_not_count(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST, verdict={"ok": True, "soft": True, "ts": time.time()})
    assert undo(p, FIRST)["also_undone"] == [SECOND]


def test_a_merged_resume_is_not_taken_along(env):
    repo, p, _ = after_cache(env)
    (p.runs / SECOND / "merge.json").write_text(json.dumps({"result": "merged"}), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "left_alone" in dry


def test_a_resume_that_was_undone_by_itself_is_not_taken_along(env):
    repo, p, _ = after_cache(env)
    (p.runs / SECOND / "undone.json").write_text(json.dumps({"ts": time.time(), "wrong": False}), encoding="utf-8")
    assert "also_undone" not in undo(p, FIRST)


def test_a_resume_without_an_end_record_is_not_taken_along(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST, finish=False)                         # killed, or still running
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "mine.py" in dry["left_alone"]


def test_a_link_of_the_resumes_chain_without_an_end_record_keeps_the_whole_group_out(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    resume(repo, p, THIRD, SECOND, finish=False)                         # joins the second's chain, then dies
    assert "also_undone" not in undo(p, FIRST)


def test_a_later_gap_after_a_run_that_stays_behind_is_not_followed(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST, verdict={"ok": True, "ts": time.time()})
    cache(repo, "__pycache__/helpers.cpython-311.pyc")
    resume(repo, p, THIRD, SECOND)
    assert "also_undone" not in undo(p, FIRST)


def test_a_piece_undo_takes_nothing_along(env):
    repo, p, _ = after_cache(env)
    snap = json.loads((p.runs / FIRST / "undo.json").read_text(encoding="utf-8"))
    assert snap["base"]
    from ccx import pieces as m
    orig = m.piece_files
    m.piece_files = lambda rec, piece: ["mine.py"]
    try:
        dry = undo(p, FIRST, piece="a")
    finally:
        m.piece_files = orig
    assert "also_undone" not in dry


def test_records_without_chain_gap_behave_as_before(env):
    repo, p, _ = after_cache(env)
    with_gap = undo(p, FIRST)
    f = p.runs / SECOND / "undo.json"
    old = json.loads(f.read_text(encoding="utf-8"))
    del old["chain_gap"]                                                  # a record written before this change
    f.write_text(json.dumps(old), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "also_undone" in with_gap
    assert dry["restore"] == [] and dry["move_aside"] == ["new_a.py"]
    assert dry["left_alone"] == ["__pycache__/mine.cpython-311.pyc", "helpers.py", "mine.py", "resume_b.py"]
    msg = dry["warning"]
    assert f"run(s) {SECOND} went on from this one but count on their own" in msg
    assert msg.index(f"ccx undo {SECOND} --apply") < msg.index(f"ccx undo {FIRST} --apply")


# ---- a partial undo, finished in the order the answer gives ---------------------------------------------------------
def test_a_partial_undo_is_finished_in_the_order_the_answer_gave(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    put(repo / "other.txt", "the lead's edit\n")                           # a tracked file: the next one breaks, no gap
    third = resume(repo, p, THIRD, SECOND)
    assert third["chain_broken"] and "chain_gap" not in third
    out = undo(p, FIRST, apply=True)
    assert out["also_undone"] == [SECOND] and out["applied"] is True
    assert "mine.py" in out["left_alone"] and "resume_c.py" in out["left_alone"]
    warning = out["warning"]
    assert f"run(s) {THIRD} went on from this one" in warning
    assert warning.index(f"ccx undo {THIRD} --apply") < warning.index(f"ccx undo {FIRST} --apply")
    second = json.loads((p.runs / SECOND / "undone.json").read_text(encoding="utf-8"))
    assert second["undone_with"] == FIRST and "mine.py" in second["not_undone"]         # not clean, and it says so
    assert undo(p, THIRD, apply=True)["applied"] is True                    # the order the answer gave
    again = undo(p, FIRST, apply=True)
    assert again["also_undone"] == [SECOND]                                 # still part of it, though marked undone
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"
    assert text(repo / "other.txt") == "the lead's edit\n"                  # the lead's own edit stays
    assert not (repo / "resume_b.py").exists() and not (repo / "resume_c.py").exists()


def test_a_run_undone_by_itself_is_not_taken_along_even_when_it_names_another_run(env):
    repo, p, _ = after_cache(env)
    (p.runs / SECOND / "undone.json").write_text(
        json.dumps({"ts": time.time(), "wrong": False, "undone_with": "some-other-run"}), encoding="utf-8")
    assert "also_undone" not in undo(p, FIRST)


def test_a_failing_gap_check_costs_the_resume_nothing_but_the_gap(env, monkeypatch):
    repo, p = env
    first_run(repo, p)
    cache(repo)

    def boom(*a, **k):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "odd name")
    monkeypatch.setattr(workspace, "_meets_tracked", boom)
    snap = resume(repo, p, SECOND, FIRST)
    assert snap["chain_broken"] and snap["base"] and "chain_gap" not in snap     # the snapshot is still there
    # #943: the failure leaves a trace in undo.json: the kind of error and a short message, nothing else
    assert snap["chain_gap_error"].startswith("UnicodeDecodeError: ") and len(snap["chain_gap_error"]) < 300


def test_a_resume_that_joins_the_chain_does_not_inherit_chain_gap_error(env, monkeypatch):
    repo, p = env                                                                # (#948 review)
    first_run(repo, p)
    cache(repo)
    with monkeypatch.context() as m:
        m.setattr(workspace, "_meets_tracked", lambda *a, **k: 1 / 0)
        second = resume(repo, p, SECOND, FIRST)
    assert "chain_gap_error" in second
    third = resume(repo, p, THIRD, SECOND)                                       # tree unchanged: joins SECOND's chain
    assert third["chain_from"] == SECOND
    assert "chain_gap_error" not in third and "chain_gap" not in third


def test_a_gap_check_that_works_leaves_no_error_field(env):
    repo, p, snap = after_cache(env)
    assert "chain_gap" in snap and "chain_gap_error" not in snap


@pytest.mark.parametrize("damage", ["no_added", "added_not_a_list", "after_not_a_name"])
def test_a_chain_gap_that_is_not_whole_joins_nothing(env, damage):
    repo, p, _ = after_cache(env)
    f = p.runs / SECOND / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    if damage == "no_added":
        del rec["chain_gap"]["added"]
    elif damage == "added_not_a_list":
        rec["chain_gap"]["added"] = "__pycache__"
    else:
        rec["chain_gap"]["after"] = None
    f.write_text(json.dumps(rec), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry
    assert "__pycache__/mine.cpython-311.pyc" in dry["left_alone"] and "went on from this one" in json.dumps(dry)


@pytest.mark.parametrize("added", [[1], [None, "__pycache__/mine.cpython-311.pyc"], [["a"]], [{"a": 1}]])
def test_a_chain_gap_whose_names_are_not_all_strings_joins_nothing_and_does_not_fail(env, added):
    repo, p, _ = after_cache(env)                                                # (#943)
    f = p.runs / SECOND / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["chain_gap"]["added"] = added
    f.write_text(json.dumps(rec), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "went on from this one" in json.dumps(dry)
    assert undo(p, FIRST, apply=True)["applied"] is True                        # undoing the first run still works


# C-quoted forms that cannot be read back: not UTF-8, a broken \x escape, a trailing backslash (#949)
UNDECODABLE = [r'"\377"', r'"\x"', '"a\\"']


@pytest.mark.parametrize("bad", UNDECODABLE)
def test_a_chain_gap_name_that_cannot_be_decoded_joins_nothing_and_does_not_fail(env, bad):
    repo, p, _ = after_cache(env)                                                # (#949)
    f = p.runs / SECOND / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["chain_gap"]["added"].append(bad)
    f.write_text(json.dumps(rec), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "went on from this one" in json.dumps(dry)
    assert "__pycache__/mine.cpython-311.pyc" in dry["left_alone"]
    assert undo(p, FIRST, apply=True)["applied"] is True


@pytest.mark.parametrize("bad", UNDECODABLE)
def test_an_undecodable_chain_gap_name_on_a_link_of_the_resumes_chain_does_not_fail(env, bad):
    repo, p, _ = after_cache(env)                                                # (#949)
    third = resume(repo, p, THIRD, SECOND)                                       # tree unchanged: joins SECOND's chain
    assert third["chain_from"] == SECOND
    third["chain_gap"] = {"after": SECOND, "added": [bad]}                       # only a damaged record has this
    (p.runs / THIRD / "undo.json").write_text(json.dumps(third), encoding="utf-8")
    assert undo(p, FIRST)["also_undone"] == [SECOND, THIRD]                      # SECOND's own record is whole


def test_a_chain_gap_with_a_c_quoted_name_still_joins(env):
    repo, p = env                                                                # (#949)
    _git(repo, "config", "core.quotepath", "true")
    first_run(repo, p)
    cache(repo, "__pycache__/a b é.pyc")
    snap = resume(repo, p, SECOND, FIRST)
    assert snap["chain_gap"]["added"] == ["__pycache__/a b é.pyc"]               # the real name (#980)
    new_dry = undo(p, FIRST)                                                     # the new form joins as well
    assert new_dry["also_undone"] == [SECOND] and "__pycache__/a b é.pyc" not in new_dry["move_aside"]
    old_form = json.loads((p.runs / SECOND / "undo.json").read_text(encoding="utf-8"))
    old_form["chain_gap"]["added"] = [r'"__pycache__/a b \303\251.pyc"']            # as an older ccx wrote it
    (p.runs / SECOND / "undo.json").write_text(json.dumps(old_form), encoding="utf-8")
    dry = undo(p, FIRST)
    assert dry["also_undone"] == [SECOND] and "__pycache__/a b é.pyc" not in dry["move_aside"]
    assert undo(p, FIRST, apply=True)["applied"] is True
    assert (repo / "__pycache__" / "a b é.pyc").exists()


@pytest.mark.parametrize("with_run", [["20261209-100002-r890b"], {"a": 1}, 5, True, None])
def test_an_undone_with_that_is_not_a_run_id_keeps_the_run_out_and_does_not_fail(env, with_run):
    repo, p, _ = after_cache(env)                                                # (#943)
    (p.runs / SECOND / "undone.json").write_text(
        json.dumps({"ts": time.time(), "wrong": False, "undone_with": with_run}), encoding="utf-8")
    dry = undo(p, FIRST)
    assert "also_undone" not in dry
    assert undo(p, FIRST, apply=True)["applied"] is True


@pytest.mark.parametrize("content", ["{not json", "", "[]", "null", "\"a string\""])
def test_a_damaged_undone_json_keeps_the_run_out_and_does_not_fail(env, content):
    repo, p, _ = after_cache(env)                                                # (#943)
    (p.runs / SECOND / "undone.json").write_text(content, encoding="utf-8")
    assert "also_undone" not in undo(p, FIRST)
    assert undo(p, FIRST, apply=True)["applied"] is True


def test_the_group_lists_in_a_taken_along_record_say_they_are_the_groups(env):
    repo, p = env
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    put(repo / "mine.py", "the lead, afterwards\n")                              # left alone: a not_undone list exists
    undo(p, FIRST, apply=True)
    first = json.loads((p.runs / FIRST / "undone.json").read_text(encoding="utf-8"))
    second = json.loads((p.runs / SECOND / "undone.json").read_text(encoding="utf-8"))
    assert first["not_undone"] == second["not_undone"] == ["mine.py"]
    assert "lists_scope" not in first and second["lists_scope"] == "group"      # #943: whose list it is


def test_after_a_complete_redo_both_records_have_no_not_undone(env):
    repo, p = env                                                                # (#943)
    first_run(repo, p)
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    put(repo / "other.txt", "the lead's edit\n")                                # the next resume breaks, no gap
    resume(repo, p, THIRD, SECOND)
    undo(p, FIRST, apply=True)
    for rid in (FIRST, SECOND):                                                  # the first pass left things behind
        assert "mine.py" in json.loads((p.runs / rid / "undone.json").read_text(encoding="utf-8"))["not_undone"]
    assert undo(p, THIRD, apply=True)["applied"] is True
    assert undo(p, FIRST, apply=True)["also_undone"] == [SECOND]
    for rid in (FIRST, SECOND):                                                  # now everything is back: clean
        done = json.loads((p.runs / rid / "undone.json").read_text(encoding="utf-8"))
        assert not done.get("not_undone") and not done.get("not_moved") and "lists_scope" not in done
    assert text(repo / "mine.py") == "orig\n" and text(repo / "helpers.py") == "orig\n"


def test_files_the_resume_said_it_changed_count_as_named(env):
    repo, p = env
    run(repo, p, FIRST, lambda: (put(repo / "mine.py", "one\n"), put(repo / "new_a.py", "x\n")),
        said=["mine.py", "new_a.py"])
    cache(repo)

    def work():
        put(repo / "helpers.py", "by the resume\n")
        put(repo / "resume_b.py", "not said by anyone\n")
    run(repo, p, SECOND, work, prev=FIRST, said=["helpers.py"])
    dry = undo(p, FIRST)
    assert dry["also_undone"] == [SECOND]
    unnamed = dry["warning"].split("unreported): ")[1].split("; ")[0]
    assert unnamed == "resume_b.py"                                            # the others were said by one of the runs


def test_the_answer_says_what_else_the_undo_reaches(env):
    repo, p, _ = after_cache(env)
    assert "another session wrote while they were running" in undo(p, FIRST)["warning"]


def folder_in_the_way(repo, p, how):
    """A tracked file the resume changed is a folder now (#870), or a folder above one is a file (#895)."""
    put(repo / "pkg" / "mod.py", "orig\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "pkg")
    run(repo, p, FIRST, lambda: (put(repo / "mine.py", "one\n"), put(repo / "pkg" / "mod.py", "first\n")))
    cache(repo)
    resume(repo, p, SECOND, FIRST)
    if how == "folder":
        (repo / "helpers.py").unlink()
        put(repo / "helpers.py" / "inner.txt", "untracked inside\n")
    else:
        import shutil
        shutil.rmtree(repo / "pkg")
        put(repo / "pkg", "a file where the folder was\n")


@pytest.mark.parametrize("how", ["folder", "file_above"])
def test_a_refused_apply_writes_no_undone_record_for_anyone(env, how):
    repo, p = env
    folder_in_the_way(repo, p, how)
    out = undo(p, FIRST, apply=True)
    assert out["also_undone"] == [SECOND] and out["applied"] is False and out["refused"]
    for rid in (FIRST, SECOND):
        assert not (p.runs / rid / "undone.json").exists()
    assert text(repo / "mine.py") == "by b\n"                                  # nothing was touched


@pytest.mark.skipif(os.name != "nt", reason="git lists the files behind a Windows junction; behind a symlink it lists "
                                            "only the link")
def test_a_new_file_the_resume_left_behind_a_junction_refuses_the_whole_group(env):
    """#900: a run taken along brings its new files into the same check."""
    repo, p = env
    outside = repo.parent / "outside900"
    outside.mkdir()
    first_run(repo, p)
    cache(repo)

    def work():
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "linked"), str(outside)], capture_output=True,
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            pytest.skip(f"cannot make a junction here (mklink /J exit {r.returncode})")
        put(outside / "extra.py", "outside\n")
    run(repo, p, SECOND, work, prev=FIRST)
    out = undo(p, FIRST, apply=True)
    assert out["also_undone"] == [SECOND] and out["applied"] is False
    assert "new files to move aside that are not real folders now: linked." in out["refused"]
    assert text(outside / "extra.py") == "outside\n"
    assert text(repo / "mine.py") == "one\n" and not (repo / ".ccx").exists()
    for rid in (FIRST, SECOND):
        assert not (p.runs / rid / "undone.json").exists()


# ---- the page ---------------------------------------------------------------------------------------------------
def test_the_page_does_not_offer_an_undo_that_would_take_another_run_along(env):
    repo, p, _ = after_cache(env)
    with pytest.raises(LookupError, match=f"also undo run\\(s\\) {SECOND}"):
        ui.undo_preview(p, FIRST)


# ---- end to end: fake codex, a real py_compile cache ----------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402


class TestResumeAfterRealCacheEndToEnd(Env):
    def test_undo_of_the_first_run_undoes_the_resume_and_leaves_pycache(self):
        for args in (("init", "-q"), ("config", "user.email", "t@e.invalid"), ("config", "user.name", "t")):
            _git(self.work, *args)
        for n in ("mine.py", "helpers.py"):
            put(self.work / n, "orig = 1\n")
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", "init")
        self.env.pop("PYTHONDONTWRITEBYTECODE", None)        # as on a machine that writes caches
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off",
                     "edit", env={"FAKE_WRITE": "mine.py=one = 1;new_a.py=first = 1"})
        first = json.loads(r.stdout)["run_id"]
        py = subprocess.run([sys.executable, "-m", "py_compile", "mine.py"], cwd=self.work, env=self.env,
                            capture_output=True, text=True)        # what running the tests does
        self.assertEqual(py.returncode, 0, py.stderr)
        self.assertTrue(list((self.work / "__pycache__").glob("*.pyc")))
        r = self.ccx("resume", first, "more", "--review", "off",
                     env={"FAKE_WRITE": "mine.py=two = 2;helpers.py=by the resume = 1;resume_new.py=x = 1",
                          "FAKE_WRITE_RESUMED": "mine.py=two = 2;helpers.py=by the resume = 1;resume_new.py=x = 1"})
        second = json.loads(r.stdout)["run_id"]
        snap = json.loads((self.hub / "ccx" / "runs" / second / "undo.json").read_text(encoding="utf-8"))
        self.assertIn("chain_broken", snap)
        self.assertEqual(snap["chain_gap"]["after"], first)
        began = json.loads((self.hub / "ccx" / "runs" / first / "undo.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["chain_start"], {k: began[k] for k in ("base", "programs", "untracked")})      # #774
        self.assertTrue(all(n.startswith("__pycache__/") for n in snap["chain_gap"]["added"]))
        dry = json.loads(self.ccx("undo", first).stdout)
        self.assertEqual(dry["also_undone"], [second])
        out = json.loads(self.ccx("undo", first, "--apply").stdout)
        self.assertTrue(out["applied"])
        names = {f.name: f.read_text(encoding="utf-8") for f in self.work.iterdir() if f.is_file()}
        self.assertEqual(names, {"mine.py": "orig = 1\n", "helpers.py": "orig = 1\n"})
        self.assertTrue(list((self.work / "__pycache__").glob("*.pyc")))          # left where it was
        again = json.loads(self.ccx("undo", second, "--apply").stdout)
        self.assertFalse(again["applied"])
        self.assertEqual({f.name: f.read_text(encoding="utf-8") for f in self.work.iterdir() if f.is_file()}, names)


class TestWhereTheWorkBegan(Env):
    """#774: the start an acceptance check compares with."""
    def setUp(self):
        super().setUp()
        for args in (("init", "-q"), ("config", "user.email", "t@e.invalid"), ("config", "user.name", "t")):
            _git(self.work, *args)
        self.commit("init")
        self.env["CCX_LEAD_SESSION"] = "lead-774"

    def commit(self, name):
        put(self.work / f"{name}.txt", "x\n")
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-qm", name)

    def snap(self, *args):
        edit = f"a.py={args[-1]} = 1"
        r = self.ccx(*args, "--review", "off", env={"FAKE_WRITE": edit, "FAKE_WRITE_RESUMED": edit})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rid = json.loads(r.stdout)["run_id"]
        f = self.hub / "ccx" / "runs" / rid / "undo.json"
        return rid, f, json.loads(f.read_text(encoding="utf-8"))

    def test_a_run_that_ended_before_it_had_a_snapshot_is_looked_past(self):
        first, _, began = self.snap("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "x")
        second, f, _ = self.snap("resume", first, "more")
        f.unlink()
        self.commit("between")
        snap = self.snap("resume", second, "again")[2]
        self.assertIn("chain_broken", snap)
        self.assertEqual(snap["chain_start"]["base"], began["base"])
        self.assertNotEqual(snap["base"], began["base"])

    def test_a_new_task_in_the_same_session_is_work_of_its_own(self):
        task = ("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write")
        first, _, _ = self.snap(*task, "x")
        self.commit("between")
        second, f, snap = self.snap(*task, "y")
        rec = json.loads((f.parent / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(rec["continued"])
        self.assertNotIn("chain_start", snap)
