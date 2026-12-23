"""Review regressions: temporary credential stand-ins only, never real CLI homes."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ccx.credential_guard import MAX_COMMAND_CHARS, MAX_SETTINGS_CHARS, _rules, protect, protected_dirs
from ccx.runners import Invocation


@pytest.fixture
def guarded(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for key, path in (("HOME", home), ("USERPROFILE", home),
                      ("CODEX_HOME", tmp_path / "codex"), ("CLAUDE_CONFIG_DIR", tmp_path / "claude")):
        monkeypatch.setenv(key, str(path))
    inv = Invocation(["fake", "--settings", '{"permissions":{"deny":["Bash(rm *)"]}}'], "task", tmp_path)
    return inv, {"security": {"credential_guard": True}}, dict(os.environ)


def test_only_credential_targets_are_denied_and_normal_context_stays_readable(guarded):
    inv, cfg, env = guarded
    result = protect("claude", inv, cfg, inv.cwd, env)
    rules = json.loads(inv.argv[-1])["permissions"]["deny"]
    assert rules[0] == "Bash(rm *)"
    assert any("/.claude/.credentials.json)" in r for r in rules)
    assert any("/.claude/auth*)" in r for r in rules)
    assert any("/.codex/auth*)" in r for r in rules)
    assert any("/*.sqlite*)" in r for r in rules)
    assert any("eval-codex-home/**)" in r for r in rules)
    assert not any(r.endswith(("/.claude)", "/.claude/**)", "/.codex)", "/.codex/**)")) for r in rules)
    # No blanket shell home or variable rule may block skills/memory/tool results.
    assert "Bash(*$CODEX_HOME*)" not in rules
    assert "Bash(*$CLAUDE_CONFIG_DIR*)" not in rules
    assert "Bash(*~/.claude*)" not in rules
    assert not any("/skills" in r or "/projects" in r or "/tool-results" in r for r in rules)
    assert result["rules_added"] is True and result["status"] == "Unknown"


def test_other_sign_ins_are_denied_where_they_exist(guarded, monkeypatch, tmp_path):
    inv, cfg, env = guarded
    home = tmp_path / "home"
    slash = lambda p: str(p).replace("\\", "/")  # noqa: E731
    before = protected_dirs(tmp_path, tmp_path, env, [])
    assert not any(x in p for p in before for x in (".gemini", ".ssh", "hosts.yml", "git", ".claude.json"))
    env.update(XDG_CONFIG_HOME=str(tmp_path / "xdg"), GH_CONFIG_DIR=str(tmp_path / "gh"), APPDATA=str(tmp_path / "Roaming"))
    files = [home / ".claude.json", tmp_path / "claude/.claude.json", home / ".gemini/oauth_creds.json", home / ".gemini/.env",
             home / ".git-credentials", home / ".config/git/credentials", home / ".config/gh/hosts.yml", tmp_path / "xdg/git/credentials",
             tmp_path / "xdg/gh/hosts.yml", tmp_path / "gh/hosts.yml", tmp_path / "Roaming/GitHub CLI/hosts.yml", home / ".ssh/id_x"]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("FAKE", encoding="utf-8")
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("read a sign-in file"))
    monkeypatch.setattr(os, "listdir", lambda *a: pytest.fail("listed a folder"))
    monkeypatch.setattr(os, "scandir", lambda *a: pytest.fail("listed a folder"))
    got = protected_dirs(tmp_path, tmp_path, env, [])
    want = {slash(f) for f in files} - {slash(home / ".gemini/oauth_creds.json"), slash(home / ".ssh/id_x")}
    assert want | {slash(home / ".gemini/oauth_creds*"), slash(home / ".ssh/id_*")} <= set(got) and set(before) <= set(got)
    protect("claude", inv, cfg, inv.cwd, env)
    rules = json.loads(inv.argv[-1])["permissions"]["deny"]
    assert any(r.startswith("Read(") and r.endswith("/.gemini/oauth_creds*)") for r in rules)
    assert "Bash(*~/.git-credentials*)" in rules and "Bash(*$HOME/.config/gh/hosts.yml*)" in rules
    assert not any(r.endswith(("/.gemini)", "/.gemini/**)", "/.ssh)", "/.ssh/**)", "/.config)", "/.config/**)")) for r in rules)


def test_windows_literals_cover_git_bash_and_common_case_spellings():
    # Literal expectations from Claude's official permissions docs, not a
    # reimplementation of the producer's Windows normalization formula.
    rules = _rules("C:/Users/Example/.claude/.credentials.json")
    assert "Read(//c/Users/Example/.claude/.credentials.json)" in rules
    assert "Bash(*C:/Users/Example/.claude/.credentials.json*)" in rules
    assert "Bash(*C:\\Users\\Example\\.claude\\.credentials.json*)" in rules
    assert "Bash(*/c/Users/Example/.claude/.credentials.json*)" in rules
    assert "Bash(*//c/Users/Example/.claude/.credentials.json*)" in rules
    assert "Bash(*/c/users/example/.claude/.credentials.json*)" in rules
    assert "Bash(*//C/USERS/EXAMPLE/.CLAUDE/.CREDENTIALS.JSON*)" in rules


def test_relative_homes_use_task_cwd_instead_of_parent_process_cwd(guarded, monkeypatch, tmp_path):
    inv, _, env = guarded
    task = tmp_path / "task"
    task.mkdir()
    child = task / "worker"
    child.mkdir()
    monkeypatch.setenv("CODEX_HOME", "original-codex")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "original-claude")
    env.update(CODEX_HOME="worker-codex", CLAUDE_CONFIG_DIR="worker-claude")
    paths = protected_dirs(task, child, env, [])
    assert str(task / "original-codex" / "auth*").replace("\\", "/") in paths
    assert str(child / "worker-codex" / "*.sqlite*").replace("\\", "/") in paths
    assert str(task / "original-claude" / ".credentials.json").replace("\\", "/") in paths
    assert str(child / "worker-claude" / ".credentials.json").replace("\\", "/") in paths


def test_separate_codex_database_folder_is_covered(guarded, monkeypatch, tmp_path):
    # CODEX_SQLITE_HOME puts Codex's databases in a folder of their own, apart from CODEX_HOME. Relative values
    # resolve like the homes: the original one against the task directory, the child one against the worker cwd.
    inv, cfg, env = guarded
    task = tmp_path / "task"
    child = task / "worker"
    child.mkdir(parents=True)
    monkeypatch.setenv("CODEX_SQLITE_HOME", "original-db")
    env["CODEX_SQLITE_HOME"] = "worker-db"
    paths = protected_dirs(task, child, env, [])
    original_db = (tmp_path / "task" / "original-db").as_posix()
    worker_db = (tmp_path / "task" / "worker" / "worker-db").as_posix()
    assert f"{original_db}/*.sqlite*" in paths and f"{worker_db}/*.sqlite*" in paths
    # only the databases: the folder itself and anything else in it stay readable
    assert not any(p in (original_db, worker_db) or p.startswith((f"{original_db}/auth", f"{worker_db}/auth"))
                   for p in paths)


def test_codex_database_folder_gets_read_and_shell_rules(guarded, monkeypatch, tmp_path):
    inv, cfg, env = guarded
    db = tmp_path / "separate-db"
    env["CODEX_SQLITE_HOME"] = str(db)
    inv.spill_dir = tmp_path / "run"        # as in a real run: rules too long for the command line go to a file
    protect("claude", inv, cfg, inv.cwd, env)
    settings = inv.settings_file.read_text(encoding="utf-8") if inv.settings_file else inv.argv[-1]
    rules = json.loads(settings)["permissions"]["deny"]
    posix = db.as_posix()
    read = ("//" + posix[0].lower() + posix[2:]) if posix[1:3] == ":/" else "/" + posix
    assert f"Read({read}/*.sqlite*)" in rules
    assert f"Bash(*{posix}/*.sqlite**)" in rules                # the path pattern, then the usual trailing *
    assert "Bash(*$CODEX_SQLITE_HOME/*.sqlite**)" in rules
    assert "Bash(*${CODEX_SQLITE_HOME}/*.sqlite**)" in rules
    assert "Bash(*$CODEX_SQLITE_HOME*)" not in rules           # no blanket rule on the variable itself


def test_resolved_alias_added_without_opening_or_listing(guarded, monkeypatch):
    inv, _, env = guarded
    alias = inv.cwd / "temporary-alias"
    target = inv.cwd / "temporary-real"
    env["CODEX_HOME"] = str(alias)
    original = Path.resolve
    # Deterministic stand-in for a Windows junction / 8.3 alias. No privileges or
    # real home inspection required, and real filesystem resolution is not claimed.
    def resolve(path, strict=False):
        return target if path == alias else original(path, strict=strict)
    monkeypatch.setattr(Path, "resolve", resolve)
    def forbidden(*a, **kw):
        raise AssertionError("credential contents and listings must never be read")
    for name in ("open", "read_text", "read_bytes", "iterdir", "glob"):
        monkeypatch.setattr(Path, name, forbidden)
    paths = protected_dirs(inv.cwd, inv.cwd, env, [])
    assert str(alias / "auth*").replace("\\", "/") in paths
    assert str(target / "auth*").replace("\\", "/") in paths


def test_large_rule_list_is_rejected_before_mutating_launch(guarded):
    inv, cfg, env = guarded
    cfg["security"]["credential_dirs"] = ["extra/" + "x" * 160 + str(i) for i in range(200)]
    before = list(inv.argv)
    with pytest.raises(ValueError, match="rule length"):
        protect("claude", inv, cfg, inv.cwd, env)
    assert inv.argv == before


def test_regular_guard_fits_launch_length_limit(guarded):
    inv, cfg, env = guarded
    home = Path.home()
    for name in (".gemini/oauth_creds.json", ".ssh/id_x", ".claude.json", ".git-credentials", ".config/gh/hosts.yml", ".config/git/credentials"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("FAKE", encoding="utf-8")
    protect("claude", inv, cfg, inv.cwd, env)
    assert len(inv.argv[-1]) <= MAX_SETTINGS_CHARS
    assert len(subprocess.list2cmdline(inv.argv).encode("utf-16-le")) // 2 <= MAX_COMMAND_CHARS


def test_invalid_guard_config_has_clear_error_and_never_starts_cli(tmp_path):
    from ccx.config import Paths
    root = Path(__file__).resolve().parents[1]
    hub = Paths(Path(os.environ["CCX_HUB"]))
    hub.state.mkdir(parents=True, exist_ok=True)
    hub.user_tiers.write_text('[security]\ncredential_guard = "invalid"\n', encoding="utf-8")
    log = tmp_path / "fake.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_") and
           k not in ("CCX_CLAUDE_SETTINGS", "CCX_CLAUDE_SETTING_SOURCES", "CCX_CODEX_ISOLATE")}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), FAKE_LOG=str(log), CCX_NO_QUOTA_PROBE="1",
               CCX_NO_BENCH_REFRESH="1", CCX_CLAUDE_BIN=str(root / "tests/fakes/fake_claude.py"),
               CCX_CODEX_BIN=str(root / "tests/fakes/fake_codex.py"))
    result = subprocess.run([sys.executable, str(root / "ccx.py"), "run", "Return done", "--to", "claude",
                             "--mode", "read", "--model", "haiku", "--effort", "low", "--review", "off",
                             "--no-escalate", "--no-fallback"], cwd=tmp_path, env=env, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 3
    assert "credential guard configuration" in result.stdout
    records = list(hub.runs.glob("*/run.json"))
    assert len(records) == 1
    record = json.loads(records[0].read_text(encoding="utf-8"))
    assert record["kind"] == "error" and record["state"] == "finished"
    assert "must be true or false" in record["error"]
    assert record["attempts"] == [] and "current" not in record
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    assert not any("-p" in c["argv"] or "exec" in c["argv"] for c in calls)
