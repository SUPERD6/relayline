"""A queue with the person's yes (`ccx q nod`) that goes on by itself (ccx/listwake.py): after a usage limit, a restart, a power
cut. Fake CLIs and the made-up Task Scheduler of test_go_on.py."""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_go_on import HOUR, Alarmed  # noqa: E402

from ccx import doctor, folderhold, listwake, netlook, nod, queue as wq, queueruns, standby, waitlist  # noqa: E402
from ccx.commands import go_on, workqueue  # noqa: E402
from ccx.config import load_config  # noqa: E402

DONE = {"status": "done", "summary": "Read it: load() has three callers, all in api.py."}
LIMIT = {"quota": 5 * HOUR}


class TheList(Alarmed):
    def setUp(self):
        super().setUp()
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:     # one call a try, by the tool that was asked
            f.write("\n[defaults]\nauto_escalate = false\ncapacity_fallback = false\ncrash_fallback = []\n")
        self.plan = self.work.parent / "fake-plan.json"
        os.environ.update(FAKE_PLAN=str(self.plan), CCX_CODEX_BIN=str(self.work.parent / "none"))     # no other tool can do it
        real = nod.Nod.limited
        self.dated = mock.patch.object(nod.Nod, "limited", lambda nod, it, stop, itself, dated: real(nod, it, stop, itself, True))
        self.dated.start()                                  # as if the one tool were all there is
        self.addCleanup(mock.patch.stopall)
        self.key = str(self.work)

    def answers(self, **plan):
        for f in self.plan.parent.glob(self.plan.name + ".*"):
            f.unlink()                                      # from the first answer on
        self.plan.write_text(json.dumps({f"<{k}>": v for k, v in plan.items()}), encoding="utf-8", newline="")

    def add(self, word, *args, to="claude"):
        return self.ccx("q", "add", word, "--brief", f"look at <{word}>", "--to", to, "--mode", "read", *args)[1]["id"]

    def asked(self, word):
        f = self.plan.with_name(f"{self.plan.name}.{word}")
        return len(f.read_text(encoding="utf-8").splitlines()) if f.exists() else 0

    def status(self, i):
        return wq.load(self.work)["items"][i]["status"]

    def lists(self):
        return waitlist.lists(self.p)

    def change(self, **fields):
        f = self.p.state / "go-on.json"
        got = json.loads(f.read_text(encoding="utf-8"))
        got["lists"][self.key].update(fields)
        f.write_text(json.dumps(got), encoding="utf-8")

    def limit_is_back(self):
        """Hours later: for the alarm, and in the queue."""
        self.change(at=time.time() - 60)
        wq.set_meta(self.work, "nod", lambda q: {**q["meta"]["nod"], "wait": {**q["meta"]["nod"]["wait"], "until": time.time() - 180}})

    def alarm(self):
        go_on.main(str(self.hub))
        error = self.p.state / "go-on-error.txt"
        self.assertFalse(error.exists() and error.read_text(encoding="utf-8"))
        self.assertIsNone(self.refused)

    def waiting(self, *args, **plan):
        """A list its limit stopped, after `one` was done."""
        self.answers(**(plan or {"one": [DONE], "two": [LIMIT, DONE]}))
        ids = [self.add(w) for w in (plan or ("one", "two"))]
        self.ccx("q", "nod")
        return ids, self.ccx("q", "run", "--from", "codex", *args)[1]

    # ------------------------------------------------------------ a usage limit
    def test_a_list_its_limit_stopped_goes_on_when_the_limit_is_back(self):
        (one, two), got = self.waiting("--max", "1")
        self.assertEqual((self.status(one), self.status(two), got["list"]["why"]), ("done", "todo", "limit"))
        at = got["list"]["at"] + standby.MARGIN_S
        self.assertEqual((self.windows.entry["at"], self.windows.waker["at"]), (None, at))
        self.assertEqual(self.windows.puts[0], (None, False), "while it worked: at sign-in only")
        said = "by itself at " + time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
        self.assertIn(said, got["go_on"])
        self.assertIn("goes on " + said, self.ccx("q", "ls")[1])
        self.assertIn(said, self.ccx("q", "ls", "--long")[1]["go_on"])
        self.assertIn("0 run(s) and 1 queue(s)", doctor.go_on_row(self.p)[1])
        self.assertEqual(self.waits(), {}, "its pieces have no entries of their own")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(two), self.asked("one"), self.asked("two")), ("done", 1, 2))
        self.assertEqual(self.resumed, [["q", "run", "--cwd", self.key, "--from", "codex", "--max", "1"]])
        self.assertIn("a usage limit was back", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])
        self.assertTrue(self.windows.none(), "nothing is left behind")
        self.assertEqual([f.name for f in self.p.state.glob("list-*")] + list(self.lists()), [])

    def test_the_next_limit_is_waited_for_too_and_counted(self):
        (one,), _ = self.waiting(one=[LIMIT, LIMIT, DONE])
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.asked("one"), self.lists()[self.key]["n"], self.windows.waker is None), (2, 1, False))
        self.limit_is_back()
        self.alarm()
        self.assertEqual(self.status(one), "done")
        self.assertIn("for the 2. time", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])

    def test_before_its_time_nothing_starts(self):
        self.waiting()
        go_on.main(str(self.hub))
        self.assertEqual((self.resumed, len(self.lists())), ([], 1))
        self.assertIsNotNone(self.windows.waker)

    def test_one_that_brought_nothing_on_is_tried_again_without_waking_the_computer(self):
        (one,), got = self.waiting(one=[{"quota": None}, DONE])
        self.assertEqual((got["list"]["next"], self.windows.waker), ("at", None))
        self.assertAlmostEqual(self.windows.entry["at"], got["list"]["at"], delta=2)
        self.limit_is_back()
        self.alarm()
        self.assertEqual(self.status(one), "done")

    def test_another_tool_that_may_be_back_sooner_is_tried_but_the_computer_is_woken_for_the_named_end_only(self):
        self.dated.stop()
        (one,), got = self.waiting(one=[LIMIT, DONE])
        named = got["list"]["named"]
        self.assertAlmostEqual(named, time.time() + 5 * HOUR, delta=30)
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + nod.WAIT_S, delta=30)
        self.assertEqual(self.windows.waker["at"], named + standby.MARGIN_S)
        self.mains = False
        self.change(at=time.time() - 5)
        self.alarm()                                        # half an hour later once more, and still for the named end
        self.assertEqual(self.lists()[self.key]["wake"], named + standby.MARGIN_S)
        self.mains = True
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(one), self.windows.none()), ("done", True))

    # ------------------------------------------------------------ what does not go on by itself
    def test_without_the_yes_no_queue_goes_on(self):
        self.answers(one=[LIMIT, DONE])
        self.add("one")
        got = self.ccx("q", "run", "--from", "codex")[1]
        self.assertNotIn("go_on", got)
        self.assertEqual((self.lists(), self.windows.puts), ({}, []))

    def test_taken_back_or_stopped_or_switched_off(self):
        for argv in (("q", "nod", "--off"), ("stop", "--all"), ("config", "set", "run.go_on", "false")):
            with self.subTest(argv):
                self.ccx("config", "set", "run.go_on", "true")
                self.waiting(one=[LIMIT, DONE])
                self.assertEqual(len(self.lists()), 1)
                self.ccx(*argv)
                self.assertEqual((self.lists(), self.windows.none()), ({}, True), "at once")
                self.assertFalse((self.p.state / "go-on.json").exists())
                self.ccx("stop", "--lift", "--yes")

    def test_a_question_waits_for_the_person(self):
        (one,), got = self.waiting(one=[{"status": "blocked", "summary": "stuck", "open_questions": ["Which currency?"]}, DONE])
        self.assertEqual((got["list"]["why"], self.lists(), self.windows.none()), ("question", {}, True))
        with self.boots():
            self.alarm()
        self.assertEqual((self.asked("one"), self.resumed), (1, []))

    def test_what_is_billed_per_token_is_not_started_with_nobody_there(self):
        for name, change in (("a piece", lambda: self.add("three", to="deepseek")),
                             ("any piece", lambda: self.ccx("config", "set", "routing.auto_paid", "true"))):
            with self.subTest(name):
                self.waiting(one=[LIMIT, DONE])
                change()
                self.ccx("q", "nod")
                self.change(at=time.time() - 60)
                self.alarm()
                self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))
        _, got = self.waiting(one=[LIMIT, DONE])
        self.assertIn("not by itself: ccx may give a piece to a tool that is billed per token", got["go_on"])

    def test_on_battery_or_with_somebody_at_work_it_waits(self):
        (one,), _ = self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        self.mains = False
        self.alarm()
        self.assertEqual((self.resumed, len(self.lists()), self.windows.waker), ([], 1, None))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.mains = True
        self.change(at=time.time() - 60)
        with mock.patch.object(folderhold, "at_work", lambda *a: "somebody"):
            self.alarm()
        self.assertEqual((self.resumed, len(self.lists())), ([], 1))
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.status(one), self.windows.none()), ("done", True))

    def test_what_happens_after_the_alarm_rang_counts_too(self):
        for argv in (("q", "nod", "--off"), ("stop", "--all"), ("config", "set", "run.go_on", "false")):
            with self.subTest(argv):
                self.ccx("config", "set", "run.go_on", "true")
                self.waiting(one=[LIMIT, DONE])
                self.limit_is_back()
                with mock.patch.object(netlook, "offline", lambda *a: self.ccx(*argv) and None):
                    self.alarm()
                self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))
                self.ccx("stop", "--lift", "--yes")

    def test_taken_back_right_before_the_new_one_looks_nothing_is_done(self):
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        real, calls = self.detach, self.asked("one")

        def later(args, log, env, cwd=None):
            nod.end(self.work, "taken back")
            return real(args, log, env, cwd)
        with mock.patch.object(workqueue, "_start", side_effect=AssertionError("it started the pieces without a yes")), \
                mock.patch("ccx.commands.common.detach", later):
            self.alarm()
        self.assertEqual((len(self.resumed), self.asked("one"), self.lists(), self.windows.none()), (1, calls, {}, True))

    def test_a_list_a_person_ended_early_is_left_alone(self):
        self.answers(one=[DONE], two=[DONE])
        self.add("one"), self.add("two")
        self.ccx("q", "nod")
        with mock.patch.object(workqueue, "_locked_run", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.ccx("q", "run", "--from", "codex")
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))
        self.assertGreater(len(self.windows.puts), 0)

    def test_a_folder_that_is_gone_is_forgotten(self):
        self.waiting(one=[LIMIT, DONE])
        self.change(at=time.time() - 60)
        f = self.p.state / "go-on.json"
        f.write_text(f.read_text(encoding="utf-8").replace(json.dumps(self.key), json.dumps(self.key + "-gone")), encoding="utf-8")
        self.alarm()
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    def test_windows_refusing_the_alarm_is_said(self):
        self.windows.refuses = "Windows refused the alarm: access is denied"
        _, got = self.waiting(one=[LIMIT, DONE])
        self.assertEqual((got["go_on"], self.lists()), ("not by itself: Windows refused the alarm: access is denied", {}))

    def test_ccx_failing_at_it_does_not_repeat_for_ever(self):
        self.waiting(one=[LIMIT, DONE])
        for n in range(standby.TRIES):
            self.assertEqual(len(self.lists()), 1, n)
            self.limit_is_back()
            with mock.patch.object(nod, "due", side_effect=RuntimeError("a mistake in ccx")):
                go_on.main(str(self.hub))
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    # ------------------------------------------------------------ the computer went down
    def cut(self):
        """The computer went down two hours ago while the `q run` of this list was at work, and is up again since one."""
        self.answers(one=[DONE])
        one = self.add("one")
        self.ccx("q", "nod")
        watch = listwake.Watch(self.p, self.work, {"args": ["--from", "codex"], "cwd": self.key, "session": None}, None)
        self.assertIsNone(workqueue._claim(self.work))
        watch.begin()
        watch._still()
        lock = wq.qdir(self.work) / queueruns.RUNNER
        lock.write_text(json.dumps({**json.loads(lock.read_text(encoding="utf-8")), "pid": 2 ** 22 + 1}), encoding="utf-8")
        self.old(standby.list_beat(self.p, self.key))
        self.assertIsNotNone(self.windows.entry, "at sign-in")
        return one

    def test_after_a_power_cut_the_list_goes_on_at_sign_in(self):
        one = self.cut()
        with self.boots():
            self.alarm()
        self.assertEqual((self.status(one), self.windows.none(), self.lists()), ("done", True, {}))
        self.assertIn("the computer had gone down", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])

    def test_it_goes_on_although_it_had_to_wait_after_the_restart(self):
        one = self.cut()
        self.mains = False
        with self.boots():
            self.alarm()
        self.assertEqual((self.resumed, len(self.lists())), ([], 1))
        self.mains = True
        self.change(at=time.time() - 5)
        with self.boots():
            self.alarm()
        self.assertEqual(self.status(one), "done")

    def test_a_list_whose_window_was_closed_does_not_come_back(self):
        self.cut()
        with self.boots(up=30 * HOUR):                          # the computer was up all the time
            self.alarm()
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    def test_one_at_work_is_left_alone(self):
        self.cut()
        with self.boots(), mock.patch.object(listwake, "runner", lambda root: {"pid": 1}), \
                mock.patch.object(standby, "runner", lambda root: {"pid": 1}):
            self.alarm()
        self.assertEqual((self.resumed, len(self.lists())), ([], 1))

    def test_another_program_with_the_number_of_the_one_that_is_gone(self):
        self.cut()
        lock = wq.qdir(self.work) / queueruns.RUNNER
        lock.write_text(json.dumps({"pid": os.getpid(), "pid_start": standby_start(-1), "started": 1}), encoding="utf-8")
        self.assertIsNone(queueruns.runner(self.work))
        lock.write_text(json.dumps({"pid": os.getpid(), "started": 1}), encoding="utf-8")
        self.assertIsNotNone(queueruns.runner(self.work), "one that did not say when it began")

    def test_a_second_run_that_is_refused_leaves_the_alarm_of_the_first(self):
        self.cut()
        entry = self.lists()[self.key]
        with mock.patch.object(listwake, "runner", lambda root: {"pid": 1}), \
                mock.patch.object(workqueue, "_start", side_effect=RuntimeError("refused")), self.assertRaises(RuntimeError):
            workqueue.cmd_q(cli_args("q", "run", "--cwd", self.key))
        self.assertEqual(self.lists()[self.key], entry)

    def test_the_list_says_when_it_can_go_on_as_before(self):
        self.cut()
        self.assertEqual(nod.due(self.p, self.work, load_config(self.p))["next"], "now")


def standby_start(shift):
    """What this process would have recorded, had it begun at another moment."""
    from ccx.runners import proc_start
    head, _, tail = proc_start(os.getpid()).rpartition(":")
    digits = "".join(c for c in tail if c.isdigit())
    return f"{head}:{tail.replace(digits, str(int(digits) + shift)) if digits else tail}"


def cli_args(*argv):
    from ccx import cli
    return cli.build_parser().parse_args(argv)


if __name__ == "__main__":
    unittest.main()
