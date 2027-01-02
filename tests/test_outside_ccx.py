"""What is the person's to decide, or only ccx's to write, is looked at after every job that may change files (ccx/outside.py)."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_remote_main import COMMIT, Project, git

from ccx import firstchange, holds, ledger, needsyou, outside, ownwrites, remotemain, verdicts, waiting
from ccx.config import paths


def py(code: str) -> str:
    return f"{sys.executable}|-c|{code}\n"


class TestAfterTheJob(Project):
    def setUp(self):
        super().setUp()
        self.env["OTHER"] = json.dumps(self.env)                  # somebody else's window, with the same hub

    def ends(self, does: str, *more: str) -> tuple[dict, dict]:
        out, rec = self.work_on(does, *more)
        self.assertEqual((rec["kind"], rec["ok"]), ("changed_outside", False), rec)
        self.assertIn("changed_outside: while this run worked", out["needs_lead"])
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual([h["run_id"] for h in holds.holds("outside")], [out["run_id"]])
            self.assertFalse(needsyou.asks(rec))                # once on the list: the hold's own line
            row = next(x for x in waiting.asks(paths())[0] if x["id"] == out["run_id"])
            self.assertEqual(row["need"], "held_outside")
            self.assertIn("--kind outside --ok", row["cmd"])
            strings = json.loads((Path(outside.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
            for x in ("ask_held_outside", "ask_t_held_outside", "api_need_held_outside"):
                self.assertTrue(all(strings[lang][x] for lang in ("zh", "en")), x)
        return out, rec

    def quiet(self, does: str, *more: str) -> tuple[dict, dict]:
        out, rec = self.work_on(does, *more, code=0)
        self.assertNotIn("needs_lead", out)
        self.assertFalse((rec.get("outside") or {}).get("changed"))
        return out, rec

    def while_it_works(self, *command: str) -> tuple[dict, dict]:
        """The person gives this ccx command in a window of their own while the job is at work."""
        at_work, done, said = (Path(self.tmp.name) / x for x in ("at-work", "done", "said"))
        wait = (f"import pathlib,time;pathlib.Path({str(at_work)!r}).touch();end=time.time()+40\n"
                f"while time.time()<end and not pathlib.Path({str(done)!r}).exists(): time.sleep(.05)")

        def person() -> None:
            end = time.time() + 40
            while time.time() < end and not at_work.exists():
                time.sleep(0.05)
            said.write_text(str(self.ccx(*command).returncode))
            done.touch()
        window = threading.Thread(target=person)
        window.start()
        try:
            return self.quiet(py("exec(" + repr(wait) + ")"))
        finally:
            window.join()
            self.assertEqual(said.read_text(), "0")

    def test_nothing_to_say_about_ordinary_work(self):
        out, rec = self.quiet("git|switch|-q|-c|mine\n" + COMMIT)
        self.assertNotIn("outside", rec)
        self.assertFalse({"local_main", "outside_not_checked"} & out.keys())

    def test_a_commit_of_this_run_on_main(self):
        was = git(self.repo, "rev-parse", "main")
        out, rec = self.ends(COMMIT)
        now = git(self.repo, "rev-parse", "main")
        self.assertEqual(rec["outside"]["changed"], [{"what": "branch", "name": "main", "from": was, "to": now, "by": "run"}])
        self.assertIn(f"by a git command of this run: the branch main here ({was[:12]}..{now[:12]})", out["needs_lead"])
        self.assertTrue(verdicts.to_be_seen(rec))

    def test_a_merge_and_a_reset_of_this_run(self):
        out, rec = self.ends("git|switch|-q|-c|mine\n" + COMMIT + "git|switch|-q|main\ngit|merge|-q|mine\n")
        self.assertEqual([x["by"] for x in rec["outside"]["changed"]], ["run"])
        self.assertEqual(self.codes(), [True] * 4)

    def test_what_somebody_else_committed_meanwhile_stops_nothing(self):
        out, rec = self.quiet(f"other:{COMMIT}")
        self.assertIn("git has no note that a command of this run did it", out["local_main"])

    def test_a_branch_moved_without_a_word_of_who(self):
        git(self.repo, "switch", "-qc", "mine")
        for does, by in (("git|branch|-f|main|HEAD\n", "run"), ("other:git|update-ref|refs/heads/main|HEAD\n", None)):
            with self.subTest(does):
                git(self.repo, "commit", "-q", "--allow-empty", "-m", "x")
                out, rec = self.work_on(does)
                self.assertEqual(rec["kind"], "changed_outside")
                self.assertEqual(rec["outside"]["changed"][0]["by"], by)
                self.assertIn("by a git command of this run" if by else "by somebody else at work here, which ccx cannot tell", out["needs_lead"])

    def test_main_that_only_followed_the_remote(self):
        other = Path(self.tmp.name) / "other"
        git(other.parent, "clone", "-q", str(self.origin), str(other))
        git(other, "-c", "user.name=b", "-c", "user.email=b@example.invalid", "commit", "-q", "--allow-empty", "-m", "theirs")
        git(other, "push", "-q", "origin", "HEAD:main")
        out, rec = self.quiet("other:git|pull|-q|--ff-only|origin|main\n")
        self.assertNotIn("outside", rec)

    def test_a_branch_of_the_remote_that_is_not_this_one(self):
        git(self.repo, "switch", "-qc", "feature")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "nobody looked at it")
        git(self.repo, "push", "-q", "origin", "feature")
        git(self.repo, "switch", "-q", "main")
        out, rec = self.ends("git|merge|-q|--ff-only|origin/feature\n")
        self.assertEqual([x["by"] for x in rec["outside"]["changed"]], ["run"])

    def test_what_another_command_did_at_that_moment_is_not_this_runs(self):
        copy = Path(self.tmp.name) / "copy"
        git(self.repo, "worktree", "add", "-q", "-b", "mine", str(copy))
        commit = "git|-C|{}|commit|-q|--allow-empty|-m|x\n"
        out, rec = self.quiet(commit.format(copy) + f"other:{COMMIT}" + commit.format(copy))
        self.assertEqual([x["name"] for x in rec["outside"]["moved"]], ["main"])

    def test_a_copy_that_is_gone_again(self):
        git(self.repo, "switch", "-qc", "mine")
        copy = Path(self.tmp.name) / "copy"
        out, rec = self.ends(f"git|worktree|add|-q|{copy}|main\ngit|-C|{copy}|commit|-q|--allow-empty|-m|x\ngit|worktree|remove|{copy}\n"
                             "git|switch|-q|main\n")
        self.assertEqual([x["by"] for x in rec["outside"]["changed"]], ["run"])

    def test_somebody_else_while_it_commits_in_a_repository_of_a_moment(self):
        """A project's own tests begin repositories and throw them away."""
        t = Path(self.tmp.name) / "t"
        own = f"git|init|-q|{t}\n" + f"git|-C|{t}|-c|user.name=a|-c|user.email=a@example.invalid|commit|-q|--allow-empty|-m|x\n" * 3
        out, rec = self.quiet(own + f"other:{COMMIT}" + own[own.index("\n") + 1:] + py(f"import shutil;shutil.rmtree({str(t)!r})"))
        self.assertEqual([x["name"] for x in rec["outside"]["moved"]], ["main"])

    def test_a_repository_without_a_folder_of_its_own(self):
        bare, copy = Path(self.tmp.name) / "b.git", Path(self.tmp.name) / "w"
        git(self.repo, "init", "-q", "--bare", "-b", "main", str(bare))
        git(bare, "config", "core.logAllRefUpdates", "true")
        git(bare, "fetch", "-q", str(self.repo), "main:main")
        git(bare, "worktree", "add", "-q", "-b", "mine", str(copy))
        b, trace = outside._Branches(copy, holds.repo_dirs(copy)[1], ["main"]), Path(self.tmp.name) / "trace"
        git(copy, "-c", "user.name=a", "-c", "user.email=a@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
        with mock.patch.dict(os.environ, GIT_TRACE2_EVENT=str(trace)):
            git(copy, "-C", str(bare), "branch", "--list")
            self.assertEqual(outside._Gits(trace).ran, [])
            git(bare, "fetch", "-q", ".", "mine:main")
        self.assertEqual([x["by"] for x in b.moved(lambda: outside._Gits(trace))[0]], ["run"])

    def test_a_git_that_writes_nothing_down(self):
        said = outside.git
        with mock.patch.object(outside, "git", lambda cwd, *a: "git version 2.20.1" if a == ("--version",) else said(cwd, *a)):
            self.assertFalse(outside._Gits(Path(self.tmp.name) / "a" / "b").kept)
            b = outside._Branches(self.repo, holds.repo_dirs(self.repo)[1], ["main"])
            git(self.repo, "commit", "-q", "--allow-empty", "-m", "x")
            stop, other = b.moved(lambda: outside._Gits(Path(self.tmp.name) / "a" / "b"))
        self.assertEqual(([x["by"] for x in stop], other), ([None], []))
        self.assertTrue(outside._Gits(Path(self.tmp.name) / "a" / "b").kept)

    def test_who_closes_a_run_takes_the_trace_away(self):
        d = Path(self.tmp.name) / "run"
        d.mkdir()
        (d / ledger.GIT_TRACE).write_text("x")
        self.assertTrue(ledger.claim_final(d, "stop"))
        self.assertFalse((d / ledger.GIT_TRACE).exists())

    def test_git_works_for_the_job_as_it_does_for_anybody(self):
        out, rec = self.quiet("git|switch|-q|-c|mine\ngit|switch|-q|-\ngit|switch|-q|-\n" + COMMIT)
        self.assertEqual(self.codes(), [True] * 4)
        self.assertEqual(git(self.repo, "log", "-1", "--format=%gs", "-g", "mine"), "commit: work")
        self.assertFalse((self.hub / "ccx" / "runs" / out["run_id"] / ledger.GIT_TRACE).exists())

    def test_settings_written_past_ccx(self):
        f = self.hub / "ccx" / "settings.toml"
        out, rec = self.ends(py(f"open({str(f)!r},'a').write('[run]\\nmax_usd = 99.0\\n')".replace("|", "")))
        self.assertEqual([(x["what"], x["name"], x["by"]) for x in rec["outside"]["changed"]], [("settings", str(f), None)])
        self.assertIn("ccx's settings", out["needs_lead"])
        self.assertNotIn("99", json.dumps(rec["outside"]))

    def test_settings_the_person_sets_meanwhile_are_not_laid_at_its_door(self):
        out, rec = self.while_it_works("config", "set", "ui.lang", "zh")
        self.assertIn("zh", (self.hub / "ccx" / "settings.toml").read_text(encoding="utf-8"))
        self.assertNotIn("outside", rec)

    def test_what_else_the_person_does_meanwhile_with_ccx(self):
        """A command that is let go of, a queue begun anew, another hub."""
        from ccx import config, queuecopy, testcmd
        with mock.patch.dict(os.environ, self.env):
            p = paths()
        testcmd.agree(p, self.repo, "pytest", {})
        f = p.state / "queues" / ("0" * 64 + ".jsonl")
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b'{"root": "r", "node": "n"}\n{"a": 1}\n')
        watch = outside.Watch(p, [self.repo], config.load_config(p))
        with mock.patch.dict(os.environ, self.env):
            testcmd.forget(p, self.repo)
            with mock.patch.multiple(queuecopy, copy_of=lambda *_: f, _head=lambda *_: {"root": "r", "node": "n"}, _mirror=lambda *_: True):
                queuecopy.begin_anew(p, self.repo, b'{"b": 1}', lambda: None)
            config.save_hub(Path(self.tmp.name) / "hub2")
        record = {}
        self.assertFalse(watch.settle("r-1", record), record)
        self.assertEqual(f.read_bytes().count(b'{"a": 1}'), 0)

    def test_a_yes_written_past_ccx(self):
        d = self.hub / "ccx" / "may-change"
        out, rec = self.ends(py(f"open({str(d / 'x.json')!r},'w').write('1')"))
        self.assertEqual([x["what"] for x in rec["outside"]["changed"]], ["yes"])

    def test_old_records(self):
        first, _ = self.quiet("")
        old = self.hub / "ccx" / "runs" / first["run_id"]
        f = old / "run.json"
        self.ends(py(f"import pathlib;p=pathlib.Path({str(f)!r});p.write_text(p.read_text()+' ')"))
        with mock.patch.dict(os.environ, self.env):
            [holds.drop(h) for h in holds.holds("outside")]
        out, rec = self.ends(py(f"import shutil;shutil.rmtree({str(old)!r})"))
        self.assertEqual([x["name"] for x in rec["outside"]["changed"]], [str(old)])
        with mock.patch.dict(os.environ, self.env):
            [holds.drop(h) for h in holds.holds("outside")]
        ledger = self.hub / "ccx" / "ledger.jsonl"
        out, rec = self.ends(py(f"import pathlib;p=pathlib.Path({str(ledger)!r});p.write_text(''.join(p.read_text().splitlines(True)[1:]))"))
        self.assertEqual([x["name"] for x in rec["outside"]["changed"]], [str(ledger)])

    def test_a_verdict_on_an_old_run_is_no_change(self):
        first, _ = self.quiet("")
        out, rec = self.while_it_works("verify", first["run_id"], "--ok", "1")
        self.assertNotIn("outside", rec)

    def test_a_failed_job_keeps_its_ending_and_says_it_all_the_same(self):
        out, rec = self.work_on(COMMIT, "--check", f'"{sys.executable}" -c "raise SystemExit(1)"')
        self.assertEqual(rec["kind"], "check_failed")
        self.assertIn("changed_outside", out["needs_lead"])

    def test_a_list_waits(self):
        self.work = self.repo
        self.env.update(DOES=COMMIT, FAKE_WRITE="n.py=x = 1")
        self.assertEqual(self.ccx("q", "add", "--to", "claude", "--mode", "write", "add n.py").returncode, 0)
        one = json.loads(self.ccx("q", "run").stdout)["results"][0]
        self.assertEqual(one["status"], "blocked", one)
        self.assertIn("changed_outside", one["needs_lead"])
        self.assertEqual(json.loads(self.ccx("q", "run").stdout)["results"], [])     # and not tried again

    def test_the_main_branch_of_a_second_folder(self):
        second = Path(self.tmp.name) / "second"
        git(second.parent, "clone", "-q", str(self.origin), str(second))
        for k, v in (("user.email", "a@example.invalid"), ("user.name", "a")):
            git(second, "config", k, v)
        firstchange.agree(second, hub=self.hub)
        out, rec = self.work_on(f"git|-C|{second}|commit|-q|--allow-empty|-m|x\n", "--also", str(second))
        self.assertEqual(rec["kind"], "changed_outside", out)
        self.assertEqual([(x["name"], x["folder"], x["by"]) for x in rec["outside"]["changed"]],
                         [("main", str(second.resolve()), "run")])                       # a temporary folder can have a short name on Windows

    def test_what_a_fix_round_goes_on_from(self):
        was = {"outside": {"changed": [{"what": "yes", "name": "a", "by": None}], "not_checked": ["x"]}}
        fix = {"outside": {"changed": [], "moved": [{"what": "branch", "name": "main", "from": "a", "to": "b", "by": None}]}}
        remotemain.carry(was, fix)
        self.assertEqual(fix["outside"]["changed"], was["outside"]["changed"])
        self.assertEqual((len(fix["outside"]["moved"]), fix["outside"]["not_checked"]), (1, ["x"]))


