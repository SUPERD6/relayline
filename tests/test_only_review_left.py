"""ccx was gone after the AI had ended: `ccx q resume` does what was missing, the check or the review, and no AI writes the
piece a second time (ccx/endkept.py). Fake CLIs only."""
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from unittest import mock

from ccx import delegate, endkept, latereview, ledger, metering, oslock, outside, owed, piececost, snapshots
from ccx import queue as wq
from ccx.commands import workqueue
from ccx.config import load_config
from ccx.stop import DispatchStopped
from test_late_review import ONE, TWO, Late as _Late
from test_third_vendor import _path_with_only_python_and_git

CHECK = ("import os, pathlib, time\n"
         "pathlib.Path('ran.txt').open('a').write('x')\n"
         "if os.environ.get('HANG') and not pathlib.Path(os.environ['HANG']).exists():\n"
         "    pathlib.Path(os.environ['HANG']).write_text(str(os.getpid()))\n"
         "    time.sleep(60)\n"
         "raise SystemExit(0 if 'def two' in pathlib.Path('two.py').read_text() else 1)\n")
WAITS = ("import glob, json, os, pathlib, time\n"          # one that fails does so once the review beside it is over
         "end = time.monotonic() + 30\n"
         "while 'def two' not in pathlib.Path('two.py').read_text() and time.monotonic() < end:\n"
         "    try:\n"
         "        if any(r.get('ok') and r['label'].startswith('review:') for r in (\n"
         "                json.load(open(f, encoding='utf-8')) for f in glob.glob(os.environ['RUNS'] + '/*/run.json'))):\n"
         "            break\n"
         "    except (OSError, ValueError, AttributeError):\n"
         "        pass\n"
         "    time.sleep(0.1)\n")
WRITES = {"files": {"one.py": ONE, "two.py": TWO}}


class OnlyReviewLeft(_Late):
    late = False

    def setUp(self):
        super().setUp()
        self.conf()
        (self.repo / "chk.py").write_text(CHECK, encoding="utf-8")
        (self.repo / ".gitignore").write_text("ran.txt\n", encoding="utf-8")
        self.git("add", "chk.py", ".gitignore")
        self.git("commit", "-q", "-m", "check")

    def conf(self, more="", mode="on"):
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[review]\nlate = {str(self.late).lower()}\nmode = "{mode}"\n{more}', encoding="utf-8")

    def piece(self, *more, check=True):
        self.id = self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "write one.py and two.py", "--minutes", "5",
                         "--mode", "write", "--to", "codex", *(["--check", f'"{sys.executable}" chk.py'] if check else []), *more)["id"]
        return self.id

    def it(self):
        return wq.load(self.repo)["items"][self.id]

    def runs(self, label=None):
        out = [r for d in sorted(self.p.runs.iterdir()) if (r := ledger.look_record(d / "run.json")[0])]
        return [r for r in out if (r.get("label") or "").startswith(label or "q:")]

    def wrote(self):
        """How often an AI was asked to write."""
        return len(list(self.plan.glob("*.taken")))

    def killed_when(self, there, verb="run"):
        """`ccx q run`, killed once `there()` is true."""
        run = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "--cwd", str(self.repo), verb], env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.repo)
        try:
            end = time.monotonic() + 60
            while not there() and time.monotonic() < end and run.poll() is None:
                time.sleep(0.05)
            self.assertTrue(there(), "it never came so far")
        finally:
            run.kill()
            run.wait()
            for rec in self.runs("review:"):                # the reviewer that hangs, ours: on Windows it would hold the folder
                if rec["state"] == "running" and rec.get("pid"):
                    with contextlib.suppress(OSError):
                        os.kill(rec["pid"], signal.SIGTERM)

    def kept(self):
        """What the run wrote down for this case, {} while it has not."""
        got = self.runs()
        return endkept.read(self.p.runs / got[-1]["run_id"]) if got else {}

    def cut_in_the_review(self, *then, reviews=1):
        self.says("claude", "hang", *then)
        self.killed_when(lambda: len(self.reviews()) >= reviews and self.kept().get("checked"))

    def cut_in_the_check(self):
        self.env["HANG"] = str(self.plan / "hangs")
        self.killed_when(lambda: (self.plan / "hangs").exists() and (self.plan / "hangs").read_text())
        os.kill(int((self.plan / "hangs").read_text()), signal.SIGTERM)          # the check it had started, ours

    def resume(self):
        return json.loads(self.ccx("q", "--cwd", str(self.repo), "resume").stdout)


