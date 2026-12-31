"""The pages are a shell: with every one of them deleted, the command line and the job tools other AIs call work as before.
What stays of ui_static is strings.json, the one table of words that the command line's own hints are read from too."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_mcp_jobs import Client

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("ui.py", "ui_grants.py", "chatdesk.py", "chatdesk_files.py", "chatdesk_hear.py", "chatdesk_sample.py", "chatdesk_window.py", "workbench_actions.py", "workbench_stream.py")


@pytest.fixture
def bare(tmp_path):
    top = tmp_path / "copy"
    for name in ("ccx", "config", "skills", "hub-seed"):
        shutil.copytree(ROOT / name, top / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "ccx.py", top / "ccx.py")
    for name in PAGES:
        (top / "ccx" / name).unlink()
    shutil.rmtree(top / "ccx" / "console")
    for f in (top / "ccx" / "ui_static").rglob("*"):
        if f.is_file() and f.name != "strings.json":
            f.unlink()
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "CCX_HUB": str(tmp_path / "hub"), "HOME": str(home), "USERPROFILE": str(home), "PYTHONUTF8": "1"}
    return top, env, tmp_path


def test_every_command_still_loads_and_only_the_page_says_it_is_not_there(bare):
    top, env, _ = bare

    def ccx(*argv):
        return subprocess.run([sys.executable, str(top / "ccx.py"), *argv], env=env, cwd=top, capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
    for argv in (["-h"], ["ui", "-h"], ["now"], ["q", "ls"], ["ui", "--changes"], ["run", "-h"], ["stop", "-h"], ["undo", "-h"]):
        r = ccx(*argv)
        assert r.returncode == 0 and "Traceback" not in r.stderr, (argv, r.stderr)
    for argv in (["ui", "--no-open"], ["ui", "--overview", "--no-open"], ["ui", "--chat", "--demo", "--no-open"], ["ui", "--chat", "--icon"]):
        r = ccx(*argv)
        assert r.returncode == 2 and "not in this copy" in r.stderr and "Traceback" not in r.stderr, r.stderr


def test_a_job_is_done_and_reviewed_without_the_pages(bare):
    top, env, tmp = bare
    c = Client([sys.executable, "-I", "-B", "-S", str(top / "ccx" / "mcp_handoff.py"), "practice", "--folder", str(tmp / "practice"),
                "--actor", "home-brain"], env)
    try:
        out = c.call("run", task="add a file. practice: issues", to="codex", mode="write")
        until = time.time() + 120
        while out["state"] == "running" and time.time() < until:
            out = c.call("show", id=out["id"], wait=40)
        assert (out["state"], out["review"]) == ("done", "pass") and out["reviewed_by"], json.dumps(out, ensure_ascii=False)
    finally:
        c.close()
