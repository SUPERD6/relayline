"""The level of a project belongs to its folder, whatever state the catalog is in."""
import json
import os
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

STATES = {"gone": None, "cut": "{bad", "empty": "", "list": "[]", "number": "3", "no-list": "{}",
          "odd-list": '{"projects": 3}',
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
    f = autonomy.store(paths())
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"projects": rows}), encoding="utf-8")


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
    assert (got["level"], got["source"], got["auto_merge"]) == ("L0", autonomy.LOST, False), got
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
    renamed = {**cat, "projects": [{**e, "name": "group/desk-pet"} if e["name"] == "desk-pet" else e
                                   for e in cat["projects"]]}
    for levels in (lambda: autonomy.set_level(p, "L0", "desk-pet"), lambda: older(**{"desk-pet": {"level": "L0"}})):
        projects.save(p, cat)
        levels()
        for now in (rest, renamed):
            projects.save(p, now)
            got = seen(pet)
            called = "group/desk-pet" if now is renamed else os.path.realpath(pet)
            assert (got["source"], got["project"]) == ("hub project", called)
            assert seen(pet.parent / "notes-site") is None and seen(tmp_path) is None


@pytest.mark.parametrize("old", [False, True])
def test_set_anew_under_another_name(pet, old):
    p, cat = paths(), projects.load(paths())
    older(**{"desk-pet": {"level": "L0"}}) if old else autonomy.set_level(p, "L0", "desk-pet")
    for e in cat["projects"]:
        if e["name"] == "desk-pet":
            e["name"] = "group/desk-pet"
            e["aliases"] = []
    projects.save(p, cat)
    for merge in (True, False):                                 # says nothing about the level: that stays
        with pytest.raises(ValueError, match="give the level as well"):
            autonomy.set_level(p, None, "group/desk-pet", auto_merge=merge)
        got = autonomy.level_for("group/desk-pet", p, {"autonomy": {"level": "L2"}})
        assert (got["level"], got["auto_merge"]) == ("L0", False) and seen(pet)["level"] == "L0"
    out = autonomy.set_level(p, "L2", "group/desk-pet", auto_merge=True)
    assert out == {"project": "group/desk-pet", "level": "L2", "auto_merge": True}
    got = autonomy.level_for("group/desk-pet", p, {})
    assert (got["level"], got["auto_merge"]) == ("L2", True) and "problem" not in got


def rename(new, folder):
    p, cat = paths(), projects.load(paths())
    cat["projects"] = [{**e, "name": new, "aliases": []} if e["path"] == str(folder) else e for e in cat["projects"]]
    projects.save(p, cat)


def test_two_folders_of_one_name(pet, tmp_path):
    """The name goes to another folder: each keeps its own level, and `set` for one leaves the other's."""
    p, site = paths(), pet.parent / "notes-site"
    autonomy.set_level(p, "L0", "desk-pet")
    rename("old-pet", pet)
    rename("desk-pet", site)
    assert seen(site) is None and autonomy.level_for("desk-pet", p, {})["source"] == "config"
    autonomy.set_level(p, "L2", "desk-pet")
    assert seen(pet)["level"] == autonomy.level_for("old-pet", p, {})["level"] == "L0"
    assert autonomy.level_for("desk-pet", p, {})["level"] == "L2"
    projects.save(p, {**(cat := projects.load(p)), "projects": [e for e in cat["projects"] if e["path"] != str(pet)]})
    got = seen(pet)
    assert got["level"] == "L0"
    autonomy.set_level(p, "L1", got["project"])                 # what a refusal says to give, although not listed
    assert seen(pet) is None and autonomy.level_for("desk-pet", p, {})["level"] == "L2"


def test_a_run_of_a_project_whose_name_is_not_the_only_one(pet, tmp_path):
    p = paths()
    autonomy.set_level(p, "L0", "desk-pet")
    rename("x/pet", pet)
    rename("x/pet", pet.parent / "notes-site")
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "read", "--project", str(pet), "x")
    assert out.get("delegated") is False and out["autonomy"]["level"] == "L0" and not calls(tmp_path), out
    assert out["autonomy"]["project"] == os.path.realpath(pet)               # the name would not do
    autonomy.set_level(p, "L1", out["autonomy"]["project"])
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "read", "--project", str(pet), "x")
    assert code == 0 and len(calls(tmp_path)) == 1, out


def test_a_name_nothing_was_set_for_is_refused(pet):
    p = paths()
    for name in ("no-such", str(pet.parent / "no-such")):
        with pytest.raises(ValueError, match="no single project named"):
            autonomy.set_level(p, "L2", name)
    assert not autonomy.store(p).exists()


