"""#964, #978: a list of file names in undo.json that cannot be used (a name that cannot be decoded, or not a list).
A list `ccx undo` has to read: it refuses before any file is touched. A later run's list only feeds a sentence: the
undo goes on. Lists it does not read are not looked at, so what worked before still works. Real git in a temp folder,
a temp hub."""
import json
import os
import sys
from pathlib import Path

import pytest

from ccx import cli, ui, workspace
from ccx.workspace import undo
from test_undo_chain_gap_890 import (FIRST, SECOND, THIRD, _git, after_cache, env, first_run, put,  # noqa: F401
                                     resume, run, text)

# C-quoted forms that cannot be read back (not UTF-8, a broken \x escape, a trailing backslash), then non-strings
BAD_ITEMS = [r'"\377"', r'"\x"', '"a\\"', 5, True, ["a"]]
GONE = object()


def edit(p, rid, change):
    f = p.runs / rid / "undo.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    change(rec)
    f.write_text(json.dumps(rec), encoding="utf-8")


def start_list(value):
    def change(rec):
        if value is GONE:
            del rec["untracked"]
        else:
            rec["untracked"] = value
    return change


def end_item(item):
    return lambda rec: rec["after"]["untracked"].append(item)


def files(repo):
    out = {}
    for f in repo.rglob("*"):
        rel = f.relative_to(repo)
        if ".git" not in rel.parts and f.is_file():
            out[rel.as_posix()] = f.read_bytes()
    return out


def lists(out):
    return {k: out.get(k) for k in ("restore", "move_aside", "left_alone", "also_undone", "warning")}


def refused(repo, p, rid, naming):
    before = files(repo)
    for how in ({}, {"apply": True}, {"apply": True, "wrong": True}):
        with pytest.raises(ValueError, match="not undone, nothing was changed") as e:
            undo(p, rid, **how)
        assert naming in str(e.value)
    assert files(repo) == before and not list(p.runs.glob("*/undone.json"))
    assert "verdict" not in (p.runs / rid / "run.json").read_text(encoding="utf-8")


def with_old_note(env):
    repo, p = env
    put(repo / "old_note.txt", "there before the run\n")
    first_run(repo, p)
    return repo, p


# ---- this run's own lists: refused ---------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [[x] for x in BAD_ITEMS] + [None, "old_note.txt", {}, GONE])
def test_a_start_list_that_cannot_be_used_is_refused_before_anything_moves(env, value):
    repo, p = with_old_note(env)
    edit(p, FIRST, start_list(value))
    refused(repo, p, FIRST, "untracked")


@pytest.mark.parametrize("item", BAD_ITEMS)
def test_an_unreadable_name_in_the_end_list_is_refused(env, item):
    repo, p = with_old_note(env)
    edit(p, FIRST, end_item(item))
    refused(repo, p, FIRST, "after.untracked")


SHAPES = [lambda r: r["after"].update(untracked="x"), lambda r: r["after"].update(untracked={}),
          lambda r: r["after"].update(untracked=None), lambda r: r["after"].pop("untracked"),
          lambda r: r.update(after="x"), lambda r: r.update(after=[])]


@pytest.mark.parametrize("change", SHAPES)
def test_an_end_record_of_the_wrong_shape_is_refused_not_read_as_no_end_record(env, change):
    repo, p = with_old_note(env)
    put(repo / "other.txt", "someone, after the run\n")          # "no end record" would put this back too
    edit(p, FIRST, change)
    refused(repo, p, FIRST, FIRST)


@pytest.mark.parametrize("change", [end_item(r'"\377"'), SHAPES[0]])
def test_a_bad_end_list_of_the_last_link_of_the_chain_names_that_run(env, change):
    repo, p = env
    first_run(repo, p)
    assert resume(repo, p, SECOND, FIRST)["chain_from"] == FIRST
    edit(p, SECOND, change)
    refused(repo, p, FIRST, f"run {SECOND}'s undo.json")


def test_a_bad_end_list_of_the_last_run_taken_along_names_that_run(env):
    repo, p, _ = after_cache(env)
    edit(p, SECOND, end_item(r'"\377"'))
    refused(repo, p, FIRST, f"run {SECOND}'s undo.json")


