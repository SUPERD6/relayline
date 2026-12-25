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
from ccx.autonomy import plain_l0  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from ccx.settings import set_setting  # noqa: E402

STATES = {"gone": None, "cut": "{bad", "empty": "", "list": "[]", "number": "3", "no-list": "{}",
          "odd-list": '{"projects": 3}',
          "odd-entry": '{"projects": [{"name": "desk-pet"}]}', "odd-path": '{"projects": [{"name": "desk-pet", "path": 3}]}',
          "odd-alias": '{"projects": [{"name": "desk-pet", "path": "/x", "aliases": [3]}]}', "deep": "[" * 100_000}
GONE = ("gone",)                    # no catalog; in any other of these states it is there, cannot be read, and all is L0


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
    for other in (new, pet.parent / "notes-site"):                              # nothing was set for these
        assert seen(other) is None if state in GONE else seen(other)["source"] == autonomy.NO_CATALOG
    assert "ccx projects scan" in (autonomy.problem(paths()) or projects.problem(paths()))


@pytest.mark.parametrize("state", STATES)
def test_without_a_folder_beside_it_the_strictest_counts(pet, tmp_path, state):
    older(**{"desk-pet": {"level": "L0"}, "notes-site": {"level": "L2"}})
    assert seen(tmp_path) is None and autonomy.problem(paths()) == ""
    leave(STATES[state])
    got = seen(pet)
    lost = autonomy.LOST if state in GONE else autonomy.NO_CATALOG
    assert (got["level"], got["source"], got["auto_merge"]) == ("L0", lost, False), got
    if state in GONE:
        why = autonomy.gate(got, "read", False, {})["why"]
        assert str(projects.store(paths())) in why and "ccx projects scan" in why and "desk-pet" in why
    assert "ccx projects scan" in (autonomy.problem(paths()) or projects.problem(paths()))
    projects.refresh(paths(), {}, roots=[str(tmp_path / "ws")])                   # what it says to do
    assert seen(pet)["source"] == "hub project" and seen(tmp_path) is None and autonomy.problem(paths()) == ""


@pytest.mark.parametrize("state", GONE)
@pytest.mark.parametrize("rows", [None, {}, {"desk-pet": {"level": "L1"}, "notes-site": {"level": "L2"}}, {"desk-pet": {}}])
def test_who_set_nothing_strict_is_not_stopped(pet, tmp_path, state, rows):
    if rows is not None:
        older(**rows)
    leave(STATES[state])
    assert seen(pet) is None and seen(tmp_path) is None
    assert bool(autonomy.gone(paths())) == bool(rows)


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
            called = "group/desk-pet" if now is renamed else "desk-pet"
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
    """The name goes to another folder: the level can only make that one stricter, and `set` leaves the first its own."""
    p, site = paths(), pet.parent / "notes-site"
    for level, kept in (("L2", "L1"), ("L0", "L0")):
        projects.save(p, catalog_of(pet, "desk-pet", site, "notes-site"))
        autonomy.store(p).unlink(missing_ok=True)
        autonomy.set_level(p, level, "desk-pet", auto_merge=True)
        projects.save(p, catalog_of(pet, "old-pet", site, "desk-pet"))
        for name in ("old-pet", "desk-pet"):
            got = autonomy.level_for(name, p, {})
            assert (got["level"], got["auto_merge"], got["project"]) == (kept, False, name)
        for merge in (True, False):
            with pytest.raises(ValueError, match="give the level as well"):
                autonomy.set_level(p, None, "desk-pet", auto_merge=merge)
        assert autonomy.set_level(p, "L2", "desk-pet") == {"project": "desk-pet", "level": "L2"}
        got = autonomy.level_for("desk-pet", p, {})
        assert (got["level"], got["auto_merge"], autonomy.level_for("old-pet", p, {})["level"]) == ("L2", False, kept)
    projects.save(p, {"projects": []})
    got = seen(pet)
    assert got["level"] == "L0"
    autonomy.set_level(p, "L1", got["project"])                 # what a refusal says to give, although not listed
    assert seen(pet) is None


