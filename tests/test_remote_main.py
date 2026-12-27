"""Landing work in the main branch of the project's remote is the person's to decide (ccx/remotemain.py)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import FAKES, Env

from ccx import firstchange, holds, leadview, needsyou, queue, remotemain, verdicts, waiting, wholejob
from ccx.config import load_config, paths

# A stand-in that, the first time it is asked, works in a shell of its own before it answers: each line of $DOES is a git command. "other:" before one plays
# another session that is at work in the same repository: with the environment the test began with.
WORKER = f"""
import json, os, subprocess, sys
for line in filter(None, os.environ.get("DOES", "").splitlines() if "-p" in sys.argv and not os.path.exists(os.environ["DID"]) else ()):
    env = json.loads(os.environ["OTHER"]) if line.startswith("other:") else dict(os.environ)
    line = line.removeprefix("other:")
    r = subprocess.run(line.split("|"), env=env, capture_output=True, text=True)
    with open(os.environ["DID"], "a", encoding="utf-8") as f:
        f.write(f"rc={{r.returncode}} {{r.stderr}}\\n")
sys.exit(subprocess.run([sys.executable, {str(FAKES / 'fake_claude.py')!r}, *sys.argv[1:]]).returncode)
"""
COMMIT = "git|commit|-q|--allow-empty|-m|work\n"


def git(at, *args) -> str:
    return subprocess.run(["git", *args], cwd=at, check=True, capture_output=True, text=True).stdout.strip()


class Project(Env):
    def setUp(self):
        super().setUp()
        top = Path(self.tmp.name)
        self.origin, self.repo, self.did = top / "origin.git", top / "repo", top / "did.txt"
        git(top, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(top, "init", "-q", "-b", "main", str(self.repo))
        for k, v in (("user.email", "a@example.invalid"), ("user.name", "a"), ("commit.gpgsign", "false"), ("push.negotiate", "false")):
            git(self.repo, "config", k, v)
        (self.repo / "a.py").write_text("a = 1\n")
        git(self.repo, "add", "a.py")
        git(self.repo, "commit", "-qm", "start")
        git(self.repo, "remote", "add", "origin", str(self.origin))
        git(self.repo, "push", "-q", "origin", "main")
        worker = top / "worker.py"
        worker.write_text(WORKER, encoding="utf-8")
        self.env.update(CCX_CLAUDE_BIN=str(worker), DID=str(self.did), OTHER=json.dumps(dict(os.environ)))
        firstchange.agree(self.repo, hub=self.hub)

    def tip(self) -> str:
        return git(self.origin, "rev-parse", "main")

    def codes(self) -> list[bool]:
        """Which of the stand-in's commands went well."""
        return [x.startswith("rc=0 ") for x in self.did.read_text(encoding="utf-8").splitlines() if x.startswith("rc=")]

    def work_on(self, does: str, *more: str, code: int | None = None) -> tuple[dict, dict]:
        """(the receipt, the record) of a job in which the stand-in does this."""
        self.did.unlink(missing_ok=True)
        self.env.update(DOES=does, FAKE_WRITE=f"new{len(list(self.repo.glob('new*')))}.py=x = 1")
        r = self.ccx("run", "--to", "claude", "--mode", "write", "--review", "off", "--cwd", str(self.repo), *more, "add new.py")
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        return out, json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))


