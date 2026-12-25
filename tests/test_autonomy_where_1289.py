"""#1289: `ccx autonomy merge` merges into the working tree the run was given from, also when that is a linked worktree
or a submodule, and under the same lock as `ccx q accept` there."""
import json
import shutil

import pytest
from test_autonomy import L2, git, worktree_run
from test_level_kept import link
from test_projects import run_ccx, run_env

from ccx import accept, automerge, autonomy, cli, landing, projects, workspace
from ccx.commands.delegation import merge_asking
from ccx.config import load_config, paths
from ccx.ledger import load_run
from ccx.workspace import full_tree, make_worktree, undo_snapshot

RUN = "20261025-000000-abcd"


def _init(at, branch):
    at.mkdir(parents=True)
    git(at, "init", "-q", "-b", branch)
    (at / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(at, "add", ".")
    git(at, "commit", "-qm", "init")
    return at


def _linked(tmp_path):
    main = _init(tmp_path / "main", "work")
    git(main, "worktree", "add", "-q", "-b", "feature", str(tmp_path / "linked"))
    return tmp_path / "linked", main, "feature"


def _submodule(tmp_path):
    source, above = _init(tmp_path / "source", "work"), _init(tmp_path / "above", "above-work")
    git(above, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "part")
    git(above, "commit", "-qm", "part")
    git(above / "part", "config", "user.name", "t")
    git(above / "part", "config", "user.email", "t@example.com")
    git(above / "part", "checkout", "-qb", "part-work")          # `work` is its remote's default branch: protected
    return above / "part", above, "part-work"


def _run(project):
    wt, p = make_worktree(project, RUN), paths()
    (p.runs / RUN).mkdir(parents=True)
    (p.runs / RUN / "undo.json").write_text(json.dumps(undo_snapshot(wt)), encoding="utf-8")
    (wt / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    (p.runs / RUN / "run.json").write_text(json.dumps(
        {"run_id": RUN, "ok": True, "kind": None, "state": "finished", "cwd": str(wt), "result": {"status": "done"},
         "check": {"cmd": "true", "passed": True, "exit": 0}, "review": {"verdict": "pass"},
         "checked_tree": full_tree(wt)}), encoding="utf-8")
    return wt


@pytest.fixture(params=[_linked, _submodule], ids=["linked worktree", "submodule"])
def layout(request, tmp_path,):
    return request.param(tmp_path)


def test_it_merges_into_the_branch_the_run_was_given_from(layout):
    project, other, branch = layout
    _run(project)
    was = git(other, "rev-parse", "HEAD"), git(other, "status", "--porcelain")
    out = automerge.merge(paths(), RUN, L2, apply=True)
    assert out["merged"] and out["into"] == branch, out
    assert "y = 2" in (project / "a.py").read_text(encoding="utf-8")
    assert git(project, "log", "-1", "--format=%s").startswith("Merge ccx/")
    if other.name == "main":                         # (a submodule that moved on shows in the repository above it)
        assert (git(other, "rev-parse", "HEAD"), git(other, "status", "--porcelain")) == was
        assert (other / "a.py").read_text(encoding="utf-8") == "x = 1\n"


def test_an_accept_there_keeps_it_out(layout):
    project, _, _ = layout
    _run(project)
    with landing.landing(paths(), accept._top(project), "ccx q accept"):
        out = automerge.merge(paths(), RUN, L2, apply=True)
    assert not out["merged"] and "ccx q accept" in out["busy"]


def test_undo_and_accept_take_the_same_lock_there(layout, monkeypatch):
    project, _, _ = layout
    wt = _run(project)
    names = {landing._landing_name(accept._top(project)), landing._landing_name(autonomy.repo_of(wt)),
             landing._landing_name(workspace.Path(undo_snapshot(project)["repo"]))}
    assert len(names) == 1


@pytest.mark.parametrize("location", ["sibling", "inside"])
def test_an_ordinary_checkout_is_found_as_before(tmp_path, monkeypatch, location):
    project = _init(tmp_path / "proj", "work")
    monkeypatch.setattr(workspace, "worktree_location", lambda cfg: location)
    wt = _run(project)
    assert (".ccx" in wt.relative_to(tmp_path).parts) == (location == "inside")
    assert autonomy.repo_of(wt) == workspace.canonical(project)


def test_a_run_given_inside_another_run_s_worktree_goes_there(tmp_path):
    outer = make_worktree(_init(tmp_path / "proj", "work"), "20261024-000000-aaaa")
    assert autonomy.repo_of(_run(outer)) == workspace.canonical(outer)


@pytest.mark.parametrize("now", ["gone", "another repository", "no repository"])
def test_where_it_cannot_tell_it_says_so_and_merges_nothing(tmp_path, now):
    linked, main, _ = _linked(tmp_path)
    _run(linked)
    shutil.rmtree(linked)
    if now == "another repository":
        _init(linked, "work")
    elif now == "no repository":
        linked.mkdir()
    was = git(main, "rev-parse", "HEAD")
    for apply in (False, True):
        out = automerge.merge(paths(), RUN, L2, apply=apply)
        assert not out["merged"] and not out["can_merge"]
        assert any("cannot tell which working tree" in x and "linked" in x for x in out["why_not"]), out["why_not"]
    assert git(main, "rev-parse", "HEAD") == was


def test_the_command_goes_by_the_project_of_a_linked_worktree_the_catalog_does_not_list(tmp_path, capsys):
    linked, main, branch = _linked(tmp_path)
    wt = _run(linked)
    projects.save(paths(), {"projects": [{"name": "main", "path": str(main), "aliases": [], "kind": "git"}]})
    autonomy.set_level(paths(), "L2", "main", True)
    (linked / ".ccx").mkdir(exist_ok=True)
    (linked / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    for named in ([], ["--project", "main"]):                # the working tree it would go into says no
        assert cli.main(["autonomy", "merge", RUN, "--apply", *named]) == 2
        out = json.loads(capsys.readouterr().out)
        assert out["autonomy"]["level"] == "L0" and not out["merged"], out
    (linked / ".ccx" / "autonomy.toml").unlink()
    away = wt.rename(tmp_path / "away")
    for named in ([], ["--project", "main"]):
        assert cli.main(["autonomy", "merge", RUN, *named]) == 2 and "why_not" in json.loads(capsys.readouterr().out)
    away.rename(wt)
    assert cli.main(["autonomy", "merge", RUN, "--apply"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["autonomy"]["project"] == "main" and out["merged"] and out["into"] == branch, out


def test_the_command_goes_by_the_level_of_the_project_the_run_was_in(tmp_path, capsys):
    a, b = _init(tmp_path / "a", "work"), _init(tmp_path / "b", "work")
    _run(a)
    projects.save(paths(), {"projects": [{"name": x.name, "path": str(x), "aliases": [], "kind": "git"} for x in (a, b)]})
    autonomy.set_level(paths(), "L2", "b", True)
    for level in (None, "L2"):                                  # a's own level, then L2 without leave to merge
        if level:
            autonomy.set_level(paths(), level, "a")
        assert cli.main(["autonomy", "merge", RUN, "--project", "b", "--apply"]) == 2
        out = json.loads(capsys.readouterr().out)
        assert not out["merged"] and not out["autonomy"]["auto_merge"], out
    autonomy.set_level(paths(), None, "a", True)
    assert cli.main(["autonomy", "merge", RUN, "--apply"]) == 0 and json.loads(capsys.readouterr().out)["merged"]


def test_also_from_a_linked_worktree_the_catalog_does_not_list(tmp_path, capsys):
    linked, main, _ = _linked(tmp_path)
    other = _init(tmp_path / "other", "work")
    _run(linked)
    projects.save(paths(), {"projects": [{"name": x.name, "path": str(x), "aliases": [], "kind": "git"}
                                         for x in (main, other)]})
    autonomy.set_level(paths(), "L2", "other", True)
    autonomy.set_level(paths(), "L0", "main")
    assert cli.main(["autonomy", "merge", RUN, "--project", "other", "--apply"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["autonomy"]["level"] == "L0" and not out["merged"], out


@pytest.mark.parametrize("listed", [True, False])
def test_the_runs_own_project_is_asked_too_whatever_is_named(tmp_path, capsys, listed):
    """Its rules on approval; and one that is not in the catalog has allowed nothing."""
    a, b = _init(tmp_path / "a", "work"), _init(tmp_path / "b", "work")
    _run(a)
    (a / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before merging.\n", encoding="utf-8")
    p = paths()
    of = {"aliases": [], "git": True, "rules": []}
    entries = [{**of, "name": "b", "path": str(b)}]
    if listed:
        entries.append({**of, "name": "a", "path": str(a), "rules": [str(a / "AGENTS.md")]})
    projects.save(p, {"projects": entries})
    for x in entries:
        autonomy.set_level(p, "L2", x["name"], auto_merge=True)
    code = cli.main(["autonomy", "merge", RUN, "--project", "b", "--apply"])
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and not out["merged"], out
    assert any(("approval rules" if listed else "ccx projects scan") in x for x in out["why_not"]), out


def _listed(*folders):
    """The catalog holds these, each with its rule file, each at L2 with leave to merge."""
    entries = [{"name": x.name, "path": str(x), "aliases": [], "kind": "git", "rules": [str(x / "AGENTS.md")]}
               for x in folders]
    projects.save(paths(), {"projects": entries})
    for x in folders:
        autonomy.set_level(paths(), "L2", x.name, auto_merge=True)


def _asked_in(at):
    f = paths().runs / RUN / "run.json"
    f.write_text(json.dumps(json.loads(f.read_text(encoding="utf-8")) | {"asked_in": str(at)}), encoding="utf-8")


def _asked(capsys, *named):
    code = cli.main(["autonomy", "merge", RUN, *named, "--apply"])
    out = json.loads(capsys.readouterr().out)
    assert (code == 0) == out["merged"], out
    return out


def _only_leave(at):
    """Set without a level."""
    f = autonomy.store(paths())
    held = json.loads(f.read_text(encoding="utf-8"))
    held["projects"][at.name] = {"auto_merge": False, "folder": str(at)}
    f.write_text(json.dumps(held), encoding="utf-8")


SAYS_NO = {"only leave": _only_leave, "level": lambda at: autonomy.set_level(paths(), "L0", at.name),
           "leave": lambda at: autonomy.set_level(paths(), None, at.name, auto_merge=False),
           "rules": lambda at: (at / "AGENTS.md").write_text("Ask the owner for approval first.\n", encoding="utf-8"),
           "file": lambda at: ((at / ".ccx").mkdir(exist_ok=True),
                               (at / ".ccx" / "autonomy.toml").write_text('level = "L1"\n', encoding="utf-8"))}


@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_submodule_goes_by_the_project_around_it(tmp_path, capsys, no):
    part, above, _ = _submodule(tmp_path)
    _run(part)
    _listed(tmp_path, above)
    if no:
        SAYS_NO[no](above)
    out = _asked(capsys)                                        # it is in no list itself: a project has to be named
    assert not out["merged"], out
    out = _asked(capsys, "--project", tmp_path.name)
    assert out["merged"] == (no is None), out


@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_worktree_listed_by_itself_goes_by_its_repository_too(tmp_path, capsys, no, listed):
    linked, main, _ = _linked(tmp_path)
    _run(linked)
    _listed(linked, main)
    if no:
        SAYS_NO[no](main)
    if not listed:
        _keep(linked.name)
    out = _asked(capsys)
    assert out["merged"] == (no is None), out


@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_repository_in_a_project_keeps_what_was_set_for_it(tmp_path, capsys, no):
    around = tmp_path / "around"
    inner = _init(around / "inner", "work")
    _run(inner)
    _listed(around, inner)
    if no:
        SAYS_NO[no](inner)
    _keep("around")
    out = _asked(capsys, "--project", "around")
    assert out["merged"] == (no is None), out


@pytest.mark.parametrize("no", [None, *SAYS_NO])
@pytest.mark.parametrize("later", [False, True])
def test_a_package_in_a_repository(tmp_path, capsys, no, later):
    """The merge at the end of `ccx run --project`, and the command afterwards, go by the package the run was given for
    and by the repository."""
    mono = _init(tmp_path / "mono", "work")
    (mono / "pkg").mkdir()
    _listed(mono / "pkg", mono)
    if no:
        SAYS_NO[no](mono)
    _keep("pkg")
    p = paths()
    _run(mono)
    _asked_in(mono / "pkg")
    if later:
        out = _asked(capsys, "--project", "pkg")
    else:
        _, out = merge_asking(p, RUN, load_config(p), projects.find(projects.load(p), "pkg"))
    assert out["merged"] == (no is None), out


@pytest.mark.parametrize("since", ["moved", "a repository", "a link"])
@pytest.mark.parametrize("no", [None, "leave", "rules"])
def test_all_are_asked_whatever_became_of_the_package(tmp_path, capsys, no, since):
    mono = _init(tmp_path / "mono", "work")
    libs, pkg = mono / "libs", mono / "libs" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "b.py").write_text("x = 1\n", encoding="utf-8")
    git(mono, "add", ".")
    git(mono, "commit", "-qm", "pkg")
    main, mono = mono, tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "feature", str(mono))
    _run(mono)
    _asked_in(mono / "libs" / "pkg")
    _listed(pkg, libs, main)
    if since == "a repository":
        git(mono / "libs" / "pkg", "init", "-q")
    else:
        git(mono, "mv", "libs/pkg", "other")
        if since == "a link":
            (tmp_path / "elsewhere").mkdir()
            (mono / "libs" / "pkg").mkdir(parents=True)
            link(mono / "libs" / "pkg", tmp_path / "elsewhere")
        git(mono, "add", ".")
        git(mono, "commit", "-qm", "moved")
    if not no:
        assert _asked(capsys)["merged"]
        return
    for at in (main, libs, pkg):
        held = autonomy.store(paths()).read_text(encoding="utf-8")
        SAYS_NO[no](at)
        for named in ([], ["--project", "pkg"]):
            out = _asked(capsys, *named)
            assert not out["merged"] and any(x.startswith(f"{at.name}: ") for x in out["why_not"]), out
        autonomy.store(paths()).write_text(held, encoding="utf-8")
        shutil.rmtree(at / ".ccx", ignore_errors=True)
        (at / "AGENTS.md").unlink(missing_ok=True)


@pytest.mark.parametrize("no", [None, "leave", "rules"])
def test_the_merge_at_the_end_of_a_run_asks_the_repository_too(tmp_path, no):
    linked, main, _ = _linked(tmp_path)
    _listed(linked, main)
    if no:
        SAYS_NO[no](main)
    env = {**run_env(tmp_path), "FAKE_TOUCH": "1"}
    task = worktree_run(linked)
    at = task.index("--cwd")
    code, out = run_ccx(env, *task[:at], "--project", "linked", *task[at + 2:])
    assert code == 0 and out["autonomy"]["level"] == "L2", out
    assert out["autonomy"]["merge"]["merged"] == (no is None), out


def _keep(*names):
    cat = projects.load(paths())
    projects.save(paths(), {"projects": [x for x in cat["projects"] if x["name"] in names]})


@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_repository_of_a_listed_worktree_goes_by_the_project_around_it(tmp_path, capsys, no):
    outer = tmp_path / "outer"
    main = _init(outer / "main", "work")
    git(main, "worktree", "add", "-q", "-b", "feature", str(tmp_path / "linked"))
    _run(tmp_path / "linked")
    _listed(outer, tmp_path / "linked")
    if no:
        SAYS_NO[no](outer)
    assert _asked(capsys)["merged"] == (no is None)


@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_submodule_in_a_linked_worktree_goes_by_its_repository(tmp_path, capsys, no, listed):
    _, above, _ = _submodule(tmp_path)
    wt = tmp_path / "wt"
    git(above, "worktree", "add", "-q", "-b", "feature", str(wt))
    git(wt, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")
    git(wt / "part", "checkout", "-qb", "part-more")
    _run(wt / "part")
    _listed(wt, above)
    if no:
        SAYS_NO[no](above)
    if not listed:
        _keep("wt")
    assert _asked(capsys, "--project", "wt")["merged"] == (no is None)


def test_the_run_says_which_package_it_was_given_for(tmp_path):
    """Also a run that goes on from it; and the package can say no although the repository gives leave."""
    mono = _init(tmp_path / "mono", "work")
    (mono / "pkg").mkdir()
    (mono / "pkg" / "b.py").write_text("x = 1\n", encoding="utf-8")
    git(mono, "add", ".")
    git(mono, "commit", "-qm", "pkg")
    _listed(mono)
    SAYS_NO["file"](mono / "pkg")
    env = {**run_env(tmp_path), "FAKE_TOUCH": "1"}
    code, out = run_ccx(env, *worktree_run(mono / "pkg"))
    assert code == 0, out
    rid = out["run_id"]
    assert load_run(paths(), rid)["asked_in"] == str((mono / "pkg").resolve())
    code, out = run_ccx(env, "autonomy", "merge", rid, "--apply")
    assert code == 2 and any("pkg: L1" in x for x in out["why_not"]), out
    code, out = run_ccx(env, "resume", rid, "go on")
    assert load_run(paths(), out["run_id"])["asked_in"] == str((mono / "pkg").resolve()), out


@pytest.mark.parametrize("no", [None, *SAYS_NO])
def test_a_worktree_the_scan_keeps_under_its_repository(tmp_path, capsys, no):
    linked, main, _ = _linked(tmp_path)
    _run(linked)
    p = paths()
    projects.refresh(p, load_config(p), [str(tmp_path)])
    entry = projects.find(projects.load(p), str(main))
    assert [x["path"] for x in entry["worktrees"]] and entry["name"] == "main"
    autonomy.set_level(p, "L2", "main", auto_merge=True)
    if no:
        SAYS_NO[no](main)                                       # the rule file is newer than the scan
    assert _asked(capsys)["merged"] == (no is None)


def test_rules_in_a_folder_between_count(tmp_path, capsys):
    around = tmp_path / "around"
    _run(_init(around / "vendor" / "inner", "work"))
    _listed(around)
    SAYS_NO["rules"](around / "vendor")
    out = _asked(capsys, "--project", "around")
    assert not out["merged"] and any("vendor" in x and "AGENTS.md:1" in x for x in out["why_not"]), out


def test_another_repository_where_a_link_was_is_not_that_project(tmp_path, capsys):
    app, new = _init(tmp_path / "data" / "app", "work"), _init(tmp_path / "roots" / "app", "work")
    _run(new)
    _listed(app)
    cat = projects.load(paths())
    cat["projects"][0]["also_at"] = [str(new)]
    projects.save(paths(), cat)
    assert not _asked(capsys)["merged"] and not _asked(capsys, "--project", "app")["merged"]


def test_the_answer_names_who_does_not_allow_it_and_what_helps(tmp_path, capsys):
    part, above, _ = _submodule(tmp_path)
    _run(part)
    _listed(above)
    assert any('--project "above"' in x for x in _asked(capsys)["why_not"])
    assert cli.main(["autonomy", "merge", RUN, "--project", "abov", "--apply"])           # misspelt: said, not left out
    assert "no single project named 'abov'" in "".join(capsys.readouterr())
    _listed(tmp_path, above)
    SAYS_NO["leave"](above)
    out = _asked(capsys, "--project", tmp_path.name)
    assert any(x.startswith("above: L2, no leave") for x in out["why_not"]), out


@pytest.mark.parametrize("named", [(), ("--project", "repo")])
def test_a_list_that_cannot_be_read_is_the_reason_given(tmp_path, capsys, named):
    repo = _init(tmp_path / "repo", "work")
    _listed(repo)
    _run(repo)
    projects.store(paths()).write_text("{bad", encoding="utf-8")
    assert cli.main(["autonomy", "merge", RUN, *named, "--apply"]) != 0
    said = capsys.readouterr().out
    assert "ccx projects scan" in said and "cannot be read" in said and "projects.roots" not in said and "no single" not in said
    _, out = merge_asking(paths(), RUN, load_config(paths()), flag="L2")
    assert not out["merged"] and "cannot be read" in out["why_not"][0]


def test_a_list_that_is_gone_is_the_reason_given(tmp_path, capsys):
    repo = _init(tmp_path / "repo", "work")
    _listed(repo)
    _run(repo)
    autonomy.set_level(paths(), "L2", project="repo", auto_merge=True)
    projects.store(paths()).unlink()
    _, out = merge_asking(paths(), RUN, load_config(paths()))
    said = " ".join(out["why_not"])
    assert not out["merged"] and "is not there" in said and "projects.roots" in said and "has neither" not in said
    capsys.readouterr()
    assert cli.main(["autonomy", "merge", RUN, "--project", "repo", "--apply"]) != 0
    said = capsys.readouterr().out
    assert "is not there" in said and "no single" not in said
