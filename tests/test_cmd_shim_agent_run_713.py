"""#713: `ccx run` starts the agent CLI through `execute`; a .cmd shim must not get an argument that cmd.exe would
re-interpret. Suffix-based logic, so these run on every platform with fake shim files; Popen is patched, no CLI starts."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from ccx.runners import Invocation, execute

NASTY_PATH = "proj & calc %PATH%"
SCHEMA = '{"type":"object","properties":{"a":{"type":"string"}}}'


def _run(argv, tmp_path):
    seen: list = []

    def fake_popen(a, **kw):
        seen.append(a)
        raise OSError("stop here")      # execute turns this into an error Outcome; we only want the argv

    with patch("subprocess.Popen", fake_popen):
        oc, _, _ = execute("codex", Invocation(argv=argv, stdin="", cwd=tmp_path), 5, {})
    return oc, seen


def _shim(tmp_path, name="codex"):
    shim = tmp_path / f"{name}.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    return shim


def test_native_exe_next_to_shim_gets_args_unchanged(tmp_path):
    shim = _shim(tmp_path)
    (tmp_path / "codex.exe").touch()
    argv = [str(shim), "exec", "-C", NASTY_PATH, "--json-schema", SCHEMA]
    _, seen = _run(argv, tmp_path)
    assert Path(seen[0][0]).suffix.lower() == ".exe" and seen[0][1:] == argv[1:]


def test_shim_only_plain_args_run_as_before(tmp_path):
    argv = [str(_shim(tmp_path, "claude")), "-p", "--json-schema", SCHEMA, "-C", "C:\\work\\proj"]   # quotes alone are not refused
    _, seen = _run(argv, tmp_path)
    assert seen == [argv]


def test_shim_only_special_chars_refused_with_variable_name(tmp_path):
    oc, seen = _run([str(_shim(tmp_path)), "exec", "-C", NASTY_PATH], tmp_path)
    assert seen == [] and not oc.ok and "CCX_CODEX_BIN" in oc.error


def test_plain_exe_argv_untouched(tmp_path):
    argv = [str(tmp_path / "codex.exe"), "exec", "-C", NASTY_PATH]
    _, seen = _run(argv, tmp_path)
    assert seen == [argv]
