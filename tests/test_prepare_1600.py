"""One command of the person's gets a new worktree ready before its agent starts (#1600): theirs alone, and no agent starts
in a folder that is half ready."""
import sys
from pathlib import Path

from ccx import prepare, testcmd
from ccx.config import Paths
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
        rid = self.go()["run_id"]
        self.j("undo", rid, "--apply")
        wt = Path(self.rec(rid)["cwd"])
        assert (wt / "made.txt").exists() and (wt / "shared.txt").read_text(encoding="utf-8").strip() == "base"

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
        assert "get.py" in out["error"] and "give the command again" in out["error"] and not self.asked()
        self.j("project", "prepare", self.cmd)
        assert (Path(self.rec(self.go()["run_id"])["cwd"]) / "ready.txt").read_text(encoding="utf-8") == "other"

    def test_one_that_cannot_be_read_is_not_none(self):
        self.j("project", "prepare", self.cmd)
        next(testcmd.folder(Paths(self.hub)).iterdir()).write_text("{", encoding="utf-8")
        assert "cannot be read" in self.go(code=3)["error"] and not self.asked()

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
