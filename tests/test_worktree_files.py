"""What a new worktree gets besides the tracked files (ccx/worktree_files.py): real git, no agent CLI except the fake."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from ccx import worktree_files
from ccx.config import worktree_link
from ccx.workspace import canonical


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def put(root: Path, files: dict) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    root = canonical(tmp_path) / "repo"
    put(root, {"a.txt": "a\n", ".gitignore": "*.local\nlocal/\n.env*\nnode_modules/\n.venv/\n"})
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def worktree(root: Path) -> Path:
    git(root, "worktree", "add", "-q", "-b", "w", str(root.parent / "wt"))
    return root.parent / "wt"


@pytest.fixture
def can_link(tmp_path):
    try:
        os.symlink(tmp_path, tmp_path / "probe", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot make symbolic links")


def test_named_ignored_files_come_along_and_nothing_else(repo):
    put(repo, {".worktreeinclude": "# mine\nsettings.local\nlocal/**\n!local/big.bin\nnew.txt\n",
               "settings.local": "x=1\n",
               "local/deep/b.cfg": "y\n", "local/big.bin": "z", "other.local": "no\n", "new.txt": "not ignored\n"})
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt)
    assert got == {"copied": ["local/deep/b.cfg", "settings.local"]}
    assert (wt / "settings.local").read_text(encoding="utf-8") == "x=1\n"
    assert not (wt / "local/big.bin").exists() and not (wt / "other.local").exists() and not (wt / "new.txt").exists()
    assert git(wt, "status", "--porcelain") == ""                    # no copy looks like a change of the run


def test_files_that_may_hold_keys_stay_behind_and_are_named(repo):
    put(repo, {".worktreeinclude": ".env*\n*.local\n",
               ".env": "A=1\n", ".env.production": "A=1\n", ".env.example": "A=\n",
               "my-secret.local": "x\n", "tokenizer.local": "x\n",
               "inside.local": "api_key = abcdef123456\n"})
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt)
    assert got["copied"] == [".env.example", "tokenizer.local"]
    assert sorted(x.split(":")[0] for x in got["skipped"]) == [
        ".env", ".env.production", "inside.local", "my-secret.local"]
    assert "abcdef" not in json.dumps(got) + worktree_files.note(got)
    assert not (wt / ".env").exists() and not (wt / "inside.local").exists()


def test_a_file_the_worktree_does_not_ignore_or_already_has_is_left_alone(repo):
    put(repo, {".worktreeinclude": "*.local\n", "a.local": "main\n", "t.local": "main\n"})
    wt = worktree(repo)
    put(wt, {"t.local": "its own\n"})
    assert worktree_files.bring(repo, wt) == {"copied": ["a.local"]}
    assert (wt / "t.local").read_text(encoding="utf-8") == "its own\n"
    put(wt, {".gitignore": "\n"})
    (wt / "a.local").unlink()
    assert worktree_files.bring(repo, wt) == {}


def test_too_much_is_not_copied(repo, monkeypatch):
    put(repo, {".worktreeinclude": "local/\n", "local/1": "12345", "local/2": "12345", "local/3": "12345"})
    wt = worktree(repo)
    monkeypatch.setattr(worktree_files, "MAX_BYTES", 11)
    got = worktree_files.bring(repo, wt)
    assert got["copied"] == ["local/1", "local/2"] and got["skipped"][0].startswith("local/3: over")
    monkeypatch.setattr(worktree_files, "MAX_FILES", 2)
    assert "matches 3 files" in worktree_files.bring(repo, wt)["skipped"][0]


def test_dependencies_are_linked_and_removing_the_worktree_keeps_them(repo, can_link):
    put(repo, {"node_modules/dep/index.js": "ok\n", "node_modules/.lock": "l\n", "node_modules/@s/p/i.js": "ok\n",
               ".venv/lib/python3.12/site-packages/dep.pth": "/opt/other\n"})
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt, ["node_modules", ".venv", "not-there"])
    assert got == {"linked": ["node_modules", ".venv"]}
    assert (wt / "node_modules/dep/index.js").read_text(encoding="utf-8") == "ok\n"
    assert not (wt / "node_modules").is_symlink() and (wt / "node_modules/dep").is_symlink()
    assert git(wt, "status", "--porcelain") == ""
    git(repo, "worktree", "remove", str(wt))                         # what a person runs when done, also on Windows
    assert not wt.exists()
    assert (repo / "node_modules/dep/index.js").is_file() and (repo / "node_modules/@s/p/i.js").is_file()
    assert (repo / ".venv/lib/python3.12/site-packages/dep.pth").is_file()


@pytest.mark.parametrize("link", ["node_modules/me", "node_modules/@s/me", "node_modules/.pnpm/node_modules/me"])
def test_a_workspace_is_not_linked(repo, can_link, link):
    put(repo, {"packages/me/i.js": "main\n", "node_modules/dep/i.js": "ok\n"})
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    os.symlink(repo / "packages/me", repo / link, target_is_directory=True)
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt, ["node_modules"])
    assert "leads back into this checkout" in got["skipped"][0] and not (wt / "node_modules").exists()


@pytest.mark.parametrize("name, text", [("__editable__.me-1.pth", "{p}/src\n"), ("easy-install.pth", "{p}\n"),
                                        ("__editable___me_finder.py", "MAPPING = {{'me': {p!r}}}\n")])
@pytest.mark.parametrize("site", ["lib/python3.12/site-packages", "Lib/site-packages"])
def test_an_editable_install_is_not_linked(repo, name, text, site):
    put(repo, {f".venv/{site}/{name}": text.format(p=str(repo))})
    wt = worktree(repo)
    assert "editable install" in worktree_files.bring(repo, wt, [".venv"])["skipped"][0]


@pytest.mark.parametrize("name", ["../x", ".git", ".git/hooks", ".ccx", "docs"])
def test_only_an_ignored_folder_of_the_repository_is_linked(repo, name):
    put(repo, {"docs/a.md": "x\n"})
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt, [name])
    assert list(got) == ["skipped"] and not (wt / "docs").exists()


def test_no_right_to_link_leaves_nothing_half_made(repo, monkeypatch):
    put(repo, {"node_modules/a/i.js": "ok\n"})
    wt = worktree(repo)

    def refuse(*a, **k):
        raise OSError(1, "not permitted")
    monkeypatch.setattr(worktree_files.os, "symlink", refuse)
    assert "not permitted" in worktree_files.bring(repo, wt, ["node_modules"])["skipped"][0]
    assert not (wt / "node_modules").exists() and (repo / "node_modules/a/i.js").is_file()


def test_the_setting_must_be_a_list():
    assert worktree_link({}) == [] and worktree_link({"worktree": {"link": ["node_modules"]}}) == ["node_modules"]
    for bad in ("node_modules", [""], [1]):
        with pytest.raises(ValueError):
            worktree_link({"worktree": {"link": bad}})
