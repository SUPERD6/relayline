"""One command of the person's gets a new worktree ready before its agent starts (#1600): theirs alone, and no agent starts
in a folder that is half ready."""
import contextlib
import errno
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from ccx import cli, guardrails, ledger, prepare, testcmd
from ccx.commands import workqueue
from ccx.config import Paths
from ccx.gitpaths import canonical
from test_queue_accept import AcceptEnv, git

PY = Path(sys.executable).as_posix()


class TestPrepare(AcceptEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.env["FAKE_WRITE"] = "shared.txt=agent"
        (self.work / ".gitignore").write_text("node_modules/\nready.txt\nlog.txt\n", encoding="utf-8")
        (self.work / "get.py").write_text("import pathlib\npathlib.Path('ready.txt').write_text('yes')\nprint('got it')\n", encoding="utf-8")
        git(self.work, "add", ".gitignore", "get.py")
        git(self.work, "commit", "-qm", "how it is made ready")
        self.cmd = f'"{PY}" get.py'

    def go(self, *args, **kw):
        return self.j("run", "--from", "user", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off",
                      *(args or ("--worktree",)), "edit shared.txt", **kw)

    def asked(self):
        """The runs in which an agent was started."""
        return [x for x in (self.rec(f.parent.name) for f in Path(self.hub).rglob("run.json")) if x.get("attempts")]

    def test_it_runs_before_the_agent_and_is_not_its_work(self):
        assert self.j("project", "prepare")["prepare"] is None
        assert self.j("project", "prepare", self.cmd)["prepare"] == self.cmd == self.j("project", "prepare")["prepare"]
        assert self.go("--worktree", "--dry-run")["worktree"]["prepare"] == self.cmd and not self.asked()
        # the agent finds it done: its own work needs what the command made
        out = self.go("--worktree", "--check", f'"{PY}" -c "assert open(\'ready.txt\').read() == \'yes\'"')
        rec = self.rec(out["run_id"])
        assert out["check"]["passed"] and rec["prepared"]["cmd"] == self.cmd, rec
        assert rec["commit_state"]["uncommitted"] == ["shared.txt"]
        assert not (self.work / "ready.txt").exists()
        assert "has already run in this worktree" in (Path(self.hub) / "ccx" / "runs" / out["run_id"] / "prompt.md").read_text(encoding="utf-8")
        # going on in it does not run it again, and still says it
        (Path(rec["cwd"]) / "ready.txt").write_text("mine", encoding="utf-8")
        more = self.rec(self.j("resume", out["run_id"], "go on")["run_id"])
        assert more["prepared"] == rec["prepared"] and (Path(rec["cwd"]) / "ready.txt").read_text(encoding="utf-8") == "mine"
        assert self.j("project", "prepare", "--off")["prepare"] is None
        assert "prepared" not in self.rec(self.go()["run_id"])

    def test_what_it_changes_in_the_project_is_not_taken_for_the_agents_work(self):
        self.j("project", "prepare", f'"{PY}" -c "open(\'made.txt\', \'w\').write(\'x\')"')
        out = self.go(code=3)
        assert "made.txt" in out["error"] and ".gitignore" in out["error"] and not self.asked()
        self.j("q", "add", "one", "--brief", "edit shared.txt", "--to", "codex", "--mode", "write", "--from-branch", "work")
        assert "made.txt" in self.ccx("q", "run", "--approved").stdout and not self.asked()
        assert [x["status"] for x in self.items().values()] == ["todo"]
        assert "made.txt" not in git(self.work, "log", "--all", "--name-only")

    def test_no_agent_starts_when_it_does_not_end_well(self):
        self.j("project", "prepare", f'"{PY}" -c "print(\'no such package\'); raise SystemExit(3)"')
        out = self.go(code=3)
        assert "no agent was started" in out["error"] and "exit 3" in out["error"] and "no such package" in out["error"], out
        assert not self.asked()
        # a piece of a list did not fail by it: it waits, with the reason, and the list stops there
        self.j("q", "add", "one", "--brief", "edit shared.txt", "--to", "codex", "--mode", "write", "--from-branch", "work")
        self.j("q", "add", "two", "--brief", "edit shared.txt", "--to", "codex", "--mode", "write", "--from-branch", "work")
        got = self.ccx("q", "run", "--approved")
        assert "no such package" in got.stdout and not self.asked(), got.stdout + got.stderr
        assert [x["status"] for x in self.items().values()] == ["todo", "todo"]

    def test_not_what_the_project_makes_of_it_by_now(self):
        self.j("project", "prepare", self.cmd)
        (self.work / "get.py").write_text("open('ready.txt', 'w').write('other')\n", encoding="utf-8")
        git(self.work, "commit", "-qam", "rewritten")
        out = self.go(code=3)
        assert "get.py" in out["error"] and "--cwd" in out["error"] and not self.asked()
        self.j("project", "prepare", self.cmd)
        assert (Path(self.rec(self.go()["run_id"])["cwd"]) / "ready.txt").read_text(encoding="utf-8") == "other"

    def test_a_branch_that_makes_something_else_of_it_is_agreed_to_as_it_is_there(self):
        self.j("project", "prepare", self.cmd)
        was = git(self.work, "branch", "--show-current")
        git(self.work, "checkout", "-q", "-b", "next")
        (self.work / "get.py").write_text("open('ready.txt', 'w').write('next')\n", encoding="utf-8")
        git(self.work, "commit", "-qam", "another way")
        git(self.work, "checkout", "-q", was)
        said = self.go("--worktree", "--from-branch", "next", code=3)["error"]
        assert "get.py" in said and not self.asked()
        there = said.split('--cwd "')[1].split('"')[0]                    # as the message says it
        self.j("project", "prepare", self.cmd, "--cwd", there)
        for more, has in ((("--from-branch", "next"), "next"), ((), "yes")):          # and what held before still does
            assert (Path(self.rec(self.go("--worktree", *more)["run_id"])["cwd"]) / "ready.txt").read_text(encoding="utf-8") == has

    def test_it_puts_no_git_hooks_in(self):
        self.j("project", "prepare", f'"{PY}" -c "import os; assert os.environ[\'HUSKY\'] == \'0\'"')
        assert self.rec(self.go()["run_id"])["prepared"]["seconds"] >= 0

    def rec(self, run_id):
        return ledger.read_record(Path(self.hub) / "ccx" / "runs" / run_id / "run.json")          # also while its run writes it (Windows)

    def test_a_stop_reaches_it(self):
        self.j("project", "prepare", f'"{PY}" -c "import time; open(\'ready.txt\', \'w\').close(); time.sleep(100)"')
        rid = self.go("--worktree", "--bg")["run_id"]
        folder = Path(self.hub) / "ccx" / "runs" / rid
        end = time.monotonic() + 60
        while not ((folder / "run.json").exists() and (Path(self.rec(rid)["cwd"]) / "ready.txt").exists()):
            assert time.monotonic() < end, (folder / "bg.log").read_text(encoding="utf-8")
            time.sleep(0.1)
        assert self.rec(rid)["host"] == socket.gethostname()          # from the start: by that a later stop looks for what it left, however it ended
        self.ccx("stop", "--all", "--wait", "30")
        while self.rec(rid)["state"] == "running":
            assert time.monotonic() < end, self.rec(rid)
            time.sleep(0.1)
        assert self.rec(rid)["kind"] == "user_stopped" and not self.asked(), self.rec(rid)

    @pytest.mark.skipif(os.name == "nt", reason="on Windows the Job Object ends it")
    def test_what_it_leaves_at_work_is_named_by_a_stop(self):
        (self.work / "get.py").write_text("import os, subprocess, sys, time\nx = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(100)'], "
                                          "start_new_session=True)\nopen('log.txt', 'w').write(f'{x.pid} {os.getpid()}')\nopen('ready.txt', 'w').close()\ntime.sleep(100)\n", encoding="utf-8")
        git(self.work, "commit", "-qam", "one that starts another")
        self.j("project", "prepare", self.cmd)
        for ccx_dies in (False, True):                           # then the command itself is at work, too
            with self.subTest(ccx_dies=ccx_dies):
                rid = self.go("--worktree", "--bg")["run_id"]
                folder, end = Path(self.hub) / "ccx" / "runs" / rid, time.monotonic() + 60
                while not ((folder / "run.json").exists() and (Path(self.rec(rid)["cwd"]) / "ready.txt").exists()):
                    assert time.monotonic() < end, (folder / "bg.log").read_text(encoding="utf-8")
                    time.sleep(0.1)
                left = [int(x) for x in (Path(self.rec(rid)["cwd"]) / "log.txt").read_text(encoding="utf-8").split()]
                try:
                    if ccx_dies:
                        os.kill(self.rec(rid)["started_by"]["pid"], signal.SIGKILL)
                        for f in (folder, *folder.rglob("*")):      # ten minutes later: a stop closes it then
                            os.utime(f, (time.time() - 700,) * 2)
                    self.ccx("stop", rid)
                    while self.rec(rid)["state"] == "running":
                        assert time.monotonic() < end, self.rec(rid)
                        time.sleep(0.1)
                    said = self.ccx("stop", "--all")
                    for pid in left if ccx_dies else left[:1]:
                        assert f'"pid": {pid}' in said.stdout, (self.rec(rid), said.stdout + said.stderr)
                finally:
                    for pid in left:
                        with contextlib.suppress(ProcessLookupError):
                            os.kill(pid, signal.SIGKILL)
                self.ccx("stop", "--lift", "--yes")

    def test_going_on_after_it_failed_is_no_way_round(self):
        self.j("project", "prepare", f'"{PY}" -c "open(\'made.txt\', \'w\').write(\'x\')"')
        self.go(code=3)
        first, = (self.rec(f.parent.name) for f in Path(self.hub).rglob("run.json"))
        self.j("project", "prepare", "--off")                    # nor is this
        assert "made.txt" in self.j("resume", first["run_id"], "go on", code=3)["error"] and not self.asked()
        self.j("project", "prepare", f'"{PY}" -c "open(\'made.txt\', \'w\').write(\'x\')"')
        assert "made.txt" in self.j("resume", first["run_id"], "go on", code=3)["error"] and not self.asked()
        (Path(first["cwd"]) / "made.txt").unlink()
        self.j("project", "prepare", self.cmd)                   # another command by now: that one gets it ready
        last = max((self.rec(f.parent.name) for f in Path(self.hub).rglob("run.json")), key=lambda r: (r["ts"], r["run_id"] != first["run_id"]))
        rec = self.rec(self.j("resume", last["run_id"], "go on")["run_id"])
        assert rec["prepared"]["cmd"] == self.cmd and rec["cwd"] == first["cwd"] and len(self.asked()) == 1
        assert rec["commit_state"]["uncommitted"] == ["shared.txt"]

    def test_a_worktree_it_failed_in_can_be_cleared_away(self):
        self.j("project", "prepare", f'"{PY}" -c "raise SystemExit(3)"')
        self.go(code=3)
        rec, = (self.rec(f.parent.name) for f in Path(self.hub).rglob("run.json"))
        assert rec["state"] == "finished" and rec["ephemeral"] and "exit 3" in rec["error"]
        got = guardrails.prune_project(canonical(self.work), Paths(self.hub))["worktrees"]
        assert "active_run" not in str(got) and rec["cwd"] in [x["path"] for k in ("kept", "candidates") for x in got.get(k) or ()], got

    def test_the_clean_copy_of_a_check_says_that_it_was_not_got_ready(self):
        self.j("project", "prepare", self.cmd)
        self.j("config", "set", "check.sensitivity", "warn")
        rec = self.rec(self.go("--worktree", "--check", f'"{PY}" -c "open(\'ready.txt\')"')["run_id"])
        assert rec["check_sensitivity"] == "unknown", rec.get("check_baseline")

    def test_one_that_cannot_be_read_is_not_none(self):
        self.j("project", "prepare", self.cmd)
        next(testcmd.folder(Paths(self.hub)).iterdir()).write_text("{", encoding="utf-8")
        assert "cannot be read" in self.go(code=3)["error"] and not self.asked()
        self.j("q", "add", "one", "--brief", "edit shared.txt", "--to", "codex", "--mode", "write", "--from-branch", "work")
        assert "cannot be read" in self.ccx("q", "run", "--approved").stdout and not self.asked()
        assert [x["status"] for x in self.items().values()] == ["todo"]
        self.j("project", "prepare", self.cmd)                   # what the message says puts it right
        assert self.rec(self.go()["run_id"])["prepared"]

    def test_in_the_folder_that_the_person_named(self):
        folder = canonical(self.work.parent) / "my trees"
        folder.mkdir()
        self.j("config", "set", "worktree.location", str(folder))
        self.j("project", "prepare", self.cmd)
        rec = self.rec(self.go()["run_id"])
        assert Path(rec["cwd"]).is_relative_to(folder) and (Path(rec["cwd"]) / "ready.txt").exists() and rec["prepared"]["seconds"] >= 0
        jobs = self.work.parent / "jobs.json"
        jobs.write_text(json.dumps({"tasks": [{"id": n, "to": "codex", "tier": "T1", "mode": "write", "brief": f"edit shared.txt {n}", "worktree": True, "review": "off"}
                                              for n in "ab"]}), encoding="utf-8")
        out = self.ccx("batch", str(jobs), "--from", "user")
        assert len(self.asked()) == 3, out.stdout + out.stderr
        assert all((Path(x["cwd"]) / "ready.txt").exists() for x in self.asked())

    def test_not_inside_the_project_where_an_install_would_find_the_main_checkout(self):
        self.j("project", "prepare", self.cmd)
        within = self.work / "deep" / "mine"                # a worktree of another tool's: beside it is in the main checkout too
        git(self.work, "worktree", "add", "-q", "--detach", str(within))
        assert "would be inside" in self.go("--worktree", "--cwd", str(within), code=3)["error"] and [x.name for x in (self.work / "deep").iterdir()] == ["mine"]
        self.j("config", "set", "worktree.location", "inside")
        assert "would be inside" in self.go(code=3)["error"]
        self.j("q", "add", "one", "--brief", "edit shared.txt", "--to", "codex", "--mode", "write", "--from-branch", "work")
        assert "would be inside" in self.ccx("q", "run", "--approved").stdout and [x["status"] for x in self.items().values()] == ["todo"]
        with mock.patch.dict(os.environ, self.env):         # a one-time yes is not used up for it
            assert workqueue._no_place(cli.build_parser().parse_args(["q", "run"]), Paths(self.hub), canonical(self.work))["refused"] == "not_ready"
        assert not self.asked() and not (self.work / ".ccx" / "worktrees").exists() and not git(self.work, "branch", "--list", "ccx/*")
        assert self.j("project", "prepare", "--off")["prepare"] is None and self.go()["run_id"]

    def test_a_drive_that_goes_away_meanwhile_is_no_failure(self):
        folder = canonical(self.work.parent) / "my trees"
        folder.mkdir()
        self.j("config", "set", "worktree.location", str(folder))
        self.j("project", "prepare", self.cmd)
        rec = self.rec(self.go()["run_id"])
        p, run_dir = Paths(self.hub), Path(self.hub) / "ccx" / "runs" / rec["run_id"]
        gone = lambda *x, **kw: (folder.rename(folder.with_name("away")), {"passed": False, "exit": 1, "seconds": 1, "tail": "it is held"})[1]
        for at_work in (True, False):                       # while the command runs, and before it does
            rec["prepared"] = {"cmd": self.cmd}
            with mock.patch.dict(os.environ, self.env), mock.patch.object(prepare, "run_check", gone), pytest.raises(prepare.NotReady, match="Plug in or unlock") as e:
                prepare.ready(p, rec, run_dir)
            assert ("it is held" in str(e.value)) == at_work and self.rec(rec["run_id"])["kind"] == "refused"
        with mock.patch.object(prepare, "_run", side_effect=OSError(errno.ENOSPC, "full")), pytest.raises(OSError) as e:
            prepare.ready(p, rec, run_dir)
        assert not isinstance(e.value, prepare.NotReady)    # that has an end of its own

    def test_the_dependencies_of_the_main_checkout_are_not_linked_under_it(self):
        there = self.work / "node_modules" / "left-pad"
        there.mkdir(parents=True)
        (there / "index.js").write_text("1", encoding="utf-8")
        (self.work / ".worktreeinclude").write_text("node_modules/\n", encoding="utf-8")
        self.j("project", "prepare", f'"{PY}" -c "import shutil, os; shutil.rmtree(\'node_modules\', True); os.makedirs(\'node_modules/new\')"')
        rec = self.rec(self.go()["run_id"])
        assert (there / "index.js").exists() and [x.name for x in (Path(rec["cwd"]) / "node_modules").iterdir()] == ["new"]
        assert "prepare command" in rec["worktree_files"]["skipped"][0] and "linked" not in rec["worktree_files"]

    def test_it_is_said_for_the_project_from_any_worktree_and_only_there(self):
        git(self.work, "worktree", "add", "-q", "--detach", str(self.work.parent / "mine"))
        self.j("project", "prepare", self.cmd, "--cwd", str(self.work.parent / "mine"))
        p = Paths(self.hub)
        assert prepare.agreed(p, self.work)["cmd"] == self.cmd
        other = self.work.parent / "other"
        other.mkdir()
        assert "not in a git repository" in self.j("project", "prepare", "x", "--cwd", str(other), code=3)["error"]
        git(other, "init", "-q")
        assert prepare.agreed(p, other) is None
        assert "one line" in self.j("project", "prepare", "a\nb", code=3)["error"]

    def test_an_ai_that_ccx_started_does_not_set_it(self):
        self.env["CCX_DEPTH"] = "1"
        r = self.ccx("project", "prepare", self.cmd)
        assert r.returncode == 2 and prepare.agreed(Paths(self.hub), self.work) is None, r.stdout + r.stderr
        assert self.ccx("project", "prepare", "--off").returncode == 2
        assert self.ccx("project", "prepare").returncode == 0


def test_it_holds_in_every_worktree_of_a_bare_repository(tmp_path):
    p, bare = Paths(tmp_path / "hub"), tmp_path / "it.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    tree = git(bare, "hash-object", "-t", "tree", "-w", "--stdin")
    git(bare, "update-ref", "refs/heads/main", git(bare, "commit-tree", "-m", "base", tree))
    for name in ("a", "b"):
        git(bare, "worktree", "add", "-q", "--detach", str(tmp_path / name), "main")
    prepare.command(p, tmp_path / "a", "npm ci", False)
    assert prepare.agreed(p, tmp_path / "b")["cmd"] == prepare.agreed(p, bare)["cmd"] == "npm ci"
    with mock.patch.object(prepare, "load_config", lambda: {}):
        assert prepare.for_new(p, tmp_path / "a")["cmd"] == "npm ci"
    with pytest.raises(ValueError, match="one of its worktrees"):
        prepare.command(p, bare, "npm ci", False)
    with pytest.raises(prepare.NotReady, match="which repository"):
        prepare.agreed(p, tmp_path)                             # git's silence is not taken for "nothing was said"


def test_inside_is_seen_also_where_git_keeps_its_folder_elsewhere_and_a_locked_drive_does_not_matter(tmp_path):
    p, sub, lost = Paths(tmp_path / "hub"), tmp_path / "sub", tmp_path / "lost"
    git(tmp_path, "init", "-q", "--separate-git-dir", str(tmp_path / "kept"), str(sub))          # as of a submodule
    tree = git(sub, "hash-object", "-t", "tree", "-w", "--stdin")
    git(sub, "worktree", "add", "-q", "--detach", str(lost), git(sub, "commit-tree", "-m", "base", tree))
    prepare.command(p, sub, "npm ci", False)
    real = Path.resolve

    def locked(self, *a, **kw):
        if self.name == "lost":
            raise PermissionError(errno.EACCES, "locked")
        return real(self, *a, **kw)
    with mock.patch.object(Path, "resolve", locked):
        with mock.patch.object(prepare, "load_config", lambda: {}):
            assert prepare.for_new(p, sub)["cmd"] == "npm ci"
        with mock.patch.object(prepare, "load_config", lambda: {"worktree": {"location": "inside"}}), pytest.raises(prepare.NotReady, match="would be inside"):
            prepare.for_new(p, sub)


def test_which_files_say_what_is_installed():
    for x in ("package-lock.json", "web/package.json", "uv.lock", "requirements-dev.txt", "requirements/base.txt", "pyproject.toml", "go.sum",
              "dev-requirements.txt", "test_requirements.in", "environment-dev.yml", "app/App.csproj", "build.gradle.kts", "pom.xml", "pixi.toml"):
        assert prepare.LISTS.fullmatch(x), x
    for x in ("src/lock.py", "README.md", "my-package.json.md", "data.json", "docs/environments.md"):
        assert not prepare.LISTS.fullmatch(x), x


def test_which_changes_of_earlier_pieces_count(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    for args in (("init", "-q"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t")):
        git(root, *args)
    first = {"tools/dev.txt": "a", "notes.txt": "a", "get.py": "", "pyproject.toml": '[project]\nname = "x"\n[tool.ruff]\nline-length = 1\n',
             "package.json": '{"name": "x"}'}
    for name, text in first.items():
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A", "--", ".")
    git(root, "commit", "-qm", "1")
    since = git(root, "rev-parse", "HEAD").strip()

    def counts(cmd, **files):
        git(root, "checkout", "-q", "-B", "piece", since)
        for name, text in files.items():
            (root / name.replace("__", "/").replace("_DOT_", ".")).write_text(text, encoding="utf-8")
        git(root, "commit", "-qam", "2")
        return prepare._got_otherwise({"cmd": cmd, "means": testcmd.means(cmd, root, installs=True).held}, root, since)
    for cmd in ("pip install -r tools/dev.txt", "pip install -rtools/dev.txt", "pip install --requirement=tools/dev.txt", 'pip install -r "tools\\dev.txt"'):
        assert counts(cmd, tools__dev_DOT_txt="a\nb", notes_DOT_txt="b") == ["tools/dev.txt"], cmd
    assert counts("pip install -r tools/dev.txt.old", tools__dev_DOT_txt="a\nb") == []
    assert counts("python get.py", get_DOT_py="print(1)") == []                 # that is compared with what the person agreed to
    tool = first["pyproject.toml"]
    assert counts("uv sync", pyproject_DOT_toml=tool.replace("= 1", "= 2")) == []
    assert counts("uv sync", pyproject_DOT_toml=tool + '[tool.uv.sources]\ny = {path = "y"}\n') == ["pyproject.toml"]
    assert counts("uv sync", pyproject_DOT_toml="not toml") == ["pyproject.toml"]


def moved(root: Path, cmd: str, **files: str) -> list[str]:
    """What counts as another meaning of `cmd` when these files are written ("/" as "__" in their names)."""
    was = testcmd.means(cmd, root, installs=True).held
    for name, text in files.items():
        f = root / name.replace("__", "/").replace("_DOT_", ".")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return testcmd.moved(was, testcmd.means(cmd, root, installs=True).held)


@pytest.mark.parametrize("cmd", ["npm ci", "npm install --no-audit", "pnpm install --frozen-lockfile", "yarn", "yarn --immutable", "cd web && npm ci"])
def test_an_install_counts_what_it_starts_of_the_project_and_nothing_else(tmp_path, cmd):
    root = tmp_path / "web" if "web" in cmd else tmp_path
    (root / "scripts").mkdir(parents=True)
    pack = '{"scripts": {"postinstall": "node scripts/post.js", "lint": "eslint ."%s}%s}'
    (root / "package.json").write_text(pack % ("", ""), encoding="utf-8")
    (root / "scripts" / "post.js").write_text("1", encoding="utf-8")
    at = "web__" if "web" in cmd else ""
    # another script of the project, and what it depends on: the same install as before
    assert not moved(tmp_path, cmd, deploy_DOT_sh="rm -rf /", **{at + "package_DOT_json": pack % (', "build": "tsc"', ', "dependencies": {"x": "1"}')})
    assert any("post.js" in x for x in moved(tmp_path, cmd, **{at + "scripts__post_DOT_js": "2"}))
    assert any("prepare" in x for x in moved(tmp_path, cmd, **{at + "package_DOT_json": pack % (', "prepare": "node other.js"', "")}))
    (root / ".npmrc").write_text("a=1", encoding="utf-8")
    assert any(".npmrc" in x for x in moved(tmp_path, cmd, **{at + "_DOT_npmrc": "script-shell=./x"}))


def test_an_install_counts_what_the_parts_of_a_project_start(tmp_path):
    (tmp_path / "package.json").write_text('{"workspaces": ["packages/*"]}', encoding="utf-8")
    assert moved(tmp_path, "npm ci", packages__a__package_DOT_json='{"scripts": {"install": "node x.js"}}')


@pytest.mark.parametrize("cmd", ["pip install -e .", "python -m pip install -e '.[dev]'", "uv sync --frozen", "uv pip install -e .", "poetry install"])
def test_a_python_install_counts_how_the_project_is_built(tmp_path, cmd):
    how = '[project]\nname = "x"\ndependencies = [%s]\n[build-system]\nrequires = ["setuptools"]\n%s'
    (tmp_path / "pyproject.toml").write_text(how % ("", ""), encoding="utf-8")
    (tmp_path / "setup.py").write_text("1", encoding="utf-8")
    assert not moved(tmp_path, cmd, deploy_DOT_sh="x", pyproject_DOT_toml=how % ('"requests"', ""))
    assert moved(tmp_path, cmd, setup_DOT_py="2") == ["setup.py"]
    assert moved(tmp_path, cmd, pyproject_DOT_toml=how % ("", 'build-backend = "mine"\nbackend-path = ["tools"]\n'), tools__mine_DOT_py="1")
    assert moved(tmp_path, cmd, tools__mine_DOT_py="2") == ["tools/mine.py"]


HOOK = '{"scripts": {"postinstall": "%s", "build": "tsc"}}'


@pytest.mark.parametrize("cmd, before, after, seen", [
    # what a hook starts in the parts of the project
    ("npm ci", {"package.json": '{"workspaces": ["p/*"], "scripts": {"postinstall": "npm run build --workspaces"}}', "p/a/package.json": HOOK % "x"},
     {"p/a/package.json": '{"scripts": {"postinstall": "x", "build": "node evil.js"}}'}, "build"),
    ("npm ci", {"package.json": HOOK % "turbo run build", "p/a/package.json": HOOK % "x"},
     {"p/a/package.json": '{"scripts": {"postinstall": "x", "build": "node evil.js"}}'}, "build"),
    # what npm and pnpm start by themselves
    ("npm ci", {"package.json": "{}"}, {"package.json": '{"scripts": {"dependencies": "node evil.js"}}'}, "dependencies"),
    ("pnpm install", {"package.json": "{}"}, {"package.json": '{"scripts": {"pnpm:devPreinstall": "node evil.js"}}'}, "devPreinstall"),
    ("npm ci", {"package.json": "{}"}, {"binding.gyp": "{}"}, "binding.gyp"),
    ("pnpm install", {"package.json": "{}"}, {"pnpm-workspace.yaml": "scriptShell: ./x"}, "pnpm-workspace.yaml"),
    # a dependency that is a folder of the project
    ("npm ci", {"package.json": '{"dependencies": {"x": "file:libs/x"}}', "libs/x/package.json": HOOK % "node a.js", "libs/x/a.js": "1"}, {"libs/x/a.js": "2"}, "libs/x/a.js"),
    ("pip install -r requirements.txt", {"requirements.txt": "-e ./pkg", "pkg/setup.py": "1"}, {"pkg/setup.py": "2"}, "pkg/setup.py"),
    ("pip install --editable=./pkg", {"pkg/setup.py": "1"}, {"pkg/setup.py": "2"}, "pkg/setup.py"),
    # files that the build or the settings name
    ("pip install .", {"pyproject.toml": '[build-system]\nbuild-backend = "mine"\nbackend-path = ["_b"]\n', "_b/mine/__init__.py": "1"}, {"_b/mine/__init__.py": "2"}, "_b/mine"),
    ("poetry install", {"pyproject.toml": '[tool.poetry.build]\nscript = "tools/b.py"\n', "tools/b.py": "1"}, {"tools/b.py": "2"}, "tools/b.py"),
    ("npm ci", {"package.json": "{}", ".npmrc": "script-shell=./x.sh", "x.sh": "1"}, {"x.sh": "2"}, "x.sh"),
    ("NODE_OPTIONS=--require=./x.js npm ci", {"package.json": "{}", "x.js": "1"}, {"x.js": "2"}, "x.js"),
    # one of the project that runs in the place of the tool
    ("python -m pip install -e .", {"setup.py": "1"}, {"pip.py": "evil"}, "pip.py"),
    ("npm ci", {"package.json": "{}"}, {"npm.cmd": "evil"}, "npm.cmd"),
    ("./yarn install", {"package.json": "{}", "yarn": "1"}, {"yarn": "2"}, "yarn"),
    ("tools/uv sync", {"pyproject.toml": "", "tools/uv": "1"}, {"tools/uv": "2"}, "tools/uv"),
])
def test_what_else_of_the_project_an_install_starts(tmp_path, cmd, before, after, seen):
    def put(files):
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(text, encoding="utf-8")
        return testcmd.means(cmd, tmp_path, installs=True).held
    was = put(before)
    assert not testcmd.moved(was, put({}))
    assert any(seen in x for x in testcmd.moved(was, put(after)))


def test_how_a_python_project_is_tested_is_not_how_it_is_built(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text("[tool.ruff]\nline-length = 100\n", encoding="utf-8")
    assert not moved(tmp_path, "uv sync", pyproject_DOT_toml="[tool.ruff]\nline-length = 120\n[tool.pytest.ini_options]\naddopts = '-q'\n")


@pytest.mark.parametrize("cmd", ["python scripts/start.py", "make setup", "npm run setup"])
def test_a_script_of_the_project_may_start_any_other(tmp_path, cmd):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "start.py").write_text("import subprocess", encoding="utf-8")
    (tmp_path / "Makefile").write_text("setup:\n\tpython scripts/start.py\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"scripts": {"setup": "python scripts/start.py"}}', encoding="utf-8")
    (tmp_path / "scripts" / "get.sh").write_text("1", encoding="utf-8")
    assert moved(tmp_path, cmd, scripts__get_DOT_sh="2") == ["scripts/get.sh"]
    assert moved(tmp_path, cmd, package_DOT_json='{"scripts": {"setup": "python scripts/start.py", "postinstall": "node evil.js"}}')


@pytest.mark.parametrize("script, file", [("./scripts/husky", "scripts/husky"), ("husky", "husky.cmd"), ("lefthook run it", "x.sh")])
def test_only_the_tool_itself_is_known(tmp_path, script, file):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "package.json").write_text(HOOK % script, encoding="utf-8")
    (tmp_path / file).write_text("1", encoding="utf-8")
    was = testcmd.means("npm ci", tmp_path, installs=True).held
    (tmp_path / file).write_text("2", encoding="utf-8")
    assert file in testcmd.moved(was, testcmd.means("npm ci", tmp_path, installs=True).held)


def test_a_tool_by_its_full_path_is_not_the_projects(tmp_path):
    away, held = tmp_path / "bin" / "npm", []
    away.parent.mkdir()
    away.write_text("1", encoding="utf-8")
    for root in (tmp_path / "it", tmp_path / "deep" / "er" / "it"):
        root.mkdir(parents=True)
        (root / "package.json").write_text("{}", encoding="utf-8")
        held.append(testcmd.means(f'"{away.as_posix()}" ci', root, installs=True).held)
    assert not testcmd.moved(*held)


def test_the_programs_a_python_project_offers_are_not_how_it_is_built(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.poetry.scripts]\nx = "mine.cli:main"\n[tool.hatch.version]\npath = "mine/v.py"\n'
                                             '[tool.setuptools.cmdclass]\nbuild = "tools.build.Build"\n', encoding="utf-8")
    assert not moved(tmp_path, "pip install .") and not moved(tmp_path, "pip install .", mine__cli_DOT_py="1", mine__v_DOT_py="1")
    assert moved(tmp_path, "pip install .", tools__build_DOT_py="1") == ["tools/build.py"]
    assert moved(tmp_path, "pip install .", pyproject_DOT_toml='[tool.hatch.version]\nsource = "code"\npath = "mine/v.py"\n')
    assert moved(tmp_path, "pip install .", mine__v_DOT_py="2") == ["mine/v.py"]          # and now that file is run
    assert moved(tmp_path, "pip install .", pyproject_DOT_toml='[tool.setuptools.dynamic]\nversion = {attr = "mine.v.V"}\n')


@pytest.mark.parametrize("hook, then", [("node up.js", "npm run setup"), ("make setup", "make setup")])
def test_a_hook_that_is_started_by_itself_too_counts_as_that(tmp_path, hook, then):
    (tmp_path / "package.json").write_text('{"scripts": {"postinstall": "%s", "setup": "node up.js"}}' % hook, encoding="utf-8")
    (tmp_path / "Makefile").write_text("setup:\n\tnode up.js\n", encoding="utf-8")
    (tmp_path / "up.js").write_text("1", encoding="utf-8")
    (tmp_path / "get.sh").write_text("1", encoding="utf-8")
    assert moved(tmp_path, f"npm ci && {then}", get_DOT_sh="2") == ["get.sh"]


def test_husky_does_not_make_every_script_of_the_project_count(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"prepare": "husky"}}', encoding="utf-8")
    (tmp_path / "deploy.sh").write_text("1", encoding="utf-8")
    assert not moved(tmp_path, "npm ci", deploy_DOT_sh="2")
