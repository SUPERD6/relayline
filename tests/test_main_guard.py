"""The plain git commands that would move a main branch are refused in a Claude sub-agent that may change files (ccx/mainguard.py)."""
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_remote_main import Project, git

from ccx import mainguard
from ccx.agents import claude_start

MAINS = ["main", "master", "release/*"]


@pytest.fixture(scope="module")
def place(tmp_path_factory):
    top = tmp_path_factory.mktemp("g")
    for name in ("repo", "other"):
        git(top, "init", "-q", "-b", "main", name)
        git(top / name, "-c", "user.name=a", "-c", "user.email=a@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
    git(top / "repo", "worktree", "add", "-q", "-b", "mine", str(top / "copy"))
    (top / "repo" / "f.py").write_text("")
    return top


def refused(place: Path, command: str, at: str = "repo") -> str | None:
    command = command.replace("{top}", place.as_posix())
    return mainguard.refuses(command, place / at, [str((place / "repo" / ".git").resolve())], MAINS)


@pytest.mark.parametrize("command", [
    "git commit -m x", "git add . && git commit -am 'a b'", "git commit -m \"$(cat <<'EOF'\nfix: it's done\n\nbody\nEOF\n)\"",
    "cd /; cd {top}/repo && git merge mine", "git -C {top}/repo merge mine", "git status\ngit commit -m y", "FOO=1 git cherry-pick abc",
    "git reset --hard HEAD~1", "git branch -f main mine", "git branch -D main", "git update-ref refs/heads/main abc", "git update-ref HEAD abc",
    "git checkout -B main mine", "git switch -C release/1 x", "git push . mine:main", "git fetch . mine:main", "git -c a.b=x -C . commit -m x",
    "git.exe commit -m x", "(git commit -m x)", "# note\ngit commit -m x", "cat <<EOF > f\nhello\nEOF\ngit commit -m x",
    "if true; then git commit -m x; fi",
    "git switch mine; git checkout main && git merge mine", "git switch -c fix; git switch main; git commit -m x", "git checkout f.py && git commit -m x",
    "(cd ../other && ls); git commit -m x", "git commit -m x 2>&1 | tail -3", "git reset --hard HEAD~1 >/dev/null", "git pull . mine",
    "git pull origin mine", "git update-ref -m why refs/heads/main abc", "git branch -m new"])
def test_written_out_it_is_refused(place, command):
    assert "main branch of this project" in refused(place, command)


@pytest.mark.parametrize("command", [
    "git status", "git log --oneline main", "echo 'git commit -m x'", "cat <<'EOF' > n.md\nthen\ngit commit -m x\nEOF\nls", "git merge --abort",
    "git reset", "git reset f.py", "git reset HEAD f.py", "git reset -- f.py", "git reset --hard", "git branch x main", "git branch -f mine main",
    "git checkout main", "git checkout -b main2", "git fetch origin main", "git pull", "git commit --dry-run", "cd $X && git commit -m x",
    "cd {top}/other && git commit -m x", "git -C {top}/other commit -m x", "cd {top}/copy && git commit -m x", "git push origin HEAD:main",
    "rg 'git commit' .", "git switch -c fix && git commit -m x", "git checkout -qb fix; git commit -m 'a > b'",
    "git checkout --detach; git commit -m x", "git switch -; git commit -m x", "git checkout fix; git commit -m x",
    "mkdir t && cd t && git init -q && git commit -m x", "git clone -q x t; cd t; git commit -m x", "git reset --hard 2>&1", "git reset >/dev/null",
    "git pull -q origin main", "(cd ../other && git commit -m x)", "cat <<<'git commit'", "# git commit", "git commit-graph write", "echo \"unclosed"])
def test_everything_else_goes_through(place, command):
    assert refused(place, command) is None


def test_from_a_copy_of_its_own(place):
    assert refused(place, "git commit -m x", "copy") is None
    assert refused(place, "git update-ref refs/heads/main x", "copy")
    assert refused(place, "git branch -M main", "copy")
    assert refused(place, "cd {top}/repo && git merge mine", "copy")


def test_a_call_it_cannot_read_goes_through(place):
    entry, = mainguard.hook_settings([place / "repo" / ".git"], MAINS)["PreToolUse"]
    hook, = entry["hooks"]

    def call(said: bytes) -> subprocess.CompletedProcess:
        return subprocess.run([hook["command"], *hook["args"]], input=said, capture_output=True, cwd=place / "other")
    assert call(b"no json").returncode == call(b"{}").returncode == 0
    r = call(json.dumps({"cwd": str(place / "repo"), "tool_input": {"command": "git commit -m x"}}).encode())
    shell = {"tool_name": "PowerShell", "tool_input": {"command": f"cd {str(place / 'repo').replace('/', chr(92))}; git commit -m x"}}
    assert call(json.dumps(shell).encode()).returncode == 2
    assert r.returncode == 2 and b"ccx refused this command" in r.stderr


class TestInAJob(Project):
    def test_a_claude_that_may_change_files_has_it(self):
        self.env["FAKE_BASH"] = "git commit -m x;;git status"
        with mock.patch.dict("os.environ", self.env):
            on = claude_start.hooks_state([])
        out, rec = self.work_on("", code=0)
        self.assertEqual(rec["main_guard"], on)
        told = [x for f in (self.hub / "ccx" / "runs" / out["run_id"]).glob("events.*.log") for x in f.read_text(encoding="utf-8").splitlines() if "tool_result" in x]
        self.assertEqual([json.loads(x)["message"]["content"][0]["is_error"] for x in told], [on == "on", False])
