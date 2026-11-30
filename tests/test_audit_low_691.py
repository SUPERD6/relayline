"""Issue #691: config files are written atomically, a failing `mcp add` is one line (not a traceback), and
`ccx doctor` says to install a missing official CLI."""
import os
import sys

import pytest

from ccx import sync
from ccx.doctor import summary_lines


def test_write_failure_keeps_the_original_file(tmp_path, monkeypatch):
    f = tmp_path / "config.toml"
    f.write_bytes(b"model = 'a'\n")

    def boom(src, dst):
        raise OSError("disk went away")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        sync._write(f, "model = 'b'\n")
    assert f.read_bytes() == b"model = 'a'\n"
    assert not [p for p in tmp_path.iterdir() if ".ccx-tmp-" in p.name]


def test_write_keeps_line_endings_and_leaves_no_temp_file(tmp_path):
    f = tmp_path / "AGENTS.md"
    f.write_bytes(b"one\r\ntwo\r\n")
    sync._write(f, "one\ntwo\nthree\n")
    assert f.read_bytes() == b"one\r\ntwo\r\nthree\r\n"
    new = tmp_path / "sub" / "settings.json"
    sync._write(new, "{}\n")
    assert new.read_bytes() == b"{}\n"
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file() and ".ccx-tmp-" in p.name) == []


def test_failing_mcp_add_is_a_one_line_error_naming_the_command():
    argv = [sys.executable, "-c", "import sys; print('no such server', file=sys.stderr); sys.exit(3)"]
    with pytest.raises(RuntimeError) as e:
        sync._run_mcp(argv, "codex mcp add demo")
    msg = str(e.value)
    assert "codex mcp add demo" in msg and "exit 3" in msg and "no such server" in msg
    assert "\n" not in msg


def test_mcp_add_that_cannot_start_is_a_runtime_error():
    with pytest.raises(RuntimeError, match="could not run"):
        sync._run_mcp(["/definitely/not/a/real/binary-691"], "claude mcp add-json -s user demo")


def test_doctor_summary_says_to_install_a_missing_cli():
    rows = [("codex CLI", "FAIL", "not on PATH"), ("claude CLI", "ok", "1.0")]
    lines = summary_lines(rows)
    assert any("install the codex CLI" in x for x in lines)
    assert not any("claude" in x for x in lines)
    assert summary_lines([("codex CLI", "ok", "1.0")]) == []


def test_write_through_a_symlink_keeps_the_link(tmp_path):
    target = tmp_path / "real.toml"
    target.write_bytes(b"a = 1\n")
    link = tmp_path / "config.toml"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be made here")
    sync._write(link, "a = 2\n")
    assert link.is_symlink()
    assert target.read_bytes() == b"a = 2\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_write_keeps_file_mode(tmp_path):
    f = tmp_path / "settings.json"
    f.write_bytes(b"{}\n")
    f.chmod(0o600)
    sync._write(f, '{"a": 1}\n')
    assert (f.stat().st_mode & 0o777) == 0o600
    assert f.read_bytes() == b'{"a": 1}\n'