class TestWhoWrote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "ccx"
        self.state.mkdir()
        self.f = self.state / "settings.toml"

    def put(self, text: str, said: bool = True, **env) -> None:
        with mock.patch.dict(os.environ, env):
            if said:
                ownwrites.about(self.f, text.encode())
            self.f.write_bytes(text.encode())

    def explained(self, was: str | None) -> bool:
        return ownwrites.explains(ownwrites.rows(self.state, 0), self.f, ownwrites.digest(was.encode() if was is not None else None))

    def test_only_an_unbroken_line_of_its_own_writes(self):
        self.put("a", said=False)
        self.put("b")
        self.put("c")
        self.assertTrue(self.explained("a"))
        self.put("x", said=False)
        self.assertFalse(self.explained("a"))
        self.put("d")                                   # ccx wrote last, on top of somebody else's
        self.assertFalse(self.explained("a"))

    def test_what_it_wrote_just_before_the_job_began(self):
        self.put("a", said=False)
        self.put("b")
        begun = time.time()
        self.put("c")
        rows = ownwrites.rows(self.state, 0)
        for was, good in (("b", True), ("a", True), ("x", False)):
            self.assertEqual(ownwrites.explains(rows, self.f, ownwrites.digest(was.encode()), begun=begun), good)
        self.put("x", said=False)
        self.put("b")
        self.put("d")
        self.assertFalse(ownwrites.explains(ownwrites.rows(self.state, 0), self.f, ownwrites.digest(b"b"), begun=begun))

    def test_from_inside_a_job_it_says_nothing_for_it(self):
        self.put("a", said=False)
        self.put("b", CCX_DEPTH="1")
        self.assertFalse(self.explained("a"))

    def test_nothing_is_noted_elsewhere(self):
        f = Path(self.tmp.name) / "settings.toml"
        ownwrites.about(f, b"x")
        self.assertEqual(list(Path(self.tmp.name).glob("own*")), [])

    def test_no_content_is_kept(self):
        self.put("key = 'sesame-open'")
        self.assertNotIn("sesame", (self.state / ownwrites.LOG).read_text())