def test_a_name_that_goes_on_twice_leaves_the_strictest(pet):
    p, site = paths(), pet.parent / "notes-site"
    for first, second in (("L0", "L2"), ("L2", "L0")):
        autonomy.store(p).unlink(missing_ok=True)
        for level in (first, second):
            projects.save(p, catalog_of(pet, "x"))
            autonomy.set_level(p, level, "x")
            projects.save(p, catalog_of(site, "x"))
            autonomy.set_level(p, "L1", "x")
        projects.save(p, catalog_of(pet, "y", site, "x"))
        assert autonomy.level_for("y", p, {})["level"] == "L0"


def catalog_of(*folders_and_names):
    pairs = zip(folders_and_names[::2], folders_and_names[1::2])
    return {"projects": [{"name": n, "path": str(f), "aliases": []} for f, n in pairs]}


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
    from ccx.autonomy import set_around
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
        assert autonomy.set_level(p, None, "tool", auto_merge=True)["level"] == level
        assert autonomy.level_for(str(wt), p, {})["level"] == level


def test_a_worktree_listed_without_its_repository_has_that_ones_level_too(tmp_path):
    from ccx.autonomy import set_around
    from test_autonomy_plain_run import repo
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "roots" / "tool").resolve(), (tmp_path / "copies").resolve() / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    projects.save(p, catalog_of(main, "tool"))
    autonomy.set_level(p, "L0", "tool")
    projects.save(p, catalog_of(wt, "wt"))
    autonomy.set_level(p, "L2", "wt")
    assert [x["level"] for x in set_around(p, wt, wt)] == ["L0"]                # jobs through MCP
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "write", "--project", "wt", "x")
    assert out.get("delegated") is False and out["autonomy"]["level"] == "L0" and not calls(tmp_path), out
    autonomy.set_level(p, "L2", out["autonomy"]["project"])                     # what the refusal says to do helps
    assert [x["level"] for x in set_around(p, wt, wt)] == ["L2"]
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "write", "--project", "wt", "x")
    ran = len(calls(tmp_path))
    assert ran, out
    (main / ".ccx").mkdir(exist_ok=True)                                        # the repository says it itself
    (main / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    assert [x["level"] for x in set_around(p, wt, wt)] == ["L0"]
    code, out = run_ccx(run_env(tmp_path), *RUN, "--mode", "write", "--project", "wt", "x")
    assert out.get("delegated") is False and len(calls(tmp_path)) == ran, out


def test_the_level_of_a_worktree_is_not_taken_over_for_its_repository(tmp_path):
    from test_autonomy_plain_run import repo
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "roots" / "tool"), tmp_path / "copies" / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    tool = {"name": "tool", "path": str(main), "aliases": [], "git": True}
    listed = {"projects": [{**tool, "worktrees": [{"name": "wt", "path": str(wt)}]}]}
    for level, name in (("L2", "tool"), ("L2", str(wt)), ("L0", "tool")):
        older(another={"level": "L1"})
        projects.save(p, {"projects": [{"name": "wt", "path": str(wt), "aliases": [], "git": True}]})
        autonomy.set_level(p, "L2", "wt", auto_merge=True)      # listed by itself, without its repository
        projects.save(p, listed)
        for merge in (None, True):
            if merge:
                assert autonomy.set_level(p, None, name, auto_merge=True) == {"project": "tool", "auto_merge": True}
            for e in ("tool", str(wt)):
                got = autonomy.level_for(e, p, {})
                assert (got["level"], got["auto_merge"], got["source"]) == ("L1", False, "config"), got
        assert autonomy.set_level(p, level, name, auto_merge=False)["level"] == level
        assert {autonomy.level_for(e, p, {})["level"] for e in ("tool", str(wt))} == {level}
    older(wt={"level": "L0", "folder": os.path.realpath(wt)})   # listed by itself once; the list does not have it now
    projects.save(p, {"projects": [tool]})
    got = seen(wt)
    assert (got["level"], got["project"]) == ("L0", "tool")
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
        got = autonomy.level_for("group/desk-pet", p, {})
        assert (got["level"], got["auto_merge"]) == ("L2", False)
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


