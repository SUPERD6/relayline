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
