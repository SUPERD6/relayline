"""What a new worktree gets besides the tracked files (ccx/worktree_files.py): real git, no agent CLI."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import worktree_files
from ccx.check_baseline import Checks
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


@pytest.mark.parametrize("text", [
    '{"db": {"password": "hunter2hunter2"}}', '{"apiKey": "abcdef"}', "SECRET_KEY = 'xxxx-yyyy'",
    "'PASSWORD' => 'xxxx',", "$cfg['password'] = 'x';", "define('DB_PASSWORD', 'hunter2');",
    "define( 'AUTH_KEY' , 'x');",
    '"password": "2024!Summer"', '"password": "12345678"', "SECRET_KEY = '12345678-abcd'", "password=2024!Summer",
    "DB_PASS=hunter2", "smtpPass: x1", '"passphrase": "a b"', "password: str = 'hunter2'", "password := \"x\"",
    "<password>hunter2</password>", '<add key="Password" value="hunter2"/>',
    '"auth": "bWU6cGFzcw=="', "APP_KEY=base64:xx",
    "secrets:\n  stripe: abc123", "stripe.api.key=abc", '"Authorization": "Basic bWU6eA=="',
    "DATABASE_URL=postgres://me:pass@host/db", "REDIS_URL=redis://:hunter2@localhost:6379/0",
    "-----BEGIN PRIVATE KEY-----\nabc"])
def test_a_key_inside_is_found_in_the_usual_ways_to_write_it(tmp_path, text):
    for encoding in ("utf-8", "utf-16"):
        (tmp_path / "c").write_text("# " + "x" * 1_100_000 + "\n" + text, encoding=encoding)
        assert worktree_files._holds_key(tmp_path / "c")


@pytest.mark.parametrize("text", [
    '{"max_tokens": 4096, "use_token": false, "url": "http://localhost:80/a", "password": null}', "max_tokens = 4096",
    'password: ""\nuser: me', "secrets:\nuser: me",
    '{"type": "password",\n  "name": "x"}', "tokenizer: cl100k_base", "tests passed: all", "token_limit: 1.5"])
def test_ordinary_settings_are_not_taken_for_keys(tmp_path, text):
    (tmp_path / "c").write_text(text, encoding="utf-8")
    assert not worktree_files._holds_key(tmp_path / "c")


def test_looking_for_keys_stays_quick_on_a_long_line(tmp_path):
    (tmp_path / "c").write_text("pwdtoken" * 100_000, encoding="utf-8")
    start = time.monotonic()
    assert not worktree_files._holds_key(tmp_path / "c")
    assert time.monotonic() - start < 10


def test_a_file_too_big_to_look_through_stays_behind(repo, monkeypatch):
    monkeypatch.setattr(worktree_files, "MAX_ONE", 3)
    put(repo, {".worktreeinclude": "*.local\n", "a.local": "1234", "b.local": "1"})
    got = worktree_files.bring(repo, worktree(repo))
    assert got["copied"] == ["b.local"] and got["skipped"][0].startswith("a.local: over ")


@pytest.mark.parametrize("name", ["local/secrets/prod.yml", "local/.aws/config", "local/passwords.txt"])
def test_a_folder_or_file_named_for_keys_stays_behind(repo, name):
    put(repo, {".worktreeinclude": "local/\n", name: "x\n"})
    assert "may hold keys" in worktree_files.bring(repo, worktree(repo))["skipped"][0]


def test_one_file_that_fails_does_not_keep_the_others_back(repo, monkeypatch):
    put(repo, {".worktreeinclude": "*.local\r\n", "a.local": "1", "b.local": "2"})
    real = worktree_files.shutil.copy2

    def copy(src, dst):
        if src.name == "a.local":
            dst.write_text("half", encoding="utf-8")
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(worktree_files.shutil, "copy2", copy)
    wt = worktree(repo)
    assert worktree_files.bring(repo, wt) == {"copied": ["b.local"], "skipped": ["a.local: in use"]}
    assert not (wt / "a.local").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux takes a name that is not text")
def test_a_name_that_is_not_text_is_copied_and_can_be_written_down(repo):
    put(repo, {".worktreeinclude": "*.local\n"})
    with open(os.path.join(os.fsencode(repo), b"caf\xe9.local"), "w") as f:
        f.write("x\n")
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt)
    json.dumps(got, ensure_ascii=False).encode("utf-8")
    assert len(got["copied"]) == 1 and os.path.isfile(os.path.join(os.fsencode(wt), b"caf\xe9.local"))


def test_a_clean_clone_is_no_baseline_for_a_check_that_needs_them(tmp_path):
    ready = {"status": "ready"}
    for record, status in (({}, "ready"), ({"worktree_files": {"skipped": ["x: y"]}}, "ready"),
                           ({"worktree_files": {"copied": ["x"]}}, "Unknown"),
                           ({"worktree_files": {"linked": ["x"]}}, "Unknown")):
        checks = Checks({"defaults": {}, "check": {"baseline": "on_fail"}}, tmp_path, tmp_path, record, None, True,
                        start=ready)
        assert checks.start["status"] == status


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


@pytest.mark.parametrize("name, text", [
    ("__editable__.me-1.pth", "{p}/src\n"), ("easy-install.pth", "{p}\n"),
    ("__editable___me_finder.py", "MAPPING = {{'me': {p!r}}}\n"),
    ("_me_editable_loader.py", "install({{'me'}}, '{posix}/src')\n"),
    ("me-1.dist-info/direct_url.json", '{{"url": "{uri}", "dir_info": {{"editable": true}}}}'),
    ("me-1.dist-info/direct_url.json", "not json")])
@pytest.mark.parametrize("site", ["lib/python3.12/site-packages", "Lib/site-packages",
                                  "one/lib/pypy3.11/site-packages"])           # .tox and .nox hold several
def test_an_editable_install_is_not_linked(repo, name, text, site):
    put(repo, {f".venv/{site}/{name}": text.format(p=str(repo), posix=repo.as_posix(), uri=repo.as_uri())})
    wt = worktree(repo)
    assert "editable install" in worktree_files.bring(repo, wt, [".venv"])["skipped"][0]


def test_an_editable_install_named_by_another_spelling_of_the_folder_is_not_linked(repo, can_link):
    site = ".venv/lib/python3.12/site-packages"
    os.symlink(repo, repo.parent / "旧 name", target_is_directory=True)
    put(repo, {f"{site}/me.pth": f"{repo.parent / '旧 name' / 'src'}\n"})
    wt = worktree(repo)
    assert "editable install" in worktree_files.bring(repo, wt, [".venv"])["skipped"][0]
    (repo / site / "me.pth").unlink()
    os.symlink(repo, repo / site / "me", target_is_directory=True)               # flit install --symlink
    assert "editable install" in worktree_files.bring(repo, wt, [".venv"])["skipped"][0]


def test_an_ordinary_install_and_one_of_another_folder_are_linked(repo, can_link):
    site = ".venv/lib/python3.12/site-packages"
    other = repo.parent / "other"
    put(repo, {f"{site}/o.pth": f"{other}\nimport os; x = 'a b'\n",
               f"{site}/o-1.dist-info/direct_url.json": json.dumps(
                   {"url": other.as_uri(), "dir_info": {"editable": True}}),
               f"{site}/w-1.dist-info/direct_url.json": json.dumps({"url": repo.as_uri(), "dir_info": {}})})
    assert worktree_files.bring(repo, worktree(repo), [".venv"]) == {"linked": [".venv"]}


def test_composer_dependencies_are_not_linked(repo):
    put(repo, {".git/info/exclude": "vendor/\n", "vendor/composer/installed.json": "{}"})
    assert "leads back" in worktree_files.bring(repo, worktree(repo), ["vendor"])["skipped"][0]


def test_an_environment_that_ignores_itself_says_what_to_do(repo):
    put(repo, {"env/.gitignore": "*\n", "env/x": "1"})
    assert "name it in the committed .gitignore" in worktree_files.bring(repo, worktree(repo), ["env"])["skipped"][0]


@pytest.mark.parametrize("name", ["../x", ".git", ".git/hooks", ".ccx", "docs"])
def test_only_an_ignored_folder_of_the_repository_is_linked(repo, name):
    put(repo, {"docs/a.md": "x\n"})
    wt = worktree(repo)
    got = worktree_files.bring(repo, wt, [name])
    assert list(got) == ["skipped"] and not (wt / "docs").exists()


@pytest.mark.parametrize("before", [0, 1])
def test_no_right_to_link_leaves_nothing_half_made(repo, monkeypatch, can_link, before):
    put(repo, {"node_modules/a/i.js": "ok\n", "node_modules/b/i.js": "ok\n"})
    wt = worktree(repo)
    real, calls = os.symlink, []

    def refuse(*a, **k):
        calls.append(a)
        if len(calls) > before:
            raise OSError(1, "not permitted")
        real(*a, **k)
    monkeypatch.setattr(worktree_files.os, "symlink", refuse)
    assert "not permitted" in worktree_files.bring(repo, wt, ["node_modules"])["skipped"][0]
    assert not (wt / "node_modules").exists() and (repo / "node_modules/a/i.js").is_file()


def test_the_setting_must_be_a_list():
    assert worktree_link({}) == [] and worktree_link({"worktree": {"link": ["node_modules"]}}) == ["node_modules"]
    for bad in ("node_modules", [""], [1]):
        with pytest.raises(ValueError):
            worktree_link({"worktree": {"link": bad}})
