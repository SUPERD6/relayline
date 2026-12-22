"""#1529: the catalog leaves out temp folders and the folders in projects.exclude."""
import tempfile
from pathlib import Path

from ccx import projects
from ccx.config import load_config, paths, set_setting


def repo(d: Path) -> Path:
    d.mkdir(parents=True)
    (d / "pyproject.toml").write_text("", encoding="utf-8")        # enough to count as a project
    return d


def names(cat: dict) -> set[str]:
    return {e["name"] for e in cat["projects"]}


def test_temp_names_are_skipped_and_look_alikes_are_kept(tmp_path):
    root = tmp_path / "ws"
    skipped = ("tmpabc", "tmpk3_x9a2b", "TMPQ1W2E3R4", "pytest-of-someone")
    kept = ("normal", "tmp-tools", "tmp_utils", "tmp_scripts", "tmpl")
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
