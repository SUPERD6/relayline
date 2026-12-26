"""A list with the person's yes goes on by itself when what it waited for has come: an answer, a review made later, the end of
a limit, a restart. Nobody types a command; one without a yes, a stopped one and one a person ended early stay as they are.
Fake AI tools only."""
import json
import subprocess
import sys
import time
from unittest import mock

from _own_procs import end_own
from ccx import nod, queue as wq
from ccx.commands import list_on, workqueue
from ccx.config import load_config
from test_ccx import ROOT
from test_go_on_queue import DONE, LIMIT, TheList as _TheList
from test_late_review import ONE, TWO, Late as _Late
from test_stop import wait_for

ASKS = {"status": "blocked", "summary": "stuck", "open_questions": ["Which currency do the prices have?"]}


def its_own(cls):
    """Without the tests of the class that it takes its setting from: they run in their own file."""
    for name in {n for n in dir(cls) if n.startswith("test")} - vars(cls).keys():
        setattr(cls, name, None)
    return cls


@its_own
class AnAnswer(_TheList):
    def asking(self, *run, yes=True, **plan):
        """`one` asks and `two` waits for it."""
        self.answers(**{"one": [ASKS, DONE], "two": [DONE], **plan})
        one = self.add("one")
        two = self.add("two", "--dep", one)
        if yes:
            self.ccx("q", "nod")
        self.ccx("q", "run", "--from", "codex", *run)
        self.assertEqual((self.status(one), self.asked("one")), ("todo" if yes else "blocked", 1))
        return one, two

    def answer(self, i, n=1):
        return self.ccx("q", "decide", f"{i}.{n}", "--answer", "euro")[1]

    def test_the_list_goes_on_as_it_was_started_whatever_the_switch(self):
        for switch in ("true", "false"):
            with self.subTest(switch=switch):
                self.ccx("config", "set", "run.go_on", switch)
                self.resumed.clear()
                one, two = self.asking("--max", "1", "--max-usd", "0.5")
                self.assertIn("goes on by itself", self.answer(one)["next"])
                self.assertEqual((self.status(one), self.status(two), self.asked("one"), self.asked("two"), self.refused),
                                 ("done", "done", 2, 1, None))
                self.assertEqual([x[4:] for x in self.resumed], [["--from", "codex", "--max", "1", "--max-usd", "0.5"]])
                self.assertEqual((self.cap(one), self.cap(two)), (0.5, 0.5))
                self.assertIn("an answer", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])
                self.assertEqual((list(self.p.state.glob("list-*")), self.windows.none()), ([], True))

    def stays(self, do, *run):
        one, _ = self.asking(*run)
        do(one)
        self.assertNotIn("goes on by itself", self.answer(one).get("next") or "")
        self.assertEqual((self.resumed, self.asked("one"), self.asked("two")), ([], 1, 0))

    def test_a_stopped_one_stays(self):
        self.stays(lambda one: nod.stopped(self.work))

    def test_a_new_yes_after_a_stop_is_no_start(self):
        def anew(one):
            nod.stopped(self.work)
            self.ccx("q", "nod")
        self.stays(anew)

    def test_one_whose_yes_was_taken_back_stays(self):
        self.stays(lambda one: self.ccx("q", "nod", "--off"))

    def test_no_more_than_one_round_was_wanted(self):
        self.stays(lambda one: None, "--once")

    def test_one_whose_window_was_closed_stays(self):
        def closed(one):                                    # it never came to its end
            e = self.begun()
            e.write_text(json.dumps({**json.loads(e.read_text(encoding="utf-8")), "ended": False}), encoding="utf-8")
        self.stays(closed)

    def test_nothing_starts_while_all_of_ccx_is_stopped(self):
        self.stays(lambda one: self.ccx("stop", "--all"))

    def test_what_may_be_billed_per_token_is_not_started_with_nobody_there(self):
        self.stays(lambda one: self.ccx("config", "set", "routing.auto_paid", "true"))

    def test_nor_one_nobody_has_started(self):
        self.answers(one=[DONE])
        one = self.add("one")
        self.ccx("q", "hold", one, "--question", "Which currency?")
        self.ccx("q", "nod")
        self.assertIn("ccx q run --bg", self.answer(one)["next"])
        self.assertEqual(self.resumed, [])

    def begun(self):
        return next(self.p.state.glob("list-*.begun"))

    def test_a_budget_that_is_used_up_holds(self):
        one, _ = self.asking()
        wq.update(self.work, one, cost_usd=3.0)
        self.ccx("q", "budget", "2")
        self.answer(one)
        self.assertEqual((self.resumed, self.asked("one")), ([], 1))

    def test_an_answer_that_comes_as_the_run_ends(self):
        real, said = workqueue._release, []

        def late(root):
            if not said:
                said.append(self.answer("q1"))
            real(root)
        with mock.patch.object(workqueue, "_release", late):
            self.answers(one=[ASKS, DONE], two=[DONE])
            one = self.add("one")
            two = self.add("two", "--dep", one)
            self.ccx("q", "nod")
            self.ccx("q", "run", "--from", "codex")
        self.assertIn("goes on by itself", said[0]["next"])
        self.assertEqual((self.status(one), self.status(two), self.asked("one"), len(self.resumed)), ("done", "done", 2, 1))

    def test_an_answer_while_one_piece_is_done_by_name(self):
        """`q run --retry` is at work: the list goes on once that is over."""
        self.answers(one=[ASKS, DONE], bad=[{"status": "failed"}] * 2 + [DONE])
        one, bad = self.add("one"), self.add("bad")
        self.ccx("q", "nod")
        self.ccx("q", "run", "--from", "codex")
        self.assertEqual(self.status(bad), "failed")
        real, said = workqueue._release, []

        def late(root):
            if not said:
                said.append(self.answer(one))
            real(root)
        with mock.patch.object(workqueue, "_release", late):
            self.ccx("q", "run", "--from", "codex", "--retry", bad, "--force", "--reason", "try again")
        self.assertEqual((self.status(one), self.status(bad), len(self.resumed)), ("done", "done", 1))

    def test_a_limit_that_holds_is_not_met_again_for_an_answer(self):
        """What is due only later waits: nothing about it is new."""
        self.answers(one=[LIMIT, DONE])
        self.add("one")
        self.ccx("q", "nod")
        self.ccx("q", "run", "--from", "codex")
        self.assertFalse(list_on.news(self.work))
        self.assertEqual((self.resumed, self.asked("one")), ([], 1))

    def test_where_the_switch_is_off_the_run_says_how_the_limit_would_be_waited_for(self):
        self.ccx("config", "set", "run.go_on", "false")
        _, got = self.waiting()
        self.assertIn("ccx config set run.go_on true", got["go_on"])


