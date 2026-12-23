import json, subprocess, sys
import pytest
from test_cmd_lines_1837 import THREE, TEXTS, script, through, CUT  # noqa: F401


def own(script, lines):
    f = script.parent.parent.parent / "own" / "ccx.cmd"
    f.parent.mkdir(exist_ok=True)
    f.write_text("\r\n".join(["@echo off", *lines, f'"{sys.executable}" -X utf8 "{script.parent.parent / "ccx.py"}" %*']) + "\r\n", encoding="utf-8", newline="")
    return f


@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_as_it_is_now(script, shell, tmp_path):
    assert through(shell, own(script, []), THREE + " .", tmp_path) == ["handoff", "--to", "claude", "one"]


@pytest.mark.parametrize("text", TEXTS, ids=range(len(TEXTS)))
@pytest.mark.parametrize("shell", ["CreateProcess", "powershell", "pwsh"])
def test_with_the_lines(script, shell, text, tmp_path):
    f = own(script, ["setlocal EnableDelayedExpansion", 'set "CCX_CMDLINE=?"', 'set "CCX_CMDLINE=!CMDCMDLINE!"', "setlocal DisableDelayedExpansion"])
    assert through(shell, f, text + " .", tmp_path) == ["handoff", "--to", "claude", text + " .", "end"]