def test_the_command_exits_3_with_the_reason(env, monkeypatch, capsys):
    repo, p = with_old_note(env)
    edit(p, FIRST, start_list([r'"\377"']))
    monkeypatch.setenv("CCX_HUB", str(p.hub))
    assert cli.main(["undo", FIRST]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and f'"\\377"' in out["error"] and f"ccx verify {FIRST} --ok 0" in out["error"]


# ---- a later run's lists: only the sentence about it ---------------------------------------------------------------
def later_run(env):
    """Run 1, an edit to a tracked file (so run 2 counts on its own), run 2: files are left for run 1's undo."""
    repo, p = env
    first_run(repo, p)
    put(repo / "other.txt", "the lead's edit\n")
    assert "chain_broken" in resume(repo, p, SECOND, FIRST)
    return repo, p


@pytest.mark.parametrize("change", [start_list([r'"\377"']), start_list([5]), end_item(r'"\x"'), end_item(True)])
def test_a_later_runs_bad_record_does_not_stop_the_undo_or_change_what_it_touches(env, change):
    repo, p = later_run(env)
    intact = undo(p, FIRST)
    assert "mine.py" in intact["left_alone"]                      # the later run's record is read for these
    edit(p, SECOND, change)
    dry = undo(p, FIRST)
    assert {k: dry[k] for k in ("restore", "move_aside", "left_alone")} \
        == {k: intact[k] for k in ("restore", "move_aside", "left_alone")}
    assert SECOND in dry["warning"] and "went on from this one" in dry["warning"]
    assert undo(p, FIRST, apply=True)["applied"] is True
    assert text(repo / "mine.py") == "by b\n" and text(repo / "other.txt") == "the lead's edit\n"
    assert text(repo / "resume_b.py") == "resume new\n" and not (repo / "new_a.py").exists()


def test_the_one_place_to_refuse_for_a_later_runs_record_instead_leaves_every_file(env, monkeypatch):
    repo, p = later_run(env)
    edit(p, SECOND, end_item(r'"\377"'))

    def stop(run_id):
        raise workspace.UndoRecordError(f"not undone, nothing was changed: run {run_id}")
    monkeypatch.setattr(workspace, "_later_unreadable", stop)
    refused(repo, p, FIRST, SECOND)


# ---- what is not read is not looked at: as before ------------------------------------------------------------------
def test_a_bad_name_in_a_run_taken_along_that_is_not_the_last_changes_nothing(env):
    repo, p, _ = after_cache(env)
    resume(repo, p, THIRD, SECOND)
    intact = undo(p, FIRST)
    assert intact["also_undone"] == [SECOND, THIRD]
    edit(p, SECOND, end_item(r'"\377"'))
    assert lists(undo(p, FIRST)) == lists(intact)


def test_a_bad_name_in_a_link_that_is_not_the_last_changes_nothing(env):
    repo, p = env
    first_run(repo, p)
    resume(repo, p, SECOND, FIRST)
    resume(repo, p, THIRD, SECOND)
    intact = undo(p, FIRST)
    edit(p, SECOND, end_item(r'"\377"'))
    assert lists(undo(p, FIRST)) == lists(intact)


def test_the_chains_first_run_needs_no_end_record_of_its_own_when_links_follow(env):
    repo, p = env
    first_run(repo, p)
    resume(repo, p, SECOND, FIRST)
    intact = undo(p, FIRST)
    edit(p, FIRST, lambda r: r.update(after="x"))
    assert lists(undo(p, FIRST)) == lists(intact)


def test_a_run_whose_end_record_has_the_wrong_shape_is_still_not_taken_along(env):
    repo, p, _ = after_cache(env)
    edit(p, SECOND, SHAPES[0])
    dry = undo(p, FIRST)
    assert "also_undone" not in dry and "mine.py" in dry["left_alone"]


@pytest.mark.parametrize("change", [lambda r: r.pop("after"), lambda r: r.update(after=None),
                                    lambda r: r["after"].update(tree=None)])
def test_a_record_without_an_end_tree_is_undone_as_before(env, change):
    repo, p = with_old_note(env)
    put(repo / "other.txt", "someone, after the run\n")
    edit(p, FIRST, change)
    dry = undo(p, FIRST)
    assert dry["restore"] == ["mine.py", "other.txt"] and dry["move_aside"] == ["new_a.py"]
    assert "also reverts any edits you made to these files after the run" in dry["warning"]


def test_a_c_quoted_name_that_can_be_read_is_left_where_it_is(env):
    repo, p = env
    _git(repo, "config", "core.quotepath", "true")
    put(repo / "a b é.txt", "there before the run\n")
    first_run(repo, p)
    assert undo(p, FIRST)["move_aside"] == ["new_a.py"]


# ---- the page ------------------------------------------------------------------------------------------------------
SHORT = "cannot read this run's undo record"


@pytest.mark.parametrize("change", [start_list([r'"\377"']), start_list("x"), start_list({}), start_list([5]),
                                    end_item(r'"\377"'), SHAPES[0]])
def test_the_card_says_the_record_cannot_be_read(env, change):
    repo, p = with_old_note(env)
    edit(p, FIRST, change)
    card = ui.judge(p, FIRST)
    assert card["note"] == "j_bad_record" and card["changed"] is None and card["diff"] is None and card["says"]


@pytest.mark.parametrize("change", [lambda r: r.pop("untracked"), start_list(None), lambda r: r.pop("after"),
                                    end_item(r'"\377"'), SHAPES[0]])
def test_the_card_does_not_look_at_what_it_does_not_use(env, change):
    repo, p = with_old_note(env)
    (repo / "old_note.txt").unlink()                              # nothing untracked before: the start list is empty
    edit(p, FIRST, start_list([]))
    workspace.write_end_tree(p.runs / FIRST, repo)                # with end.json the card never reads `after`
    intact = ui.judge(p, FIRST)
    assert intact["source"] == "end" and intact["changed"]
    edit(p, FIRST, change)
    assert ui.judge(p, FIRST) == intact


def test_the_card_has_the_words_in_both_languages():
    strings = json.loads((Path(ui.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
    assert all(words.get("j_bad_record") for words in strings.values())


def test_the_undo_button_says_it_in_one_short_line(env, monkeypatch):
    repo, p = with_old_note(env)
    edit(p, FIRST, start_list([r'"\377"']))
    with pytest.raises(LookupError, match=SHORT):
        ui.undo_preview(p, FIRST)
    edit(p, FIRST, start_list(["old_note.txt"]))
    monkeypatch.setattr(ui, "judge", lambda *a: {"note": "j_bad_record", "changed": None})
    with pytest.raises(LookupError, match=SHORT):
        ui.undo_preview(p, FIRST)


def test_the_review_button_still_refuses_a_record_that_cannot_be_read(env):
    repo, p = with_old_note(env)
    f = p.runs / FIRST / "run.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "cwd": str(repo)}), encoding="utf-8")
    edit(p, FIRST, start_list([r'"\377"']))
    with pytest.raises(ValueError, match=SHORT):
        ui._chat_words_argv(["review", FIRST], repo, ui.Reader(p))
    assert not list((p.runs / FIRST).glob("ui-review-*"))


# ---- a real name that is not UTF-8 (Linux: Windows and macOS file systems refuse to make one) ----------------------
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a file name that is not UTF-8")


def not_utf8(repo):
    _git(repo, "config", "core.quotepath", "true")
    path = os.fsencode(repo) + b"/a\xff.txt"
    with open(path, "wb") as f:
        f.write(b"not utf-8 in the name\n")
    return path


@linux
def test_a_real_name_that_is_not_utf8_in_this_runs_list_is_refused(env):
    repo, p = env
    path = not_utf8(repo)
    first_run(repo, p)
    refused(repo, p, FIRST, "not UTF-8")
    assert os.path.exists(path)


@linux
def test_a_real_name_that_is_not_utf8_only_in_a_later_runs_record_stays_where_it_is(env):
    repo, p = env
    first_run(repo, p)
    put(repo / "other.txt", "the lead's edit\n")
    path = not_utf8(repo)
    resume(repo, p, SECOND, FIRST)
    assert undo(p, FIRST, apply=True)["applied"] is True
    assert os.path.exists(path) and not (repo / "new_a.py").exists()


@linux
def test_a_real_name_that_is_not_utf8_in_a_list_that_is_not_read_still_undoes(env):
    repo, p = env
    made = {}

    def work():
        made["path"] = not_utf8(repo)                             # made by the run, in its end list
        put(repo / "mine.py", "one\n")
        put(repo / "new_a.py", "first new\n")
    run(repo, p, FIRST, work)

    def go_on():
        os.remove(made["path"])                                   # and gone before the link that follows ended
        put(repo / "mine.py", "by b\n")
    assert run(repo, p, SECOND, go_on, prev=FIRST)["chain_from"] == FIRST
    dry = undo(p, FIRST)
    assert dry["restore"] == ["mine.py"] and dry["move_aside"] == ["new_a.py"] and "left_alone" not in dry
    assert undo(p, FIRST, apply=True)["applied"] is True and text(repo / "mine.py") == "orig\n"