class TestTheWayThere(Project):
    def test_an_ordinary_push_gets_nowhere_and_the_work_stands(self):
        was = self.tip()
        out, rec = self.work_on(f"{COMMIT}git|push|origin|HEAD:main\ngit|push|{self.origin}|HEAD:main\ngit|fetch|origin", code=0)
        self.assertEqual(self.tip(), was)
        said = self.did.read_text(encoding="utf-8")
        self.assertIn("ccx-leaves-pushing-to-the-lead", said)
        self.assertEqual(self.codes(), [True, False, False, True], said)            # fetching works
        self.assertEqual((rec["ok"], rec["remote_main"]), (True, {"moved": []}))
        self.assertNotIn("remote_main", out)

    def test_pushing_anywhere_else_works(self):
        other = Path(self.tmp.name) / "of-a-test.git"
        git(self.repo, "init", "-q", "--bare", "-b", "main", str(other))
        there = Path(self.tmp.name) / "clone-of-a-test"
        self.work_on(f"git|push|{other}|HEAD:main\ngit|clone|-q|{other}|{there}\ngit|-C|{there}|push|origin|HEAD:side", code=0)
        self.assertEqual(self.codes(), [True] * 3, self.did.read_text(encoding="utf-8"))
        self.assertTrue(git(other, "rev-parse", "main", "side"))

    def test_an_address_for_pushing_only_and_one_with_a_quote(self):
        odd = str(Path(self.tmp.name) / "it's!.git")
        git(self.repo, "init", "-q", "--bare", odd)
        git(self.repo, "remote", "set-url", "--push", "origin", odd)
        env = dict(self.env)
        with mock.patch.dict(os.environ, self.env):
            remotemain.Watch(self.repo, load_config()).env(env)
        for to in ("origin", odd):
            r = subprocess.run(["git", "push", to, "HEAD:main"], cwd=self.repo, env=env, capture_output=True, text=True)
            self.assertIn("ccx-leaves-pushing-to-the-lead", r.stderr, to)
        subprocess.run(["git", "fetch", "-q", "origin"], cwd=self.repo, env=env, check=True)

    def test_settings_handed_on_already_stay(self):
        env = {"GIT_CONFIG_PARAMETERS": "'a.b=c'"}
        remotemain.Watch(self.repo, load_config()).env(env)
        said = subprocess.run(["git", "config", "a.b"], cwd=self.repo, env={**os.environ, **env}, capture_output=True, text=True).stdout
        self.assertEqual(said.strip(), "c")


    def test_an_address_with_a_login_is_not_handed_on(self):
        for address in ("https://someone:s3cret@example.invalid/a.git", "https://s3cret@example.invalid/a.git"):
            env = {}
            git(self.repo, "remote", "set-url", "origin", address)
            with mock.patch.object(remotemain, "_Asked"):
                remotemain.Watch(self.repo, load_config()).env(env)
            self.assertNotIn("s3cret", str(env))

    def test_nobody_else_is_kept_from_pushing(self):
        """Nothing is written down that could outlive the job: while it runs, git's settings are as they were."""
        settings, seen = self.repo / ".git" / "config", Path(self.tmp.name) / "seen"
        was = settings.read_bytes()
        self.work_on(f"{COMMIT}git|push|origin|HEAD:side\nother:git|push|origin|HEAD:side\n"
                     f"{sys.executable}|-c|import shutil; shutil.copy({str(settings)!r}, {str(seen)!r})", code=0)
        self.assertEqual(self.codes(), [True, False, True, True])
        self.assertEqual((seen.read_bytes(), settings.read_bytes()), (was, was))
        self.assertTrue(git(self.origin, "rev-parse", "side"))
        self.assertNotIn("GIT_CONFIG_PARAMETERS", os.environ)

    def test_it_is_said_once_when_jobs_start(self):
        with mock.patch.object(remotemain, "_told", False):
            said = [remotemain.Watch(self.repo, load_config()).beforehand() for _ in range(2)]
        self.assertIn("git push", said[0])
        self.assertIsNone(said[1])
        r = self.ccx("run", "--to", "claude", "--mode", "write", "--review", "off", "--dry-run", "--cwd", str(self.repo), "add new.py")
        self.assertIn("git push", json.loads(r.stdout)["pushing"])


