"""The level of a project belongs to its folder, whatever state the catalog is in."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest  # noqa: E402
from test_autonomy_plain_run import RUN, both_stop, calls, queue_one  # noqa: E402
from test_projects import catalog, run_ccx, run_env  # noqa: E402

from ccx import autonomy, projects  # noqa: E402
from ccx.commands.delegation import plain_l0  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from ccx.settings import set_setting  # noqa: E402

STATES = {"gone": None, "cut": "{bad", "empty": "", "list": "[]", "number": "3", "no-list": "{}", "odd-list": '{"projects": 3}',
          "odd-entry": '{"projects": [{"name": "desk-pet"}]}', "odd-path": '{"projects": [{"name": "desk-pet", "path": 3}]}',
          "odd-alias": '{"projects": [{"name": "desk-pet", "path": "/x", "aliases": [3]}]}', "deep": "[" * 100_000}


@pytest.fixture
def pet(tmp_path):
    catalog(tmp_path)
    return tmp_path / "ws" / "group" / "desk-pet"


def leave(text):
    f = projects.store(paths())
    f.unlink() if text is None else f.write_text(text, encoding="utf-8")


def older(**rows):
    """The levels as an older ccx wrote them, or a person."""
    autonomy.store(paths()).write_text(json.dumps({"projects": rows}), encoding="utf-8")


def seen(folder):
    p = paths()
    return plain_l0(p, load_config(p), folder)


@pytest.mark.parametrize("state", STATES)
def test_the_level_is_kept(pet, tmp_path, state):
    new = tmp_path / "new"
    new.mkdir()
    (pet / "src").mkdir(exist_ok=True)
    autonomy.set_level(paths(), "L0", "desk-pet")
    leave(STATES[state])
    assert seen(pet)["level"] == seen(pet / "src")["level"] == "L0"
    assert seen(new) is None and seen(pet.parent / "notes-site") is None         # nothing was set for these
    assert "ccx projects scan" in autonomy.problem(paths())


@pytest.mark.parametrize("state", STATES)
def test_without_a_folder_beside_it_the_strictest_counts(pet, tmp_path, state):
    older(**{"desk-pet": {"level": "L0"}, "notes-site": {"level": "L2"}})
    assert seen(tmp_path) is None and autonomy.problem(paths()) == ""
    leave(STATES[state])
    got = seen(pet)
    assert (got["level"], got["source"], got["auto_merge"]) == ("L0", autonomy.LOST, False)
    why = autonomy.gate(got, "read", False, {})["why"]
    assert str(projects.store(paths())) in why and "ccx projects scan" in why and "desk-pet" in why
    assert "ccx projects scan" in autonomy.problem(paths())
    projects.refresh(paths(), {}, roots=[str(tmp_path / "ws")])                   # what it says to do
    assert seen(pet)["source"] == "hub project" and seen(tmp_path) is None and autonomy.problem(paths()) == ""


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("rows", [None, {}, {"desk-pet": {"level": "L1"}, "notes-site": {"level": "L2"}}, {"desk-pet": {}}])
def test_who_set_nothing_strict_is_not_stopped(pet, tmp_path, state, rows):
    if rows is not None:
        older(**rows)
    leave(STATES[state])
    assert seen(pet) is None and seen(tmp_path) is None
    assert bool(autonomy.lost(paths())) == bool(rows or STATES[state] is not None)


def test_an_entry_or_a_file_of_levels_that_is_odd_as_well(pet):
    older(**{"desk-pet": "L0"})
    leave(None)
    assert seen(pet)["source"] == autonomy.LOST
    autonomy.store(paths()).write_text("{", encoding="utf-8")
    assert seen(pet)["source"] == autonomy.UNREADABLE


def test_a_level_between_counts_too(pet):
    p = paths()
    set_setting(p, "autonomy.level", "L2")
    older(**{"desk-pet": {"level": "L1"}})
    leave(None)
    got = autonomy.level_for({"name": None, "path": str(pet)}, p, load_config(p))
    assert (got["level"], got["source"]) == ("L1", autonomy.LOST)
    assert autonomy.gate(got, "read", False, {}) is None and "edits wait" in autonomy.gate(got, "write", False, {})["why"]


def test_a_scan_that_leaves_the_project_out_or_names_it_anew(pet, tmp_path):
    p, cat = paths(), projects.load(paths())
    rest = {**cat, "projects": [e for e in cat["projects"] if e["name"] != "desk-pet"]}
    renamed = {**cat, "projects": [{**e, "name": "group/desk-pet"} if e["name"] == "desk-pet" else e for e in cat["projects"]]}
    for levels in (lambda: autonomy.set_level(p, "L0", "desk-pet"), lambda: older(**{"desk-pet": {"level": "L0"}})):
        projects.save(p, cat)
        levels()
        for now in (rest, renamed):
            projects.save(p, now)
            assert seen(pet)["source"] == "hub project" and seen(pet.parent / "notes-site") is None and seen(tmp_path) is None


def test_set_anew_under_another_name(pet):
    p, cat = paths(), projects.load(paths())
    autonomy.set_level(p, "L0", "desk-pet")
    for e in cat["projects"]:
        if e["name"] == "desk-pet":
            e["name"] = "pet"
            e["aliases"] = []
    projects.save(p, cat)
    assert autonomy.level_for("pet", p, {})["level"] == "L0"
    out = autonomy.set_level(p, "L2", "pet", auto_merge=True)
    assert out == {"project": "pet", "level": "L2", "auto_merge": True}
    got = autonomy.level_for("pet", p, {})
    assert (got["level"], got["auto_merge"]) == ("L2", True) and "problem" not in got


def test_run_and_queue_stop_and_say_what_to_do(pet, tmp_path):
    older(**{"desk-pet": {"level": "L0"}})
    leave("{bad")
    both_stop(tmp_path, pet, autonomy.LOST)


def test_a_first_run_goes_on(tmp_path):
    env, d = run_env(tmp_path), tmp_path / "first"
    d.mkdir()
    code, out = run_ccx(env, *RUN, "--mode", "write", "--cwd", str(d), "x")
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out
    queue_one(env, d)
    assert run_ccx(env, "q", "run", "--cwd", str(d))[0] == 0 and len(calls(tmp_path)) == 2
