"""#1390: neither half of an incomplete git listing is safe to apply, even with --wrong."""
import json
import subprocess
import sys
from pathlib import Path

from ccx import cli, workspace
from test_undo_bad_untracked_964 import edit, files
from test_undo_chain_gap_890 import FIRST, _git, env, put, run  # noqa: F401 (env is a fixture)


def make_run(repo, p):
    def work():
        put(repo / "mine.py", "changed\n")
        put(repo / "staged.txt", "added to the index\n")
        _git(repo, "add", "staged.txt")
        put(repo / "loose.txt", "untracked\n")

    run(repo, p, FIRST, work)


def state(repo, p):
    # Include the entire run directory: both run.json (verdict) and any undone.json.
    return files(repo), (repo / ".git" / "index").read_bytes(), files(p.runs / FIRST)


def test_diff_failure_refuses_undo(env):
    repo, p = env
    make_run(repo, p)
    edit(p, FIRST, lambda snap: snap.update(base="0" * 40))  # missing base, ls-files still lists loose.txt
    before = state(repo, p)
    entry = Path(__file__).resolve().parents[1] / "ccx.py"
    result = subprocess.run([sys.executable, str(entry), "undo", FIRST, "--apply", "--wrong"],
                            cwd=repo.parent, capture_output=True, stdin=subprocess.DEVNULL)
    assert result.returncode == 2, result.stdout + result.stderr
    out = json.loads(result.stdout)
    assert "if the base commit is gone" in out["refused"] and out["applied"] is False
    assert "ls-files exit 0" in out["git_error"]
    assert state(repo, p) == before


def test_ls_files_failure_refuses_undo(env, monkeypatch, capsys):
    repo, p = env
    make_run(repo, p)
    before = state(repo, p)
    real = workspace._git_z

    def fail_others(cwd, *args):
        if args[:2] == ("ls-files", "--others"):
            return 128, []
        return real(cwd, *args)

    monkeypatch.setattr(workspace, "_git_z", fail_others)
    assert cli.main(["undo", FIRST, "--apply", "--wrong"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert "if the base commit is gone" in out["refused"] and out["applied"] is False
    assert "diff exit 0, ls-files exit 128" in out["git_error"]
    assert state(repo, p) == before