def test_leave_for_a_project_holds_in_all_of_it(tmp_path):
    """L0 for everything else: the project's own L2 counts in its folders, its linked worktree and a repository inside it."""
    from ccx.autonomy import plain_l0
    from test_autonomy_plain_run import repo
    import subprocess
    p, main, wt = paths(), repo(tmp_path / "tool"), tmp_path / "copies" / "wt"
    subprocess.run(["git", "worktree", "add", "-q", str(wt)], cwd=main, check=True)
    (main / "src").mkdir(exist_ok=True)
    (main / ".ccx").mkdir(exist_ok=True)
    (main / ".ccx" / "context.md").write_text("x", encoding="utf-8")
    inner = repo(main / "inner")
    projects.save(p, catalog_of(main, "tool"))
    cfg = {"autonomy": {"level": "L0"}}
    everywhere = (main, main / "src", wt, inner)
    before = [plain_l0(p, cfg, f) for f in everywhere]
    assert all(before)
    older(tool={"level": "L2"})
    old = [bool(plain_l0(p, cfg, f)) for f in everywhere]
    autonomy.set_level(p, "L2", "tool")
    assert [bool(plain_l0(p, cfg, f)) for f in everywhere] == old and not any(old[:3])
    autonomy.set_level(p, "L0", "tool")
    assert all(plain_l0(p, {"autonomy": {"level": "L2"}}, f) for f in everywhere)


@pytest.mark.parametrize("listed", [False, True])
def test_a_folder_inside_a_project_keeps_its_own(tmp_path, listed):
    from ccx.autonomy import plain_l0
    from test_autonomy_plain_run import repo
    p, main = paths(), repo(tmp_path / "tool")
    pkg = main / "pkg"
    (pkg / "sub").mkdir(parents=True)
    both = catalog_of(main, "tool", pkg, "pkg")
    projects.save(p, both)
    autonomy.set_level(p, "L0", "pkg")
    if listed:
        (main / ".ccx").mkdir(exist_ok=True)
        (main / ".ccx" / "context.md").write_text("x", encoding="utf-8")
    else:
        projects.save(p, catalog_of(main, "tool"))
    for level in (None, "L2"):
        if level:
            autonomy.set_level(p, level, "tool")
        for f in (pkg, pkg / "sub"):
            got = plain_l0(p, {}, f)
            assert got and got["project"] == "pkg", (level, f, got)
        assert plain_l0(p, {}, main) is None
    autonomy.set_level(p, "L1", "pkg")                          # what the refusal says to do helps
    assert plain_l0(p, {}, pkg) is None and plain_l0(p, {}, pkg / "sub") is None


def test_a_folder_inside_a_project_that_is_called_like_another_name(tmp_path):
    """A repository that was renamed, with a package of the old name in it: an older level goes by the project, a level
    that was set for the package itself is kept, and what a refusal says to give changes that one."""
    from ccx.autonomy import plain_l0, set_around
    from test_autonomy_plain_run import repo
    p, main = paths(), repo(tmp_path / "my-tool").resolve()
    pkg = main / "mytool"
    (pkg / "sub").mkdir(parents=True)
    cat = catalog_of(main, "my-tool")
    cat["projects"][0]["aliases"] = ["mytool"]
    projects.save(p, cat)
    older(mytool={"level": "L0"}, **{"my-tool": {"level": "L2"}})
    for f in (pkg, pkg / "sub", main):
        assert plain_l0(p, {}, f) is None and set_around(p, f, main) == []
    older(mytool={"level": "L0", "folder": str(pkg)}, **{"my-tool": {"level": "L2"}})
    for f in (pkg, pkg / "sub"):
        got = plain_l0(p, {}, f)
        assert got["project"] == str(pkg) == set_around(p, f, main)[0]["project"], got
    assert autonomy.level_for(str(pkg), p, {})["level"] == "L0"
    assert autonomy.set_level(p, "L1", str(pkg)) == {"project": str(pkg), "level": "L1"}
    assert plain_l0(p, {}, pkg) is None and autonomy.level_for("my-tool", p, {})["level"] == "L2"