def test_a_linked_worktree_has_the_level_of_its_repository(tmp_path):
    from test_autonomy_plain_run import repo
    from ccx.commands.delegation import set_around
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "roots" / "tool"), tmp_path / "copies" / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    entry = {"name": "tool", "path": str(main), "aliases": [], "git": True, "worktrees": [{"name": "wt", "path": str(wt)}]}
    for listed in (entry, {**entry, "worktrees": []}):
        for old in (False, True):
            autonomy.store(p).unlink(missing_ok=True)
            projects.save(p, {"projects": [listed]})
            older(tool={"level": "L1"}) if old else autonomy.set_level(p, "L1", "tool")
            for name in ("tool",) if old else ("tool", "g/tool"):
                projects.save(p, {"projects": [{**listed, "name": name}]})
                e = autonomy._entry(p, str(wt))
                got = autonomy.level_for(e, p, {"autonomy": {"level": "L2"}}) if e else set_around(p, wt.resolve(), None)[0]
                assert (got["level"], got["source"], got["project"]) == ("L1", "hub project", name), (listed, old, got)
    projects.save(p, {"projects": [entry]})
    (main / ".ccx").mkdir(exist_ok=True)                        # its own file counts there too
    (main / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "read", "--project", str(wt), "x")
    assert out.get("delegated") is False and "autonomy.toml" in out["autonomy"]["source"] and not calls(tmp_path), out
    (main / ".ccx" / "autonomy.toml").unlink()
    autonomy.set_level(p, "L0", str(wt))
    autonomy.set_level(p, "L2", "tool", auto_merge=True)        # the repository's name is enough for all of its folders
    assert seen(wt) is None and seen(main) is None
    around = {"name": "copies", "path": str(wt.parent), "aliases": []}
    projects.save(p, {"projects": [{**entry, "worktrees": []}, around]})        # a worktree made since the scan
    autonomy.set_level(p, "L2", "copies")
    autonomy.set_level(p, "L1", "tool")
    assert "L1" in [x["level"] for x in set_around(p, wt.resolve(), wt.parent.resolve())]
    autonomy.set_level(p, "L2", "tool")
    subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=main, check=True)
    wt.mkdir()                                                  # its folder is another project now
    projects.save(p, {"projects": [entry | {"worktrees": []}, {"name": "pet", "path": str(wt), "aliases": []}]})
    got = autonomy.level_for("pet", p, {})
    assert (got["source"], got["auto_merge"]) == ("config", False)
    autonomy.set_level(p, "L0", "pet")
    assert [autonomy.level_for(n, p, {})["level"] for n in ("pet", "tool")] == ["L0", "L2"]


def test_an_older_level_of_the_repository_and_one_of_its_worktree(tmp_path):
    """The worktree was once listed by itself and got a level: the older one of the repository still counts, the
    strictest wins, and setting it anew leaves one."""
    from test_autonomy_plain_run import repo
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "roots" / "tool"), tmp_path / "copies" / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    alone = {"name": "wt", "path": str(wt), "aliases": [], "git": True}
    tool = {"name": "tool", "path": str(main), "aliases": [], "git": True}
    for level in ("L0", "L1"):
        older(tool={"level": level})
        projects.save(p, {"projects": [alone]})
        autonomy.set_level(p, "L2", "wt", auto_merge=True)
        projects.save(p, {"projects": [tool, alone]})
        for name in ("tool", str(wt), str(main)):
            got = autonomy.level_for(name, p, {})
            assert (got["level"], got["auto_merge"], got["project"]) == (level, False, "tool"), got
        code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "write", "--project", str(wt), "x")
        assert out.get("delegated") is False and out["autonomy"]["level"] == level and not calls(tmp_path), out
        for merge in (True, False):
            with pytest.raises(ValueError, match="give the level as well"):
                autonomy.set_level(p, None, "tool", auto_merge=merge)
        assert autonomy.set_level(p, level, "tool", auto_merge=True)["level"] == level
        assert list(autonomy.hub_levels(p)[0]["projects"]) == ["tool"]