PC = '''"""ccx on a computer with an alarm that the test rings: argv = "ccx" ARGS... | "alarm" HUB"""
import sys, time
sys.path.insert(0, {root!r})
from ccx import alarm, awake, standby
alarm.here, alarm.put, alarm.there, alarm.drop = lambda: True, lambda *a, **k: None, lambda *a, **k: True, lambda *a, **k: True
awake.on_mains, standby.trial_hub, standby.HERE = lambda: True, lambda p: False, True
standby._last_shutdown = lambda: 0.0
standby.clock_base = lambda now=time.time(): now - (0.5 if sys.argv[1] == "alarm" else 360000)      # it began anew just now
from ccx import cli
from ccx.commands import go_on
sys.exit(go_on.main(sys.argv[2]) if sys.argv[1] == "alarm" else cli.main(sys.argv[2:]))
'''


@its_own
class TheWholeWay(_Late):
    installed = ("codex", "claude", "antigravity")

    def third(self, used):
        """How much of Antigravity's quota is used, as it said itself."""
        self.p.state.mkdir(parents=True, exist_ok=True)
        with open(self.p.state / "agents-asked.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "agent": "antigravity", "quota": [
                {"window": "gemini-weekly", "group": "gemini", "used": used, "resets_at": time.time() + 7200, "window_minutes": 10080}]}) + "\n")

    def test_one_yes_a_limit_a_restart_another_tool_a_later_review_and_the_next_piece(self):
        """The person says yes once. Codex runs out of quota in the middle, Claude takes over, the computer goes down, Claude
        finishes; nobody can review it. Hours later Antigravity can, and the next piece starts. No command by hand after `q run`."""
        self.env.pop("CCX_NO_ALARM", None)
        self.env.update(CCX_NO_NET_LOOK="1", CCX_NO_LATE_REVIEW="1")                 # the test says when it is looked for
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n[run]\ngo_on = true\n' + "".join(
            f'[tiers.{t}]\nantigravity = {{ model = "gemini-x-high", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")), encoding="utf-8")
        pc = self.plan / "pc.py"
        pc.write_text(PC.format(root=str(ROOT)), encoding="utf-8")
        q = ("q", "--cwd", str(self.repo))
        one = self.j(*q, "add", "one", "--brief", "write one.py", "--mode", "write", "--to", "codex", "--check", "python -c 1")["id"]
        two = self.j(*q, "add", "two", "--brief", "write two.py", "--mode", "write", "--to", "claude", "--dep", one, "--check", "python -c 1")["id"]
        self.steps("codex", {"files": {"half.py": "half = 1\n"}, "quota": True}, *[{"quota": True}] * 3)
        self.steps("claude", {"files": {"one.py": ONE}, "hang": True}, {"files": {"half.py": None}}, {"files": {"two.py": TWO}},
                   {"files": {"twice.py": "twice = 1\n"}})
        self.third(1.0)

        def item(i):
            return wq.load(self.repo)["items"][i]
        self.ccx(*q, "nod")
        run = subprocess.Popen([sys.executable, str(pc), "ccx", *q, "run", "--from", "user"], cwd=self.repo, env=self.env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(wait_for(lambda: (self.repo / "one.py").exists(), 60))
        finally:
            run.kill()                                                               # the power goes: all of it at once
            run.wait(30)
        live = item(one)["live"]
        rec = self.rec(live)
        end_own(rec["pid"], rec.get("pid_start"))
        self.assertEqual((item(one)["status"], item(two)["status"]), ("doing", "todo"))
        time.sleep(1)
        rang = subprocess.run([sys.executable, str(pc), "alarm", str(self.hub)], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(rang.returncode, 0, rang.stderr)
        self.assertTrue(wait_for(lambda: item(one)["status"] != "doing", 60))
        self.assertEqual((item(one)["status"], item(one)["agent"], item(two)["status"]), ("unverified", "claude", "todo"), self.p.state)
        self.assertTrue(wait_for(lambda: nod.due(self.p, self.repo, load_config(self.p))["why"] != "running", 30))
        self.third(0.1)
        self.assertEqual([x["review"] for x in self.j("owed", "--due")["reviewed"]], ["pass"])
        self.assertTrue(wait_for(lambda: item(two)["status"] not in ("todo", "doing"), 60), item(two))
        self.assertEqual(item(one)["status"], "done")
        self.assertEqual(((self.repo / "one.py").read_text(encoding="utf-8"), (self.repo / "two.py").read_text(encoding="utf-8")), (ONE, TWO))
        self.assertFalse((self.repo / "twice.py").exists(), "each was done once")
        rows = [json.loads(x) for x in wq.journal(self.repo).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len([r for r in rows if r.get("id") == one and r.get("status") == "done"]), 1)
        review = self.rec(item(one)["run"])["review"]
        self.assertEqual((review["by"], review["late"], review["verdict"]), ("antigravity:gemini-x-high:default", True, "pass"))
        self.assertTrue(wait_for(lambda: nod.due(self.p, self.repo, load_config(self.p))["why"] != "running", 30))


del _TheList, _Late