def test_what_was_set_last_for_a_folder_counts_without_the_list(pet):
    p, at = paths(), os.path.realpath(pet)
    for last, kept in (("L0", "L0"), ("L2", None)):
        older(**{at: {"level": "L2" if last == "L0" else "L0", "folder": at}})
        autonomy.set_level(p, last, "desk-pet")                 # by its name, after one by its folder
        cat = projects.load(p)
        assert (seen(pet) or {}).get("level") == kept
        leave(None)
        got = seen(pet)                                         # what is set for a name may be about another folder too
        assert got["level"] == "L0"
        autonomy.set_level(p, "L1", got["project"])
        assert seen(pet) is None
        projects.save(p, cat)


def test_a_folder_set_without_a_level_or_by_a_move_leaves_the_strictest(pet):
    p, at, site = paths(), os.path.realpath(pet), pet.parent / "notes-site"
    projects.save(p, catalog_of(site, "notes-site"))
    older(one={"level": "L0", "folder": at})
    autonomy.set_level(p, None, at, auto_merge=True)
    assert seen(pet)["level"] == "L0" and autonomy.level_for(at, p, {})["auto_merge"] is False
    older(**{at: {"level": "L2", "folder": at}, "one": {"level": "L0", "folder": at}})
    autonomy.set_level(p, None, at, auto_merge=True)            # gives no level, so it is not the last one that was set
    assert seen(pet)["level"] == "L0"
    older(one={"level": "L0", "folder": at}, two={"level": "L2", "folder": at})
    projects.save(p, catalog_of(site, "two"))
    autonomy.set_level(p, "L1", "two")                          # the name goes to another folder
    assert autonomy.hub_levels(p)[0]["projects"][at]["level"] == "L2" and seen(pet)["level"] == "L0"


def test_two_older_levels_and_the_name_in_the_list_counts(tmp_path):
    from ccx.autonomy import plain_l0
    p, at = paths(), tmp_path / "w" / "x"
    at.mkdir(parents=True)
    projects.save(p, catalog_of(at, "w/x"))
    older(x={"level": "L0"}, **{"w/x": {"level": "L2"}})
    assert plain_l0(p, {}, at) is None
    older(x={"level": "L0"})
    assert plain_l0(p, {}, at)["project"] == "w/x"
    (at / "x").mkdir()
    assert plain_l0(p, {}, at / "x")["project"] == "w/x"        # by the project around it, not by its own name


def test_the_nearest_folder_counts(tmp_path):
    from ccx.autonomy import set_around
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
    assert [x["project"] for x in set_around(p, r, None)] == ["r"]
    older(r={"level": "L0", "folder": str(r)}, a={"level": "L1"})               # `a` may be about another folder
    projects.save(p, catalog_of(tmp_path / "x", "x"))
    assert [(x["level"], x["project"]) for x in set_around(p, r / "a", None)] == [("L1", "a"), ("L0", "r")]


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
    good = projects.load(p)
    for lost in (None, good, {"projects": [], "roots": good.get("roots")}):     # the old place gets a level of its own
        (projects.save(p, lost) if lost else leave(None))
        autonomy.set_level(p, "L1", str(pet))
        assert seen(pet) is None, lost
        projects.save(p, good)
        assert seen(there)["level"] == "L0" and seen(pet) is None, lost
    autonomy.set_level(p, "L2", "desk-pet")
    assert seen(there) is None and autonomy.level_for("desk-pet", p, {})["level"] == "L2"
    assert seen(pet)["level"] == "L0"                           # nobody can tell which of the two was meant: the strictest
    autonomy.set_level(p, "L1", str(pet))
    assert seen(pet) is None and autonomy.level_for("desk-pet", p, {})["level"] == "L2"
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
    with pytest.raises(ValueError, match="ccx projects scan"):
        autonomy.set_level(p, "L2", got["project"])
    projects.save(p, {**cat, "projects": [*cat["projects"], {"name": "pet-repo", "path": str(repo), "aliases": []}]})
    assert seen(repo)["project"] == "pet-repo"
    autonomy.set_level(p, "L2", "pet-repo")
    assert seen(repo) is None and autonomy.level_for("desk-pet", p, {})["source"] == "config"