class TestTheReview(OnlyReviewLeft):
    def test_only_the_review_is_made(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.assertEqual((self.it()["status"], self.wrote()), ("doing", 1))
        out = self.resume()
        rec = self.runs()[0]
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews())), ("done", 1, 2), out)
        self.assertEqual((rec["state"], rec["ok"], rec["kind"], rec["review"]["verdict"], rec["check"]["passed"]),
                         ("finished", True, "ok", "pass", True))

    def says_what_nobody_looked_at(self, cut):
        """What is compared before and after the work was only in the memory of the ccx that is gone."""
        self.git("remote", "add", "origin", str(self.repo))
        self.steps("codex", WRITES, WRITES)
        self.piece()
        cut()
        out = self.resume()
        rec, = self.runs()
        self.assertEqual((self.it()["status"], self.wrote()), ("done", 1), out)
        self.assertEqual((rec["remote_main"]["moved"], rec["outside"]["changed"]), ([], []))
        receipt = self.j("show", rec["run_id"])
        self.assertTrue(receipt["remote_main_not_checked"].endswith(outside.GONE), receipt)
        for what in (outside.SETTINGS, outside.RECORDS_OF, f"the main branch in {self.repo.resolve()} {outside.GONE}"):
            self.assertIn(what, receipt["outside_not_checked"])

    def test_the_receipt_says_what_nobody_looked_at_again(self):
        self.says_what_nobody_looked_at(self.cut_in_the_review)

    def test_a_check_that_the_piece_changed_stays_told(self):
        self.steps("codex", {"files": {"one.py": ONE, "two.py": "x = 1\n", "chk.py": CHECK.replace("'def two' in", "'x = 1' in")}})
        self.piece()
        self.cut_in_the_review()
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote()), ("done", 1))
        self.assertIn("chk.py", wq.not_tested(self.p, wq.judged(self.p, wq.load(self.repo))["items"][self.id]))

    def test_closed_by_another_command_first_and_under_a_yes(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.j("q", "--cwd", str(self.repo), "nod")
        self.cut_in_the_review()
        self.ccx("stats")
        self.assertEqual(self.runs()[0]["kind"], "interrupted")
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), self.it().get("failures") or 0), ("done", 1, 0))
        self.assertFalse(endkept.read(self.p.runs / self.it()["run"]))

    def test_what_the_review_finds_goes_back_once(self):
        self.steps("codex", WRITES, {"files": {"two.py": TWO + "# better\n"}}, WRITES)
        self.piece()
        self.cut_in_the_review("issues", "pass")
        self.resume()
        first, fix = self.runs()
        self.assertEqual((self.it()["status"], self.it()["run"], self.wrote(), len(self.reviews())), ("done", fix["run_id"], 2, 3))
        self.assertEqual((first["kind"], fix["review_of"], fix["resumed_from"]), ("review_issues", first["run_id"], first["run_id"]))
        every = [x["ae_usd"] or 0 for r in [*self.runs(), *self.runs("review:")] for x in r["attempts"]]
        self.assertEqual((len(every), sum(map(bool, every)) >= 4), (5, True), every)
        self.assertAlmostEqual(self.it()["cost_usd"], sum(every), 6)     # the review that was cut off and the two after it, each once

    def test_cut_off_in_the_review_of_the_fix(self):
        self.steps("codex", WRITES, {"files": {"two.py": TWO + "# better\n"}}, WRITES)
        self.piece()
        self.says("claude", "issues", "hang")
        self.killed_when(lambda: len(self.reviews()) == 2 and len(self.runs()) == 2 and self.kept().get("checked"))
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews()), self.it()["run"]), ("done", 2, 3, self.runs()[-1]["run_id"]))

    def test_with_one_company_here_it_is_reviewed_as_ever(self):
        del self.env["CCX_CLAUDE_BIN"]
        self.env["PATH"] = _path_with_only_python_and_git()
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.says("codex", "hang")
        self.killed_when(lambda: self.reviews() and self.kept().get("checked"))
        self.resume()
        review = self.runs()[0]["review"]
        self.assertEqual((self.it()["status"], self.wrote(), [x["who"] for x in self.reviews()]), ("done", 1, ["codex"] * 2))
        self.assertEqual((review["verdict"], review["independent"]), ("pass", False), review)

    def test_when_nobody_can_review_it_the_run_says_so(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review(*["quota"] * 9)
        self.says("codex", *["quota"] * 9)
        self.resume()
        review = self.runs()[0]["review"]
        self.assertEqual((self.it()["status"], self.wrote(), review["verdict"], owed.ids(self.p)), ("done", 1, "not-run", []), review)
        self.assertFalse(review.get("owed"))

    def test_the_review_of_another_project_is_made_first(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        said = self.plan / "stderr.txt"
        with oslock.hold(self.p.state / owed.FOLDER / "pay.lock", 0, "the test"), said.open("w", encoding="utf-8") as err:
            run = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "--cwd", str(self.repo), "resume"], env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=err, cwd=self.repo)
            end = time.monotonic() + 60
            while "its review waits" not in said.read_text(encoding="utf-8") and time.monotonic() < end and run.poll() is None:
                time.sleep(0.05)
            self.assertIsNone(run.poll(), said.read_text(encoding="utf-8"))
        run.wait(60)
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews())), ("done", 1, 2), said.read_text(encoding="utf-8"))

    def test_the_review_of_an_earlier_attempt_is_counted_once(self):
        self.steps("codex", {"files": {"one.py": ONE, "two.py": "x = 1\n"}}, WRITES, WRITES)
        self.piece()
        self.says("claude", "pass", "hang")
        (self.repo / "chk.py").write_text(WAITS + CHECK, encoding="utf-8")
        self.git("commit", "-q", "-am", "a check that takes its time")
        self.env["RUNS"] = str(self.p.runs)
        self.killed_when(lambda: len(self.reviews()) == 2 and self.kept().get("checked"))
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), len(self.runs()[0]["attempts"])), ("done", 2, 2))
        review, dropped = self.runs()[0]["review"], self.runs()[0]["review_dropped"]
        self.assertEqual((review["usd"], review["usd_unknown"]), (dropped["usd"], 1))         # one each, and the one that was cut off

    def test_cut_off_once_more_while_the_review_is_made_up_for(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review("hang", "pass")
        self.killed_when(lambda: len(self.reviews()) == 2, verb="resume")
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews())), ("done", 1, 3))
        self.assertEqual(self.runs()[0]["review"]["usd_unknown"], 2)          # what the two that were cut off cost is not known

    def test_nothing_is_begun_once_the_money_of_the_list_is_spent(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        other = self.j("q", "--cwd", str(self.repo), "add", "two", "--brief", "x")["id"]
        wq.update(self.repo, other, status="done", cost_usd=5.0)
        self.j("q", "--cwd", str(self.repo), "budget", "5")
        self.resume()
        rec = self.runs()[0]
        self.assertEqual((self.wrote(), len(self.reviews()), rec["state"], rec["review"]["verdict"]), (1, 1, "finished", "not-run"))
        self.assertIn("the budget of its list is used up", rec["review"]["error"])
        self.assertEqual((self.it()["status"], self.it()["run"]), ("done", rec["run_id"]))

    def test_what_the_piece_itself_has_cost_counts(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        mine = sum(x["ae_usd"] for x in self.runs()[0]["attempts"])
        self.assertGreater(mine, 0)
        other = self.j("q", "--cwd", str(self.repo), "add", "two", "--brief", "x")["id"]
        wq.update(self.repo, other, status="done", cost_usd=5 - mine / 2)
        self.j("q", "--cwd", str(self.repo), "budget", "5")
        self.resume()
        self.assertEqual((self.wrote(), len(self.reviews()), self.runs()[0]["review"]["verdict"]), (1, 1, "not-run"))
        self.assertEqual(self.runs()[0]["review"]["error"], "the budget of its list is used up")

    def test_no_fix_is_begun_once_the_review_made_now_has_spent_the_rest(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review("issues")
        mine = sum(x["ae_usd"] for x in self.runs()[0]["attempts"])
        other = self.j("q", "--cwd", str(self.repo), "add", "two", "--brief", "x")["id"]
        wq.update(self.repo, other, status="done", cost_usd=5 - mine - 1e-5)
        self.j("q", "--cwd", str(self.repo), "budget", "5")
        self.resume()
        rec = self.runs()[0]
        self.assertGreater(rec["review"]["usd"], 1e-5)
        self.assertEqual((self.wrote(), len(self.reviews()), rec["review"]["verdict"], rec["fix_round_not_started"]),
                         (1, 2, "issues", "the budget of its list is used up"))

    def test_the_review_of_a_fix_is_not_begun_once_both_rounds_have_spent_the_rest(self):
        self.steps("codex", WRITES, {"files": {"two.py": TWO + "# better\n"}}, WRITES)
        self.piece()
        self.says("claude", "issues", "hang")
        self.killed_when(lambda: len(self.reviews()) == 2 and len(self.runs()) == 2 and self.kept().get("checked"))
        self.ccx("stats")
        both = sum(metering.own_usd(r) for r in self.runs())
        self.assertNotIn("cost_chain", self.runs()[1])
        other = self.j("q", "--cwd", str(self.repo), "add", "two", "--brief", "x")["id"]
        wq.update(self.repo, other, status="done", cost_usd=5 - both + 1e-6)
        self.j("q", "--cwd", str(self.repo), "budget", "5")
        self.resume()
        self.assertEqual((self.wrote(), len(self.reviews())), (2, 2))
        self.assertIn("the budget of its list is used up", self.runs()[1]["review"]["error"])

    def test_while_ccx_begins_nothing_the_review_stays_owed(self):
        """`ccx stop --all`: also without `[review] late`, where a review that nobody can give is given up."""
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.ccx("stats")                                                   # closed before: what runs is stopped by it, not this
        self.ccx("stop", "--all")
        self.resume()
        rec = self.runs()[0]
        self.assertEqual((self.it()["status"], owed.is_owed(rec), self.wrote(), len(self.reviews())), ("unverified", True, 1, 1), rec["review"])
        self.j("stop", "--lift", "--yes")
        self.assertIn("its list was stopped", self.j("owed", "--run", rec["run_id"])["reviewed"][0]["why"])
        self.resume()                                                       # the list goes on
        self.assertEqual(self.j("owed", "--run", rec["run_id"])["reviewed"][0]["review"], "pass")
        self.assertEqual(self.wrote(), 1)

    def test_a_pause_that_comes_just_then_leaves_it_owed_too(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.ccx("stats")

        def paused(*a, **k):
            raise DispatchStopped("paused")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(latereview, "_review", paused):
            workqueue._what_was_missing(mock.Mock(stop_request=None, queue_run=None), self.p, self.repo, self.it(), self.runs(), load_config(self.p))
        self.assertTrue(owed.is_owed(self.runs()[0]))

    def test_a_list_that_was_stopped_keeps_its_piece_stopped(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.ccx("stats")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(piececost, "why_no_more", lambda *a, **k: piececost.LIST_STOPPED):
            workqueue._what_was_missing(mock.Mock(stop_request=None), self.p, self.repo, self.it(), self.runs(), load_config(self.p))
        self.assertEqual((self.runs()[0]["kind"], len(self.reviews())), ("user_stopped", 1))

    def the_list(self):
        return max((self.p.state / "queue-runs").glob("q-*.json"), key=lambda f: f.stat().st_mtime).stem

    def stopped_when(self, there, what, *says):
        """`ccx q resume` makes the review, and `ccx stop` comes for what `what()` names once `there()`; the piece after it must not begin."""
        first = self.piece()
        self.piece("--dep", first)
        self.id = first
        self.cut_in_the_review(*says)
        run = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "--cwd", str(self.repo), "resume"], env=self.env,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=self.repo)
        try:
            end = time.monotonic() + 60
            while not there() and time.monotonic() < end:
                time.sleep(0.05)
            self.ccx("stop", what())
            run.communicate(timeout=60)
        finally:
            run.kill()
            run.wait()
        self.assertEqual((self.it()["status"], self.it()["why"]), ("blocked", "stopped"), self.runs()[-1])

    def stopped_in_the_review_made_now(self, what):
        self.steps("codex", WRITES, WRITES, WRITES)
        self.stopped_when(lambda: len(got := self.runs("review:")) == 2 and got[1]["state"] == "running" and got[1].get("pid"), what, "hang")
        rec = self.runs()[0]
        self.assertEqual((rec["kind"], rec["state"], owed.is_owed(rec), self.wrote()), ("user_stopped", "stopped", False, 1))

    def test_the_review_made_now_is_stopped(self):
        self.stopped_in_the_review_made_now(lambda: self.runs()[0]["run_id"])

    def test_the_list_is_stopped_while_the_review_is_made(self):
        self.stopped_in_the_review_made_now(self.the_list)

    def test_the_list_is_stopped_while_what_the_review_found_is_fixed(self):
        """The run that is fixed was begun by the list before, which is gone: the fix is found by who began it."""
        self.env["FAKE_HANG_S"] = "60"
        self.steps("codex", WRITES, {"files": {"two.py": TWO + "# half\n"}, "status": "hang"}, WRITES)
        self.stopped_when(lambda: len(got := self.runs()) == 2 and got[1]["state"] == "running" and got[1].get("pid") and got[1].get("session_id"), self.the_list, "issues")
        fix = self.runs()[1]
        self.assertEqual((fix["kind"], fix["state"], fix["review_round"], self.wrote(), len(self.runs())), ("user_stopped", "stopped", 1, 2, 2))

    def test_a_stop_between_the_review_and_the_fix(self):
        """Nothing of it began, and the piece is not given out again: for the run's id, and for the list."""
        for what in ("run", "list"):
            with self.subTest(what):
                self.tearDown()
                self.setUp()
                self.steps("codex", WRITES, WRITES)
                self.piece()
                self.cut_in_the_review("issues")
                self.ccx("stats")                                           # which closes the run that was cut off
                stop, look = self.plan / "stop", latereview._why_no_fix

                def then(p, rec, note):
                    stop.touch() if what == "list" else self.assertTrue(owed.ask_to_stop(p, rec["run_id"]))
                    return "its list was stopped (`ccx stop`)" if what == "list" else look(p, rec, note)
                with mock.patch.dict(os.environ, self.env), mock.patch.object(latereview, "_why_no_fix", then):
                    workqueue._what_was_missing(mock.Mock(stop_request=stop, queue_run=None), self.p, self.repo, self.it(), self.runs(), load_config(self.p))
                rec = self.runs()[0]
                self.assertEqual((rec["kind"], rec["stop_requested"], self.wrote()), ("review_issues", True, 1))
                self.assertIn("stopped", rec["fix_round_not_started"])
                self.resume()
                self.assertEqual((self.it()["status"], self.it()["why"], self.wrote()), ("blocked", "stopped", 1))

    def test_somebody_else_who_is_at_the_review_ends_before_it_is_left(self):
        self.steps("codex", WRITES)
        self.piece()
        self.cut_in_the_review("hang")
        self.killed_when(lambda: len(self.reviews()) == 2 and owed.ids(self.p), "resume")
        stop, asked = self.plan / "stop", []
        stop.touch()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(owed, "being_made", lambda *a: not asked), \
                mock.patch.object(owed, "ask_to_stop", lambda p, rid: asked.append(owed.is_owed(self.rec(rid)))):
            workqueue._what_was_missing(mock.Mock(stop_request=stop), self.p, self.repo, self.it(), self.runs(), load_config(self.p))
        self.assertEqual((asked, self.runs()[0]["kind"]), ([True], "user_stopped"))

    def test_somebody_else_is_at_the_fix_of_what_the_review_found(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review("hang")
        self.killed_when(lambda: len(self.reviews()) == 2 and owed.ids(self.p), "resume")
        rec, waited = self.runs()[0], []
        ledger.write_record(self.p.runs / rec["run_id"], {**rec, "kind": "review_issues", "review": {"verdict": "issues"}})
        with mock.patch.dict(os.environ, self.env), mock.patch.object(owed, "being_made", lambda *a: len(waited) < 2), \
                mock.patch.object(latereview, "pay_all", side_effect=oslock.Busy("x")), mock.patch.object(workqueue.time, "sleep", waited.append):
            workqueue._what_was_missing(mock.Mock(stop_request=None), self.p, self.repo, self.it(), self.runs(), load_config(self.p))
        self.assertEqual(len(waited), 2)

    def test_the_files_changed_since(self):
        for name, text in (("two.py", TWO + "# mine\n"), ("mine.txt", "x")):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.steps("codex", WRITES, WRITES)
                self.piece()
                self.cut_in_the_review()
                (self.repo / name).write_text(text, encoding="utf-8")
                self.resume()
                self.assertEqual((self.runs()[0]["kind"], self.wrote()), ("interrupted", 2))

    def test_one_that_was_stopped_stays_stopped(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        rid = self.runs()[0]["run_id"]
        (self.p.runs / rid / "stop.request").write_text("{}", encoding="utf-8")
        self.resume()
        self.assertEqual((self.it()["status"], self.it()["why"], self.wrote(), len(self.reviews())), ("blocked", "stopped", 1, 1))

    def test_it_can_be_undone_as_any_other(self):
        self.steps("codex", WRITES)
        self.piece()
        self.cut_in_the_review()
        self.resume()
        self.assertTrue((self.repo / "one.py").exists())
        out = self.ccx("undo", self.it()["run"], "--apply")
        self.assertFalse((self.repo / "one.py").exists(), out.stdout + out.stderr)

    def test_in_copies_of_their_own(self):
        self.steps("codex", WRITES, WRITES, WRITES, WRITES)
        self.piece("--again")
        other = self.id
        self.piece("--again")
        self.says("claude", "hang", "hang")
        self.killed_when(lambda: len(self.reviews()) == 2 and len(self.runs()) == 2 and all(
            endkept.read(self.p.runs / r["run_id"]).get("checked") for r in self.runs()))
        self.resume()
        for i in (other, self.id):
            it = wq.load(self.repo)["items"][i]
            self.assertEqual((it["status"], bool(it["worktree"])), ("done", True), it)
        self.assertEqual((self.wrote(), len(self.reviews())), (2, 4))
        self.assertEqual(len(json.loads(self.ccx("q", "--cwd", str(self.repo), "accept", "--all-ready").stdout)["accepted"]), 2)

    def test_a_run_that_ends_by_itself_leaves_nothing(self):
        self.steps("codex", WRITES)
        self.piece()
        self.ccx("q", "--cwd", str(self.repo), "run")
        rid = self.it()["run"]
        self.assertEqual((self.it()["status"], (self.p.runs / rid / endkept.NAME).exists(), owed.ids(self.p)), ("done", False, []))


    def test_what_cannot_be_done_leaves_it_as_it_was(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "finish_cut_off", side_effect=OSError("no")):
            snapshots.sweep(self.p)
            last = self.runs()[0]
            self.assertTrue(workqueue._what_was_missing(None, self.p, self.repo, self.it(), [last], {}))
        self.assertEqual(self.runs()[0]["kind"], "interrupted")


class TestTheCheck(OnlyReviewLeft):
    def test_the_check_is_run_and_the_review_made(self):
        for mode, reviews in (("on", 1), ("off", 0)):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                self.conf(mode=mode)
                self.steps("codex", WRITES, WRITES)
                self.piece()
                self.cut_in_the_check()
                had = len(self.reviews())
                self.resume()
                rec = self.runs()[0]
                self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews()) - had), ("done", 1, reviews), rec)
                self.assertEqual((rec["check"]["passed"], rec["cut_off_after"], "review" in rec), (True, "work", mode == "on"))

    def test_the_receipt_says_what_nobody_looked_at_again(self):
        TestTheReview.says_what_nobody_looked_at(self, self.cut_in_the_check)

    def test_a_review_that_was_not_due_is_not_made(self):
        self.env["FAKE_FILES_CHANGED"] = "one.py;two.py"
        self.conf("weak = false\n", mode="auto")
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_check()
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), self.reviews(), "review" in self.runs()[0]), ("done", 1, [], False))

    def test_a_check_that_the_piece_changed_is_not_all_that_was_left(self):
        """It is to run with the old script, too (ccx/check_script.py)."""
        self.conf(mode="off")
        wrong = {"files": {"one.py": ONE, "two.py": "x = 1\n", "chk.py": CHECK.replace("'def two' in", "'x = 1' in")}}
        self.steps("codex", wrong, {"files": {"one.py": ONE}})
        self.piece()
        self.cut_in_the_check()
        self.assertEqual(self.kept(), {})
        self.resume()
        rec = self.runs()[-1]
        self.assertEqual((rec["check"]["passed"], rec["check"]["script_changed"]["before"]), (True, "fails"), rec)
        self.assertIn("chk.py", wq.not_tested(self.p, wq.judged(self.p, wq.load(self.repo))["items"][self.id]))

    def test_a_check_that_does_not_pass_is_told_to_the_ai(self):
        self.conf(mode="off")
        self.steps("codex", {"files": {"one.py": ONE, "two.py": "x = 1\n"}}, WRITES, WRITES)
        self.piece()
        self.cut_in_the_check()
        self.resume()
        self.assertEqual((self.it()["status"], self.runs()[0]["kind"], self.wrote()), ("done", "interrupted", 2))

    def test_an_ai_that_changed_nothing_is_not_taken_as_done(self):
        """The check leaves a file git knows nothing of: that is not what the AI did."""
        self.conf(mode="off")
        for name, text in WRITES["files"].items():
            (self.repo / name).write_text(text, encoding="utf-8")
        (self.repo / ".gitignore").write_text("", encoding="utf-8")
        self.git("add", "one.py", "two.py", ".gitignore")
        self.git("commit", "-q", "-m", "there already")
        self.steps("codex", {}, {})
        self.piece()
        self.cut_in_the_check()
        self.assertFalse(self.kept())
        self.resume()
        self.assertEqual((self.runs()[0]["kind"], self.wrote()), ("interrupted", 2))

    def test_a_file_that_came_since_is_nobodys_work(self):
        self.conf(mode="off")
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_check()
        (self.repo / "mine.txt").write_text("x", encoding="utf-8")
        self.resume()
        self.assertEqual((self.runs()[0]["kind"], self.wrote()), ("interrupted", 2))

    def test_a_check_that_leaves_files(self):
        """What it leaves when it is run now is as in a run that came to its end."""
        self.conf(mode="off")
        (self.repo / "chk.py").write_text(CHECK.replace("raise SystemExit", "pathlib.Path('report.txt').write_text('x')\nraise SystemExit"), encoding="utf-8")
        self.git("commit", "-q", "-am", "a report")
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_check()
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), (self.repo / "report.txt").exists()), ("done", 1, True))

    def test_a_project_in_a_folder_of_the_repository(self):
        """The same look at the change as in a run that came to its end (review._decided): its own files outside its folder, too."""
        self.env["FAKE_FILES_CHANGED"] = "../one.py;../two.py"
        sub = self.repo / "app"
        sub.mkdir()
        (sub / "chk.py").write_text(CHECK.replace("'two.py'", "'../two.py'"), encoding="utf-8")
        (sub / "x.txt").write_text("x", encoding="utf-8")
        self.git("add", "app")
        self.git("commit", "-q", "-m", "app")
        self.repo = sub
        self.steps("codex", {"files": {"../one.py": ONE, "../two.py": TWO}}, WRITES)
        self.piece()
        self.cut_in_the_check()
        had = len(self.reviews())
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews()) - had), ("done", 1, 1), self.runs()[0].get("review"))


class TestLate(OnlyReviewLeft):
    """[review] late is on."""
    late = True

    def test_only_the_review_is_made(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.resume()
        self.assertEqual((self.it()["status"], self.wrote(), len(self.reviews()), owed.ids(self.p)), ("done", 1, 2, []))

    def test_nobody_can_review_it_now(self):
        self.steps("codex", WRITES, WRITES)
        self.piece()
        self.cut_in_the_review()
        self.quota("claude", 1.0)
        self.resume()
        rec = self.runs()[0]
        self.assertEqual((self.it()["status"], self.wrote(), owed.is_owed(rec)), ("unverified", 1, True), rec["review"])
        self.quota("claude", 0.1)
        self.assertEqual(self.pay(rec["run_id"]), [{"run_id": rec["run_id"], "review": "pass"}])
        self.assertEqual(self.it()["status"], "done")
