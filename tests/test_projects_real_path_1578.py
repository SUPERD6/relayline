"""A project scanned through a link is found by its real folder too (#1578), so its level and its rules hold for a
run that names the folder. Real CLI in a subprocess, fake agents."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest  # noqa: E402
from test_ccx import read_fake_calls  # noqa: E402
from test_projects import run_ccx, run_env  # noqa: E402

from ccx import autonomy, projects  # noqa: E402
from ccx.config import paths  # noqa: E402

RUN = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off")


def git(d, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=d, check=True,
                   capture_output=True)


def link(at, to):
    try:
        at.symlink_to(to, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("this machine makes no links")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)    # a junction


@pytest.fixture
def linked(tmp_path):
    """real/proj, a git repository with a rule on approval, scanned as link/proj -> (its env, its real folder)"""
    repo = tmp_path.resolve() / "real" / "proj"
    (repo / "sub").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "AGENTS.md").write_text("# Rules\n- Ask the owner for approval before any change.\n", encoding="utf-8")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-qm", "start")
    link(tmp_path / "link", tmp_path / "real")
    env = run_env(tmp_path)
    code, out = run_ccx(env, "projects", "scan", "--root", str(tmp_path / "link"))
    assert code == 0, out
    assert [e["path"] for e in projects.load(paths())["projects"]] == [str(tmp_path / "link" / "proj")]
    return env, repo


def started(tmp_path):
    f = tmp_path / "calls.jsonl"
    return read_fake_calls(f) if f.exists() else []


def test_l0_of_the_project_holds_for_a_plain_run_in_its_real_folder(tmp_path, linked):
    env, repo = linked
    git(repo, "worktree", "add", "-q", str(tmp_path / "elsewhere"))
    autonomy.set_level(paths(), "L0", "proj")
    for d in (repo, repo / "sub", tmp_path / "link" / "proj", tmp_path / "elsewhere"):
        code, out = run_ccx(env, *RUN, "--mode", "write", "--no-worktree", "--cwd", str(d), "add x")
        assert code == 0 and out["delegated"] is False, (d, out)
        assert out["autonomy"]["level"] == "L0" and out["autonomy"]["project"] == "proj", (d, out)
    assert not started(tmp_path)


def test_its_rules_on_approval_are_shown_when_it_is_named_by_its_real_folder(tmp_path, linked):
    env, repo = linked
    code, out = run_ccx(env, *RUN, "--mode", "write", "--project", str(repo), "add x")
    assert code == 0 and out["delegated"] is False, out
    assert [r["text"] for r in out["approval_rules"]] == ["- Ask the owner for approval before any change."]
    assert not started(tmp_path)


def test_the_level_can_be_set_and_read_by_either_path(tmp_path, linked):
    _, repo = linked
    autonomy.set_level(paths(), "L0", str(repo))
    for name in ("proj", str(repo), str(tmp_path / "link" / "proj")):
        assert autonomy.level_for(name, paths())["level"] == "L0", name


def test_a_project_scanned_by_its_real_folder_is_found_through_a_link(tmp_path):
    (tmp_path / "real" / "proj").mkdir(parents=True)
    link(tmp_path / "link", tmp_path / "real")
    cat = {"projects": [{"name": "proj", "path": str(tmp_path / "real" / "proj"), "aliases": []}]}
    assert projects.find(cat, str(tmp_path / "link" / "proj"))["name"] == "proj"


def test_a_name_kept_from_the_scan_does_not_hide_the_project_that_is_there_now(tmp_path):
    for n in ("old", "new"):
        (tmp_path / "real" / n).mkdir(parents=True)
    link(tmp_path / "link", tmp_path / "real")
    now = str(tmp_path / "real" / "new")
    old = {"name": "old", "path": str(tmp_path / "real" / "old"), "aliases": [], "also_at": [now]}
    new = {"name": "new", "path": str(tmp_path / "link" / "new"), "aliases": []}
    assert projects.find({"projects": [old, new]}, now)["name"] == "new"
    assert projects.find({"projects": [old]}, now)["name"] == "old"             # nothing else is there: as before


def test_a_link_that_leads_somewhere_else_by_now_is_not_the_project_it_was(tmp_path):
    for n in ("old", "new"):
        (tmp_path / "real" / n).mkdir(parents=True)
    link(tmp_path / "link", tmp_path / "real" / "new")
    cat = {"projects": [{"name": "old", "path": str(tmp_path / "real" / "old"), "aliases": [], "also_at": [str(tmp_path / "link"), str(tmp_path / "gone")]}]}
    with pytest.raises(ValueError, match="in exactly this folder"):
        projects.resolve(cat, str(tmp_path / "link"))
    assert autonomy.named(cat, str(tmp_path / "link")) is None and autonomy.named(cat, "old")
    assert projects.resolve(cat, str(tmp_path / "gone"))["name"] == "old"
    cat["projects"][0]["path"] = str(tmp_path / "real" / "new")
    assert projects.resolve(cat, str(tmp_path / "link"))["name"] == "old"


def test_two_entries_of_one_folder_the_one_written_that_way_is_taken(tmp_path):
    (tmp_path / "real" / "proj").mkdir(parents=True)
    link(tmp_path / "link", tmp_path / "real")
    rows = [{"name": n, "path": str(tmp_path / n / "proj"), "aliases": []} for n in ("link", "real")]
    for n in ("link", "real"):
        assert projects.find({"projects": rows}, str(tmp_path / n / "proj"))["name"] == n


def test_a_name_is_never_taken_for_a_folder(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    monkeypatch.chdir(tmp_path)
    cat = {"projects": [{"name": "other", "path": str(tmp_path / "proj"), "aliases": []}]}
    assert projects.find(cat, "proj") is None


def test_a_relative_path_of_an_old_scan_is_not_read_from_where_we_are(tmp_path, monkeypatch):
    (tmp_path / "client" / "api").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "client")
    cat = {"projects": [{"name": "api", "path": "api", "aliases": []},
                        {"name": "b", "path": str(tmp_path / "b"), "aliases": [], "worktrees": [{"name": "w", "path": "api"}]}]}
    assert projects.find(cat, str(tmp_path / "client" / "api")) is None


def test_a_scan_of_a_relative_root_writes_full_paths(tmp_path, monkeypatch):
    (tmp_path / "work" / "api").mkdir(parents=True)
    git(tmp_path / "work" / "api", "init", "-q")
    monkeypatch.chdir(tmp_path / "work")
    p, there = paths(), [str(tmp_path / "work" / "api")]
    assert [e["path"] for e in projects.refresh(p, {}, ["."])["projects"]] == there
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")           # the daily scan runs in another folder, with the roots of the last one
    assert [e["path"] for e in projects.refresh(p, {})["projects"]] == there


def test_a_scan_of_the_folder_above_does_not_depend_on_the_one_we_are_in(tmp_path, monkeypatch):
    (tmp_path / "work" / "api").mkdir(parents=True)
    (tmp_path / "work" / "tools").mkdir()
    git(tmp_path / "work" / "api", "init", "-q")
    monkeypatch.chdir(tmp_path / "work" / "tools")
    cat = projects.refresh(paths(), {}, [".."])
    assert ([e["path"] for e in cat["projects"]], cat["roots"]) == ([str(tmp_path / "work" / "api")], [str(tmp_path / "work")])


@pytest.mark.skipif(os.name == "nt", reason="Windows takes the .. away before it follows the link")
def test_a_scan_above_a_link_is_not_taken_for_the_folder_beside_it(tmp_path):
    for d in ("other/x", "other/proj", "here/proj"):
        (tmp_path / d).mkdir(parents=True)
    git(tmp_path / "other" / "proj", "init", "-q")
    (tmp_path / "here" / "link").symlink_to(tmp_path / "other" / "x", target_is_directory=True)
    cat = projects.refresh(paths(), {}, [str(tmp_path / "here" / "link" / "..")])
    assert "proj" in [e["name"] for e in cat["projects"]]
    assert projects.find(cat, str(tmp_path / "other" / "proj"))["name"] == "proj"
    assert projects.find(cat, str(tmp_path / "here" / "proj")) is None


@pytest.mark.skipif(os.name != "nt", reason="only Windows has paths without a drive")
def test_a_path_without_a_drive_is_not_read_from_the_drive_we_are_on(tmp_path):
    (tmp_path / "api").mkdir()
    bare = os.path.splitdrive(str(tmp_path / "api"))[1]
    assert projects.by_folder({"projects": [{"name": "api", "path": bare}]}) == {}


def test_a_broken_entry_costs_only_itself_in_by_folder(tmp_path):
    (tmp_path / "proj").mkdir()
    rows = [{"name": "bad"}, {"name": "worse", "path": None}, {"name": "ok", "path": str(tmp_path / "proj")}]
    assert [e["name"] for e in projects.by_folder({"projects": rows}).values()] == ["ok"]


def test_the_merge_check_uses_the_level_and_the_rules_of_the_project(tmp_path, linked):
    env, repo = linked
    autonomy.set_level(paths(), "L0", "proj")
    git(repo, "worktree", "add", "-q", "-b", "ccx/r1", str(tmp_path / "r1"))
    run = paths().runs / "r1" / "run.json"
    run.parent.mkdir(parents=True)
    run.write_text(json.dumps({"run_id": "r1", "cwd": str(tmp_path / "r1"), "mode": "write"}), encoding="utf-8")
    _, out = run_ccx(env, "autonomy", "merge", "r1")
    assert (out["autonomy"]["project"], out["autonomy"]["level"], out["can_merge"]) == ("proj", "L0", False), out
    assert any("approval" in x for x in out["why_not"]), out