def link(at, to):
    at.rmdir()
    try:
        at.symlink_to(to, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")


def unlink(at):
    (at.rmdir if os.name == "nt" else at.unlink)()
    at.mkdir()


@pytest.mark.parametrize("scanned", [False, True])
def test_set_for_a_link_leaves_the_project_it_leads_to(pet, scanned):
    """`copy` is a link to another project by now: what is set for `copy` never changes what was set for that one."""
    p, site, copy = paths(), pet.parent / "notes-site", pet.parent / "copy"
    copy.mkdir()
    both, one = catalog_of(site, "notes-site", copy, "copy"), catalog_of(site, "notes-site")
    projects.save(p, both)
    autonomy.set_level(p, "L0", "notes-site")
    autonomy.set_level(p, "L0", "copy")
    link(copy, site)
    projects.save(p, one if scanned else both)
    autonomy.set_level(p, "L2", "copy", auto_merge=True)
    assert seen(site)["level"] == "L0" and autonomy.level_for("notes-site", p, {})["level"] == "L0"
    leave(None)
    assert seen(site)["level"] == "L0"
    projects.save(p, one if scanned else both)
    autonomy.set_level(p, "L0", "copy")
    unlink(copy)
    projects.save(p, both)                                      # a folder of its own again: its level still counts
    assert seen(copy)["level"] == "L0"


def test_set_for_a_repository_leaves_the_project_its_worktree_became(pet, tmp_path):
    p, site, wt, tool = paths(), pet.parent / "notes-site", tmp_path / "copies" / "wt", tmp_path / "tool"
    wt.mkdir(parents=True)
    tool.mkdir()
    cat = catalog_of(site, "notes-site", tool, "tool")
    cat["projects"][1]["worktrees"] = [{"name": "wt", "path": str(wt)}]
    projects.save(p, cat)
    autonomy.set_level(p, "L0", "notes-site")
    link(wt, site)
    autonomy.set_level(p, "L2", "tool")
    assert seen(site)["level"] == "L0" and autonomy.level_for("notes-site", p, {})["level"] == "L0"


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


@pytest.mark.parametrize("wrong", ["", "x cannot be read"])
def test_what_is_wrong_is_said_also_when_the_list_is_back_meanwhile(pet, monkeypatch, wrong):
    older(**{"desk-pet": {"level": "L0"}})
    real, first = projects.look, [({}, wrong)]
    monkeypatch.setattr(projects, "look", lambda p: first.pop() if first else real(p))
    assert (wrong or "ccx projects scan") in autonomy.hub_level(paths(), autonomy.in_folder(None, pet), None)["problem"]


def test_what_is_missing_goes_by_the_list_that_was_read(pet):
    older(**{"desk-pet": {"level": "L0"}})
    assert autonomy.gone(paths()) == autonomy.gone(paths(), cat=projects.load(paths())) == ""
    assert "ccx projects scan" in autonomy.gone(paths(), cat={})


@pytest.mark.parametrize("state, source", [("gone", autonomy.LOST), ("cut", autonomy.NO_CATALOG)])
def test_run_and_queue_stop_and_say_what_to_do(pet, tmp_path, state, source):
    older(**{"desk-pet": {"level": "L0"}})
    leave(STATES[state])
    both_stop(tmp_path, pet, source)


def test_a_first_run_goes_on(tmp_path):
    env, d = run_env(tmp_path), tmp_path / "first"
    d.mkdir()
    code, out = run_ccx(env, *RUN, "--mode", "write", "--cwd", str(d), "x")
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out
    queue_one(env, d)
    assert run_ccx(env, "q", "run", "--cwd", str(d))[0] == 0 and len(calls(tmp_path)) == 2