def test_the_level_of_a_worktree_is_not_taken_over_for_its_repository(tmp_path):
    from test_autonomy_plain_run import repo
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "roots" / "tool"), tmp_path / "copies" / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    tool = {"name": "tool", "path": str(main), "aliases": [], "git": True}
    listed = {"projects": [{**tool, "worktrees": [{"name": "wt", "path": str(wt)}]}]}
    for level, name in (("L2", "tool"), ("L2", str(wt)), ("L0", "tool")):
        older(another={"level": "L1"})
        projects.store(p).unlink(missing_ok=True)
        autonomy.set_level(p, "L2", str(wt), auto_merge=True)   # taken while the list is gone
        projects.save(p, listed)
        for e in ("tool", str(wt)):
            got = autonomy.level_for(e, p, {})
            assert (got["level"], got["auto_merge"], got["source"]) == ("L1", False, "config"), got
        with pytest.raises(ValueError, match="give the level as well"):
            autonomy.set_level(p, None, name, auto_merge=True)
        assert autonomy.set_level(p, level, name) == {"project": "tool", "level": level}
        assert sorted(autonomy.hub_levels(p)[0]["projects"]) == ["another", "tool"]
    older(wt={"level": "L0", "folder": os.path.realpath(wt)})   # listed by itself once; the list does not have it now
    projects.save(p, {"projects": [tool]})
    got = seen(wt)
    assert (got["level"], got["project"]) == ("L0", os.path.realpath(wt))
    autonomy.set_level(p, "L1", got["project"])
    assert seen(wt) is None


def test_an_entry_on_another_name_only_makes_it_stricter(pet, tmp_path):
    """A project listed anew under another name, a worktree once listed by itself, a folder that is a link by now."""
    p, cat, site = paths(), projects.load(paths()), pet.parent / "notes-site"
    for level, kept in (("L2", "L1"), ("L0", "L0")):
        projects.save(p, cat)
        autonomy.set_level(p, level, "desk-pet", auto_merge=True)
        rename("group/desk-pet", pet)
        got = autonomy.level_for("group/desk-pet", p, {})
        assert (got["level"], got["auto_merge"]) == (kept, False), got
        out = autonomy.set_level(p, "L2", "group/desk-pet")     # leave to merge is not taken over either
        assert out == {"project": "group/desk-pet", "level": "L2"}
        assert list(autonomy.hub_levels(p)[0]["projects"]) == ["group/desk-pet"]
        autonomy.store(p).unlink()
    for level, kept in (("L2", "L1"), ("L0", "L0")):
        copy = pet.parent / f"copy-{level}"
        copy.mkdir()
        entry = {"name": "copy", "path": str(copy), "aliases": []}
        projects.save(p, {**cat, "projects": [*cat["projects"], entry]})
        rename("copy", copy)
        autonomy.set_level(p, level, "copy", auto_merge=True)
        copy.rmdir()
        try:
            copy.symlink_to(site, target_is_directory=True)
        except OSError:
            pytest.skip("no links here")
        for scanned in (projects.load(p), cat):
            projects.save(p, scanned)
            for e in ("notes-site", autonomy.in_folder(None, site)):
                got = autonomy.level_for(e, p, {})
                assert (got["level"], got["auto_merge"]) == (kept, False), got
        autonomy.set_level(p, "L2", "notes-site")
        assert autonomy.level_for("notes-site", p, {})["level"] == "L2"
        (copy.rmdir if os.name == "nt" else copy.unlink)()
        copy.mkdir()                                            # the folder is back, and so is its level
        projects.save(p, {**cat, "projects": [*cat["projects"], entry]})
        assert autonomy.level_for("copy", p, {})["level"] == level
        autonomy.store(p).unlink()


def test_the_nearest_folder_counts(tmp_path):
    from ccx.commands.delegation import set_around
    from test_autonomy_plain_run import repo
    p, r = paths(), repo(tmp_path / "r").resolve()
    (r / "a" / "b").mkdir(parents=True)
    outer, a = ({"name": n, "path": str(f), "aliases": []} for n, f in (("r", r), ("a", r / "a")))
    projects.save(p, {"projects": [outer, a]})
    autonomy.set_level(p, "L1", "r")
    autonomy.set_level(p, "L2", "a")
    projects.save(p, {"projects": [a]})
    assert set_around(p, r / "a" / "b", r / "a") == []
    assert [x["level"] for x in set_around(p, r / "a" / "b", None)] == ["L2"]
    assert [x["project"] for x in set_around(p, r, None)] == [os.path.realpath(r)]


def test_a_project_that_was_moved(pet, tmp_path):
    p = paths()
    autonomy.set_level(p, "L0", "desk-pet")
    there = tmp_path / "ws" / "desk-pet"
    pet.rename(there)
    projects.refresh(p, {}, roots=[str(tmp_path / "ws")])
    assert seen(there)["source"] == "hub project"
    pet.mkdir()                                                 # something is where it was: the level stays
    got = seen(there)
    assert (got["level"], got["project"]) == ("L0", "desk-pet")
    autonomy.set_level(p, "L2", "desk-pet")
    assert seen(there) is None and autonomy.level_for("desk-pet", p, {})["level"] == "L2" and seen(pet)["level"] == "L0"
    autonomy.store(p).unlink()
    autonomy.set_level(p, "L0", "desk-pet")
    there.rename(tmp_path / "ws" / "pets")
    leave(None)
    assert seen(tmp_path / "ws" / "pets")["source"] == autonomy.LOST


