"""#1529: the catalog leaves out temp folders and the folders in projects.exclude."""
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from ccx import projects
from ccx.config import load_config, paths
from ccx.settings import set_setting


def repo(d: Path) -> Path:
    d.mkdir(parents=True)
    (d / "pyproject.toml").write_text("", encoding="utf-8")        # enough to count as a project
    return d


def names(cat: dict) -> set[str]:
    return {e["name"] for e in cat["projects"]}


def test_temp_names_are_skipped_and_look_alikes_are_kept(tmp_path):
    root = tmp_path / "ws"
    skipped = ("tmpk3_x9a2b", "tmp_x9a2bcd", "TMPQ1W2E3R4", "pytest-of-someone")
    kept = ("normal", "tmp-tools", "tmp_scripts", "tmpabc", "tmpwatch", "tmpl_engine", "tmpfile_ops")
    for n in skipped:
        repo(root / n / "inner")
    for n in kept:
        repo(root / n)
    assert names(projects.scan([str(root)])) == set(kept)


def test_under_the_system_temp_folder(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    repo(root / "normal")
    repo(root / "scratch" / "throwaway")
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(root / "scratch"))
    assert names(projects.scan([str(root)])) == {"normal"}
    # a root named inside the temp folder was asked for
    assert names(projects.scan([str(root / "scratch")])) == {"throwaway"}
    assert names(projects.scan([str(root), str(root / "scratch")])) == {"normal", "throwaway"}


def test_exclude_from_config_and_the_old_catalog(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    repo(home / "ws" / "normal")
    repo(home / "ws" / "mine" / "one")
    repo(home / "ws" / "mine-too")
    p = paths()
    set_setting(p, "projects.roots", str(home / "ws"))
    assert names(projects.refresh(p, load_config(p))) == {"normal", "one", "mine-too"}
    set_setting(p, "projects.exclude", "~/ws/mine")
    projects.refresh(p, load_config(p))
    assert names(projects.load(p)) == {"normal", "mine-too"}


def test_an_excluded_root_lists_nothing(tmp_path):
    repo(tmp_path / "ws" / "normal")
    assert names(projects.scan([str(tmp_path / "ws")], exclude=[str(tmp_path)])) == set()


def link(at: Path, to: Path) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
        else:
            at.symlink_to(to, target_is_directory=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("cannot make a link here")


def test_links_into_left_out_folders_are_not_listed(tmp_path, monkeypatch):
    root, temp, private = tmp_path / "ws", tmp_path / "systemp", tmp_path / "private"
    repo(root / "normal")
    repo(temp / "scratch")
    repo(private / "secret")
    link(root / "to-temp", temp / "scratch")
    link(root / "to-private", private / "secret")
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    assert names(projects.scan([str(root)], exclude=[str(private)])) == {"normal"}


def test_a_link_under_an_excluded_root_is_not_followed(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "systemp"))
    root = tmp_path / "ws"
    root.mkdir()
    repo(tmp_path / "elsewhere" / "outside")
    link(root / "away", tmp_path / "elsewhere" / "outside")
    assert names(projects.scan([str(root)])) == {"outside"}
    assert names(projects.scan([str(root)], exclude=[str(root)])) == set()


def test_an_excluded_subfolder_says_nothing_about_its_parent(tmp_path):
    root = tmp_path / "ws"
    (root / "group").mkdir(parents=True)
    (root / "group" / "CLAUDE.md").write_text("# Group\n", encoding="utf-8")
    repo(root / "group" / "other")
    repo(root / "group" / "secret")
    host = repo(root / "host")
    for n in ("shown", "secret-topic"):
        (host / "topics" / n).mkdir(parents=True)
    for d in (root / "group" / "secret", host / "secret", host / "tmp1234abcd"):
        d.mkdir(exist_ok=True)
        (d / "README.md").write_text("# Hidden Thing\n\nhidden words\n", encoding="utf-8")
    cat = projects.scan([str(root)], exclude=[str(root / "group" / "secret"), str(host / "secret"),
                                                str(host / "topics" / "secret-topic")])
    assert names(cat) == {"other", "host"}
    entry = next(e for e in cat["projects"] if e["name"] == "host")
    assert entry["keywords"] == [] and entry["summary"] == "" and entry["topics"] == ["shown"]


def test_a_relative_exclude_is_refused_or_ignored_and_said(tmp_path, monkeypatch):
    repo(tmp_path / "ws" / "normal")
    monkeypatch.chdir(tmp_path / "ws")
    p = paths()
    with pytest.raises(ValueError, match="absolute"):
        set_setting(p, "projects.exclude", "normal")
    cfg = {"projects": {"roots": [str(tmp_path / "ws")], "exclude": ["normal"]}}
    cat = projects.refresh(p, cfg)
    assert names(cat) == {"normal"} and cat["ignored_exclude"] == ["normal"]