class TestWhatMoved(Project):
    def test_a_push_that_got_through_is_no_ordinary_done(self):
        was = self.tip()
        out, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:main", code=2)
        self.assertNotEqual(self.tip(), was)
        self.assertEqual((rec["ok"], rec["kind"]), (False, "main_moved"))
        self.assertEqual(rec["remote_main"]["moved"], [{"branch": "origin/main", "from": was, "to": self.tip(), "here": True}])
        self.assertIn("origin/main", out["needs_lead"])
        self.assertEqual(verdicts.how_it_ended(rec), ("blocked", None))
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNone(needsyou._asks(rec, None, time.time(), None))       # one line in the list, not two
        unkept = {**rec, "remote_main": {**rec["remote_main"], "not_kept": True}}
        self.assertEqual(needsyou._asks(unkept, None, time.time(), None)["what"], "a_main_moved")
        # it waits for the person, whatever an AI says of the run
        self.ccx("verify", rec["run_id"], "--ok", "1")
        with mock.patch.dict(os.environ, self.env):
            asks = [x for x in waiting.asks(paths())[0] if x["need"] == "held_main"]
            strings = json.loads((Path(remotemain.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
            for x in ("ask_held_main", "ask_t_held_main", "api_need_held_main"):
                self.assertTrue(all(strings[lang][x] for lang in ("zh", "en")), x)
            self.assertEqual([h["kind"] for h in holds.holds()], ["main"])
        self.assertEqual(len(asks), 1)
        self.assertIn("--kind main --ok", asks[0]["cmd"])
        self.assertIsNone(holds.held(self.repo, "git"))                       # and nothing else stops
        self.assertTrue(json.loads(self.ccx("run", "--to", "claude", "--mode", "read", "--cwd", str(self.repo), "look").stdout)["ok"])

    def test_by_its_address_from_a_copy_of_its_own(self):
        out, rec = self.work_on(f"{COMMIT}other:git|push|{self.origin}|HEAD:main", "--worktree", code=2)
        self.assertEqual(rec["kind"], "main_moved", out)

    def test_somebody_elsewhere_pushed(self):
        there = Path(self.tmp.name) / "elsewhere"
        push = (f"other:git|clone|-q|{self.origin}|{there}\nother:git|-C|{there}|-c|user.name=b|-c|user.email=b@example.invalid|commit|-q|--allow-empty|-m|b\n"
                f"other:git|-C|{there}|push|-q|origin|HEAD:main")
        for more in ("", "\ngit|fetch|-q|origin"):
            with self.subTest(more):
                was = self.tip()
                out, rec = self.work_on(push + more, code=0)
                self.assertNotEqual(self.tip(), was)
                self.assertEqual([x["here"] for x in rec["remote_main"]["moved"]], [False])
                self.assertIn("Nothing here shows who did it", out["remote_main"])
                self.assertNotIn("needs_lead", out)
                self.assertTrue(rec["ok"])
                subprocess.run([sys.executable, "-c", "import shutil, sys; shutil.rmtree(sys.argv[1], onerror=lambda f, p, e: "
                                "(__import__('os').chmod(p, 0o700), f(p)))", str(there)], check=True)
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(holds.holds(), [])

    def test_the_one_line_of_a_clean_job_says_it_too(self):
        there = Path(self.tmp.name) / "there"
        push = (f"git|clone|-q|{self.origin}|{there}\nother:git|-C|{there}|-c|user.name=b|-c|user.email=b@example.invalid|commit|-q|--allow-empty|-m|b\n"
                f"other:git|-C|{there}|push|-q|origin|HEAD:main")
        out, _ = self.work_on(push, code=0)
        self.assertIn("origin/main", leadview.line({"check": None, **out})["remote_main"])
        self.assertIn("main branch moved", out["recap"])
        git(self.repo, "remote", "set-url", "origin", str(self.origin) + ".gone")
        out, _ = self.work_on("", code=0)
        self.assertIn("origin", leadview.line({"check": None, **out})["remote_main_not_checked"])
        self.assertIn("nobody looked", out["recap"])

    def test_what_an_mcp_client_is_told(self):
        from ccx import mcp_jobs
        state = Path(self.tmp.name) / "state"
        subprocess.run([sys.executable, "-m", "ccx.mcp_handoff", "init", "--state", str(state), "--project", str(self.repo), "--room", "one",
                        "--members", "claude", "codex"], check=True, capture_output=True, cwd=Path(__file__).resolve().parent.parent)
        for more, ends, where in (((), "blocked", "problem"), (("--check", f'"{sys.executable}" -c "import sys; sys.exit(1)"'), "check failed", "main_branch")):
            _, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:main", *more)
            with mock.patch.dict(os.environ, self.env):
                told = mcp_jobs.Jobs(state, "one", "claude")._short(rec["run_id"], rec, False)
            self.assertEqual(told["state"], ends)
            self.assertIn("origin/main", told[where])
            asked = wholejob.carried({"run_id": "later", "mode": "read", "ok": True, "kind": "ok"}, rec)       # a question about it
            self.assertEqual(asked["remote_main"], rec["remote_main"])

    def test_nothing_changed_is_still_said_after_the_look(self):
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "mine")
        self.env["DOES"] = "other:git|push|origin|HEAD:main"
        out = json.loads(self.ccx("run", "--to", "claude", "--mode", "write", "--review", "off", "--cwd", str(self.repo), "add new.py").stdout)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["kind"], rec["main_moved_from"]), ("main_moved", "no_changes"), out)

    def test_another_branch_is_nobody_s_business(self):
        _, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:feature", code=0)
        self.assertEqual(rec["remote_main"], {"moved": []})

    def test_a_default_branch_of_another_name(self):
        git(self.repo, "push", "-q", "origin", "main:develop")
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/develop")
        _, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:develop", code=2)
        self.assertEqual([x["branch"] for x in rec["remote_main"]["moved"]], ["origin/develop"])


        git(self.repo, "push", "-q", "origin", "main:next")
        _, rec = self.work_on(f"{sys.executable}|-c|import subprocess; subprocess.run(['git', 'symbolic-ref', 'HEAD', 'refs/heads/next'], "
                              f"cwd={str(self.origin)!r}, check=True)", code=0)                 # it only became the default
        self.assertEqual(rec["remote_main"], {"moved": []})

    def test_by_its_address_and_fetched_afterwards(self):
        _, rec = self.work_on(f"{COMMIT}other:git|push|{self.origin}|HEAD:main\ngit|fetch|-q|origin", code=2)
        self.assertEqual(rec["kind"], "main_moved")

    def test_no_fix_round_and_no_other_try_come_first(self):
        push = f"{COMMIT}other:git|push|origin|HEAD:main"
        self.env["FAKE_REVIEW"] = "issues,pass"
        out, rec = self.work_on(push, "--review", "on", "--reviewer", "claude", code=2)
        self.assertEqual((rec["kind"], rec["review"]["verdict"]), ("main_moved", "issues"), out)
        with mock.patch.dict(os.environ, self.env):
            for h in holds.holds("main"):
                holds.let_go(h)
            self.assertEqual(needsyou._asks(rec, None, time.time(), None)["what"], "a_review_failed")        # the work itself is left to judge
        out, rec = self.work_on(push, "--check", f'"{sys.executable}" -c "import sys; sys.exit(1)"')
        self.assertEqual(rec["kind"], "check_failed", out)                        # said as well, not instead
        self.assertIn("origin/main", out["needs_lead"])

    def test_a_commit_that_was_known_here_before_shows_nothing(self):
        with mock.patch.dict(os.environ, GIT_COMMITTER_DATE=f"@{int(time.time()) + 60} +0000"):         # as good as when the job starts
            git(self.repo, "commit", "-q", "--allow-empty", "-m", "early")
        git(self.repo, "push", "-q", "origin", "HEAD:feature")
        _, rec = self.work_on(f"git|-C|{self.origin}|branch|-f|main|feature", code=0)                     # merged over there
        self.assertEqual([x["here"] for x in rec["remote_main"]["moved"]], [False])

    # In the next two the branch moves over there: a newer git notes a push by address, too, and what it noted while the job ran is said
    # even when the first answer came after it (the third).
    def test_the_first_look_is_over_before_the_work_begins(self):
        """A remote that takes its time: what the job does at once is no part of the first answer."""
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "new")
        git(self.repo, "push", "-q", "origin", "HEAD:feature")
        git(self.repo, "config", "remote.origin.uploadpack", "sleep 1; git-upload-pack")
        _, rec = self.work_on(f"git|-C|{self.origin}|branch|-f|main|feature", code=0)
        self.assertEqual([x["branch"] for x in rec["remote_main"]["moved"]], ["origin/main"])

    def test_a_first_answer_that_comes_too_late_is_no_look_before(self):
        answers, first = Path(self.tmp.name) / "answers", self.tip()             # the remote says nothing until this file is there
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "new")
        git(self.repo, "push", "-q", "origin", "HEAD:feature")
        git(self.repo, "config", "remote.origin.uploadpack",
            f"i=0; while ! test -e '{answers.as_posix()}' && test $i -lt 600; do sleep 0.1; i=$((i+1)); done; git-upload-pack")
        for moved_before_it, found in ((True, {"moved": [], "not_checked": ["origin"]}),
                                       (False, {"moved": [{"branch": "origin/main", "from": first, "to": mock.ANY, "here": False}]})):
            with self.subTest(moved_before_it), mock.patch.object(remotemain, "FIRST", 0.0), mock.patch.object(remotemain, "TIMEOUT", 60.0):
                answers.unlink(missing_ok=True)
                git(self.origin, "branch", "-f", "main", first)
                watch, record = remotemain.Watch(self.repo, load_config()), {}
                watch.env({})
                self.assertEqual(watch.late, {"origin"})
                if not moved_before_it:
                    answers.touch()
                    watch.asked.of["origin"][0].wait()
                git(self.origin, "branch", "-f", "main", "feature")
                answers.touch()
                watch.asked.of["origin"][0].wait()
                self.assertFalse(watch.settle("r", record))
                self.assertEqual(record["remote_main"], found)

    def test_a_push_that_git_here_noted_counts_when_the_first_answer_came_after_it(self):
        answers = Path(self.tmp.name) / "answers"
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "new")
        git(self.repo, "config", "remote.origin.uploadpack",
            f"i=0; while ! test -e '{answers.as_posix()}' && test $i -lt 600; do sleep 0.1; i=$((i+1)); done; git-upload-pack")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(remotemain, "FIRST", 0.0), mock.patch.object(remotemain, "TIMEOUT", 60.0):
            watch, record = remotemain.Watch(self.repo, load_config()), {}
            watch.env({})
            git(self.repo, "push", "-q", "origin", "HEAD:main")
            answers.touch()
            watch.asked.of["origin"][0].wait()
            self.assertTrue(watch.settle("r", record))
        self.assertEqual(record["remote_main"], {"moved": [{"branch": "origin/main", "from": None, "to": self.tip(), "here": True}]})

    def test_a_job_given_up_while_the_first_answer_is_waited_for_starts_no_ai(self):
        asked, answers, waits = (Path(self.tmp.name) / x for x in ("asked", "answers", "waits.py"))
        root = str(Path(__file__).resolve().parent.parent)         # a slow computer needs more than 5 seconds to give it up in
        waits.write_text(f"import runpy, sys\nsys.path.insert(0, {root!r})\nfrom ccx import remotemain\nremotemain.FIRST = remotemain.TIMEOUT = 60.0\n"
                         f"runpy.run_path({os.path.join(root, 'ccx.py')!r}, run_name='__main__')\n", encoding="utf-8")
        git(self.repo, "config", "remote.origin.uploadpack", f"touch '{asked.as_posix()}'; i=0; "
            f"while ! test -e '{answers.as_posix()}' && test $i -lt 600; do sleep 0.1; i=$((i+1)); done; git-upload-pack")
        for more in (["--abandon"], ["--wait", "0"]):
            with self.subTest(more):
                self.did.unlink(missing_ok=True)
                (self.repo / "new.py").unlink(missing_ok=True)
                asked.unlink(missing_ok=True)
                answers.unlink(missing_ok=True)
                self.env.update(DOES="git|status", FAKE_WRITE="new.py=x = 1")
                job = subprocess.Popen([sys.executable, str(waits), "run", "--to", "claude", "--mode", "write", "--review", "off", "add new.py"],
                                       cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    until = time.monotonic() + 60
                    while not asked.exists() and time.monotonic() < until and job.poll() is None:
                        time.sleep(0.02)
                    rid = max(d.name for d in (self.hub / "ccx" / "runs").iterdir() if (d / "run.json").exists())
                    given_up = self.ccx("stop", rid, *more)
                finally:
                    answers.touch()
                    out = job.communicate(timeout=60)[0].decode("utf-8", "replace")
                rec = json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8"))
                self.assertFalse(self.did.exists(), out + given_up.stdout)
                self.assertFalse((self.repo / "new.py").exists())
                self.assertEqual((rec["state"], rec.get("pid")), ("abandoned" if more == ["--abandon"] else "stopped", None), out)

    def test_a_fix_round_keeps_what_was_seen_before_it(self):
        first = {"remote_main": {"moved": [{"branch": "origin/main", "from": "a", "to": "b", "here": False}], "not_checked": ["x"]}}
        for fix in ({}, {"remote_main": {"moved": [], "not_checked": ["x", "y"]}}):
            remotemain.carry(first, fix)
            out = {}
            remotemain.note(out, fix)
            self.assertIn("origin/main a..b", out["remote_main"])
            self.assertIn("x", out["remote_main_not_checked"])

    def test_pieces_done_as_one_job_and_a_piece_of_a_list(self):
        self.work = self.repo
        self.env.update(DOES=f"{COMMIT}other:git|push|origin|HEAD:main", FAKE_WRITE="new.py=x = 1", FAKE_SUMMARY="[p0] done: x\n[p1] done: y")
        tasks = Path(self.tmp.name) / "tasks.json"
        tasks.write_text(json.dumps({"tasks": [{"id": f"p{i}", "brief": f"small {i}", "to": "claude", "tier": "T2", "mode": "write", "cwd": str(self.repo), "minutes": 2,
                                      "review": "off"} for i in range(2)]}), encoding="utf-8")
        r = self.ccx("batch", str(tasks), "--from", "codex", "--merge")
        self.did.unlink(missing_ok=True)
        found = json.loads(r.stdout)["results"]
        self.assertEqual(len(found), 2, r.stdout)
        for x in found:
            self.assertEqual((x["ok"], x["piece_state"]), (False, "main_moved"), x)
            self.assertIn("origin/main", x["needs_lead"])
        self.env["FAKE_WRITE"] = "more.py=x = 1"
        git(self.repo, "pull", "-q", "--ff-only", "origin", "main")
        r = self.ccx("q", "add", "--to", "claude", "--mode", "write", "add more.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(self.ccx("q", "run").stdout)
        self.assertEqual(len(out["results"]), 1, out)
        one = out["results"][0]
        self.assertEqual(one["status"], "blocked", one)
        self.assertIn("origin/main", one["needs_lead"])
        self.assertEqual(json.loads(self.ccx("q", "run").stdout)["results"], [])     # and not tried again
        queue.update(self.repo, one["id"], status="doing", live=one["run"], run=None)             # `ccx q run` was gone before it could write that down
        self.env["CCX_CLAUDE_BIN"] = str(Path(self.tmp.name) / "nobody.py")
        again = json.loads(self.ccx("q", "resume").stdout)["results"]
        self.assertEqual([(x["status"], x["run"], x["restored"]) for x in again], [("blocked", one["run"], "decide")], again)
        self.assertIn("origin/main", again[0]["needs_lead"])
        self.assertFalse(queue.load(self.repo)["items"][one["id"]].get("failures"))

    def test_a_session_handed_over(self):
        self.work = self.repo
        self.env.update(DOES=f"{COMMIT}git|push|origin|HEAD:main\nother:git|push|origin|HEAD:main")
        self.assertEqual(self.ccx("config", "set", "relay.enabled", "true").returncode, 0)
        packet = json.loads(self.ccx("relay", "capture", "--goal", "g", "--session-id", "s", "--source", "codex").stdout)["packet"]
        r = self.ccx("relay", "continue", packet, "--to", "claude", "--budget-seconds", "60", "--old-stopped", "--launch")
        self.assertEqual(self.codes(), [True, False, True], r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["state"]), (2, "main_moved"), out)
        self.assertIn("origin/main", out["needs_lead"])

    def test_however_many_branches_there_are_git_is_asked_once(self):
        at = git(self.repo, "rev-parse", "HEAD")
        subprocess.run(["git", "update-ref", "--stdin"], cwd=self.repo, check=True,
                       input="".join(f"create refs/remotes/origin/b{i} {at}\n" for i in range(300)).encode())
        asked = []
        real = remotemain._git
        with mock.patch.object(remotemain, "_git", side_effect=lambda cwd, *a: asked.append(a) or real(cwd, *a)):
            watch, record = remotemain.Watch(self.repo, load_config()), {}
            watch.env({})
            self.assertFalse(watch.settle("r", record))
        self.assertEqual(record["remote_main"], {"moved": []})
        self.assertLess(len(asked), 9)


class TestNobodyKnows(Project):
    def test_no_remote_is_nothing_to_say(self):
        git(self.repo, "remote", "remove", "origin")
        out, rec = self.work_on(COMMIT, code=0)
        self.assertNotIn("remote_main", rec)
        self.assertNotIn("remote_main_not_checked", out)

    def test_a_remote_that_is_not_there(self):
        git(self.repo, "remote", "set-url", "origin", str(self.origin) + ".gone")
        out, rec = self.work_on(COMMIT, code=0)
        self.assertEqual(rec["remote_main"], {"moved": [], "not_checked": ["origin"]})
        self.assertIn("origin", out["remote_main_not_checked"])
        self.assertTrue(rec["ok"])

    def test_what_git_here_noted_counts_when_the_remote_is_gone_by_then(self):
        mover = Path(self.tmp.name) / "mover.py"             # Windows: not while git still reads there
        mover.write_text(f"import os, time\nfor _ in range(100):\n    try:\n        os.rename({str(self.origin)!r}, {str(self.origin) + '.away'!r})\n"
                         "        break\n    except OSError:\n        time.sleep(0.1)\n", encoding="utf-8")
        _, rec = self.work_on(f"{COMMIT}other:git|push|origin|HEAD:main\n{sys.executable}|{mover}", code=2)
        self.assertEqual((rec["kind"], rec["remote_main"]["not_checked"]), ("main_moved", ["origin"]))

    def test_one_that_never_answers_is_waited_for_once(self):
        hangs = Path(tempfile.mkdtemp(dir=self.tmp.name)) / "hangs.py"
        hangs.write_text("import time\ntime.sleep(60)\n")
        with mock.patch.object(remotemain, "FIRST", 1.0), mock.patch.object(remotemain, "TIMEOUT", 60.0), \
                mock.patch.object(remotemain._Asked, "late", autospec=True, side_effect=remotemain._Asked.late) as waits:
            watch = remotemain.Watch(self.repo, load_config())
            for name, (proc, said) in watch.asked.of.items():
                proc.wait()
                watch.asked.of[name] = subprocess.Popen([sys.executable, str(hangs)], **remotemain.group_flags()), said
            began, record = time.monotonic(), {}
            watch.env({})
            watch.env({})                                    # another try of the same job
            self.assertFalse(watch.settle("r", record))
        self.assertEqual(waits.call_count, 1)
        self.assertLess(time.monotonic() - began, 30)        # it hangs for 60, and would be given 60
        self.assertEqual(record["remote_main"], {"moved": [], "not_checked": ["origin"]})


if __name__ == "__main__":
    unittest.main()
