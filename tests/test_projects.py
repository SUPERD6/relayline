"""ccx projects: the project catalog, found by code in a fake folder tree (no real CLI, no model)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import projects
from ccx.config import load_config, paths
from ccx.settings import set_setting

REPO = Path(__file__).resolve().parent.parent


def ccx(*args, cwd=None):
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), *args], capture_output=True, text=True,
                       encoding="utf-8", cwd=cwd)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def git_repo(d: Path, subjects=("first commit",), remote="https://github.com/someone/pet-repo.git"):
    d.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    # #1864: what a commit leaves running in the background (git 2.56) takes a worktree folder that is not finished yet
    # for a left-over and deletes it; git's own `worktree add` locks its folder, fake_worktree below writes it by hand
    for key, value in (("maintenance.auto", "false"), ("gc.auto", "0")):
        subprocess.run(["git", "-C", str(d), "config", key, value], check=True)
    if remote:
        subprocess.run(["git", "-C", str(d), "remote", "add", "origin", remote], check=True)
    for i, s in enumerate(subjects):
        (d / f"f{i}.txt").write_text(s, encoding="utf-8")
        subprocess.run(["git", "-C", str(d), "add", "."], check=True, env=env)
        subprocess.run(["git", "-C", str(d), "commit", "-qm", s], check=True, env=env)


def tree(tmp_path: Path) -> Path:
    """root/
        AGENTS.md                      rules of the whole workspace
        group/  CLAUDE.md              a group: rules only, projects inside
          desk-pet/  (git) README: 桌宠
          notes-site/ package.json
          node_modules/junk/ package.json   skipped
        lab/ (git) AGENTS.md (approval rules), docs/STATUS.md, topics/a-topic, .ccx/journal.jsonl
        plain-readme/ README.md        a README right under the root
        wrapper/ AGENTS.md, shared/source/engine (git)   a project holding its source repo deeper inside
        deep/x/y/z/w/pyproject.toml    deeper than max_depth: not found
    """
    root = tmp_path / "ws"
    (root / "group").mkdir(parents=True)
    (root / "AGENTS.md").write_text("# Workspace rules\n\nWhere things go.\n", encoding="utf-8")
    (root / "group" / "CLAUDE.md").write_text("# Group\n\nProjects of the group.\n", encoding="utf-8")
    pet = root / "group" / "desk-pet"
    git_repo(pet, ("add sprites", "fix drag on second screen"))
    (pet / "README.md").write_text("# Desk Pet 桌宠 — a cat on your screen\n\n[![ci](x)](y)\n\n"
                                   "A small **desktop pet** that walks on the taskbar.\nSecond line.\n\n"
                                   "## Install\n\nnope\n", encoding="utf-8")
    site = root / "group" / "notes-site"
    site.mkdir()
    (site / "package.json").write_text(json.dumps({"name": "my-notes", "bin": {"notes": "x.js"}}), encoding="utf-8")
    (site / "node_modules" / "junk").mkdir(parents=True)
    (site / "node_modules" / "junk" / "package.json").write_text("{}", encoding="utf-8")
    lab = root / "lab"
    git_repo(lab, ("stage 2 results",), remote=None)
    (lab / "AGENTS.md").write_text("# Research lab\n\nApproval needed before each stage.\n", encoding="utf-8")
    (lab / "docs").mkdir()
    (lab / "docs" / "STATUS.md").write_text("now", encoding="utf-8")
    (lab / "topics" / "a-topic").mkdir(parents=True)
    (lab / "topics" / "a-topic" / "AGENTS.md").write_text("# not a project\n", encoding="utf-8")
    (lab / ".ccx").mkdir()
    (lab / ".ccx" / "journal.jsonl").write_text(json.dumps({"seq": 1, "text": "ran the ablation"}) + "\n",
                                                encoding="utf-8")
    (root / "plain-readme").mkdir()
    (root / "plain-readme" / "README.md").write_text("Just notes.\n", encoding="utf-8")
    (root / "wrapper" / "shared" / "source").mkdir(parents=True)
    (root / "wrapper" / "AGENTS.md").write_text("# Wrapper\n\n[中文](README.zh.md) | English\n\nThe wrapper.\n",
                                                encoding="utf-8")
    git_repo(root / "wrapper" / "shared" / "source" / "engine", remote=None)
    (root / "wrapper" / "ui").mkdir()                       # a project right inside, but wrapper has work of its own
    (root / "wrapper" / "ui" / "AGENTS.md").write_text("# UI\n", encoding="utf-8")
    (root / "wrapper" / ".ccx").mkdir()
    fish = root / "fish"                                    # no README on top; one in pet/
    git_repo(fish, ("基线：桌面伙伴",), remote=None)
    (fish / "pet").mkdir()
    (fish / "pet" / "README.md").write_text("# 大鱼 · 桌面伙伴\n\nA whale on the desktop.\n", encoding="utf-8")
    deep = root / "deep" / "x" / "y" / "z" / "v" / "w"
    deep.mkdir(parents=True)
    (deep / "pyproject.toml").write_text('name = "deep"\n', encoding="utf-8")
    return root


def by_name(cat):
    return {e["name"]: e for e in cat["projects"]}


def test_scan_finds_projects_groups_and_skips(tmp_path):
    root = tree(tmp_path)
    cat = projects.scan([str(root)])
    got = by_name(cat)
    assert set(got) == {"desk-pet", "notes-site", "lab", "plain-readme", "wrapper", "engine", "ui", "fish"}   # no group, junk, deep
    assert got["engine"]["parent"] == "wrapper" and got["engine"]["rules"] == [str(root / "wrapper" / "AGENTS.md"),
                                                                                str(root / "AGENTS.md")]
    assert got["wrapper"]["summary"] == "The wrapper." and got["ui"]["parent"] == "wrapper"
    assert got["fish"]["keywords"] == ["大鱼 · 桌面伙伴"] and got["fish"]["summary"] == "A whale on the desktop."
    pet = got["desk-pet"]
    assert pet["summary"] == "A small desktop pet that walks on the taskbar. Second line."
    assert {"desk-pet", "Desk Pet 桌宠", "桌宠", "pet-repo"} <= set(pet["aliases"])
    assert pet["recent"][0] == "fix drag on second screen" and pet["git"]
    assert pet["rules"] == [str(root / "group" / "CLAUDE.md"), str(root / "AGENTS.md")]   # inherited, nearest first
    assert {"my-notes", "notes"} <= set(got["notes-site"]["aliases"])
    lab = got["lab"]
    assert lab["rules"][0] == str(root / "lab" / "AGENTS.md")
    assert "docs/STATUS.md" in lab["state"] and "topics/" in lab["state"] and lab["topics"] == ["a-topic"]
    assert lab["journal"] == ["ran the ablation"]
    assert all(e["last_active"] > 0 for e in cat["projects"])


def test_a_link_to_a_seen_folder_is_recorded_once(tmp_path):
    root = tree(tmp_path)
    link = root / "pet-link"
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(root / "group" / "desk-pet")],
                           check=True, capture_output=True)
        else:
            link.symlink_to(root / "group" / "desk-pet", target_is_directory=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("cannot make a link here")
    cat = projects.scan([str(root)])
    pets = [e for e in cat["projects"] if e["path"].endswith("desk-pet")]
    assert len(pets) == 1 and pets[0]["also_at"] == [str(link)]
    assert "pet-link" not in by_name(cat)


def test_same_folder_name_twice_gets_parent_prefix(tmp_path):
    for parent in ("a", "b"):
        d = tmp_path / "ws" / parent / "tool"
        d.mkdir(parents=True)
        (d / "pyproject.toml").write_text('name = "x"\n', encoding="utf-8")
    names = set(by_name(projects.scan([str(tmp_path / "ws")])))
    assert names == {"a/tool", "b/tool"}


def test_summary_skips_badges_code_and_imports():
    t, s = projects.title_and_summary("@AGENTS.md\n\n# T\n\n```\ncode\n```\n<p>x</p>\n\nReal text [link](u).\n")
    assert (t, s) == ("T", "Real text link.")


def test_roots_setting_and_commands(tmp_path):
    root = tree(tmp_path)
    p = paths()
    assert ccx("projects")["projects"] == []                      # no catalog yet: says how to make one
    set_setting(p, "projects.roots", f"{root};{tmp_path / 'nope'}")
    assert projects.configured_roots(load_config(p)) == [str(root), str(tmp_path / "nope")]
    out = ccx("projects", "scan")
    assert out["projects"] == 8 and out["missing_roots"] == [str(tmp_path / "nope")]
    assert Path(out["catalog"]).parent == p.state
    rows = ccx("projects")["projects"]
    assert {r["name"] for r in rows} == {"desk-pet", "notes-site", "lab", "plain-readme", "wrapper", "engine", "ui", "fish"}
    assert ccx("projects", "show", "桌宠")["name"] == "desk-pet"      # an alias works as a name
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "projects", "show", "nothing"], capture_output=True,
                       text=True, encoding="utf-8")
    assert r.returncode == 3 and "no project named" in r.stdout


def test_scan_without_roots_says_how(tmp_path):
    with pytest.raises(ValueError, match="projects.roots"):
        projects.refresh(paths(), load_config(paths()))


# ---- ccx where ----

def catalog(tmp_path):
    cat = projects.scan([str(tree(tmp_path))])
    projects.save(paths(), cat)
    return cat


def test_where_chinese_name_from_title_or_commits(tmp_path):
    cat = catalog(tmp_path)
    r = projects.where(cat, "改一下那个桌宠")
    assert r["terms"] == ["桌宠"] and r["pick"] == "desk-pet"
    assert "桌宠" in r["candidates"][0]["why"][0]
    assert projects.where(cat, "桌面伙伴 的问题")["pick"] == "fish"        # a README one level down


def test_where_english_typo_and_remote_name(tmp_path):
    cat = catalog(tmp_path)
    assert projects.where(cat, "the pet-repo PR")["pick"] == "desk-pet"   # git remote name
    assert projects.where(cat, "fix the notse site")["pick"] == "notes-site"   # one letter off


def test_where_lists_when_several_fit(tmp_path):
    cat = catalog(tmp_path)
    r = projects.where(cat, "wrapper ui")
    assert r["pick"] is None
    assert {"wrapper", "ui"} <= {c["name"] for c in r["candidates"]}


def test_where_nothing(tmp_path):
    cat = catalog(tmp_path)
    r = projects.where(cat, "完全无关 quantum")
    assert r["pick"] is None and r["candidates"] == []


def test_where_command(tmp_path):
    catalog(tmp_path)
    out = ccx("where", "那个", "桌宠")
    assert out["pick"] == "desk-pet" and out["candidates"][0]["path"].endswith("desk-pet")
    assert out["read_first"][0].endswith("CLAUDE.md")


# ---- ccx run --project ----

def run_env(tmp_path):
    fakes = REPO / "tests" / "fakes"
    return {**os.environ, "CCX_CODEX_BIN": str(fakes / "fake_codex.py"), "CCX_CLAUDE_BIN": str(fakes / "fake_claude.py"),
            "FAKE_LOG": str(tmp_path / "calls.jsonl"), "CCX_AB_RATE": "0", "CCX_NO_BENCH_REFRESH": "1",
            "CCX_NO_QUOTA_PROBE": "1"}


def run_ccx(env, *args):
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), *args], capture_output=True, text=True,
                       encoding="utf-8", env=env)
    return r.returncode, json.loads(r.stdout)


def test_run_project_goes_into_it_with_its_rules(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    env["FAKE_TOUCH"] = "1"            # the write run changes something (else it is kind no_changes)
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "桌宠",
                        "--approved", "--review", "off",                  # its change alone, not a reviewer's call
                        "rename foo to bar in a.py")                        # a write run: L1 waits for a yes
    assert code == 0, out
    assert out["project"]["name"] == "desk-pet"
    call = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert call["prompt"].count("Project: desk-pet") == 1 and "CLAUDE.md" in call["prompt"]
    assert any(x.endswith("desk-pet") for x in call["argv"])                       # it runs in that folder


def test_run_project_with_approval_rules_stops_until_the_lead_read_them(tmp_path):
    catalog(tmp_path)
    env = run_env(tmp_path)
    env["FAKE_TOUCH"] = "1"            # the write run changes something (else it is kind no_changes)
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "lab", "x")
    assert code == 0 and out["delegated"] is False
    assert out["approval_rules"][0]["text"] == "Approval needed before each stage."     # quoted as written
    assert not (tmp_path / "calls.jsonl").exists()
    code, out = run_ccx(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "lab",
                        "--rules-ok", "--approved", "x")
    assert code == 0 and out["project"]["approval_rules"]


@pytest.mark.parametrize("asked", ["shop-old", "shop.bak", "elsewhere/shop", "other", "shop/src"])
def test_a_whole_path_names_that_folder_or_no_project(tmp_path, monkeypatch, asked):
    shop = tmp_path / "ws" / "shop"
    (tmp_path / "ws" / asked).mkdir(parents=True)
    shop.mkdir(exist_ok=True)
    cat = {"projects": [{"name": "shop", "path": str(shop), "aliases": ["store"]}]}
    for path in (str(tmp_path / "ws" / asked), (tmp_path / "ws" / asked).as_posix() + "/"):
        with pytest.raises(ValueError, match="no project of the catalog is in exactly this folder") as e:
            projects.resolve(cat, path)
        assert ("it lies inside shop" in str(e.value)) == (asked == "shop/src")
    monkeypatch.setenv("HOME", str(tmp_path / "ws"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "ws"))
    with pytest.raises(ValueError, match="in exactly this folder"):
        projects.resolve(cat, f"~/{asked}")
    for words in (str(shop), str(shop) + os.sep, "~/shop", "shop", "store", "fix the shop"):
        assert projects.resolve(cat, words)["path"] == str(shop)


@pytest.mark.skipif(os.name != "nt", reason="Git Bash's way to write a Windows path")
def test_a_path_as_git_bash_writes_it(tmp_path):
    cat = {"projects": [{"name": "shop", "path": str(tmp_path)}]}
    drive, rest = tmp_path.as_posix().split(":", 1)
    assert projects.resolve(cat, f"/{drive.lower()}{rest}")["path"] == str(tmp_path)


def test_run_project_not_unique_lists_candidates(tmp_path):
    catalog(tmp_path)
    code, out = run_ccx(run_env(tmp_path), "run", "--from", "claude", "--project", "wrapper ui", "x")
    assert code == 3 and "candidates" in out["error"] and "wrapper" in out["error"]
    code, out = run_ccx(run_env(tmp_path), "run", "--from", "claude", "--project", "lab", "--cwd", ".", "x")
    assert code == 3 and "not both" in out["error"]


def test_where_shows_approval_rules_and_session_start_points_at_where(tmp_path):
    catalog(tmp_path)
    out = ccx("where", "research", "lab")
    assert out["pick"] == "lab" and out["approval_rules"][0]["line"] == 3
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "mem", "delta", "--as", "claude", "--peek"],
                       capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
    assert "ccx where" in r.stdout and "8 projects" in r.stdout


# ---- background refresh at session start ----

def test_refresh_due_rules(tmp_path):
    p = paths()
    cfg = load_config(p)
    assert not projects.refresh_due(p, cfg)                       # no roots, no catalog: nothing to do
    root = tree(tmp_path)
    cfg["projects"]["roots"] = [str(root)]
    assert projects.refresh_due(p, cfg)                           # roots set, never scanned
    projects.refresh(p, cfg)
    assert not projects.refresh_due(p, cfg)                       # fresh
    later = time.time() + 25 * 3600
    assert projects.refresh_due(p, cfg, now=later)                # a day old
    cfg["projects"]["roots"] = []
    assert projects.refresh_due(p, cfg, now=later)                # the roots of the last scan are enough
    (p.state / "projects.scanning").write_text("1", encoding="utf-8")
    assert not projects.refresh_due(p, cfg, now=time.time() + 60)  # a scan just started: the next start waits
    assert projects.refresh_due(p, cfg, now=later)
    cfg["projects"]["refresh_hours"] = 0
    assert not projects.refresh_due(p, cfg, now=later)            # 0 = off


def test_session_start_rescans_in_the_background_once(tmp_path):
    root = tree(tmp_path)
    p = paths()
    set_setting(p, "projects.roots", str(root))
    env = {**os.environ, "CCX_NO_BENCH_REFRESH": "1"}
    for _ in range(2):                                            # the second start sees the guard and waits
        subprocess.run([sys.executable, str(REPO / "ccx.py"), "mem", "delta", "--as", "claude"],
                       capture_output=True, text=True, encoding="utf-8", cwd=tmp_path, env=env)
    deadline = time.time() + 60
    while time.time() < deadline and not projects.load(p).get("projects"):
        time.sleep(0.5)
    assert len(projects.load(p)["projects"]) == 8
    assert (p.state / "projects.scanning").exists()
    assert not projects.refresh_due(p, load_config(p))


# ---- one repository seen several times (#835) ----

def fake_worktree(repo: Path, wt: Path, name: str) -> None:
    """What `git worktree add` leaves behind, written by hand: no git process, same on every system."""
    gd = repo / ".git" / "worktrees" / name
    gd.mkdir(parents=True)
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    (gd / "gitdir").write_text(str(wt / ".git") + "\n", encoding="utf-8")
    wt.mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {gd}\n", encoding="utf-8")
    (wt / "README.md").write_text(f"# {name}\n\nA branch checkout.\n", encoding="utf-8")


def repo_with_worktree(tmp_path: Path, repo_name="engine", wt_name="fix-branch"):
    root = tmp_path / "ws"
    git_repo(root / repo_name, remote=None)
    (root / repo_name / "README.md").write_text("# Engine\n\nThe engine.\n", encoding="utf-8")
    (root / repo_name / "AGENTS.md").write_text("# Engine rules\n", encoding="utf-8")
    fake_worktree(root / repo_name, root / wt_name, wt_name)
    return root


def test_linked_worktree_is_folded_into_its_repository(tmp_path):
    root = repo_with_worktree(tmp_path)
    cat = projects.scan([str(root)])
    assert [e["name"] for e in cat["projects"]] == ["engine"]             # not a second project
    e = cat["projects"][0]
    assert [w["path"] for w in e["worktrees"]] == [str(root / "fix-branch")]
    r = projects.where(cat, "engine fix-branch")
    assert [c["name"] for c in r["candidates"]] == ["engine"] and r["pick"] == "engine"
    assert "same_repo_as" not in r["candidates"][0]


def test_an_old_catalog_with_the_worktree_listed_alone_is_folded_when_asked(tmp_path):
    root = repo_with_worktree(tmp_path)
    old = projects._scan_raw([str(root)])                                  # as a scan before this change saved it
    assert {e["name"] for e in old["projects"]} == {"engine", "fix-branch"}
    r = projects.where(old, "fix-branch engine")
    assert [c["name"] for c in r["candidates"]] == ["engine"]
    assert {e["name"] for e in old["projects"]} == {"engine", "fix-branch"}    # the catalog itself is not rewritten


def test_naming_the_worktree_still_works(tmp_path):
    root = repo_with_worktree(tmp_path)
    cat = projects.scan([str(root)])
    wt = str(root / "fix-branch")
    for name in (wt, "fix-branch"):
        e = projects.find(cat, name)
        assert e["path"] == wt and e["name"] == "engine"                    # works in that folder, under the repo's name
        assert e["rules"] == [x.replace(str(root / "engine"), wt) for x in cat["projects"][0]["rules"]]
    assert projects.find(cat, str(root / "engine"))["path"] == str(root / "engine")
    assert projects.resolve(cat, wt)["path"] == wt


def test_a_worktree_made_by_git_itself_is_folded(tmp_path):
    root = tmp_path / "ws"
    git_repo(root / "engine", remote=None)
    r = subprocess.run(["git", "-C", str(root / "engine"), "worktree", "add", "-q", "-b", "side", str(root / "side-wt")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("this git cannot make a worktree: " + r.stderr)
    (root / "side-wt" / "README.md").write_text("# Side\n\nx\n", encoding="utf-8")
    cat = projects.scan([str(root)])
    assert [e["name"] for e in cat["projects"]] == ["engine"]
    assert projects.find(cat, str(root / "side-wt"))["path"] == str(root / "side-wt")


def test_worktree_whose_repository_is_not_in_the_roots_stays_a_project(tmp_path):
    root = tmp_path / "ws"
    git_repo(tmp_path / "elsewhere" / "engine", remote=None)
    fake_worktree(tmp_path / "elsewhere" / "engine", root / "fix-branch", "fix-branch")
    cat = projects.scan([str(root)])
    assert [e["name"] for e in cat["projects"]] == ["fix-branch"]
    assert projects.where(cat, "fix-branch")["pick"] == "fix-branch"


def test_a_submodule_or_a_broken_git_file_is_its_own_project(tmp_path):
    root = tmp_path / "ws"
    git_repo(root / "outer", remote=None)
    mod = root / "outer" / ".git" / "modules" / "inner"
    mod.mkdir(parents=True)
    sub = root / "inner-lib"
    sub.mkdir()
    (sub / ".git").write_text(f"gitdir: {mod}\n", encoding="utf-8")        # a submodule: no commondir
    (sub / "README.md").write_text("# Inner lib\n\nA library.\n", encoding="utf-8")
    broken = root / "broken-one"
    broken.mkdir()
    (broken / ".git").write_text("this is not a gitdir line\n", encoding="utf-8")
    (broken / "README.md").write_text("# Broken one\n\nx\n", encoding="utf-8")
    cat = projects.scan([str(root)])
    assert {e["name"] for e in cat["projects"]} == {"outer", "inner-lib", "broken-one"}
    assert all("worktrees" not in e for e in cat["projects"])
    assert projects.where(cat, "inner-lib")["pick"] == "inner-lib"


def test_folders_that_are_not_git_are_untouched(tmp_path):
    cat = projects.scan([str(tree(tmp_path))])
    again = projects.fold(cat)
    assert again["projects"] == cat["projects"]
    assert not any(e.get("worktrees") for e in cat["projects"])


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive paths are a Windows thing")
def test_windows_path_case_does_not_split_a_repository(tmp_path):
    root = repo_with_worktree(tmp_path)
    old = projects._scan_raw([str(root)])
    for e in old["projects"]:
        if e["name"] == "engine":
            e["path"] = e["path"].swapcase()                                # the catalog spelled it another way
    r = projects.where(old, "engine fix-branch")
    assert [c["name"] for c in r["candidates"]] == ["engine"]


def two_clones(tmp_path):
    root = tmp_path / "ws"
    for n in ("tool-a", "tool-b"):
        git_repo(root / n, remote="git@github.com:someone/tool.git")
    return root


def test_two_clones_of_one_repository_stay_two_and_say_so(tmp_path):
    root = two_clones(tmp_path)
    cat = projects.scan([str(root)])
    assert {e["name"] for e in cat["projects"]} == {"tool-a", "tool-b"}      # not merged: each may have its own edits
    r = projects.where(cat, "tool")
    by = {c["name"]: c for c in r["candidates"]}
    assert by["tool-a"]["same_repo_as"] == [str(root / "tool-b")]
    assert by["tool-b"]["same_repo_as"] == [str(root / "tool-a")]
    assert r["pick"] is None                                                # the person chooses


def test_the_clone_used_last_comes_first_counting_its_worktrees(tmp_path):
    root = two_clones(tmp_path)
    fake_worktree(root / "tool-a", root / "wt-a", "wt-a")
    old = projects._scan_raw([str(root)])
    now = int(time.time())
    ago = {"tool-a": 9000, "tool-b": 600, "wt-a": 30}          # tool-a itself is the oldest, its worktree the newest
    for e in old["projects"]:
        e["last_active"] = now - ago[e["name"]]
    got = projects.where(old, "tool")["candidates"]
    assert [c["name"] for c in got] == ["tool-a", "tool-b"]    # one folder's work counts for the whole repository
    assert got[0]["worktrees"] == ["wt-a"] and "worktrees" not in got[1]
    assert got[0]["same_repo_as"] == [str(root / "tool-b")]


def test_the_main_folder_gone_leaves_its_worktree_a_project(tmp_path):
    import shutil
    root = repo_with_worktree(tmp_path)
    old = projects._scan_raw([str(root)])
    shutil.rmtree(root / "engine", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    r = projects.where(old, "fix-branch")
    assert [c["name"] for c in r["candidates"]] == ["fix-branch"] and r["pick"] == "fix-branch"
    assert [c["name"] for c in projects.where(old, "engine")["candidates"]] == []


def test_a_project_gone_is_listed_marked_and_a_worktree_is_not_listed_alone(tmp_path):
    import shutil
    root = repo_with_worktree(tmp_path)
    git_repo(root / "other", remote=None)
    projects.save(paths(), projects._scan_raw([str(root)]))
    shutil.rmtree(root / "other", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    rows = {r["name"]: r for r in ccx("projects")["projects"]}
    assert set(rows) == {"engine", "other"} and rows["other"]["missing"] is True and "missing" not in rows["engine"]


def test_an_alias_does_not_stand_in_for_a_project_of_that_exact_name_that_is_gone(tmp_path):
    root = tmp_path / "ws"
    git_repo(root / "live-one", remote=None)
    cat = projects.scan([str(root)])
    cat["projects"][0]["aliases"].append("old-name")
    cat["projects"].append(dict(cat["projects"][0], name="old-name", aliases=["old-name"],
                                path=str(tmp_path / "gone" / "old-name")))
    assert projects.find(cat, "old-name") is None                  # the person says which
    assert projects.find(cat, "live-one")["path"] == str(root / "live-one")


def test_remote_key_keeps_only_host_and_path():
    key = projects._remote_key
    assert key("https://user:p@ss@Example.com/A/b.git") == "example.com/a/b"
    assert key("git@github.com:A/b") == "github.com/a/b" == key("ssh://git@github.com/A/b.git/")
    assert key("git@host:path@x/repo.git") == "host/path@x/repo"
    assert key("") == ""


def worktree_run_env(tmp_path):
    root = repo_with_worktree(tmp_path)
    projects.save(paths(), projects.scan([str(root)]))
    env = run_env(tmp_path)
    env["FAKE_TOUCH"] = "1"
    return root, env


def run_raw(env, *args):
    return subprocess.run([sys.executable, str(REPO / "ccx.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", env=env)


def test_run_project_on_a_repository_with_worktrees_says_where_it_runs(tmp_path):
    root, env = worktree_run_env(tmp_path)
    out = ccx("where", "engine")
    assert out["candidates"][0]["worktrees"] == ["fix-branch"]
    args = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--approved", "--review", "off")
    r = run_raw(env, *args, "--project", "engine", "rename foo to bar in a.py")
    assert r.returncode == 0 and "running in the repository folder" in r.stderr and "fix-branch" in r.stderr
    r = run_raw(env, *args, "--project", str(root / "fix-branch"), "rename foo to bar in a.py")
    assert r.returncode == 0 and "running in the repository folder" not in r.stderr    # asked for the worktree


def test_run_project_whose_folder_is_gone_starts_nothing(tmp_path):
    import shutil
    root = tmp_path / "ws"
    git_repo(root / "solo", remote=None)
    projects.save(paths(), projects.scan([str(root)]))
    shutil.rmtree(root / "solo", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    env = run_env(tmp_path)
    r = run_raw(env, "run", "--from", "claude", "--to", "codex", "--tier", "T1", "--project", "solo", "x")
    assert r.returncode == 3 and "is not there" in r.stdout and "disk" in r.stdout
    assert not (tmp_path / "calls.jsonl").exists()

def test_other_remotes_are_not_the_same_repository(tmp_path):
    root = tmp_path / "ws"
    git_repo(root / "tool-a", remote="git@github.com:someone/tool.git")
    git_repo(root / "tool-b", remote="git@github.com:someone/other.git")
    git_repo(root / "tool-c", remote=None)
    r = projects.where(projects.scan([str(root)]), "tool")
    assert len(r["candidates"]) == 3 and all("same_repo_as" not in c for c in r["candidates"])
    # https and ssh spellings of one remote are one repository
    g = tmp_path / "ws2"
    git_repo(g / "app-a", remote="https://github.com/someone/App.git")
    git_repo(g / "app-b", remote="git@github.com:someone/app")
    r = projects.where(projects.scan([str(g)]), "app")
    assert all(c.get("same_repo_as") for c in r["candidates"])


def test_a_deleted_folder_is_not_recommended_and_nothing_fails(tmp_path):
    import shutil
    root = tmp_path / "ws"
    git_repo(root / "alpha-tool", remote=None)
    git_repo(root / "alpha-gone", remote=None)
    cat = projects.scan([str(root)])
    projects.save(paths(), cat)
    stored = projects.store(paths()).read_bytes()
    shutil.rmtree(root / "alpha-gone", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    out = ccx("where", "alpha")
    assert [c["name"] for c in out["candidates"]] == ["alpha-tool"]
    assert out["pick"] == "alpha-tool"
    assert projects.store(paths()).read_bytes() == stored                  # the user's record is left as it was
    assert {e["name"] for e in projects.load(paths())["projects"]} == {"alpha-tool", "alpha-gone"}
    assert ccx("projects", "show", "alpha-gone")["name"] == "alpha-gone"   # a name given in full still shows its record


def test_a_deleted_folder_does_not_hide_a_live_one_of_the_same_name(tmp_path):
    import shutil
    root = tmp_path / "ws"
    git_repo(root / "twin", remote=None)
    cat = projects.scan([str(root)])
    ghost = dict(cat["projects"][0], path=str(tmp_path / "gone" / "twin"))
    cat["projects"].append(ghost)
    assert projects.find(cat, "twin")["path"] == str(root / "twin")
    assert [c["path"] for c in projects.where(cat, "twin")["candidates"]] == [str(root / "twin")]
    shutil.rmtree(root / "twin", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    assert projects.where(cat, "twin")["candidates"] == []


def test_one_result_keeps_its_old_shape(tmp_path):
    catalog(tmp_path)
    out = ccx("where", "那个", "桌宠")
    assert set(out) == {"query", "terms", "pick", "candidates", "path", "read_first"}
    assert set(out["candidates"][0]) == {"name", "path", "score", "confidence", "why", "summary"}


@pytest.mark.serial
def test_many_projects_fold_quickly(tmp_path):
    root = tmp_path / "ws"
    for i in range(60):
        d = root / f"proj{i:02d}"
        d.mkdir(parents=True)
        (d / "pyproject.toml").write_text('name = "x"\n', encoding="utf-8")
    fake_worktree(root / "proj00", root / "wt00", "wt00")                   # one linked worktree among them
    cat = projects.scan([str(root)])
    t = time.time()
    for _ in range(20):
        projects.where(cat, "proj")
    assert (time.time() - t) / 20 < 0.5


@pytest.mark.parametrize("since", [False, True])
def test_the_rules_of_the_folders_around_a_worktree_hold_there(tmp_path, since):
    """The repository is elsewhere and has none. As the last scan saw them, and written since."""
    root = tmp_path / "ws"
    git_repo(root / "engine", remote=None)
    fake_worktree(root / "engine", root / "group" / "side", "side")
    rule = root / "group" / "AGENTS.md"
    (tmp_path / "AGENTS.md").write_text("# Not scanned\n\nApproval required.\n", encoding="utf-8")
    if since:
        projects.save(paths(), projects.scan([str(root)]))
    rule.write_text("# Group\n\nApproval required before any change.\n", encoding="utf-8")
    if not since:
        projects.save(paths(), projects.scan([str(root)]))
    env = run_env(tmp_path)
    line = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--project", "side")
    code, out = run_ccx(env, *line, "look")
    assert code == 0 and out["delegated"] is False, out
    assert [r["file"] for r in out["approval_rules"]] == [str(rule)]
    assert not (tmp_path / "calls.jsonl").exists()
    code, out = run_ccx(env, *line, "--rules-ok", "look")
    assert code == 0 and str(rule) in json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])["prompt"]
    assert run_ccx(env, *line[:-1], "engine", "look")[1].get("approval_rules") is None


@pytest.mark.parametrize("name", projects.RULE_FILES)
def test_rules_that_only_the_worktree_has_hold_there(tmp_path, name):
    """Written since the last scan, too: the files are looked for when the job is to start."""
    root = repo_with_worktree(tmp_path)
    projects.save(paths(), projects.scan([str(root)]))
    (root / "fix-branch" / name).write_text("# Here\n\nApproval needed before each change.\n", encoding="utf-8")
    env = run_env(tmp_path)
    line = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--project", "fix-branch")
    code, out = run_ccx(env, *line, "look")
    assert code == 0 and out["delegated"] is False
    assert [Path(r["file"]).parent.name for r in out["approval_rules"]] == ["fix-branch"]
    assert not (tmp_path / "calls.jsonl").exists()
    code, out = run_ccx(env, *line, "--rules-ok", "look")
    assert code == 0 and name in json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])["prompt"]
