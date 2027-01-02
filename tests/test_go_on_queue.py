"""A queue with the person's yes (`ccx q nod`) that goes on by itself (ccx/listwake.py): after a usage limit, a restart, a power
cut. Fake CLIs and the made-up Task Scheduler of test_go_on.py."""
import contextlib
import json
import ntpath
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_go_on import HOUR, Alarmed  # noqa: E402

from ccx import alarm, apidoes, awake, diskroom, doctor, folderhold, gitpaths, hello, listwake, nested, netlook, nod, onlyperson, oslock, owed, \
    personcheck, piececost, queue as wq, queueruns, standby, stop, waitlist  # noqa: E402
from ccx.api import Api, Caller  # noqa: E402
from ccx.commands import common, go_on, workqueue  # noqa: E402
from ccx.commands.list_on import news  # noqa: E402
from ccx.commands.workqueue import left_alone  # noqa: E402
from ccx.config import load_config  # noqa: E402

DONE = {"status": "done", "summary": "Read it: load() has three callers, all in api.py."}
LIMIT = {"quota": 5 * HOUR}


class TheList(Alarmed):
    def setUp(self):
        super().setUp()
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:     # one call a try, by the tool that was asked
            f.write("\n[defaults]\nauto_escalate = false\ncapacity_fallback = false\ncrash_fallback = []\n")
        self.plan = self.work.parent / "fake-list.json"
        os.environ.update(FAKE_LIST=str(self.plan), CCX_CODEX_BIN=str(self.work.parent / "none"))     # no other tool can do it
        real = nod.Nod.limited
        self.dated = mock.patch.object(nod.Nod, "limited", lambda nod, it, stop, itself, dated: real(nod, it, stop, itself, True))
        self.dated.start()                                  # as if the one tool were all there is
        self.addCleanup(mock.patch.stopall)
        self.key = listwake.key(self.work)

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

    def cap(self, i):
        return wq.load(self.work)["items"][i].get("max_usd")

    def lists(self):
        return waitlist.lists(self.p)

    def hours_later(self, hours=6):
        """What the clock says from now on, for the alarm and the queue."""
        real = time.time
        patch = mock.patch.object(time, "time", lambda: real() + hours * HOUR)
        patch.start()
        return patch

    def change(self, **fields):
        f = self.p.state / "go-on.json"
        got = json.loads(f.read_text(encoding="utf-8"))
        got["lists"][self.key].update(fields)
        f.write_text(json.dumps(got), encoding="utf-8")

    def limit_is_back(self):
        """Hours later: for the alarm, and in the queue."""
        self.change(at=time.time() - 60)
        wq.set_meta(self.work, "nod", lambda q: {**q["meta"]["nod"], "wait": {**q["meta"]["nod"]["wait"], "until": time.time() - 180}})

    def limit_is_over(self):
        """For the queue only; no alarm is set."""
        wq.set_meta(self.work, "nod", lambda q: {k: v for k, v in q["meta"]["nod"].items() if k != "wait"})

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
        self.assertEqual(self.resumed, [["q", "run", "--cwd", str(gitpaths.canonical(self.work)), "--from", "codex", "--max", "1"]])
        self.assertIn("a usage limit was back", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])
        self.assertTrue(self.windows.none(), "nothing is left behind")
        self.assertEqual([f.name for f in self.p.state.glob("list-*")] + list(self.lists()), [])

    def test_the_cap_named_for_the_list_holds_when_it_goes_on(self):
        """Also for a piece that had not begun, which knows nothing of it yet."""
        for usd in ("0.5", "0"):
            with self.subTest(usd):
                self.ccx("config", "set", "run.max_usd", "2")
                (one, two), _ = self.waiting("--max", "1", "--max-usd", usd, one=[LIMIT, DONE], two=[DONE])
                self.assertEqual((self.status(two), self.asked("two")), ("todo", 0))
                self.limit_is_back()
                self.alarm()
                self.assertEqual([wq.load(self.work)["items"][i]["max_usd"] for i in (one, two)], [float(usd)] * 2)
                self.assertEqual((self.status(two), self.windows.none()), ("done", True))

    def test_a_cap_named_for_one_piece_while_the_list_waits_is_the_last_word(self):
        """More than for the list, less, and none at all."""
        for whole, own in ("0.5", "2"), ("2", "0.5"), ("0", "0.5"), ("0.5", "0"):
            with self.subTest(whole=whole, own=own):
                (one, two), _ = self.waiting("--max", "1", "--max-usd", whole, one=[LIMIT, LIMIT, DONE], two=[DONE])
                wq.update(self.work, one, status="blocked", why=wq.STOPPED)      # a person stopped this piece
                self.ccx("q", "run", "--from", "codex", "--retry", one, "--max-usd", own)
                self.assertEqual((self.status(one), self.asked("one")), ("todo", 2))
                self.limit_is_back()
                self.alarm()
                self.assertEqual([wq.load(self.work)["items"][i]["max_usd"] for i in (one, two)], [float(own), float(whole)])
                self.assertEqual((self.status(one), self.status(two)), ("done", "done"))

    def test_the_cap_of_one_piece_holds_for_its_parts_and_the_next_times_too(self):
        parts = json.dumps([{"title": f"part {x}", "brief": f"look at <{x}>"} for x in "ab"])
        big = {"status": "blocked", "summary": "SPLIT: too big", "next_step": parts}
        (one,), _ = self.waiting("--max", "1", "--max-usd", "0.5", one=[LIMIT, big])
        self.answers(one=[big], a=[LIMIT, LIMIT, DONE], b=[DONE])
        wq.update(self.work, one, status="blocked", why=wq.STOPPED)
        self.ccx("q", "run", "--from", "codex", "--max", "1", "--retry", one, "--max-usd", "0")
        children = [i for i, it in wq.load(self.work)["items"].items() if it.get("parent") == one]
        self.assertEqual(len(children), 2)
        self.ccx("q", "nod")
        self.change(at=time.time() - 60)
        self.alarm()
        for _ in range(2):
            self.limit_is_back()
            self.alarm()
        self.assertEqual([(self.status(i), wq.load(self.work)["items"][i]["cap_now"]) for i in children], [("done", 0.0)] * 2)

    def test_a_later_cap_for_all_is_not_undone_by_an_older_one_for_a_piece(self):
        (one, two), _ = self.waiting("--max", "1", "--max-usd", "2", one=[LIMIT, LIMIT, DONE], two=[LIMIT, DONE])
        wq.update(self.work, two, status="blocked", why=wq.STOPPED)
        self.ccx("q", "run", "--from", "codex", "--retry", two, "--max-usd", "3")
        self.ccx("q", "run", "--from", "codex", "--max", "1", "--max-usd", "0.5")
        self.assertEqual((self.asked("one"), self.asked("two"), self.cap(two)), (2, 1, 3))      # its turn did not come
        self.limit_is_back()
        self.alarm()
        self.assertEqual([(self.status(i), self.cap(i)) for i in (one, two)], [("done", 0.5)] * 2)

    def test_a_later_cap_under_a_yes_for_that_call_holds_for_the_pieces_it_took_up(self):
        (one, two), _ = self.waiting("--max", "1", "--max-usd", "2", one=[LIMIT, LIMIT, DONE], two=[DONE])
        self.ccx("q", "run", "--from", "codex", "--approved", "--max", "1", "--max-usd", "0.5")
        self.assertEqual((self.asked("one"), self.asked("two")), (2, 0))
        self.limit_is_back()
        self.alarm()
        self.assertEqual([(self.status(i), self.cap(i)) for i in (one, two)], [("done", 0.5), ("done", 2)])

    def test_and_also_when_the_piece_was_held_before_its_agent_began(self):
        """Lower or higher: the last amount a person said for it."""
        for whole, own in ("2", "0.5"), ("0.5", "2"):
            with self.subTest(whole=whole, own=own):
                (one,), _ = self.waiting("--max-usd", whole, one=[LIMIT, DONE])
                with mock.patch.object(workqueue, "run", side_effect=diskroom.DiskFull("no room")):
                    self.ccx("q", "run", "--from", "codex", "--approved", "--max-usd", own)
                self.assertEqual((self.status(one), self.asked("one")), ("todo", 1))
                self.limit_is_back()
                self.alarm()
                self.assertEqual((self.status(one), self.cap(one)), ("done", float(own)))

    # ------------------------------------------------------------ a raised cap and the Windows Hello window
    def raised(self, max_=("--max", "1"), **plan):
        """A list with a cap of 1 for each piece, which `q run --max-usd 2` raises."""
        self.windows_asked = []
        verify = mock.patch.object(hello.HelloVerifier, "__call__", lambda _, text: self.windows_asked.append(text) or hello.VERIFIED)
        for patch in (verify, mock.patch.object(personcheck, "_too_old", lambda *a: "")):
            patch.start()
        self.ccx("config", "set", "run.max_usd", "1")
        return self.waiting(*max_, "--max-usd", "2", **plan)

    def switch(self):
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write("\n[security]\nhello_verifier = true\n")

    def test_a_raised_cap_the_person_agreed_to_holds_each_time_without_a_window(self):
        self.switch()
        (one, two), got = self.raised(one=[LIMIT, LIMIT, DONE], two=[DONE])
        self.assertEqual(self.cap(two), None, "it has not begun: the cap is raised for it only later")
        self.assertIn("by itself at", got["go_on"])
        for asked, state in (2, "todo"), (3, "done"):
            asked_there = len(self.windows_asked)
            self.limit_is_back()
            self.alarm()
            self.assertEqual((self.asked("one"), self.status(one), len(self.windows_asked)), (asked, state, asked_there))
        self.assertEqual((self.status(two), self.cap(one), self.cap(two), len(self.windows_asked)), ("done", 2, 2, 2))
        self.assertEqual([*(self.p.state / "only-person").glob("*.passed")], [])

    def test_a_cap_nobody_agreed_to_there_raises_nothing(self):
        (one, two), _ = self.raised(one=[LIMIT, DONE], two=[DONE])
        self.switch()                                       # afterwards
        self.assertEqual(self.lists()[self.key]["agreed"], {})
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(one), self.status(two), self.cap(one), self.cap(two)), ("done", "done", 2, None))
        self.assertEqual((self.windows_asked, self.windows.none()), ([], True))

    def test_a_piece_the_person_said_yes_to_later_keeps_its_own_cap(self):
        """New or changed, before the list goes on or while it does: nobody was asked about that one."""
        self.switch()
        for changed, during in (False, False), (True, False), (False, True), (True, True):
            with self.subTest(changed=changed, during=during):
                (one, two), _ = self.raised(one=[LIMIT, DONE], two=[DONE])
                asked = len(self.windows_asked)
                if not during:
                    two = self.later(changed and two)
                self.change(at=time.time() - 60)
                self.limit_is_over()
                with self.while_at_work(lambda: self.later(changed and two)) if during else contextlib.nullcontext() as new:
                    self.alarm()
                    if self.lists():                        # `--max 1` a start
                        self.change(at=time.time() - 60)
                        self.alarm()
                two = new[0] if during else two
                self.assertEqual((self.status(one), self.cap(one), self.status(two), self.cap(two)), ("done", 2, "done", None))
                self.assertEqual(len(self.windows_asked), asked)

    def later(self, piece=None):
        """The person says yes to one that is new, or that was changed."""
        if piece:
            wq.update(self.work, piece, brief="look at <two>, and more")
        piece = piece or self.add("two", "--again")
        nod.give(self.work)
        return piece

    @contextlib.contextmanager
    def while_at_work(self, do):
        """Once, when the first piece is about to start. -> [what it gave]"""
        real, got = workqueue.resolve, []

        def resolve(*args, **kw):
            if not got:
                got.append(do())
            return real(*args, **kw)
        with mock.patch.object(workqueue, "resolve", resolve):
            yield got

    def test_nor_is_it_raised_for_one_that_comes_while_the_persons_own_run_is_at_work(self):
        self.switch()
        with self.while_at_work(self.later) as new:
            (one,), _ = self.raised(one=[DONE], max_=())
        self.assertEqual((self.cap(one), self.status(new[0]), self.cap(new[0])), (2, "done", None))

    def test_one_that_is_only_added_does_not_hold_up_the_list(self):
        self.switch()
        (one,), _ = self.raised(one=[LIMIT, DONE])
        two = self.add("two")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(one), self.status(two), self.cap(two)), ("done", "todo", None))

    def test_the_parts_of_an_agreed_piece_are_under_it(self):
        parts = json.dumps([{"title": f"part {x}", "brief": f"look at <{x}>"} for x in "ab"])
        big = {"status": "blocked", "summary": "SPLIT: too big", "next_step": parts}
        self.switch()
        (one,), _ = self.raised(one=[LIMIT, big])
        asked = len(self.windows_asked)
        self.answers(one=[big], a=[LIMIT, DONE], b=[DONE])
        for _ in range(2):
            self.limit_is_back()
            self.alarm()
        self.assertEqual(len(self.windows_asked), asked)
        parts = [i for i, it in wq.load(self.work)["items"].items() if it.get("parent") == one]
        self.assertEqual([self.status(i) for i in parts], ["done", "done"])

    def test_a_start_whose_word_does_not_arrive_is_refused_without_a_window(self):
        self.switch()
        (one,), _ = self.raised(one=[LIMIT, DONE])
        asked = len(self.windows_asked)
        wq.update(self.work, one, max_usd=1, cap_at=0)      # as one that had not begun
        self.limit_is_back()
        with mock.patch.object(personcheck, "handed_on", lambda *a: None):
            self.alarm()
        self.assertEqual((self.asked("one"), self.status(one), len(self.windows_asked)), (1, "todo", asked))

    def test_the_window_says_that_the_cap_holds_later_too(self):
        self.switch()
        self.raised(one=[LIMIT, LIMIT, LIMIT, LIMIT, DONE])
        self.assertIn(personcheck.LATER, self.windows_asked[-1])
        self.assertNotIn(personcheck.LATER, self.windows_asked[0])
        for usd, more, says in ("3", (), True), ("4", ("--approved",), False), ("5", ("--once",), False):
            self.ccx("q", "--cwd", str(self.work), "run", "--from", "codex", "--max-usd", usd, *more)
            self.assertIn(f"--max-usd {usd}", self.windows_asked[-1])
            self.assertEqual(personcheck.LATER in self.windows_asked[-1], says)

    def test_nor_does_it_without_a_yes_to_the_list_and_then_the_cap_is_not_kept(self):
        """Also when that yes comes while the window is open: this run has the cap, and later only what it had begun.
        And a yes that `ccx stop` ended is none."""
        self.switch()
        self.raised(one=[DONE])                             # for the made-up window
        for comes in (False, True):
            with self.subTest(comes=comes):
                self.ccx("q", "nod", "--off")
                self.answers(two=[LIMIT, DONE], three=[LIMIT, DONE])
                two, three = self.add("two"), self.add("three")
                window = hello.HelloVerifier.__call__

                def verify(it, text):
                    if comes:
                        nod.give(self.work)
                    return window(it, text)
                with mock.patch.object(hello.HelloVerifier, "__call__", verify):
                    self.ccx("q", "run", "--from", "codex", "--max", "1", "--max-usd", "2")
                self.assertNotIn(personcheck.LATER, self.windows_asked[-1])
                self.assertEqual(self.cap(two), 2)
                self.assertEqual([e["agreed"] for e in self.lists().values()], [{}] * comes)
                for i in (two, three):
                    wq.update(self.work, i, status="done")
        self.answers(four=[DONE])
        self.add("four")
        nod.give(self.work)
        nod.stopped(self.work)
        self.ccx("q", "run", "--from", "codex", "--max", "1", "--max-usd", "3")
        self.assertIn("--max-usd 3", self.windows_asked[-1])
        self.assertNotIn(personcheck.LATER, self.windows_asked[-1])

    def test_a_lower_cap_named_later_for_a_piece_needs_no_window_either(self):
        """The list's own cap raises nothing then, although it is higher."""
        (one,), _ = self.waiting("--max", "1", "--max-usd", "2", one=[LIMIT, LIMIT, DONE])
        wq.update(self.work, one, status="blocked", why=wq.STOPPED)
        self.ccx("q", "run", "--from", "codex", "--retry", one, "--max-usd", "0.5")
        self.switch()
        self.limit_is_back()
        with mock.patch.object(personcheck, "check", side_effect=AssertionError("a window")):
            self.alarm()
        self.assertEqual((self.status(one), self.cap(one)), ("done", 0.5))

    def test_a_raised_cap_goes_on_also_where_ccx_cannot_tell_who_started_it(self):
        (one,), _ = self.raised(one=[LIMIT, DONE])
        self.limit_is_back()
        real = nested.inside_job
        with mock.patch.object(nested, "inside_job", lambda p, sure=False: real(p, sure=True) if sure else "ccx cannot tell: made up"):
            self.alarm()
        self.assertEqual((self.status(one), self.cap(one), self.windows_asked), ("done", 2, []))

    def test_a_cap_that_is_none_is_refused_and_not_kept_for_the_alarm(self):
        self.waiting("--max", "1", "--max-usd", "0.5", one=[LIMIT, DONE])
        was = self.lists()
        self.ccx("q", "run", "--from", "codex", "--max-usd", "-1")
        self.assertEqual((self.lists(), self.asked("one")), (was, 1))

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
        os.environ.update(CCX_CODEX_BIN=os.environ["CCX_CLAUDE_BIN"].replace("fake_claude", "fake_codex"),
                          FAKE_STATUS_CODEX="quota")        # it is here, and does not say when its limit is over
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
                self.waiting("--max", "1", one=[LIMIT, DONE])
                self.assertEqual(len(self.lists()), 1)
                self.ccx(*argv)
                self.assertEqual((self.lists(), self.windows.none()), ({}, True), "at once")
                self.assertFalse((self.p.state / "go-on.json").exists())
                self.ccx("stop", "--lift", "--yes")

    def test_a_stop_while_the_list_ends(self):
        """It comes after the last look at it; the `ccx stop` that asked is not there any more to see the end."""
        real = listwake.Watch.end

        def ends(watch, due):
            next((self.p.state / "queue-runs").glob("q-*.json")).with_suffix(".stop").touch()
            return real(watch, due)
        with mock.patch.object(listwake.Watch, "end", ends):
            self.waiting(one=[LIMIT, DONE])
        self.assertEqual((list((self.p.state / "queue-runs").iterdir()), self.lists(), self.windows.none()), ([], {}, True))
        self.assertIn("was stopped", nod.due(self.p, self.work, load_config(self.p))["say"])

    def test_a_stop_that_could_not_be_noted_counts_when_the_alarm_rings(self):
        real = listwake.Watch.end

        def ends(watch, due):
            next((self.p.state / "queue-runs").glob("q-*.json")).with_suffix(".stop").touch()
            patch.start()
            return real(watch, due)
        patch = mock.patch.object(nod, "stopped", side_effect=wq.LockBusy("busy"))
        with mock.patch.object(listwake.Watch, "end", ends):
            self.waiting(one=[LIMIT, DONE])
        patch.stop()
        self.assertEqual(len(list((self.p.state / "queue-runs").iterdir())), 2, "left for the next one that looks")
        self.change(at=time.time() - 60)
        with mock.patch.object(piececost, "pid_alive", lambda pid: False), mock.patch.object(listwake, "runner", lambda root: None):
            self.alarm()
        self.assertEqual((self.resumed, self.asked("one"), self.lists()), ([], 1, {}))

    def test_a_stop_of_a_runner_that_is_gone_takes_the_alarm_away_at_once(self):
        self.waiting(one=[LIMIT, DONE])
        batch = self.gone_runner()
        self.ccx("stop", batch, "--wait", "0")
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_a_queue_that_cannot_be_read_does_not_hide_what_a_stop_came_to(self):
        self.waiting(one=[LIMIT, DONE])
        self.change(at=time.time() + HOUR)
        for error in wq.QueueUnreadable("in use"), KeyError("ts"), OSError("in use"), AttributeError("no dict"):
            with self.subTest(error=error), mock.patch.object(listwake, "stands", side_effect=error):
                self.assertEqual(self.ccx("stop", self.gone_runner(), "--wait", "0")[1]["run_id"], "q-" + "a" * 32)
                self.assertEqual(len(self.lists()), 1, "looked at when the alarm rings")

    def gone_runner(self):
        """What a `q run` that was killed leaves in the hub -> its id."""
        batch, where = "q-" + "a" * 32, self.p.state / "queue-runs"
        where.mkdir(exist_ok=True)
        (where / f"{batch}.json").write_text(json.dumps({
            "run_id": batch, "pid": 2 ** 22 + 1, "pid_start": None, "host": socket.gethostname(), "parent_run": None,
            "root": str(self.work)}), encoding="utf-8")
        return batch

    def test_a_question_waits_for_the_person(self):
        (one,), got = self.waiting(one=[{"status": "blocked", "summary": "stuck", "open_questions": ["Which currency?"]}, DONE])
        self.assertEqual((got["list"]["why"], self.lists(), self.windows.none()), ("question", {}, True))
        with self.boots():
            self.alarm()
        self.assertEqual((self.asked("one"), self.resumed), (1, []))

    def _check_paid_change(self, change):
        self.waiting("--max", "1", one=[LIMIT, DONE])
        self.assertIn(self.key, self.lists())
        change()
        self.assertEqual(self.ccx("q", "nod")[0], 0)
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    def test_what_is_billed_per_token_is_not_started_with_nobody_there(self):
        self._check_paid_change(lambda: self.add("three", to="deepseek"))

    def enable_paid_routing(self):
        self.assertEqual(self.ccx("config", "set", "routing.auto_paid", "true")[0], 0)

    def test_paid_routing_prevents_an_existing_alarm_from_starting_work(self):
        self._check_paid_change(self.enable_paid_routing)

    def test_paid_routing_prevents_a_new_alarm(self):
        self.enable_paid_routing()
        _, got = self.waiting("--max", "1", one=[LIMIT, DONE])
        self.assertIn("not by itself: ccx may give a piece to a tool that is billed per token", got["go_on"])
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def used(self, share, hours, paid=True):
        """What Claude Code last said of its weekly quota, for a plan that goes on for money."""
        with open(self.p.state / "quota.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "agent": "claude", "window": "seven_day", "used": share, "paid": paid,
                                "resets_at": time.time() + hours * HOUR, "window_minutes": 10080}) + "\n")

    def test_one_not_started_so_near_the_end_of_its_plan_waits_for_the_reset(self):
        """As at a usage limit: the computer is woken for it, and it does not give up before."""
        self.used(0.85, 72)
        (one,), got = self.waiting(one=[DONE])
        self.assertEqual((got["results"][0]["refused"], got["list"]["why"], self.asked("one")), ("no_quota", "limit", 0))
        at = time.time() + 72 * HOUR
        self.assertAlmostEqual(self.windows.waker["at"], at + standby.MARGIN_S, delta=30)
        self.assertAlmostEqual(got["list"]["at"], at, delta=30)
        self.used(0.85, -0.01)
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(one), self.windows.none()), ("done", True))

    def test_when_another_piece_waits_for_something_else_the_list_is_tried_before_that_too(self):
        self.used(0.85, 72)
        self.answers(one=[DONE], two=[DONE])
        for word, to in ("one", "claude"), ("two", "codex"):               # codex cannot be started
            self.add(word, to=to)
        self.ccx("q", "nod")
        got = self.ccx("q", "run", "--from", "codex")[1]
        self.assertAlmostEqual(got["list"]["at"], time.time() + nod.WAIT_S, delta=30)
        self.assertAlmostEqual(self.windows.waker["at"], time.time() + 72 * HOUR + standby.MARGIN_S, delta=30)

    def test_a_yes_to_paid_use_is_not_one_with_nobody_there(self):
        self.ccx("config", "set", "quota.paid_overflow", "claude=ok")
        (one, two), _ = self.waiting("--max", "1", one=[LIMIT, DONE], two=[DONE])
        self.used(0.95, 72)
        self.limit_is_back()
        wq.set_meta(self.work, "nod", lambda q: {**q["meta"]["nod"], "wait": {**q["meta"]["nod"]["wait"], "named": time.time() - 180}})
        self.alarm()
        self.assertEqual((self.asked("one"), self.asked("two")), (1, 0))
        self.assertAlmostEqual(self.windows.waker["at"], time.time() + 72 * HOUR + standby.MARGIN_S, delta=30)
        self.ccx("q", "run", "--from", "codex")             # a person did
        self.assertEqual((self.status(one), self.status(two), self.windows.none()), ("done", "done", True))

    def test_a_tool_that_is_not_there_any_more_does_not_hold_up_the_others(self):
        """A module that is off now, or no name at all; how the network is, is asked for another tool."""
        for to in "gone-module", "auto":
            with self.subTest(to), mock.patch.dict(os.environ), mock.patch.object(netlook, "_nobody", lambda: False):
                self.answers(two=[LIMIT, DONE])
                one, two = self.add("one", to=to) if to == "auto" else self.add("one"), self.add("two")
                wq.update(self.work, one, to=to, **({"status": "done"} if to == "auto" else {}))
                self.ccx("q", "nod")
                self.ccx("q", "run", "--from", "codex", "--max", "1")
                self.assertEqual(self.asked("two"), 1)
                self.limit_is_back()
                del os.environ["CCX_NO_NET_LOOK"]
                with mock.patch.object(nod, "due", side_effect=lambda *a, real=nod.due, **k: self.first(real(*a, **k), one)):
                    self.alarm()
                self.assertEqual(self.status(two), "done")

    @staticmethod
    def first(due, i):
        return {**due, "ids": [i, *due["ids"]]} if due.get("ids") else due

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

    # ------------------------------------------------------------ another branch in the folder
    def writers(self, **plan):
        """`waiting`, for pieces that change files: its limit stopped the second."""
        self.git("add", "-A")
        self.git("commit", "-qm", "all", "--allow-empty")
        plan = plan or {"one": [DONE], "two": [LIMIT, DONE]}
        self.answers(**{w: [{**a, "write": {str(self.work / f"{w}.py"): f"n = {n}\n"}} if a is DONE else a for n, a in enumerate(of)]
                        for w, of in plan.items()})
        ids = [self.ccx("q", "add", w, "--brief", f"look at <{w}>", "--to", "claude", "--mode", "write", "--check", "exit 0")[1]["id"]
               for w in plan]
        self.ccx("q", "nod")
        return ids, self.ccx("q", "run", "--from", "codex", "--max", "1")[1]

    def says(self, *args):
        return subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True, text=True).stdout.strip()

    def branch(self):
        return self.says("symbolic-ref", "--short", "HEAD")

    def test_another_branch_checked_out_holds_the_list_until_its_own_is_back(self):
        (one, two), got = self.writers()
        self.assertEqual((self.status(one), self.status(two), got["list"]["why"]), ("done", "todo", "limit"), got)
        was = self.branch()
        self.git("checkout", "-q", "-b", "mine")
        self.assertIn("(now: branch mine)", self.ccx("q", "ls")[1], "before the alarm looked, too")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.resumed, self.asked("two"), self.status(two)), ([], 1, "todo"))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.assertIsNone(self.windows.waker, "it does not wake the computer for that")
        for said in (self.ccx("q", "ls")[1], self.ccx("q", "ls", "--long")[1]["go_on"]):
            self.assertIn(f"by itself only once branch {was} is checked out again (now: branch mine)", said)
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.resumed, len(self.lists())), ([], 1), "it still waits")
        self.git("checkout", "-q", was)
        self.assertRegex(self.ccx("q", "ls")[1], r"goes on by itself at \d")
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.status(two), self.asked("two"), self.windows.none()), ("done", 2, True))
        self.assertIn("the branch its list waited for", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])

    def test_a_person_goes_on_with_it_on_any_branch_and_then_it_is_that_one(self):
        (one, two, three), _ = self.writers(one=[DONE], two=[LIMIT, LIMIT, DONE], three=[DONE])
        self.git("checkout", "-q", "-b", "mine")
        self.limit_is_over()
        self.ccx("q", "run", "--from", "codex", "--max", "1")
        self.assertEqual((self.asked("two"), self.lists()[self.key]["branch"]), (2, "refs/heads/mine"))
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(two), self.status(three)), ("done", "done"))

    def checked_out_meanwhile(self, look):
        """The list goes on, and another branch is checked out right before ccx looks for the `look`th time whether to go on."""
        (one, two), _ = self.writers(one=[LIMIT, DONE], two=[DONE])
        was, real, seen = self.branch(), workqueue._budget_stop, []

        def budget_stop(*args, **kw):
            seen.append(1)
            if len(seen) == look:
                self.git("checkout", "-q", "-b", "mine")
            return real(*args, **kw)
        self.limit_is_back()
        with mock.patch.object(workqueue, "_budget_stop", budget_stop):
            self.alarm()
        self.assertEqual((self.status(two), self.asked("two"), self.asked("one")), ("todo", 0, min(look, 2)))
        self.assertIn(f"by itself only once branch {was} is checked out again", self.ccx("q", "ls", "--long")[1]["go_on"])
        self.git("checkout", "-q", was)
        self.limit_is_back() if self.status(one) == "todo" else self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.status(one), self.status(two), self.windows.none()), ("done", "done", True))

    def test_a_branch_checked_out_after_the_alarm_looked_counts_too(self):
        self.checked_out_meanwhile(1)

    def test_and_one_checked_out_while_a_piece_was_at_work(self):
        self.checked_out_meanwhile(4)

    def test_a_restart_and_news_go_by_the_branch_too(self):
        (_, two), _ = self.writers()
        self.git("checkout", "-q", "-b", "mine")
        self.limit_is_over()
        self.assertFalse(news(self.work))
        self.change(at=None, cut=time.time() - 60)
        self.alarm()
        self.assertEqual((self.resumed, self.asked("two"), len(self.lists())), ([], 1, 1))

    def answered_elsewhere(self, page=False):
        """A piece asked, another branch was checked out, and the person answered. (the piece, its branch, what ccx said)"""
        ask = {"status": "blocked", "summary": "Which port?", "open_questions": ["Which port?"]}
        (one,), _ = self.writers(one=[ask, DONE])
        was = self.branch()
        self.git("checkout", "-q", "-b", "mine")
        asked = wq.load(self.work)["items"][one]["questions"][-1]["id"]
        with mock.patch.dict(os.environ):
            os.environ.pop("CCX_NO_ALARM", None)
            if page:
                [need] = Api(self.p).call("look", {"trial": True}, Caller("person"))["data"]["needs"]
                said = Api(self.p).call("answer", {"trial": True, "need": need["id"], "say": "8080", "request_id": "a"}, Caller("person"))
                return one, was, said["data"]["done"]["say"]
            return one, was, self.ccx("q", "decide", asked, "--answer", "8080")[1]

    def test_an_answer_that_comes_on_another_branch_waits_for_its_own(self):
        one, was, said = self.answered_elsewhere()
        self.assertIn(f"the list goes on by itself only once branch {was} is checked out again", said["next"])
        self.assertEqual((self.resumed, self.asked("one"), len(self.lists())), ([], 1, 1))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.resumed, len(self.lists())), ([], 1))
        self.git("checkout", "-q", was)
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.status(one), self.asked("one"), self.windows.none()), ("done", 2, True))

    def test_with_the_switch_off_the_answer_says_that_it_waits(self):
        self.ccx("config", "set", "run.go_on", "false")
        _, was, said = self.answered_elsewhere()
        self.assertIn("does not go on by itself", said["next"])
        self.assertIn(f"with `ccx q run`, once branch {was} is checked out again (now: branch mine)", said["next"])
        self.assertEqual((self.resumed, self.lists()), ([], {}))

    def test_the_page_says_the_same(self):
        said = self.answered_elsewhere(page=True)[2]
        self.assertIn("another branch and goes on with this answer once that is checked out again", said)

    def test_and_with_the_switch_off(self):
        self.ccx("config", "set", "run.go_on", "false")
        self.assertIn("another branch and does not go on by itself", self.answered_elsewhere(page=True)[2])

    def test_a_list_that_stops_there_promises_no_more_than_comes(self):
        self.writers()
        self.git("checkout", "-q", "-b", "mine")
        came = {"why": "news", "n": 0}
        watch = listwake.Watch(self.p, self.work, {}, came)
        with mock.patch.dict(os.environ, {"CCX_NO_ALARM": "1"}):            # in the shell that asks, not where the alarm rings
            self.assertIn("by itself only once", self.ccx("q", "ls")[1])
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8") as f:        # by hand, while its entry is there
            f.write("\n[routing]\nauto_paid = true\n")
        ls = self.ccx("q", "ls")[1]
        self.assertNotIn("by itself", ls)
        self.assertIn("goes on with `ccx q run`, once", ls)
        with mock.patch.object(listwake, "load_config", lambda p: {"run": 1}):
            self.assertFalse(listwake.comes(self.p, self.work))
        yes = nod.standing(wq.load(self.work))
        yes.elsewhere = watch.elsewhere
        ask = yes.over(wq.load(self.work))["ask"]
        self.assertIn("the list goes on with `ccx q run`, once", ask)
        self.assertNotIn("by itself", ask)

    def test_an_answer_promises_nothing_when_the_list_cannot_go_on_anyway(self):
        with mock.patch.object(nod, "due", lambda *a, **k: {"next": "no", "why": "budget"}):
            _, _, said = self.answered_elsewhere()
        self.assertNotIn("goes on", str(said.get("next")))
        self.assertEqual(self.lists(), {})

    def test_one_that_only_reads_does_not_take_the_list_to_the_other_branch(self):
        (_, two), _ = self.waiting("--max", "1", one=[DONE], two=[LIMIT, LIMIT, DONE])
        was = self.lists()[self.key]["branch"]
        self.git("checkout", "-q", "-b", "mine")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.asked("two"), self.lists()[self.key]["branch"]), (2, was))

    def test_a_piece_the_level_of_the_project_leaves_alone_holds_nobody_up(self):
        self.answers(one=[LIMIT, DONE])
        one = self.add("one")
        self.ccx("q", "add", "two", "--brief", "change <two>", "--to", "claude", "--mode", "write", "--check", "exit 0")
        self.ccx("q", "nod")
        q = wq.load(self.work)
        self.assertTrue(nod.standing(q).writes(q))
        self.assertFalse(nod.standing(q, lambda: True).writes(q))
        self.assertTrue(one)

    def test_what_only_reads_goes_on_on_any_branch(self):
        (_, two), _ = self.waiting("--max", "1")
        self.git("checkout", "-q", "-b", "mine")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(two), self.windows.none()), ("done", True))

    def test_on_no_branch_it_goes_by_the_commit(self):
        self.git("checkout", "-q", "--detach")
        (_, two), _ = self.writers()
        self.git("commit", "-qm", "further", "--allow-empty")               # a piece may have made one
        self.assertIsNone(listwake.elsewhere(self.work, self.lists()[self.key]))
        later, e = self.says("rev-parse", "HEAD"), self.lists()[self.key]
        self.git("cherry-pick", "--allow-empty", "HEAD")
        self.git("config", "log.showSignature", "true")
        self.assertIsNone(listwake.elsewhere(self.work, e), "one picked there")
        here = self.says("rev-parse", "HEAD")
        for how in (["merge", "-q", "ahead"], ["merge", "-q", "-m", "x", "ahead"], ["merge", "-q", "ahead^{/a: b}"], ["cherry-pick", "--ff", "ahead"]):
            with self.subTest(how):
                self.git("branch", "-f", "ahead", self.says("-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "a: b"))
                self.git(*how)
                self.assertIsNotNone(listwake.elsewhere(self.work, e), "moved on to commits made elsewhere")
                self.git("checkout", "-q", e["branch"])
                self.git("cherry-pick", "--allow-empty", here)
        self.git("commit", "-qm", "Allow Fast-forward", "--allow-empty")
        self.assertIsNone(listwake.elsewhere(self.work, e))
        self.git("checkout", "-q", e["branch"])
        self.assertIsNone(listwake.elsewhere(self.work, e))
        self.git("checkout", "-q", later)
        self.assertIn(f"commit {later[:10]}", listwake.elsewhere(self.work, e), "a later one that was checked out")
        self.assertIsNone(listwake.elsewhere(self.work, {**e, "branch": None}), "one from before ccx kept it")

    def test_what_happens_after_the_alarm_rang_counts_too(self):
        for argv in (("q", "nod", "--off"), ("stop", "--all"), ("config", "set", "run.go_on", "false")):
            with self.subTest(argv):
                self.ccx("config", "set", "run.go_on", "true")
                self.waiting("--max", "1", one=[LIMIT, DONE])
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
            nod.end(self.work)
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

    def test_at_l0_a_piece_that_changes_files_is_not_started(self):
        self.answers(one=[LIMIT, DONE])
        i = self.ccx("q", "add", "one", "--brief", "change <one>", "--to", "claude", "--mode", "write")[1]["id"]
        self.ccx("q", "nod")
        self.assertIn("go_on", self.ccx("q", "run", "--from", "codex")[1])
        (self.work / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.resumed, self.asked("one"), self.status(i), self.lists(), self.windows.none()), ([], 1, "todo", {}, True))

    def test_one_that_got_further_and_then_could_not_go_on_is_tried_again(self):
        self.answers(one=[DONE], two=[DONE])
        one, two = self.add("one"), self.add("two")
        self.ccx("q", "nod")
        real = diskroom.enough

        def full(*a, **kw):
            if self.asked("one"):
                raise diskroom.DiskFull("99 MB more must be free")
            return real(*a, **kw)
        with mock.patch.object(diskroom, "enough", full):
            got = self.ccx("q", "run", "--from", "codex", "--max", "1")[1]
        self.assertEqual((self.status(one), self.status(two), got["stopped"], got["list"]["next"]), ("done", "todo", "disk full", "now"))
        self.assertIn("by itself at", got["go_on"])
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + nod.WAIT_S, delta=30)
        self.assertIsNone(self.windows.waker)
        self.change(at=time.time() - 60)
        self.alarm()
        self.assertEqual((self.status(two), self.asked("one"), self.windows.none()), ("done", 1, True))

    def test_an_alarm_that_cannot_be_set_is_said_also_for_one_that_got_further(self):
        self.answers(one=[LIMIT])
        self.add("one")
        self.ccx("q", "nod")
        watch = listwake.Watch(self.p, self.work, {"args": []}, None)
        watch.begin()
        with mock.patch.object(waitlist, "arm", side_effect=OSError("access denied")):
            self.assertIn("is open (access denied)", watch.end({"next": "now", "why": "ready"}))
        self.assertEqual(self.lists()[self.key]["no_alarm"], "access denied")

    def test_a_folder_that_is_gone_is_forgotten(self):
        self.waiting(one=[LIMIT, DONE])
        self.change(at=time.time() - 60)
        f = self.p.state / "go-on.json"
        f.write_text(f.read_text(encoding="utf-8").replace(json.dumps(str(gitpaths.canonical(self.work))), json.dumps(self.key + "-gone")), encoding="utf-8")
        self.alarm()
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    # ------------------------------------------------------------ without an alarm: once somebody is there
    def somebody_comes(self):
        """A conversation begins, or ccx's page is open."""
        with mock.patch.object(listwake, "_ring", lambda p, may_have: self.alarm()):
            return listwake.kick(self.p)

    def no_alarm(self):
        """Not Windows."""
        return mock.patch.object(alarm, "here", lambda: False)

    def test_windows_refusing_the_alarm_does_not_lose_the_list(self):
        self.windows.refuses = "Windows refused the alarm: access is denied"
        for switch in ("true", "lists"):
            with self.subTest(switch):
                self.assertEqual(self.ccx("config", "set", "run.go_on", switch)[1], {"run.go_on": {"true": True}.get(switch, switch)})
                (one,), got = self.waiting(one=[LIMIT, LIMIT, DONE])
                self.assertIn("once a conversation begins or ccx's page (`ccx ui`) is open (Windows refused the alarm: access is denied)", got["go_on"])
                self.assertIn("a queue goes on once a conversation begins", doctor.go_on_row(self.p)[1])
                self.assertFalse(self.somebody_comes(), "its time has not come")
                self.limit_is_back()
                self.assertTrue(self.somebody_comes())
                self.assertEqual((self.status(one), self.lists()[self.key].get("errors")), ("todo", None))
                self.limit_is_back()
                self.assertTrue(self.somebody_comes())
                self.assertEqual((self.status(one), self.lists()), ("done", {}))
        self.assertFalse((self.p.state / "go-on-error.txt").exists())

    def test_and_a_single_run_is_told_nothing_of_it(self):
        self.ccx("config", "set", "run.go_on", "lists")
        self.windows.refuses = "Windows refused the alarm: access is denied"
        self.waiting(one=[LIMIT, DONE])
        rid, got = self.stopped()
        self.assertEqual(("go_on" in got, "go_on" in self.rec(rid)), (False, False))

    def test_the_alarm_is_tried_again_and_then_no_reason_stays(self):
        self.windows.refuses = "Windows refused the alarm: access is denied"
        self.waiting(one=[LIMIT, LIMIT, DONE])
        self.windows.refuses = None
        self.limit_is_back()
        self.assertTrue(self.somebody_comes())
        self.assertNotIn("no_alarm", self.lists()[self.key])
        self.assertIsNotNone(self.windows.entry)

    def test_where_there_is_no_alarm_a_list_goes_on_once_somebody_is_there(self):
        with self.no_alarm():
            (one, two), got = self.waiting()
            self.assertIn(", once a conversation begins or ccx's page (`ccx ui`) is open; not wanted: ccx q nod --off", got["go_on"])
            self.assertFalse(self.somebody_comes())
            self.limit_is_back()
            self.assertTrue(self.somebody_comes())
        self.assertEqual((self.status(one), self.status(two), self.lists(), self.windows.puts), ("done", "done", {}, []))
        self.assertFalse(self.somebody_comes())

    def test_there_too_a_restart_is_told_from_a_closed_window(self):
        for up, then in ((HOUR, "done"), (30 * HOUR, "todo")):
            with self.subTest(up=up), self.no_alarm():
                one = self.cut(alarm=False)
                with self.boots(up=up):
                    self.assertEqual(self.somebody_comes(), then == "done")
                self.assertEqual((self.status(one), len(self.resumed)), (then, 1))
                (wq.qdir(self.work) / queueruns.RUNNER).unlink(missing_ok=True)

    def test_a_window_closed_long_before_the_restart_is_still_a_closed_window(self):
        with self.no_alarm():
            one = self.cut(alarm=False)
            with self.boots(up=30 * HOUR):
                self.assertFalse(self.somebody_comes())                 # looked at before that restart
            self.assertEqual(self.lists(), {})
            with self.boots(), mock.patch.object(standby, "_last_shutdown", lambda: 0.0):
                self.assertFalse(self.somebody_comes())
            self.assertEqual((self.status(one), len(self.resumed)), ("todo", 0))

    def test_a_week_counts_from_its_last_sign_of_life(self):
        with self.no_alarm():
            one = self.cut(alarm=False)
            self.old(waitlist.beat(self.p, self.key), ago=8 * 24 * HOUR)
            with self.boots(), mock.patch.object(standby, "_last_shutdown", lambda: 0.0):
                self.assertTrue(self.somebody_comes())
        self.assertEqual((self.status(one), self.resumed, self.lists()), ("todo", [], {}))

    @unittest.skipIf(os.name == "nt", "its own clock counts sleep")
    def test_a_night_with_the_lid_closed_is_no_restart(self):
        with mock.patch.object(awake, "_clock", lambda: 20 * HOUR), mock.patch.object(time, "monotonic", lambda: 3 * HOUR):
            self.assertAlmostEqual(awake.began(), time.time() - 20 * HOUR, delta=5)

    def test_while_one_is_at_work_nothing_is_started_for_the_next(self):
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        with oslock.hold(self.p.state / "go-on-work.lock", 0.0, "a test"):
            self.assertFalse(self.somebody_comes())
        self.assertTrue(self.somebody_comes())

    def test_it_is_not_of_the_conversation_that_happens_to_be_open(self):
        with mock.patch.dict(os.environ, OPENAI_API_KEY="k"):
            self.waiting(one=[LIMIT, LIMIT, DONE])
        self.limit_is_back()
        with mock.patch.dict(os.environ, ANTHROPIC_API_KEY="k"):
            self.alarm()
        self.assertEqual(self.lists()[self.key]["logins"], ["OPENAI_API_KEY"], "as the person started it")
        self.limit_is_back()
        around = {k: "x" for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID",
                                   "DSH_SESSION_ID", "CCX_LEAD", "CCX_LEAD_SESSION", "HTTPS_PROXY")}
        with mock.patch.dict(os.environ, around), mock.patch.object(listwake.subprocess, "run") as run:
            self.assertTrue(listwake.kick(self.p))
        env = run.call_args.kwargs["env"]
        self.assertEqual({k for k in around if k in env}, {"OPENAI_API_KEY", "HTTPS_PROXY"}, "a login only if it was started with one")

    def test_nobody_starts_what_is_not_to_go_on(self):
        for argv in (("q", "nod", "--off"), ("stop", "--all"), ("config", "set", "run.go_on", "false")):
            with self.subTest(argv), self.no_alarm():
                self.ccx("config", "set", "run.go_on", "lists")
                self.waiting(one=[LIMIT, DONE])
                kept = self.lists()
                self.assertEqual(len(kept), 1)
                self.limit_is_back()
                self.ccx(*argv)
                self.assertFalse(self.somebody_comes())
                stop.dispatch_mark(self.p).unlink(missing_ok=True)
        self.assertEqual(self.resumed, [])

    def test_nor_does_a_run_of_ccx_or_one_that_comes_while_it_is_at_work(self):
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        with mock.patch.dict(os.environ, CCX_PARENT_RUN="r1"):
            self.assertFalse(self.somebody_comes())
        with mock.patch.object(listwake, "runner", lambda root: {"pid": 1}):
            self.assertFalse(self.somebody_comes())
        self.assertEqual(self.resumed, [])

    def test_a_new_conversation_and_the_open_page_look_for_it(self):
        self.waiting(one=[LIMIT, DONE])
        with mock.patch.object(listwake, "kick", side_effect=[False, False, SystemExit]) as looked:
            self.ccx("mem", "delta", "--as", "claude")
            self.assertEqual(looked.call_count, 1)
            over = mock.Mock(wait=lambda seconds: seconds != listwake.BEAT_S)
            with self.assertRaises(SystemExit):
                listwake.while_open(self.p, over)               # at once, and then every minute

    def test_only_lists(self):
        """`lists`: a single run that its limit stopped waits for the person, also one that was waiting when that was said."""
        self.assertEqual(self.ccx("config", "set", "run.go_on", "maybe")[0], 3)
        run, _ = self.stopped()
        self.waiting(one=[LIMIT, DONE])
        self.assertEqual((list(self.waits()), len(self.lists())), ([run], 1))
        self.ccx("config", "set", "run.go_on", "lists")
        self.assertEqual((self.waits(), len(self.lists())), ({}, 1))
        self.assertIsNotNone(self.windows.entry, "for the list")
        self.old(self.work / ".git" / "logs" / "HEAD")
        _, got = self.stopped()
        self.assertEqual((self.waits(), len(self.lists()), "go_on" in got), ({}, 1, False))
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.lists(), self.windows.none(), [x[0] for x in self.resumed]), ({}, True, ["q"]))

    def test_ccx_failing_at_it_does_not_repeat_for_ever(self):
        self.waiting(one=[LIMIT, DONE])
        for n in range(standby.TRIES):
            self.assertEqual(len(self.lists()), 1, n)
            self.limit_is_back()
            with mock.patch.object(nod, "due", side_effect=RuntimeError("a mistake in ccx")):
                go_on.main(str(self.hub))
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    # ------------------------------------------------------------ the computer went down
    def cut(self, once=False, alarm=True):
        """The computer went down two hours ago while the `q run` of this list was at work, and is up again since one."""
        self.answers(one=[DONE])
        one = self.add("one")
        self.ccx("q", "nod")
        watch = listwake.Watch(self.p, self.work, {"args": ["--from", "codex"], "cwd": self.key, "session": None}, None, once)
        self.assertIsNone(workqueue._claim(self.work))
        watch.begin()
        watch._still()
        lock = wq.qdir(self.work) / queueruns.RUNNER
        lock.write_text(json.dumps({**json.loads(lock.read_text(encoding="utf-8")), "pid": 2 ** 22 + 1}), encoding="utf-8")
        if (beat := waitlist.beat(self.p, self.key)).exists():
            self.old(beat)
        self.assertEqual(self.windows.entry is None, once or not alarm, "at sign-in")
        return one

    def test_after_a_power_cut_the_list_goes_on_at_sign_in(self):
        one = self.cut()
        with self.boots():
            self.alarm()
        self.assertEqual((self.status(one), self.windows.none(), self.lists()), ("done", True, {}))
        self.assertIn("the computer had gone down", self.ccx("q", "ls", "--long")[1]["last_run"]["went_on"])

    def test_a_stop_nobody_could_note_before_the_power_cut_counts_at_sign_in(self):
        one = self.cut()
        (self.p.state / "queue-runs" / f"{self.gone_runner()}.stop").touch()
        with self.boots():
            self.alarm()
        self.assertEqual((self.status(one), self.resumed, self.lists(), self.windows.none()), ("todo", [], {}, True))
        self.assertIn("was stopped", nod.due(self.p, self.work, load_config(self.p))["say"])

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

    def test_after_the_restart_ccx_fails_once_and_goes_on_the_next_time(self):
        """Neither a queue file that cannot be read for a moment nor a `q run` that ends at once loses it."""
        dies = mock.patch("ccx.commands.common.detach", self.keeps(lambda: mock.Mock(poll=lambda: 1)))
        for fails in (mock.patch.object(nod, "due", side_effect=OSError("in use")), dies):
            with self.subTest(fails=str(fails.attribute)):
                one = self.cut()
                with self.boots():
                    with fails:
                        go_on.main(str(self.hub))
                    (self.p.state / "go-on-error.txt").unlink(missing_ok=True)
                    self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
                    self.change(at=time.time() - 5)
                    self.alarm()
                self.assertEqual((self.status(one), self.lists()), ("done", {}))
                (wq.qdir(self.work) / queueruns.RUNNER).unlink(missing_ok=True)

    def test_that_it_was_cut_is_kept_until_it_goes_on(self):
        """Even over another restart: a person is at work on it at sign-in, or its tool is back only later."""
        a, b = self.somebody()
        later = mock.patch.object(nod, "due", lambda *_: {"next": "at", "at": time.time() + HOUR, "why": "limit", "ids": []})
        for name, waits in (("retry", (a, b)), ("limit", (later,)),
                            ("other work", (mock.patch.object(go_on, "_not_now", side_effect=SystemExit),))):
            with self.subTest(name), self.boots():
                one = self.cut()
                with contextlib.ExitStack() as all_:
                    for w in waits:
                        all_.enter_context(w)
                    with contextlib.suppress(SystemExit):
                        self.alarm()
                got = self.lists()[self.key]
                self.assertTrue(got.get("cut") or got.get("since"))
                if got["at"]:
                    self.change(at=time.time() - 5)
                with self.boots(up=60, down=120):         # an orderly restart since
                    self.alarm()
                self.assertEqual((self.status(one), self.lists()), ("done", {}))
                (wq.qdir(self.work) / queueruns.RUNNER).unlink(missing_ok=True)

    def test_ccx_fails_at_one_whose_window_was_closed(self):
        self.cut()
        with self.boots(up=30 * HOUR), mock.patch.object(listwake, "due", side_effect=RuntimeError("a mistake in ccx")):
            go_on.main(str(self.hub))
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_after_the_restart_it_is_not_forgotten_while_it_starts(self):
        """Not in the list of those that are due either, as one that was cut has no time of its own."""
        self.cut()
        with self.boots():
            one, = listwake.due(self.p, load_config(self.p), lambda key: contextlib.nullcontext(), {}, 0, left_alone)
            self.assertIsNotNone(listwake.starts(self.p, one))
            for works, n in (({self.key: 1}, 0), ({}, 1)):
                self.assertEqual(len(listwake.due(self.p, load_config(self.p), lambda key: contextlib.nullcontext(), works, 0, left_alone)), n)

    def test_a_list_whose_window_was_closed_does_not_come_back(self):
        self.cut()
        with self.boots(up=30 * HOUR):                          # the computer was up all the time
            self.alarm()
        self.assertEqual((self.resumed, self.lists(), self.windows.none()), ([], {}, True))

    def test_one_at_work_is_left_alone(self):
        self.cut()
        a, b = self.somebody()
        with self.boots(), a, b:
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
        a, b = self.somebody()
        with a, b, mock.patch.object(workqueue, "_start", side_effect=RuntimeError("refused")), self.assertRaises(RuntimeError):
            workqueue.cmd_q(cli_args("q", "run", "--cwd", self.key))
        self.assertEqual(self.lists()[self.key], entry)

    # ------------------------------------------------------------ a stop on the page
    def page(self, **what):
        return Api(self.p).call("stop", {"trial": True, **what}, Caller("person"))

    def project(self):
        return Api(self.p).call("look", {"trial": True}, Caller("person"))["data"]["jobs"][0]["project"]

    def test_a_stop_on_the_page_calls_it_off(self):
        self.waiting(one=[LIMIT, DONE])
        project = self.project()
        for n, what in enumerate(({"project": project}, {"all": True})):
            with self.subTest(what):
                if n:
                    self.ccx("q", "nod")
                    self.answers(one=[LIMIT, DONE])
                    self.limit_is_over()
                    self.ccx("q", "run", "--from", "codex")
                self.assertEqual(list(self.lists()), [self.key])
                self.assertEqual(self.page(**what, request_id=f"s{n}")["data"], {"stopped": [], "stopping": [], "failed": []})
                self.assertEqual((self.lists(), self.windows.none()), ({}, True))
        self.alarm()
        self.assertEqual(self.resumed, [])

    def test_a_stop_of_another_project_leaves_it(self):
        self.waiting(one=[LIMIT, DONE])
        with mock.patch.object(apidoes.Reads, "_known"):
            self.page(project="another", request_id="s")
        self.assertEqual(list(self.lists()), [self.key])

    def test_a_stop_on_the_page_that_could_not_be_written_down_says_so(self):
        self.waiting(one=[LIMIT, DONE])
        with mock.patch.object(waitlist, "clear", side_effect=OSError("no")):
            got = self.page(project=self.project(), request_id="s")["error"]
        self.assertIn("ccx q --cwd", str(got))
        self.assertIn("nod --off", str(got))
        self.page(project=self.project(), request_id="s")   # the same request again
        self.assertEqual(self.lists(), {})

    def test_one_that_cannot_be_called_off_does_not_hold_up_the_others(self):
        self.waiting(one=[LIMIT, DONE])
        f, real = self.p.state / "go-on.json", waitlist.clear
        got = json.loads(f.read_text(encoding="utf-8"))
        got["lists"] = {"held": {**got["lists"][self.key], "root": str(self.work / "held")}, **got["lists"]}
        f.write_text(json.dumps(got), encoding="utf-8")

        def clear(p, k=None, **kw):
            if k in (None, "held"):
                raise OSError("no")
            return real(p, k, **kw)
        with mock.patch.object(waitlist, "clear", clear):
            self.assertIn("held", str(self.page(all=True, request_id="s")["error"]))
        self.assertEqual((list(self.lists()), stop.dispatch_mark(self.p).exists()), (["held"], False))

    def test_a_list_that_cannot_be_read_is_no_list_that_was_stopped(self):
        self.waiting(one=[LIMIT, DONE])
        ask = {"project": self.project(), "request_id": "s"}
        with mock.patch.object(waitlist, "lists", side_effect=OSError("no")):
            self.assertIn("nod --off", str(self.page(**ask)["error"]))
        self.page(**ask)
        self.assertEqual(self.lists(), {})

    def test_a_stop_sent_again_reaches_the_list_that_began_meanwhile(self):
        self.waiting(one=[LIMIT, DONE])
        project, was = self.project(), self.lists()[self.key]
        for n, (now, stopped) in enumerate((({"at": None, "new": True}, ["q-1"]), ({}, []))):     # {}: a person's `q run --retry`
            with self.subTest(now):
                listwake._put(self.p, self.key, was)
                ask, asked = {"project": project, "request_id": f"s{n}"}, []
                with mock.patch.object(waitlist, "clear", side_effect=OSError("no")):
                    self.assertIn("error", self.page(**ask))
                self.change(**now)
                with mock.patch.object(stop, "queue_runners", lambda p: {"q-1": self.work, "q-2": self.work.parent}), \
                        mock.patch.object(stop, "stop_for_cli", lambda p, rid, wait: asked.append(rid) or {"stopped": True}):
                    self.page(**ask)
                self.assertEqual((asked, self.lists()), (stopped, {}))

    def test_a_stop_sent_again_leaves_a_list_started_since(self):
        self.waiting(one=[LIMIT, DONE])
        ask = {"project": self.project(), "request_id": "s"}
        self.page(**ask)
        self.answers(one=[LIMIT, DONE])
        self.limit_is_over()
        self.ccx("q", "run", "--from", "codex")
        self.assertEqual(list(self.lists()), [self.key])
        self.page(**ask)
        self.assertEqual(list(self.lists()), [self.key])

    def test_a_stop_on_the_page_reaches_one_that_starts_right_now(self):
        self.waiting(one=[LIMIT, DONE])
        project, real = self.project(), common.detach

        def stopped_first(*a, **k):
            self.page(project=project, request_id="s")
            return real(*a, **k)
        self.limit_is_back()
        with mock.patch.object(common, "detach", stopped_first):
            go_on.main(str(self.hub))
        self.assertNotIn("this very moment", json.dumps(wq.load(self.work)["meta"]), "nothing to try again")
        self.assertEqual((self.asked("one"), self.lists(), self.windows.none()), (1, {}, True))

    # ------------------------------------------------------------ order, and what is left
    @staticmethod
    def somebody():
        """Another `q run` works on it."""
        return mock.patch.multiple(listwake, runner=lambda root: {"pid": 1}), mock.patch.multiple(standby, runner=lambda root: {"pid": 1})

    def test_near_its_end_a_limit_is_waited_for_once(self):
        """The tool is back in two minutes, and the queue tries again after ten: one alarm, not one a minute until then."""
        (one,), got = self.waiting(one=[{"quota": 120}, DONE])
        self.assertEqual(self.windows.waker["at"], got["list"]["at"])
        self.assertGreater(got["list"]["at"], got["list"]["named"] + standby.MARGIN_S)
        for hours, goes in ((0.05, []), (0.18, [self.key])):
            clock = self.hours_later(hours)
            due = listwake.due(self.p, load_config(self.p), lambda key: contextlib.nullcontext(), {}, time.time() + 60, left_alone)
            clock.stop()
            self.assertEqual([one["key"] for one in due], goes)
        self.assertEqual(self.lists()[self.key]["at"], got["list"]["at"])

    def test_a_run_of_the_persons_own_at_work_when_the_alarm_rings(self):
        self.waiting(one=[LIMIT, DONE])
        self.change(at=time.time() - 60)
        a, b = self.somebody()
        with a, b:
            self.alarm()
        self.assertEqual(self.resumed, [])
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.assertIsNone(self.windows.waker)

    def test_a_person_starts_one_while_ccx_waits_for_the_network(self):
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        a, b = self.somebody()

        def meanwhile(*_):
            a.start(), b.start()
            listwake.Watch(self.p, self.work, {"args": []}, None).begin()
        with mock.patch.object(netlook, "offline", meanwhile):
            self.alarm()
        self.assertEqual((self.resumed, self.lists()[self.key]["at"], "new" in self.lists()[self.key]), ([], None, False))
        self.assertIsNotNone(self.windows.entry)

    def test_a_person_starts_one_and_the_network_stays_away(self):
        """Theirs is at work, or came to another time: what the alarm saw before does not count."""
        self.waiting(one=[LIMIT, DONE])
        a, b = self.somebody()

        def begins(*_):
            a.start(), b.start()
            listwake.Watch(self.p, self.work, {"args": []}, None).begin()
            return "no network"

        def came_to(says):
            def ended(*_):
                self.change(at=time.time() + 5 * HOUR)
                return says
            return ended
        for says in ("no network", None):
            self.limit_is_back()
            with mock.patch.object(go_on, "_not_now", came_to(says)):
                self.alarm()
            self.assertEqual(self.resumed, [])
            self.assertAlmostEqual(self.lists()[self.key]["at"], time.time() + 5 * HOUR, delta=30)
        self.limit_is_back()
        with mock.patch.object(go_on, "_not_now", begins):
            self.alarm()
        self.assertIsNone(self.lists()[self.key]["at"])
        self.assertTrue(waitlist.beat(self.p, self.key).exists())

    def test_an_answer_older_than_the_entry_changes_nothing(self):
        self.waiting(one=[LIMIT, DONE])
        seen = self.lists()[self.key]
        self.change(at=5.0)
        for new in ({**seen, "at": 7.0}, None):
            self.assertFalse(listwake._put(self.p, self.key, new, seen))
            self.assertEqual(self.lists()[self.key]["at"], 5.0)

    def test_a_person_retries_a_piece_just_as_the_list_starts(self):
        """`q run --retry` does not go by the yes, and has no entry: the one of the alarm is looked at again."""
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        a, b = self.somebody()

        def busy():
            a.start(), b.start()
            return mock.Mock(poll=lambda: 2)
        with mock.patch("ccx.commands.common.detach", self.keeps(busy)):
            self.alarm()
        got = self.lists()[self.key]
        self.assertAlmostEqual(got["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.assertFalse(got["new"])

    def test_one_that_failed_after_it_let_go_leaves_the_next_alone(self):
        self.answers(one=[LIMIT])
        self.add("one")
        self.ccx("q", "nod")
        first, second = (listwake.Watch(self.p, self.work, {"args": []}, None) for _ in range(2))
        first.begin()
        first.over()
        a, b = self.somebody()
        with a, b:
            second.begin()
            first.end({"next": "at", "at": time.time() + 600, "why": "held up"})
        second._still()
        self.assertIsNone(self.lists()[self.key]["at"])

    def test_the_yes_or_the_switch_goes_while_a_run_ends(self):
        for how in (("q", "nod", "--off"), ("config", "set", "run.go_on", "false")):
            self.answers(one=[LIMIT])
            self.add("one")
            self.ccx("q", "nod")
            watch = listwake.Watch(self.p, self.work, {"args": []}, None)
            watch.begin()
            real = listwake._when

            def meanwhile(*a):
                got = real(*a)
                self.ccx(*how)
                return got
            with mock.patch.object(listwake, "_when", meanwhile):
                self.assertIsNone(watch.end({"next": "at", "at": time.time() + 600, "why": "held up"}))
            self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_a_damaged_entry_stops_neither_a_command_nor_the_alarm(self):
        self.waiting(one=[LIMIT, DONE])
        self.change(root=None)
        self.assertEqual(self.lists(), {})
        self.alarm()
        with mock.patch.object(waitlist, "lists", side_effect=KeyError("x")):
            listwake.tidy(self.p, lambda: self.work)

    def test_the_list_it_has_just_started_is_not_forgotten_when_it_looks_again(self):
        self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        seen, real = [], self.detach

        class Slow:                                         # its process has not taken the queue yet
            n = 0

            def poll(slow):
                slow.n += 1
                if slow.n < 3:
                    seen.append(self.lists().get(self.key, {}).get("new"))
                    return None
                if slow.n == 3:
                    real(*slow.args)
                return 0
        with mock.patch.object(go_on, "LOOK_S", 0.0), mock.patch("ccx.commands.common.detach", self.keeps(Slow)):
            self.alarm()
        self.assertEqual((seen, len(self.resumed), self.lists(), self.windows.none()), ([True, True], 1, {}, True))

    @staticmethod
    def keeps(what):
        def start(args, log, env, cwd=None):
            got = what()
            got.args = args, log, env, cwd
            return got
        return start

    def test_one_that_failed_before_it_could_say_anything_is_tried_again_but_not_for_ever(self):
        self.waiting(one=[LIMIT, DONE])
        for _ in range(standby.TRIES):
            self.assertEqual(len(self.lists()), 1)
            self.limit_is_back()
            with mock.patch("ccx.commands.common.detach", self.keeps(lambda: mock.Mock(poll=lambda: 1))):
                self.alarm()
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_once_is_once(self):
        got = self.waiting("--once", one=[LIMIT, DONE])[1]
        self.assertEqual((got["list"]["next"], "go_on" in got, self.lists(), self.windows.none()), ("at", False, {}, True))

    def test_a_power_cut_in_the_middle_of_once(self):
        self.cut(once=True)
        with self.boots():
            self.alarm()
        self.assertEqual((self.resumed, self.lists()), ([], {}))

    def test_once_takes_the_place_of_what_waits(self):
        self.waiting(one=[LIMIT, DONE])
        listwake.Watch(self.p, self.work, {"args": []}, None, once=True).begin()
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_once_refused_before_it_began_leaves_what_waits(self):
        self.waiting(one=[LIMIT, DONE])
        watch = listwake.Watch(self.p, self.work, {"args": []}, None, once=True)
        self.assertIsNone(watch.end({"next": "no", "why": "x"}))
        self.assertEqual(len(self.lists()), 1)

    def test_once_leaves_what_it_did_not_come_to_for_now(self):
        for once, says in ((True, "now"), (False, "at")):
            self.answers(one=[DONE], two=[LIMIT])
            self.add("one"), self.add("two")
            self.ccx("q", "nod")
            got = nod.ends(self.p, self.work, load_config(self.p), nod.standing(wq.load(self.work)), "otherwise", {"kind": "quota"}, once=once)
            self.assertEqual(got["next"], says)

    def test_while_dispatch_is_stopped_no_alarm_is_set(self):
        self.answers(one=[DONE])
        self.add("one")
        self.ccx("q", "nod")
        self.ccx("stop", "--all")
        got = self.ccx("q", "run", "--from", "codex")[1]
        self.assertEqual((got.get("go_on"), self.lists(), self.windows.none()), (None, {}, True))

    def test_the_rest_settled_by_a_person_needs_no_alarm(self):
        (one,), _ = self.waiting(one=[LIMIT, DONE])
        self.ccx("q", "done", one, "--ok", "1")
        self.assertEqual((self.lists(), self.windows.none()), ({}, True))

    def test_a_closed_window_is_noticed_by_the_next_queue_command(self):
        self.cut()
        with self.boots(up=30 * HOUR):
            self.ccx("q", "ls")
        self.assertEqual((self.lists(), self.windows.none(), list(self.p.state.glob("list-*"))), ({}, True, []))

    def test_a_folder_is_the_same_however_it_is_written(self):
        self.answers(one=[LIMIT, DONE])
        self.add("one")
        self.ccx("q", "nod")
        here = os.getcwd()
        os.chdir(self.work.parent)
        try:
            workqueue.cmd_q(cli_args("q", "run", "--from", "codex", "--cwd", self.work.name))
        finally:
            os.chdir(here)
        self.assertEqual(list(self.lists()), [self.key])
        with contextlib.suppress(OSError, NotImplementedError):     # Windows may not let an ordinary user make one
            (link := self.work.parent / "link").symlink_to(self.work, target_is_directory=True)
            self.assertEqual(listwake.key(link), self.key)
        with mock.patch.object(os.path, "normcase", ntpath.normcase):
            self.assertEqual(listwake.key(self.work), ntpath.normcase(gitpaths.canonical(self.work)))
        self.assertTrue(Path(self.lists()[self.key]["root"]).is_absolute())
        self.assertIn("goes on by itself at", self.ccx("q", "ls")[1])
        self.ccx("q", "nod", "--off")
        self.assertTrue(self.windows.none())

    def test_a_drive_that_stays_away_is_not_waited_for_for_ever(self):
        self.waiting(one=[LIMIT, DONE])
        there, exists, root = Path.is_dir, os.path.exists, gitpaths.canonical(self.work)
        gone = (mock.patch.object(Path, "is_dir", lambda f: f != root and there(f)),
                mock.patch.object(os.path, "exists", lambda f: str(f) != root.anchor and exists(f)))
        self.change(at=time.time() - 60)
        with gone[0], mock.patch.object(go_on, "_not_now", lambda *a: "there is no E:"), gone[1]:
            go_on.go(self.p)
            self.assertEqual(len(self.lists()), 1)
            self.change(at=time.time() - 60, since=time.time() - standby.KEEP_S - 60)
            go_on.go(self.p)
        self.assertEqual((self.resumed, self.lists()), ([], {}))

    def test_a_piece_that_may_write_is_not_reviewed_for_money(self):
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write('\n[review]\nalso = ["dsh:x:high"]\n')
        self.answers(one=[LIMIT, DONE])
        self.ccx("q", "add", "fix it", "--brief", "fix the bug in <one>", "--to", "claude")
        self.ccx("q", "nod")
        got = self.ccx("q", "run", "--from", "codex")[1]
        self.assertIn("dsh", got["go_on"])
        self.assertEqual(self.lists(), {})

    def test_a_piece_that_only_waits_for_its_review_is_not_done_again(self):
        self.ccx("config", "set", "review.late", "true")
        os.environ.update(CCX_CODEX_BIN=os.environ["CCX_CLAUDE_BIN"].replace("fake_claude", "fake_codex"), FAKE_STATUS_CODEX="quota",
                          FAKE_WRITE="b.py=b = 1", CCX_NO_LATE_REVIEW="1")
        self.answers(one=[DONE], two=[LIMIT, DONE])
        one = self.ccx("q", "add", "one", "--brief", "fix the bug in <one>", "--to", "claude")[1]["id"]
        two = self.add("two")
        self.ccx("q", "nod")
        self.ccx("q", "run", "--from", "codex", "--max", "1")
        piece = wq.load(self.work)["items"][one]
        self.assertTrue(owed.is_owed(self.rec(piece["run"])))
        self.assertEqual((piece["status"], self.status(two)), ("unverified", "todo"))
        self.limit_is_back()
        self.alarm()
        self.assertEqual((self.status(one), self.status(two), self.asked("one"), self.asked("two")), ("unverified", "done", 1, 2))
        self.assertTrue(self.windows.none())

    def test_the_conversation_that_is_told_is_not_handed_to_the_sub_agents(self):
        with mock.patch.dict(os.environ, CCX_LEAD_SESSION="s-1"):
            self.waiting(one=[LIMIT, DONE])
        self.limit_is_back()
        real, envs, told = self.detach, [], []
        with mock.patch("ccx.commands.common.detach", lambda a, l, env, cwd=None: envs.append(env) or real(a, l, env, cwd)), \
                mock.patch("ccx.wake.queue_ended", lambda p, cfg, out, lead, session, *a, **k: told.append(session)):
            self.alarm()
        self.assertEqual((told, "CCX_LEAD_SESSION" in envs[0]), (["s-1"], False))


def standby_start(shift):
    """What this process would have recorded, had it begun at another moment."""
    from ccx.runners import proc_start
    now = proc_start(os.getpid())
    return now[:-1] + str((int(now[-1]) + shift) % 10)          # each kind ends in a number


def cli_args(*argv):
    from ccx import cli
    return cli.build_parser().parse_args(argv)


if __name__ == "__main__":
    unittest.main()
