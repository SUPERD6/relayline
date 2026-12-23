"""#713: `ccx run` starts the agent CLI through `execute`; a .cmd shim must not get an argument that cmd.exe would
re-interpret. Suffix-based logic, so these run on every platform with fake shim files; Popen is patched, no CLI starts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from ccx.cliparts import Invocation
from ccx.runners import execute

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


def test_shim_path_itself_with_ampersand_is_refused(tmp_path):
    d = tmp_path / "a&b"
    d.mkdir()
    oc, seen = _run([str(_shim(d)), "exec", "-C", "plain"], tmp_path)
    assert seen == [] and not oc.ok and "CCX_CODEX_BIN" in oc.error


def test_refusal_message_has_no_unworkable_node_launcher_advice(tmp_path):
    oc, _ = _run([str(_shim(tmp_path)), "exec", "-C", NASTY_PATH], tmp_path)
    assert "(.exe)" in oc.error and "node launcher" not in oc.error


def test_a_refused_launch_ends_the_run_as_env_without_climbing(tmp_path):
    """End to end (suffix-based, any platform): a .cmd-only codex plus a project path holding `%` -> kind env,
    one attempt, the hint names CCX_CODEX_BIN, no other agent is started."""
    root = Path(__file__).resolve().parent.parent
    _shim(tmp_path)
    (tmp_path / "brief.md").write_text("say ok", encoding="utf-8")
    proj = tmp_path / "pro%j"
    proj.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    env = {**os.environ, "CCX_HUB": str(tmp_path / "hub"), "CCX_CODEX_BIN": str(tmp_path / "codex.cmd"),
           "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_BENCH_REFRESH": "1"}
    r = subprocess.run([sys.executable, str(root / "ccx.py"), "run", "--to", "codex", "--brief-file",
                        str(tmp_path / "brief.md"), "--cwd", str(proj), "--mode", "read", "--review", "off", "--force"],
                       cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=90)
    out = json.loads(r.stdout[r.stdout.index("{"):])
    assert out["kind"] == "env" and "CCX_CODEX_BIN" in out["hint"] and "needs_lead" in out
    rec = json.loads(next((tmp_path / "hub").glob("ccx/runs/*/run.json")).read_text(encoding="utf-8"))
    assert len(rec["attempts"]) == 1 and rec["attempts"][0]["kind"] == "env"


def test_plain_exe_argv_untouched(tmp_path):
    argv = [str(tmp_path / "codex.exe"), "exec", "-C", NASTY_PATH]
    _, seen = _run(argv, tmp_path)
    assert seen == [argv]
