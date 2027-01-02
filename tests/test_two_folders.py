"""One job in two repositories (`ccx run --also FOLDER`, #2250): both are changed by one AI under one run, the receipt names what git
saw in each, and undo takes both back or neither. Fake CLIs only. What the real codex sandbox lets through is noted in
ccx/alongside.py."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import agents, alongside, beside, check_baseline, check_reach, firstchange, grant_dispatch, holds, ledger, notin, same_task, undoboth, waitlist, wholejob, workspace  # noqa: E402
from ccx.agents import codex as codex_agent  # noqa: E402
from ccx.config import Paths, load_config  # noqa: E402
from ccx.runners import proc_start  # noqa: E402
from ccx.api import Caller  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402
from test_api_reads import Api  # noqa: E402
from test_pictures import PNG, seen  # noqa: E402
from test_who_asks import a_process_beside_this_one  # noqa: E402

RUN = ("run", "--from", "user", "--tier", "T2", "--mode", "write", "--review", "off", "--no-ab", "--new")


def repo(at: Path) -> Path:
    at.mkdir(parents=True)
    at = at.resolve()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t"),
                 ("config", "core.autocrlf", "false"), ("config", "maintenance.auto", "false"), ("config", "gc.auto", "0")):
        subprocess.run(["git", *args], cwd=at, check=True)
    (at / "app.py").write_bytes(b"old\n")
    (at / "sub").mkdir()
    (at / "sub" / "deep.py").write_bytes(b"deep\n")
    commit(at)
    return at


def commit(at: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=at, check=True)
    subprocess.run(["git", "commit", "-qm", "x"], cwd=at, check=True)


class TwoFolders(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = (repo(Path(self.tmp.name) / "repos" / x) for x in ("server", "client", "third"))

    def go(self, *more, to="codex", env=None, write=None, run=RUN, cwd=None):
        """A job that changes one file and adds one on both sides, unless `write` says otherwise."""
        write = write if write is not None else {self.a / "app.py": "new a", self.a / "new_a.py": "1", self.b / "app.py": "new b", self.b / "new_b.py": "1"}
        return self.ccx(*run, *(("--to", to) if to else ()), *(("--cwd", str(cwd or self.a)) if run is RUN else ()), *more, "change both",
                        env={"FAKE_WRITE": ";".join(f"{k}={v}" for k, v in write.items()), **(env or {})})

    def out(self, *more, **kw):
        r = self.go(*more, **kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def both(self, *more, **kw):
        return self.out("--also", str(self.b), *more, **kw)

    def refused(self, *more, says, **kw):
        before = len(self.calls())
        r = self.go(*more, **kw)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(says, r.stdout + r.stderr)
        self.assertEqual(len(self.calls()), before, "no AI was started")

    def let_in(self) -> bool:
        """Did the last AI that was started get the second folder?"""
        argv = self.calls()[-1]["argv"]
        return str(self.b) in argv or f"sandbox_workspace_write.writable_roots={json.dumps([str(self.b)], ensure_ascii=False)}" in argv

    def undo(self, run, *more, code=0):
        r = self.ccx("undo", run, *more)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def text(self, at: Path) -> str | None:
        return at.read_text(encoding="utf-8") if at.exists() else None

    def files(self) -> list:
        return [self.text(x / n) for x, new in ((self.a, "new_a.py"), (self.b, "new_b.py")) for n in ("app.py", new)]


class TestBothAreChanged(TwoFolders):
    def test_the_receipt_and_the_record_name_what_git_saw_on_both_sides(self):
        for to in ("codex", "claude"):
            with self.subTest(to):
                out = self.both(to=to, env={"FAKE_FILES_CHANGED": "nothing-of-it.py"})       # what the AI says is not where it comes from
                want = [{"folder": str(x), "changed": ["app.py"], "new": [n]} for x, n in ((self.a, "new_a.py"), (self.b, "new_b.py"))]
                self.assertEqual(out["folders"], want)
                self.assertEqual(self.j("show", out["run_id"])["folders"], want)
                also = self.rec(out["run_id"])["also"]
                self.assertEqual((also["cwd"], also["files"]["new"], also["first_files"]["changed"]), (str(self.b), ["new_b.py"], ["app.py"]))
                self.undo(out["run_id"], "--apply")

    def test_the_ai_is_let_into_that_one_folder_and_told_of_it(self):
        self.both()
        argv = self.calls()[-1]["argv"]
        self.assertIn(f"sandbox_workspace_write.writable_roots={json.dumps([str(self.b)], ensure_ascii=False)}", argv)
        self.assertIn('sandbox_mode="workspace-write"', argv)
        self.assertIn(str(self.b), self.calls()[-1]["prompt"])
        self.both(to="claude", write={self.b / "app.py": "newer"})
        argv = self.calls()[-1]["argv"]
        self.assertIn(str(self.b), argv[argv.index("--add-dir"):])
        self.assertNotIn(str(self.c), json.dumps(argv))

    def test_a_picture_goes_along_with_it_and_with_what_goes_on(self):
        shot = Path(self.tmp.name) / "shot.png"
        shot.write_bytes(PNG)
        for to in ("codex", "claude"):
            with self.subTest(to):
                out = self.both("--image", str(shot), to=to)
                self.assertEqual((seen(self.calls()[-1])[0], out["pictures"], len(out["folders"])), ([PNG], f"shot.png; sent to {to}", 2))
                other = "claude" if to == "codex" else "codex"
                went_on = self.out("--after", out["run_id"], to=other, write={self.b / "app.py": to})
                self.assertEqual((seen(self.calls()[-1])[0], went_on["folders"][1]["changed"]), ([PNG], ["app.py"]))

    def test_a_job_in_one_folder_is_as_it_was(self):
        out = self.out(write={self.a / "app.py": "x"})
        self.assertIn("sandbox_workspace_write.writable_roots=[]", self.calls()[-1]["argv"])
        self.assertNotIn("folders", out)
        self.assertNotIn("also", self.rec(out["run_id"]))
        self.assertFalse((self.hub / "ccx" / "alongside").exists())

    def test_in_the_background_too(self):
        out = self.both("--bg", "--wait", "60")
        self.assertEqual([x["new"] for x in out["folders"]], [["new_a.py"], ["new_b.py"]])

    def test_who_changed_a_file_is_known_for_the_second_folder(self):
        run = self.both()["run_id"]
        self.assertIn(run, json.dumps(self.j("show", str(self.b / "new_b.py"))))
        self.assertIn(run, json.dumps(self.j("show", str(self.a / "new_a.py"))))

    def test_the_page_says_that_its_changes_are_the_first_folders_only(self):
        api = Api(Paths(self.hub))
        for write, said in ((None, True), ({self.a / "app.py": "x"}, False)):
            ran = self.both("--cwd", str(self.a), run=tuple(x for x in RUN if x != "--no-ab"), write=write)   # the page leaves trials out
            job = api.call("job", {"id": ran["run_id"]}, Caller("person"))
            self.assertIs(str(self.b) in job["data"].get("heed", ""), said, job)

    def test_a_change_there_alone_is_a_change(self):
        out = self.both(write={self.b / "app.py": "new b"})
        self.assertIn("client", out["diffstat"])
        self.assertEqual([x.get("changed") for x in out["folders"]], [None, ["app.py"]])


class TestWhatIsRefused(TwoFolders):
    def test_folders_that_do_not_go(self):
        plain = Path(self.tmp.name).resolve() / "plain"
        plain.mkdir()
        inner = repo(self.a / "vendor" / "inner")
        subprocess.run(["git", "worktree", "add", "-q", str(self.a.parent / "wt")], cwd=self.a, check=True)
        for at, says in ((self.a.parent / "none", "there is no folder"), (plain, "under git"), (self.a / "sub", "same repository"), (self.a, "same repository"),
                         (self.a.parent / "wt", "same repository"), (inner, "inside the other")):
            with self.subTest(at.name):
                self.refused("--also", str(at), says=says)

    def test_only_two_can(self):
        self.assertEqual([a.name for a in agents.all_adapters() if a.second_folder], ["codex", "claude"])
        for who in ("dsh", "antigravity", "nobody"):
            self.assertIn("only Claude Code and Codex can", beside.cannot(who, {}))
        self.assertIn("only Claude Code and Codex can", beside.cannot("x", {"providers": {"x": {"agent": "gemini"}}}))

    def test_ways_that_do_not_go(self):
        self.refused("--also", str(self.b), to="gemini", says="only Claude Code and Codex can")
        for more in (("--worktree",), ("--branch", "team/"), ("--from-branch", "main"), ("--worktree", "--from-branch", "main", "--branch", "team/")):
            with self.subTest(more):
                self.refused("--also", str(self.b), *more, says="--also does not go with --worktree yet, nor with --branch or --from-branch")
        self.refused("--also", str(self.b), "--mode", "read", says="may change files")
        first = self.both()["run_id"]
        self.refused("--also", str(self.c), "--after", first, run=(*RUN[:5],), says="--after does not go with --also")

    def test_a_dispatched_ai_cannot_name_one(self):
        self.refused("--also", str(self.b), env={"CCX_DEPTH": "1"}, says="only whoever leads")

    def test_the_first_change_of_the_second_project_waits_for_the_person(self):
        env = {"PYTHONPATH": os.pathsep.join(x for x in os.environ.get("PYTHONPATH", "").split(os.pathsep) if Path(x).name != "agreed")}
        firstchange._count_earlier()
        firstchange.agree(self.a)
        self.refused("--also", str(self.b), env=env, says=json.dumps(str(self.b))[1:-1])
        self.assertTrue([h for h in holds.holds("first") if h["cwd"] == str(self.b)])
        firstchange.agree(self.b)
        self.both(env=env)

    def test_another_job_at_work_there_holds_it_up(self):
        run = self.both()["run_id"]
        f = self.hub / "ccx" / "runs" / run / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        with a_process_beside_this_one() as going:
            f.write_text(json.dumps({**rec, "state": "running", "ccx_pid": going.pid, "ccx_start": proc_start(going.pid), "pid": going.pid,
                                     "cwd": str(self.b), "also": {"cwd": str(self.c)}}), encoding="utf-8")
            self.refused("--also", str(self.b), says=run)
            self.refused("--also", str(self.c), says=run)

    def test_l0_of_the_second_project_counts(self):
        run = self.both()["run_id"]
        (self.b / ".ccx").mkdir()
        (self.b / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        before = len(self.calls())
        for args, how in ((("--also", str(self.b)), {}), (("--after", run), {"run": RUN[:5]})):
            r = self.go(*args, **how)
            self.assertIn("L0", r.stdout + r.stderr)
            self.assertIn(f'"second_folder": {json.dumps(str(self.b))}', r.stdout)
        self.assertEqual(len(self.calls()), before)

    def test_a_git_folder_that_lies_in_the_other_one(self):
        subprocess.run(["git", "init", "-q", "--separate-git-dir", str(self.a / "elsewhere")], cwd=self.c, check=True)
        self.refused("--also", str(self.c), says="is inside the other repository")
        self.refused("--also", str(self.a), says="is inside the other repository", cwd=self.c)


class TestUndo(TwoFolders):
    OLD = ["old\n", None, "old\n", None]

    def test_both_or_neither(self):
        run = self.both()["run_id"]
        dry = self.undo(run)
        self.assertEqual((dry["restore"], dry["also"]["restore"], dry["also"]["folder"]), (["app.py"], ["app.py"], str(self.b)))
        self.assertEqual(self.files(), ["new a", "1", "new b", "1"])
        (self.b / "app.py").write_text("somebody since", encoding="utf-8")
        out = self.undo(run, "--apply", code=2)
        self.assertIn("nothing was changed in either folder", out["refused"])
        self.assertIn("--only", out["refused"])
        self.assertEqual(self.files(), ["new a", "1", "somebody since", "1"])
        (self.b / "app.py").write_text("new b", encoding="utf-8")
        self.undo(run, "--apply")
        self.assertEqual(self.files(), self.OLD)
        self.assertFalse(any(json.loads(self.undone(run).read_text(encoding="utf-8")).get(k) for k in ("not_restored", "left_untracked")))

    def undone(self, run):
        return self.hub / "ccx" / "runs" / run / "undone.json"

    def left(self, run, stray=False) -> list:
        done = json.loads(self.undone(run).read_text(encoding="utf-8"))
        if not stray:                     # a file of somebody else's: whether all is as before is not asked then
            self.assertEqual(done["as_before"], not done.get("not_restored"))
        return done.get("not_restored") or []

    def test_one_alone_and_then_the_rest(self):
        for only, after in ((self.a, ["old\n", None, "new b", "1"]), (self.b, ["new a", "1", "old\n", None])):
            with self.subTest(only.name):
                run = self.both()["run_id"]
                self.undo(run, "--apply", "--only", str(only))
                self.assertEqual(self.files(), after)
                self.assertEqual(self.left(run), [f"{self.b if only == self.a else self.a}: all it changed there"])
                self.undo(run, "--apply")
                self.assertEqual((self.files(), self.left(run)), (self.OLD, []))

    def test_a_folder_that_is_neither(self):
        r = self.ccx("undo", self.both()["run_id"], "--apply", "--only", str(self.c))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("neither of the two", r.stdout + r.stderr)
        self.assertEqual(self.files(), ["new a", "1", "new b", "1"])

    def test_one_that_changed_only_the_second_is_undone_after_it(self):
        run = self.both(write={self.b / "app.py": "new b"})["run_id"]
        self.undo(run, "--apply")
        self.assertEqual(self.files(), self.OLD)
        self.assertTrue(self.undone(run).exists())

    def test_the_second_fails_midway_and_the_same_command_does_the_rest(self):
        run = self.both()["run_id"]
        with mock.patch.object(workspace, "undo", side_effect=self.fails_there(workspace.undo)):
            out = undoboth.undo(Paths(self.hub), run, True)
        self.assertIn("only one side is done", out["refused"])
        self.assertEqual(self.files(), ["old\n", None, "new b", "1"])
        self.assertEqual(undoboth.undo_exit(out), 2)
        self.undo(run, "--apply")
        self.assertEqual(self.files(), self.OLD)

    def test_one_that_is_killed_midway_has_not_noted_more_than_it_did(self):
        run = self.both()["run_id"]
        with mock.patch.object(workspace, "undo", side_effect=self.fails_there(workspace.undo, KeyboardInterrupt())), self.assertRaises(KeyboardInterrupt):
            undoboth.undo(Paths(self.hub), run, True)
        self.assertEqual((self.files()[0], self.left(run)), ("old\n", [f"{self.b}: all it changed there"]))
        self.undo(run, "--apply")
        self.assertEqual((self.files(), self.left(run)), (self.OLD, []))

    def test_what_a_later_round_changed_there_counts(self):
        first = self.both(write={self.a / "app.py": "new a"})["run_id"]
        self.out("resume", first, to=None, run=(), write={self.b / "app.py": "new b"})
        self.undo(first, "--apply", "--only", str(self.a))
        self.assertEqual(self.left(first), [f"{self.b}: all it changed there"])

    def test_after_a_commit_in_the_first_alone_both_go_back_to_the_same_point(self):
        first = self.both()["run_id"]
        commit(self.a)
        second = self.out("resume", first, to=None, run=(), write={self.a / "app.py": "later a", self.b / "app.py": "later b"})["run_id"]
        self.undo(second, "--apply")
        self.assertEqual(self.files(), ["new a", "1", "new b", "1"])

    def test_a_run_that_goes_on_after_a_stray_new_file_is_undone_with_the_first_on_both_sides(self):
        for change in ({self.a / "app.py": "2", self.b / "later.py": "2"}, {self.a / "app.py": "2", self.b / "app.py": "2"}):
            with self.subTest(str(change)):
                first = self.both()["run_id"]
                (self.a / "stray.txt").write_text("mine", encoding="utf-8")
                later = self.out("resume", first, to=None, run=(), write=change)["run_id"]
                out = self.undo(first, "--apply")
                self.assertEqual((out["also_undone"], out["also"]["also_undone"]), ([later], [later]))
                self.assertEqual((self.files(), self.text(self.b / "later.py"), self.left(first, True), self.left(later, True)), (self.OLD, None, [], []))
                (self.a / "stray.txt").unlink()

    def test_one_side_first_and_then_the_rest_with_a_run_that_went_on(self):
        for of, change in ((0, "app.py"), (0, "later.py"), (1, "app.py")):       # which of the two is named first; what the later one changed
            with self.subTest(f"{of} {change}"):
                first = self.both()["run_id"]
                (self.a / "stray.txt").write_text("mine", encoding="utf-8")
                later = self.out("resume", first, to=None, run=(), write={self.a / change: "2", self.b / change: "2"})["run_id"]
                self.undo((first, later)[of], "--apply", "--only", str(self.b))
                self.assertEqual(self.left(later, True), [f"{self.a}: all it changed there"])
                self.undo(first, "--apply")
                self.assertEqual((self.files(), self.text(self.a / "later.py"), self.text(self.b / "later.py")), (self.OLD, None, None))
                self.assertEqual((self.left(first, True), self.left(later, True)), ([], []))
                self.assertNotIn("not_here", json.loads(self.undone(later).read_text(encoding="utf-8")))
                (self.a / "stray.txt").unlink()

    def test_a_run_that_only_read_in_between_parts_both_sides_alike(self):
        first = self.both()["run_id"]
        read = self.out("--after", first, "--mode", "read", to="codex", run=RUN[:3], write={})["run_id"]
        last = self.out("--after", read, "--mode", "write", to="codex", run=RUN[:3] + RUN[7:9], write={self.a / "a3.py": "3", self.b / "b3.py": "3"})["run_id"]
        self.undo(first, "--apply")
        self.assertEqual([self.text(self.a / "a3.py"), self.text(self.b / "b3.py")], ["3", "3"])
        self.assertFalse(self.undone(last).exists())

    def test_a_look_says_which_side_cannot_be_undone(self):
        run = self.both()["run_id"]
        self.b.rename(self.b.parent / "away")
        out = json.loads(self.ccx("undo", run).stdout)
        self.assertRegex(out["one_side"], f"--only \"?{re.escape(str(self.a))}")
        self.assertIn("cannot be looked at", out["also"]["refused"])
        self.a.rename(self.a.parent / "away2")
        self.assertNotIn("--only", self.undo(run, "--apply", code=2)["refused"])

    def test_one_folder_that_is_gone_does_not_hold_the_other(self):
        for gone, only, after in ((self.b, self.a, ["old\n", None]), (self.a, self.b, ["old\n", None])):
            with self.subTest(only.name):
                run = self.both()["run_id"]
                gone.rename(gone.parent / "away")
                out = self.undo(run, "--apply", code=2)
                self.assertRegex(out["refused"], f"--only \"?{re.escape(str(only))}")
                self.undo(run, "--apply", "--only", str(only))
                self.assertEqual([self.text(only / "app.py"), self.text(only / ("new_a.py" if only == self.a else "new_b.py"))], after)
                self.assertEqual(self.left(run), [f"{gone}: all it changed there"])
                (gone.parent / "away").rename(gone)
                self.undo(run, "--apply")
                self.assertEqual(self.files(), self.OLD)

    def test_the_ledger_is_the_one_there_is(self):
        """The undo of the second side is written there, and a row that waits beside it goes in there too."""
        run, p = self.both()["run_id"], Paths(self.hub)
        ledger._write_side(p, {"type": "dismiss", "run_id": "waits", "ts": 1.0})
        self.undo(run, "--apply", "--only", str(self.b))
        rows = [json.loads(x) for x in p.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["type"], r["run_id"]) for r in rows if r.get("type") in ("dismiss", "undo")], [("dismiss", "waits"), ("undo", run)])
        self.assertEqual([x.name for x in (self.hub / "ccx" / "alongside").iterdir()], ["runs"])

    def test_a_job_that_would_go_on_by_itself_does_not_say_so_any_more(self):
        run, p = self.both()["run_id"], Paths(self.hub)
        waitlist.write(p, {**waitlist.read(p), "runs": {run: {"at": 9e9}}})
        ledger.write_record(p.runs / run, {**self.rec(run), "go_on": {"at": 9e9}})
        with mock.patch.object(waitlist, "arm"):
            undoboth.undo(p, run, True, only=str(self.b))
        self.assertEqual((waitlist.listed(p), self.rec(run)["go_on"]["at"]), ({}, None))

    def test_what_the_second_side_kept_is_still_said_after_the_first(self):
        run = self.both()["run_id"]
        self.undo(run, "--apply", "--only", str(self.b))
        f = self.hub / "ccx" / "alongside" / "runs" / run / "undone.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "left_ignored": ["b.log"], "as_before": False}), encoding="utf-8")
        self.undo(run, "--apply", "--only", str(self.a))
        done = json.loads(self.undone(run).read_text(encoding="utf-8"))
        self.assertEqual((done["left_ignored"], done["as_before"]), ([f"{self.b}: b.log"], False))

    def test_what_does_not_go_together(self):
        run = self.both()["run_id"]
        for more in (("--piece", "x"), ("--only", str(self.b), "--wrong")):
            r = self.ccx("undo", run, "--apply", *more)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(self.files(), ["new a", "1", "new b", "1"])

    def fails_there(self, undo, how=None):
        def go(p, *args, **kw):
            if isinstance(p, beside.Beside):
                raise how or OSError("the disk went away")
            return undo(p, *args, **kw)
        return go


class TestGoingOn(TwoFolders):
    def on(self, *args, **kw):
        return self.out(*args, to=None, run=(), **kw)

    def test_the_second_folder_comes_along_and_undo_goes_back_to_before_the_first_round(self):
        for to in ("codex", "claude"):
            with self.subTest(to):
                first = self.both(to=to)["run_id"]
                out = self.on("resume", first, write={self.b / "later.py": "2"})
                self.assertTrue(self.let_in())
                self.assertEqual(out["folders"][1]["new"], ["later.py", "new_b.py"])
                self.undo(out["run_id"], "--apply")
                self.assertEqual([*self.files(), self.text(self.b / "later.py")], [*TestUndo.OLD, None])

    def test_it_goes_on_again_and_again_after_the_first_folder_alone_was_committed(self):
        run = self.both()["run_id"]
        commit(self.a)
        for n in "12":
            run = self.on("resume", run, write={self.a / f"a{n}.py": n, self.b / f"b{n}.py": n})["run_id"]
        self.undo(run, "--apply")
        self.assertEqual([*self.files(), *(self.text(d / f"{x}{n}.py") for d, x in ((self.a, "a"), (self.b, "b")) for n in "12")],
                         ["new a", "1", "new b", "1", None, None, None, None])

    def test_another_ai_takes_it_over_with_both(self):
        first = self.both()["run_id"]
        out = self.out("--after", first, to="claude", run=RUN[:5], write={self.b / "later.py": "2"})
        self.assertTrue(self.let_in())
        self.assertIn("new_b.py", self.calls()[-1]["prompt"])
        self.assertEqual(out["folders"][1]["new"], ["later.py", "new_b.py"])
        self.refused("--after", first, to="gemini", run=RUN[:5], says="only Claude Code and Codex can")

    def test_out_of_quota_only_one_of_the_two_that_can_goes_on(self):
        out = self.both(env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual([c["agent"] for c in self.calls() if c["prompt"]], ["codex", "claude"])
        self.assertEqual(out["folders"][1]["new"], ["new_b.py"])

    def test_it_stops_when_the_second_folder_is_not_as_it_was_left(self):
        first = self.both()["run_id"]
        (self.b / "app.py").write_text("somebody since", encoding="utf-8")
        self.refused("resume", first, to=None, run=(), says=f"is not as run {first} left it")
        self.undo(first, code=0)

    def test_one_that_was_cut_off_is_told_that_nobody_knows_who_edited_there(self):
        first = self.both()["run_id"]
        f = self.kept(first)
        f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k != "after"}), encoding="utf-8")
        self.on("resume", first, write={})
        self.assertIn("The run before you was cut off", self.calls()[-1]["prompt"])

    def test_it_stops_when_the_record_of_the_second_folder_is_damaged(self):
        first = self.both()["run_id"]
        self.kept(first).write_text("{", encoding="utf-8")
        self.refused("resume", first, to=None, run=(), says="cannot be read")

    def kept(self, run) -> Path:
        return self.hub / "ccx" / "alongside" / "runs" / run / "undo.json"

    def test_a_yes_does_not_cover_a_later_round_that_changed_only_the_second_folder(self):
        first = self.both()["run_id"]
        self.ccx("verify", first, "--ok", "1")
        self.assertTrue(self.rec(first)["verdict"]["ok"])
        later = self.on("resume", first, write={self.b / "later.py": "2"})["run_id"]
        self.assertNotIn("verdict", self.rec(later))
        p = Paths(self.hub)
        self.assertFalse(notin.only_spoke(p.runs / later, self.rec(later)))
        self.assertEqual(wholejob.in_work(p, [self.rec(later), self.rec(first)])[0]["run_id"], later)
        asked = self.on("resume", later, write={})["run_id"]
        self.assertTrue(notin.only_spoke(p.runs / asked, self.rec(asked)))

    def test_a_commit_there_stops_it_too(self):
        first = self.both()["run_id"]
        commit(self.b)
        self.refused("resume", first, to=None, run=(), says=f"is not as run {first} left it")


class TestIsItDone(TwoFolders):
    def test_a_check_that_passed_is_no_proof_for_the_second_folder(self):
        (self.a / "test_app.py").write_text("def test_x():\n    assert open('app.py').read()\n", encoding="utf-8")
        commit(self.a)
        check = ("--check", f'"{sys.executable}" -m pytest -q test_app.py')
        out = self.both(*check)
        self.assertEqual(out["check"]["status"], "unconfirmed")
        self.assertIn(str(self.b), out["check"]["weak"])
        self.undo(out["run_id"], "--apply")
        out = self.both(*check, write={self.a / "app.py": "new a"})
        self.assertNotEqual(out["check"].get("status"), "unconfirmed")

    def checked(self, asks: str, *more, cmd="-m pytest -q test_both.py", write=None, env=None):
        """One job with a check in the first folder, `asks` its only test; then what the answer says of it."""
        write = write or {"app.py": "new a", "new_a.py": "1", "../client/app.py": "new b", "../client/new_b.py": "1"}      # no full path in a variable
        (self.a / "test_both.py").write_text(f"from pathlib import Path\n\n\ndef test_x():\n    {asks}\n", encoding="utf-8")
        commit(self.a)
        out = self.both("--check", f'"{sys.executable}" {cmd}', *more, write=write, env=env)
        self.assertEqual([*(self.hub / "ccx" / "runs").glob("*/baseline-tree-*")], [])
        return out, out["check"]

    def test_it_is_when_it_fails_without_what_was_changed_there(self):
        for asks in ("assert Path('../client/app.py').read_text() == 'new b'", "assert Path('../client/new_b.py').exists()"):
            with self.subTest(asks):
                out, check = self.checked(asks)
                self.assertEqual((check.get("status"), check["reached_beside"]), (None, "yes"), check)
                self.assertNotIn("weak", check)
                self.assertEqual(self.files(), ["new a", "1", "new b", "1"])
                self.undo(out["run_id"], "--apply")

    def test_the_copies_have_what_each_of_the_two_names_for_a_new_worktree(self):
        for at, name in ((self.a, "of_a"), (self.b, "of_b")):
            (at / ".gitignore").write_text("node_modules\n", encoding="utf-8")
            (at / ".worktreeinclude").write_text("node_modules\n", encoding="utf-8")
            (at / "node_modules" / name).mkdir(parents=True)
            (at / "node_modules" / name / "x.js").write_text("1", encoding="utf-8")
        commit(self.b)
        there = "Path('node_modules/of_a/x.js').exists() and Path('../client/node_modules/of_b/x.js').exists()"
        out, check = self.checked(f"assert {there}\n    assert Path('../client/app.py').read_text() == 'new b'")
        if os.name == "nt" and check["reached_beside"] == "unknown" and not os.environ.get("CI"):
            self.skipTest("this account cannot make symbolic links")
        self.assertEqual((check.get("status"), check["reached_beside"]), (None, "yes"), check)
        for at, name in ((self.a, "of_a"), (self.b, "of_b")):
            self.assertTrue((at / "node_modules" / name / "x.js").exists(), "the copies are gone, not what they lead to")

    def test_a_file_that_the_copy_got_may_say_where_the_second_one_is(self):
        (self.a / ".gitignore").write_text("local.json\n", encoding="utf-8")
        (self.a / ".worktreeinclude").write_text("local.json\n", encoding="utf-8")
        (self.a / "local.json").write_text(json.dumps({"client": str(self.b)}), encoding="utf-8")
        out, check = self.checked("import json; assert Path(json.loads(Path('local.json').read_text(encoding='utf-8'))['client'], 'app.py').read_text() == 'new b'")
        self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "unknown"), check)
        self.assertIn("local.json says where", check["reached_beside_why"])

    def test_however_that_file_writes_the_way(self):
        there, f = "C:/work/repos/client", self.a / "x.txt"
        for text, says in (("d: C:/work/repos/client/app.py", "x.txt"), (r"C:\WORK\Repos\Client", "x.txt"), (r'{"at": "C:\\work\\repos\\client"}', "x.txt"),
                           ("C:/work/repos/server", None), ("client", None)):
            for encoding in ("utf-8", "utf-16"):
                with self.subTest(text, encoding=encoding):
                    f.write_bytes(text.encode(encoding))
                    self.assertEqual(check_reach._goes_there([], there, [str(f)]), says)
        self.assertEqual(check_reach._goes_there([], there, [str(self.a / "gone.txt")]), "gone.txt")

    def test_no_baseline_of_the_first_alone_calls_it_an_old_failure(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8", newline="") as f:
            f.write('[check]\nbaseline = "on_fail"\n')
        out, check = self.checked("assert Path('../client/app.py').read_text() == 'old\\n'")      # the job breaks it
        self.assertEqual((check["passed"], check["baseline_comparison"]), (False, "Unknown"), check)
        self.assertNotEqual(out.get("kind"), "check_baseline_failed")

    def test_it_is_not_when_it_passes_without_that_too(self):
        out, check = self.checked("assert Path('../client/app.py').exists() and Path('app.py').read_text() == 'new a'")
        self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "no"))
        self.assertIn(f"does not test what changed in {self.b}", check["weak"])

    def test_it_is_not_known_when_the_check_goes_to_the_folder_itself(self):
        for asks, why in ((f"assert Path({str(self.b)!r}, 'app.py').read_text() == 'new b'", "test_both.py says where"),
                          (f"assert Path({self.b.as_posix()!r}, 'app.py').exists()", "test_both.py says where"),
                          ("import os; assert Path(os.environ['CLIENT'], 'app.py').read_text() == 'new b'", "the variable CLIENT says where"),
                          ("import pytest; Path('../client/node_modules').exists() or pytest.skip('no')", "no test was seen to run"),
                          ("pass\n\n\ndef test_y():\n    import pytest; Path('../client/node_modules').exists() or pytest.skip('no')", "there 1 tests passed, not 2"),
                          ("assert Path('../client/app.py').read_text() == 'new b' and Path('../third/app.py').exists()", "does not pass with the change either")):
            with self.subTest(asks):
                (self.b / "node_modules").mkdir(exist_ok=True)
                (self.b / "node_modules" / ".gitignore").write_text("*", encoding="utf-8")
                out, check = self.checked(asks, env={"CLIENT": str(self.b)} if "CLIENT" in asks else None)
                self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "unknown"), check)
                self.assertIn(why, check["weak"])
                self.undo(out["run_id"], "--apply")

    def test_a_script_of_the_other_side_that_the_command_names_is_no_change_it_tests(self):
        py = Path(sys.executable).as_posix()
        for cmd, more in (("../client/verify.py", {"../client/verify.py": "print(1)"}), ("app.py", {"app.py": "print(1)", "../client/app.py": "print(2)"}),
                          (f'-m pytest -q && cd ../client && "{py}" .', {"../client/__main__.py": "print(1)"}),
                          (f'-m pytest -q && (cd ../client && "{py}" verify.py)', {"../client/verify.py": "print(1)"}),
                          (f"""-c "import subprocess, sys; sys.exit(subprocess.call([sys.executable, '../client/verify.py', '--fast']))" """, {"../client/verify.py": "print(1)"})):
            with self.subTest(cmd):
                out, check = self.checked(f"assert {cmd!r}", cmd=cmd, write={"../client/api.py": "x = 1", **more})
                self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "unknown"), check)
                self.undo(out["run_id"], "--apply")

    def test_tests_that_the_job_wrote_there_are_looked_at_by_the_person(self):
        out, check = self.checked("pass", cmd="-m pytest -q ../client/test_new.py",
                                  write={"../client/api.py": "x = 1", "../client/test_new.py": "from api import x\n\n\ndef test_x():\n    assert x == 1\n"})
        self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "yes"), check)
        self.assertIn("(test_new.py): look at those", check["weak"])

    def test_a_usual_command_names_no_file_by_the_way(self):
        (self.b / "test_old.py").write_text("from client import x\n\n\ndef test_x():\n    assert x == 2\n", encoding="utf-8")
        for name in ("client.py", "api.py"):
            (self.b / name).write_text("x = 1\n", encoding="utf-8")
        commit(self.b)
        py = Path(sys.executable).as_posix()
        for cmd in (f'-m pytest -q && cd ../client && "{py}" -m pytest -q', f'-m pytest -q && "{py}" -m pytest -q ../client/test_old.py'):
            with self.subTest(cmd):
                out, check = self.checked(f"assert {cmd!r}", cmd=cmd, write={"../client/client.py": "x = 2  # unittest", "../client/api.py": "x = 2", "../client/new.md": "unittest"})
                self.assertEqual((check.get("status"), check["reached_beside"], check.get("weak")), (None, "yes", None), check)
                self.undo(out["run_id"], "--apply")

    def test_other_tests_that_the_job_wrote_there_are_looked_at_too(self):
        test = ("import unittest\nfrom pathlib import Path\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        self.assertEqual(Path(__file__).with_name('app.py').read_text(), 'new b')\n")
        py = Path(sys.executable).as_posix()
        for name, cmd in (("checks.py", f'-c pass && cd ../client && "{py}" -m unittest checks'), ("verify.py", f'-c pass && cd ../client && "{py}" -m pytest -q verify.py')):
            with self.subTest(cmd):
                out, check = self.checked(f"assert {cmd!r}", cmd=cmd, write={"../client/app.py": "new b", f"../client/{name}": test})
                self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "yes"), check)
                self.assertIn(f"({name}): look at those", check["weak"])
                self.undo(out["run_id"], "--apply")

    def test_the_whole_output_is_looked_at_for_a_test_that_failed(self):
        fails = "import sys; ok = Path('../client/app.py').read_text() == 'new b'; %s; print('x\\n' * 2000, file=sys.stderr); sys.exit(not ok)"
        # the person is told of the failure itself; why nothing is said of the second folder stands beside it
        for says, reached, weak, why in (("print('1 passed in 0.1s' if ok else '1 failed in 0.1s')", "yes", None, None),
                                         ("print('1 failed in 0.1s')", "unknown", "its report says that a test failed (1 failed in 0.1s)",
                                          "it says that a test failed also when it passes")):
            with self.subTest(says):
                out, check = self.checked(fails % says, cmd='-c "from test_both import test_x; test_x()"')
                self.assertEqual(check["reached_beside"], reached, check)
                if why:
                    self.assertEqual(check["status"], "unconfirmed", check)
                    self.assertIn(weak, check["weak"])
                    self.assertIn(why, check["reached_beside_why"])
                self.undo(out["run_id"], "--apply")

    def test_a_script_of_its_own_that_asks_for_the_change_is_no_test_that_failed(self):
        out, check = self.checked("pass", cmd="../client/verify.py", write={"../client/api.py": "x = 1", "../client/verify.py": "import api"})
        self.assertEqual((check["status"], check["reached_beside"]), ("unconfirmed", "unknown"), check)
        self.assertIn("no test was seen to fail", check["weak"])

    def test_in_folders_of_the_two_repositories_and_with_the_first_side_asked_too(self):
        for at in (self.a, self.b):
            (at / "sub").mkdir(exist_ok=True)
            (at / "sub" / "x.py").write_text("old", encoding="utf-8")
        (self.a / "sub" / "test_x.py").write_text("from pathlib import Path\n\n\ndef test_x():\n    assert Path('x.py').read_text() == "
                                                  "Path('../../client/sub/x.py').read_text() == 'new'\n", encoding="utf-8")
        for at in (self.a, self.b):
            commit(at)
        (self.hub / "ccx").mkdir(exist_ok=True)
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8", newline="") as f:
            f.write('[check]\nsensitivity = "reach"\n')
        out = self.out("--cwd", str(self.a / "sub"), "--also", str(self.b / "sub"), "--check", f'"{sys.executable}" -m pytest -q test_x.py',
                       run=tuple(RUN), cwd=self.a / "sub", write={"x.py": "new", "../../client/sub/x.py": "new"})
        self.assertEqual((out["check"].get("status"), out["check"]["reached"], out["check"]["reached_beside"]), (None, "yes", "yes"), out["check"])

    def test_the_way_from_one_copy_to_the_other_is_as_between_the_folders(self):
        for one, other in (("w/a", "w/b"), ("w/x/a", "w/b"), ("w/a", "w/y/z/b")):
            top = self.hub / "copies"
            got = check_baseline._side_by_side(top, str(self.hub / one), str(self.hub / other))
            self.assertEqual(os.path.relpath(got[1], got[0]), os.path.relpath(self.hub / other, self.hub / one))
        with self.assertRaises(OSError):
            check_baseline._side_by_side(top, str(self.hub / "a/b/c/d"), str(self.hub / "e/f/g/h"))

    def test_nor_for_what_was_changed_there_before_a_new_start(self):
        (self.a / "test_app.py").write_text("def test_x():\n    assert open('app.py').read()\n", encoding="utf-8")
        commit(self.a)
        run = self.both()["run_id"]
        commit(self.a)
        for n in "12":
            out = self.out("resume", run, "--check", f'"{sys.executable}" -m pytest -q test_app.py', to=None, run=(), write={self.a / "app.py": n})
            run = out["run_id"]
            self.assertEqual(out["check"]["status"], "unconfirmed")

    def test_nor_when_the_session_only_answers_a_message(self):
        p = Paths(self.hub)
        for write, there in (({self.a / "app.py": "x"}, None), (None, True)):
            rec = self.rec(self.both(write=write)["run_id"])
            req = SimpleNamespace(mode="write", also=None, worktree=False, own_folder=False, provider=None, to="codex", cwd=self.a, not_agent=None, resume_run=rec["run_id"])
            self.assertIs(alongside.of(p, load_config(p), req, rec, None).snap.get("changed_before"), there)

    def test_nor_is_one_that_a_run_which_only_reads_has_run(self):
        (self.a / "test_app.py").write_text("def test_x():\n    assert open('app.py').read()\n", encoding="utf-8")
        commit(self.a)
        run = self.both()["run_id"]
        out = self.out("--after", run, "--mode", "read", "--check", f'"{sys.executable}" -m pytest -q test_app.py', to="codex", run=RUN[:3], write={})
        self.assertEqual(out["check"]["status"], "unconfirmed")

    def test_a_record_that_cannot_be_written_there_leaves_that_of_the_first_whole(self):
        side = alongside.Second(Paths(self.hub), self.b, workspace.undo_snapshot(self.b), named=str(self.b))
        record = {"run_id": "x", "diffstat": "no changes", **side.first_words()}
        side.begin(record)
        (self.b / "app.py").write_text("new b", encoding="utf-8")
        with mock.patch.object(alongside, "mark_run_end", side_effect=OSError("full")):
            side.end(record, workspace.undo_snapshot(self.a), False)
        self.assertEqual((record["also"]["files"]["changed"], record["also"]["end_not_noted"]), (["app.py"], "OSError: full"))

    def test_a_new_file_beside_the_folder_named_is_told_to_the_reviewer(self):
        self.out("--also", str(self.b / "sub"), "--review", "on", run=(*RUN[:7], *RUN[9:], "--cwd", str(self.a)), write={self.b / "sub" / "deep.py": "x", self.b / "beside.py": "y"})
        asked = next(c["prompt"] for c in self.calls() if "[ccx review" in c["prompt"])
        self.assertIn(f"{self.b.as_posix()}/sub/deep.py", asked)
        self.assertIn(f"{self.b.as_posix()}/beside.py", asked)

    def test_the_reviewer_gets_both_sides(self):
        out = self.both("--review", "on", run=(*RUN[:7], *RUN[9:], "--cwd", str(self.a)))
        asked = next(c["prompt"] for c in self.calls() if "[ccx review" in c["prompt"])
        top = self.b.as_posix()
        for x in (f"+++ b/{top}/app.py", f"+++ b/{top}/new_b.py", "+++ b/app.py", "second repository"):
            self.assertIn(x, asked)
        self.assertIn(out["review"]["verdict"], ("pass", "issues"))


class TestTheParts(TwoFolders):
    def test_a_yes_is_for_one_folder_wherever_it_is_typed(self):
        def op(also, at):
            old = os.getcwd()
            os.chdir(at)
            try:
                return grant_dispatch.operation(Paths(self.hub), SimpleNamespace(cmd="run", brief=["x"], cwd=str(self.a), project=None, mode="write", role=None, also=also, _explicit=set()))["payload"]
            finally:
                os.chdir(old)
        self.assertEqual(op("../client", self.a)["also"], str(self.b))
        self.assertNotEqual(op("../client", self.a), op("../client", self.b / "sub"))
        self.assertNotIn("also", op(None, self.a))

    def test_another_second_folder_is_another_task(self):
        keys = [same_task.key(SimpleNamespace(cwd=str(self.a), **more), "x") for more in ({}, {"also": None}, {"also": str(self.b)}, {"also": str(self.c)})]
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(len({*keys}), 3)

    def test_a_step_that_begins_anew_keeps_it(self):
        from ccx.commands import delegation
        run, got = self.both()["run_id"], []
        with mock.patch.object(delegation, "_run_step", side_effect=lambda req, *_: got.append(req) or {**self.rec(run)}), mock.patch.object(delegation, "_out"):
            for mode in ("write", "read"):
                delegation._restart_step(Paths(self.hub), SimpleNamespace(caller="user", task="t"), self.a, {"n": 1, "title": "x"},
                                         {**self.rec(run), "mode": mode}, "go on", None)
        self.assertEqual([x.also for x in got], [self.b, None])

    def test_who_can(self):
        self.assertEqual(beside.able(["gemini", "claude", "codex", "odd"], {"providers": {"odd": {"agent": "codex", "args": ["-c", "sandbox_workspace_write.writable_roots=[]"]}}}), ["claude", "codex"])

    def test_odd_names_and_files_that_are_not_text(self):
        diff = 'diff --git "a/x\\ty.py" "b/x\\ty.py"\n--- "a/x\\ty.py"\n+++ "b/x\\ty.py"\n@@ -1 +1 @@\n-1\n+2\ndiff --git a/p.bin b/p.bin\nindex 1..2\nBinary files a/p.bin and b/p.bin differ\n'
        self.assertEqual(alongside._from_top(diff, "/b/"),
                         'diff --git "a//b/x\\ty.py" "b//b/x\\ty.py"\n--- "a//b/x\\ty.py"\n+++ "b//b/x\\ty.py"\n@@ -1 +1 @@\n-1\n+2\n'
                         'diff --git a//b/p.bin b//b/p.bin\nindex 1..2\nBinary files a//b/p.bin and b//b/p.bin differ\n')

    def test_the_diff_there_is_named_from_the_top(self):
        diff = "diff --git a/x y.py b/x y.py\nindex 1..2 100644\n--- a/x y.py\n+++ b/x y.py\n@@ -1 +1 @@\n---- a/no\n+--- a/no\n\n--- /dev/null\n+++ b/n.py\n+--- a/no\n"
        self.assertEqual(alongside._from_top(diff, "/b/"),
                         "diff --git a//b/x y.py b//b/x y.py\nindex 1..2 100644\n--- a//b/x y.py\n+++ b//b/x y.py\n@@ -1 +1 @@\n---- a/no\n+--- a/no\n\n"
                         "--- /dev/null\n+++ b//b/n.py\n+--- a/no\n")

    def test_codex_keeps_the_persons_own_folders_when_its_own_settings_rule(self):
        home = Path(self.tmp.name) / "codex-home"
        home.mkdir(exist_ok=True)
        (home / "config.toml").write_text('[sandbox_workspace_write]\nwritable_roots = ["/mine"]\n', encoding="utf-8")
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        self.assertEqual(codex_agent.reach_args("config", Path("/b")), ["-c", f'sandbox_workspace_write.writable_roots={json.dumps(["/mine", str(Path("/b"))])}'])
        self.assertEqual(codex_agent.reach_args("config"), [])
        self.assertEqual(codex_agent.reach_args("config", Path("/b"), False), ["-c", f'sandbox_workspace_write.writable_roots={json.dumps([str(Path("/b"))])}'])
        off = {"clean": False}
        self.assertTrue(codex_agent.reads_own_config({}, off, False, []))
        for extra, lean, args in (({"CODEX_HOME": "x", "CODEX_SQLITE_HOME": "x"}, False, []), ({}, True, []), ({}, False, ["--ignore-user-config"])):
            self.assertFalse(codex_agent.reads_own_config(extra, off, lean, args))