def test_an_older_level_for_a_name_that_is_also_anothers(pet, tmp_path):
    """What a refusal says to give sets the level of that folder, not of the project that has the name as an alias."""
    p, cat, repo = paths(), projects.load(paths()), tmp_path / "ws" / "pet-repo"
    repo.mkdir()
    for e in cat["projects"]:
        e["aliases"] = ["pet-repo"] if e["name"] == "desk-pet" else []
    projects.save(p, cat)
    older(**{"pet-repo": {"level": "L0"}})
    got = seen(repo)
    assert (got["level"], got["project"]) == ("L0", os.path.realpath(repo))
    autonomy.set_level(p, "L2", got["project"])
    assert seen(repo) is None and autonomy.level_for("desk-pet", p, {})["source"] == "config"


def test_set_says_the_level_of_a_folder_given_from_here(pet, tmp_path, monkeypatch):
    p, cat = paths(), projects.load(paths())
    autonomy.set_level(p, "L0", "desk-pet")
    projects.save(p, {**cat, "projects": [e for e in cat["projects"] if e["name"] != "desk-pet"]})
    monkeypatch.chdir(pet.parent)
    code, out = run_ccx(run_env(tmp_path), "autonomy", "set", "L2", "--project", "./desk-pet")
    assert code == 0 and out["now"]["level"] == "L2" and seen(pet) is None, out


def test_a_folder_given_as_the_one_here_is_that_folder(tmp_path, monkeypatch):
    """`.` or `./x` typed in two places is two folders; with and without a place in the catalog."""
    p, env = paths(), run_env(tmp_path)
    tops = [tmp_path / "ws" / n for n in ("one", "two")]
    for t in tops:
        (t / "api").mkdir(parents=True)
    every = [{"name": f"{t.name}-{n}", "path": str(t / n), "aliases": []} for t in tops for n in ("", "api")]
    projects.save(p, {"projects": every})
    for e in every:
        autonomy.set_level(p, "L0", e["name"])
    for listed in (every, []):
        projects.save(p, {"projects": listed})
        for t, level in zip(tops, ("L1", "L2")):
            for at, as_typed in ((t, "."), (t, "./api"), (t / "api", ".."), (t / "api", ".")):
                monkeypatch.chdir(at)
                code, out = run_ccx(env, "autonomy", "set", level, "--project", as_typed)
                assert code == 0 and out["now"]["level"] == level, out
        for t, level in zip(tops, ("L1", "L2")):
            for f in (t, t / "api"):
                assert autonomy.level_for(autonomy.in_folder(None, f), p, {})["level"] == level, (listed, f)
    assert sorted(autonomy.hub_levels(p)[0]["projects"]) == sorted(e["name"] for e in every)        # the labels stay


def test_another_name_of_a_folder_that_leads_elsewhere_now(pet):
    p, cat = paths(), projects.load(paths())
    site = pet.parent / "notes-site"
    autonomy.set_level(p, "L0", "notes-site")
    for e in cat["projects"]:
        if e["name"] == "desk-pet":
            e["also_at"] = [str(site)]
    projects.save(p, cat)
    autonomy.set_level(p, "L1", "desk-pet")
    leave(None)
    assert seen(site)["level"] == "L0" and seen(pet) is None


def test_one_odd_entry_costs_only_its_own(pet, tmp_path):
    p, cat = paths(), projects.load(paths())
    older(**{"desk-pet": {"level": "L0"}})
    projects.save(p, {**cat, "projects": [{"name": e["name"]} if e["name"] == "desk-pet" else e for e in cat["projects"]]})
    assert seen(pet)["source"] == autonomy.LOST and len(projects.load(p)["projects"]) == len(cat["projects"]) - 1
    projects.save(p, {"roots": cat["roots"], "projects": [{"name": "x"}]})
    assert projects.refresh(p, {})["projects"] and seen(pet)["source"] == "hub project"        # it still knows the roots


def test_what_is_wrong_is_said_also_when_the_list_is_back_meanwhile(pet, monkeypatch):
    older(**{"desk-pet": {"level": "L0"}})
    real, first = projects.read, [({}, "ValueError: x")]
    monkeypatch.setattr(projects, "read", lambda p: first.pop() if first else real(p))
    assert "ValueError: x" in autonomy.hub_level(paths(), autonomy.in_folder(None, pet), None)["problem"]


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