def _only(monkeypatch, tmp_path, *agents):
    """A PATH with nothing on it, plus a fake binary only for the named agents."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    for a in ("claude", "codex", "gemini", "dsh", "deepseek"):
        monkeypatch.delenv(f"CCX_{a.upper()}_BIN", raising=False)
    for a in agents:
        monkeypatch.setenv(f"CCX_{a.upper()}_BIN", sys.executable)


def _tool_files(tmp_path):
    return sorted(str(p.relative_to(tmp_path)) for d in ("claude-home", "codex-home") for p in (tmp_path / d).rglob("*")
                  if p.is_file())


def test_sync_writes_nothing_for_tools_that_are_not_installed(tmp_path, monkeypatch):
    from ccx.config import Paths
    _only(monkeypatch, tmp_path)
    plan = sync.sync_all(Paths(tmp_path / "hub"), apply=True, parts=["memory", "hooks"])
    assert _tool_files(tmp_path) == []
    assert any("Claude hooks" in a and "not installed" in a for a in plan.actions)
    assert any("Codex hooks" in a and "not installed" in a for a in plan.actions)
    assert any("memory: claude not installed" in a for a in plan.actions)
    assert any("memory: codex not installed" in a for a in plan.actions)


def test_sync_with_only_codex_installed_leaves_claude_alone(tmp_path, monkeypatch):
    from ccx.config import Paths
    _only(monkeypatch, tmp_path, "codex")
    sync.sync_all(Paths(tmp_path / "hub"), apply=True, parts=["memory", "hooks"])
    files = _tool_files(tmp_path)
    assert any(f.startswith("codex-home") for f in files)
    assert not any(f.startswith("claude-home") for f in files)


def test_sync_with_only_claude_installed_leaves_codex_alone(tmp_path, monkeypatch):
    from ccx.config import Paths
    _only(monkeypatch, tmp_path, "claude")
    sync.sync_all(Paths(tmp_path / "hub"), apply=True, parts=["memory", "hooks"])
    files = _tool_files(tmp_path)
    assert any(f.startswith("claude-home") for f in files)
    assert not any(f.startswith("codex-home") for f in files)


def test_both_installed_still_writes_both(tmp_path, monkeypatch):
    from ccx.config import Paths
    _only(monkeypatch, tmp_path, "claude", "codex")
    sync.sync_all(Paths(tmp_path / "hub"), apply=True, parts=["memory", "hooks"])
    names = _tool_files(tmp_path)
    assert any(n.endswith("settings.json") for n in names) and any(n.endswith("config.toml") for n in names)
    assert any(n.endswith("CLAUDE.md") for n in names) and any(n.endswith("AGENTS.md") for n in names)


def test_uninstall_still_reaches_a_tool_that_is_no_longer_installed(tmp_path, monkeypatch):
    from ccx.config import Paths
    _only(monkeypatch, tmp_path, "claude", "codex")
    p = Paths(tmp_path / "hub")
    sync.sync_all(p, apply=True, parts=["memory", "hooks"])
    _only(monkeypatch, tmp_path)                     # both removed from the machine afterwards
    sync.uninstall(p, apply=True)
    for f in (tmp_path / "claude-home" / "CLAUDE.md", tmp_path / "codex-home" / "AGENTS.md"):
        assert sync.BEGIN.format(id="memory") not in f.read_text(encoding="utf-8")
    assert "mem delta" not in (tmp_path / "claude-home" / "settings.json").read_text(encoding="utf-8")
    assert "ccx:begin hooks" not in (tmp_path / "codex-home" / "config.toml").read_text(encoding="utf-8")


def test_doctor_does_not_send_the_person_to_sync_for_a_tool_that_is_not_installed(tmp_path, monkeypatch, capsys):
    from ccx.config import Paths
    from ccx.doctor import doctor
    _only(monkeypatch, tmp_path)
    ok = doctor(Paths(tmp_path / "hub"))
    out = capsys.readouterr().out
    rows = {line.split("  ")[0].strip(): line for line in out.splitlines()}
    for name in ("Claude memory block", "Codex memory block", "Claude SessionStart hook", "Codex SessionStart hook"):
        assert "skipped" in rows[name] and "missing" not in rows[name]
    # (the skill rows may still say missing: sync does link skills for a tool that is not installed)
    assert "FAIL" in rows["claude CLI"] and "not on PATH" in rows["claude CLI"]   # the install row is unchanged
    assert ok is False                                # exit status: still driven by the missing CLI, as before


def test_doctor_still_says_missing_for_an_installed_tool(tmp_path, monkeypatch, capsys):
    from ccx.config import Paths
    from ccx.doctor import doctor
    _only(monkeypatch, tmp_path, "claude", "codex")
    doctor(Paths(tmp_path / "hub"))
    out = capsys.readouterr().out
    assert "Claude memory block" in out and "missing" in out and "ccx sync" in out
