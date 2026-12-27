"""One yes for a whole list (`ccx q nod`, ccx/nod.py): what goes on without the person, what stops for them, and that a
restart in the middle changes nothing. Fake AI tools only."""
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

from _own_procs import end_own
from ccx import ledger, nod, oslock, queue as wq, stop
from ccx.commands import workqueue
from ccx.commands.workqueue import left_alone
from ccx.queueruns import runner as wq_runner
from ccx.config import load_config, paths
from test_ccx import ROOT
from test_queue_pipeline import QEnv
from test_stop import wait_for

DONE = {"status": "done", "summary": "Read it: load() has three callers, all in api.py."}


class NodEnv(QEnv):
    def setUp(self):
        super().setUp()
        self.env.pop("CCX_PARENT_RUN", None)
        self.plan_file = self.work.parent / "fake-plan.json"
        self.env["FAKE_LIST"] = str(self.plan_file)
        # one call a try, by the tool that was asked: climbing and other tools have tests of their own
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            "[defaults]\nauto_escalate = false\ncapacity_fallback = false\ncrash_fallback = []\n",
            encoding="utf-8")

    def answers(self, **plan):
        self.plan_file.write_text(json.dumps({f"<{k}>": v for k, v in plan.items()}), encoding="utf-8", newline="")

    def add(self, word, *args, mode="read"):
        return self.q("add", word, "--brief", f"look at <{word}>", "--to", "claude", "--mode", mode, *args)["id"]

    def nobody_else(self):
        """The other tool has reached its limit too: else the piece goes on there, and nothing has to wait."""
        self.env["FAKE_STATUS_CODEX"] = "quota"

    def asked(self, word):
        """What the fake AI got for this piece, one row a call."""
        f = self.plan_file.with_name(f"{self.plan_file.name}.{word}")
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def due(self):
        return nod.due(paths(), self.work, load_config(paths()), left_alone(self.work))

    def run_list(self, code=0, *args):
        return self.q("run", "--from", "claude", *args, code=code)


class TestTheWholeList(NodEnv):
    def test_seven_pieces_two_that_cannot_be_one_that_asks_and_a_restart(self):
        self.answers(
            good=[DONE], flaky=[{"status": "failed", "summary": "the network was gone"}, DONE],
            hopeless=[{"status": "failed", "summary": f"reason {x}"} for x in "abcdef"],
            stubborn=[{"status": "failed", "summary": "no such table: orders (0.12s)"},
                      {"status": "failed", "summary": "no such table: orders (3.4s)"}, DONE],
            asks=[{"status": "blocked", "summary": "stuck", "open_questions": ["Which currency do the prices have?"]}, DONE],
            after=[DONE], slow=[{**DONE, "hang": 120}, DONE])
        ids = {w: self.add(w) for w in ("good", "flaky", "hopeless", "stubborn", "asks")}
        ids["after"] = self.add("after", "--dep", ids["flaky"])
        ids["slow"] = self.add("slow")
        said = self.q("nod")
        self.assertEqual(said["nod"], list(ids.values()))
        self.assertEqual(self.q("ls", "--long")["nod"], list(ids.values()))
        self.assertEqual(self.due()["next"], "now")

        # the computer goes down while `slow` is at work
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude", "--max", "2"], cwd=self.work,
                               env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        rec = None
        try:
            def begun():
                live = self.item(ids["slow"]).get("live")
                rec = ledger.look_record(paths().runs / str(live) / "run.json")[0] or {}
                return self.asked("slow") and rec.get("session_id") and rec.get("pid") and rec
            rec = wait_for(begun, 90)
            self.assertTrue(rec, "slow never got to work")

            # two are at work at a time: one cut off beside `slow` would rightly be asked once more (#2000)
            def rested():
                tries = {"good": 1, "flaky": 2, "hopeless": 3, "stubborn": 2, "asks": 1, "after": 1}
                return all(len(self.asked(w)) == n and self.item(ids[w])["status"] != "doing" for w, n in tries.items())
            self.assertTrue(wait_for(rested, 90), "the others never came to rest beside slow")
            self.assertEqual(self.due()["why"], "running")
        finally:
            run.kill()
            run.wait(timeout=30)
            if rec:
                end_own(rec["pid"], rec.get("pid_start"))
        self.assertEqual({k: v for k, v in self.due().items() if k != "ids"}, {"next": "now", "why": "cut off"})

        out = self.run_list()                       # nobody says yes again
        state = {w: self.item(i)["status"] for w, i in ids.items()}
        self.assertEqual(state, {"good": "done", "flaky": "done", "hopeless": "failed", "stubborn": "failed",
                                 "asks": "todo", "after": "done", "slow": "done"})
        self.assertEqual([len(self.asked(w)) for w in ("good", "flaky", "hopeless", "stubborn", "asks", "after", "slow")],
                         [1, 2, 3, 2, 1, 1, 2])
        self.assertTrue(self.asked("slow")[1]["resuming"])           # the same conversation went on
        self.assertEqual(out["given_up"][ids["stubborn"]], {"tries": 2, "why": "no such table: orders (3.4s)"})
        self.assertEqual(out["given_up"][ids["hopeless"]]["tries"], 3)
        self.assertEqual(out["held"][ids["asks"]]["question"], "Which currency do the prices have?")
        self.assertEqual(out["list"], {"next": "no", "why": "question", "ids": [ids["asks"]]})
        self.assertEqual(self.due(), out["list"])
        tries = self.asked("hopeless")[2]["prompt"]
        self.assertIn("reason a", tries)
        self.assertIn("reason b", tries)

        # nothing more happens until the answer is there, and then it goes on in the same conversation
        self.assertEqual(self.run_list()["results"], [])
        answered = self.q("decide", out["held"][ids["asks"]]["id"], "--answer", "euro")
        self.assertIn("ccx q run", answered["next"])
        out = self.run_list()
        self.assertEqual(self.item(ids["asks"])["status"], "done")
        first, second = self.asked("asks")
        self.assertEqual((second["resuming"], second["sid"]), (True, first["sid"]))
        self.assertIn("euro", second["prompt"])
        self.assertNotIn("ccx was stopped", second["prompt"])
        self.assertEqual(out["list"]["why"], "look")                # the two that cannot be are the person's now
        self.assertEqual(sorted(out["list"]["ids"]), sorted([ids["hopeless"], ids["stubborn"]]))


class TestWhatTheYesCovers(NodEnv):
    def test_a_piece_added_later_waits_and_a_part_of_one_does_not(self):
        parts = json.dumps([{"title": "p1", "brief": "look at <p1>"}, {"title": "p2", "brief": "look at <p2>"}])
        self.answers(big=[{"status": "blocked", "summary": "SPLIT: too big", "next_step": parts}], p1=[DONE], p2=[DONE], late=[DONE])
        big = self.add("big")
        self.q("nod")
        late = self.add("late")
        typed = self.q("add", "typed", "--brief", "look at <late>", "--parent", big, "--to", "claude", "--mode", "read")["id"]
        out = self.run_list()
        self.assertEqual((len(self.asked("p1")), len(self.asked("p2")), self.asked("late")), (1, 1, []))
        self.assertEqual(out["needs_approval"], [late, typed])
        self.assertIn("ccx q nod", out["next"])
        self.q("nod")
        self.run_list()
        self.assertEqual(self.item(late)["status"], "done")

    def test_l0_needs_no_second_yes(self):
        self.answers(one=[{"status": "failed", "summary": "x"}, DONE])
        i = self.add("one")
        (self.work / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        self.assertFalse(self.run_list()["delegated"])
        self.q("nod")
        self.run_list()
        self.assertEqual(self.item(i)["status"], "done")

    def test_what_was_agreed_to_is_what_runs(self):
        """A piece that says something else by the time it is its turn needs a new yes; how it stands may change."""
        self.answers(one=[DONE], two=[DONE])
        one, two = self.add("one"), self.add("two")
        self.q("nod")
        yes, it = nod.standing(wq.load(self.work)), self.item(one)
        for key in nod.AGREED:
            self.assertFalse(yes.allows({**it, key: "another"}), key)
        self.assertTrue(yes.allows({**it, "status": "failed", "failures": 1, "run": "r"}))
        wq.update(self.work, one, brief="look at <one> and delete the rest")
        self.assertEqual(self.run_list()["needs_approval"], [one])
        self.assertEqual(self.run_list()["needs_approval"], [one])          # also when it is the last one
        self.assertEqual((self.asked("one"), self.item(two)["status"], self.due()["why"]), ([], "done", "look"))

    def test_a_project_that_is_to_be_left_as_it_is(self):
        """L0: that files may be changed at all is a yes of its own, whichever came first."""
        self.answers(w=[DONE], r=[DONE])
        write, read = self.add("w", mode="write"), self.add("r")
        level = self.work / ".ccx" / "autonomy.toml"
        level.write_text('level = "L0"\n', encoding="utf-8")
        self.assertIn(f"L0 (nothing in it is changed) and {write} would", self.q("nod")["first"])
        out = self.run_list()
        self.assertEqual((out["needs_approval"], self.asked("w"), self.item(read)["status"]), ([write], [], "done"))
        self.assertIn("raised the level", out["next"])
        self.assertNotIn("from before", out["next"])
        self.assertEqual((out["list"]["next"], out["list"]["why"], out["list"]["ids"]), ("no", "look", [write]))
        self.assertIn("raised the level", out["list"]["say"])
        for _ in range(nod.IN_VAIN + 1):
            self.run_list()
        level.unlink()                                      # the same yes goes on, whoever starts it
        self.assertEqual(self.due(), {"next": "now", "why": "ready", "ids": [write]})
        self.run_list()
        self.assertEqual(self.item(write)["status"], "unverified")

    def test_a_project_left_alone_while_the_list_is_at_work(self):
        self.answers(one=[DONE], two=[DONE])
        one, two = self.add("one"), self.add("two", mode="write")
        self.q("nod")
        yes = nod.standing(wq.load(self.work))
        level = [False]
        yes.left_alone = lambda: level[0]
        yes.over(wq.load(self.work))
        self.assertEqual([yes.allows(self.item(i)) for i in (one, two)], [True, True])
        level[0] = True
        yes.over(wq.load(self.work))                        # asked before each start
        self.assertEqual([yes.allows(self.item(i)) for i in (one, two)], [True, False])

    def test_a_piece_that_only_reads_has_no_part_that_changes_files(self):
        parts = json.dumps([{"title": "Say what <p1> does", "brief": "explain <p1>"}, {"title": "Implement <p2>", "brief": "implement <p2> in b.py"}])
        self.answers(big=[{"status": "blocked", "summary": "SPLIT: too big", "next_step": parts}], p1=[DONE], p2=[DONE])
        big = self.q("add", "big", "--brief", "explain what <big> does", "--to", "claude")["id"]
        self.q("nod")
        out = self.run_list()
        self.assertEqual((self.item(big)["status"], len(self.asked("p1")), self.asked("p2")), ("split", 1, []))
        self.assertEqual(len(out["needs_approval"]), 1)
        self.assertEqual(self.run_list()["needs_approval"], out["needs_approval"])          # nor when it is the last one
        self.assertEqual(self.asked("p2"), [])

    def test_lines_taken_over_from_elsewhere_are_not_covered(self):
        self.answers(one=[DONE], two=[DONE], part=[DONE])
        one, two = self.add("one"), self.add("two")
        self.q("nod")

        def stray(*rows):
            with (self.work / ".ccx" / "queue" / "queue.jsonl").open("a", encoding="utf-8", newline="") as f:
                f.writelines(json.dumps({**r, "ts": time.time()}) + "\n" for r in rows)
            asked = self.q("confirm", "--all")
            self.q("confirm", "--all", "--ok", "1", "--code", asked["next"].split()[-1])
        part = {**self.item(one), "id": "q9", "brief": "look at <part>", "parent": two, "part": True}
        stray({"ev": "update", "id": one, "resume": "answer", "run": "another"}, {"ev": "add", **part})
        out = self.run_list()
        self.assertEqual((out["needs_approval"], self.item(two)["status"], self.asked("one"), self.asked("part")),
                         ([one, "q9"], "done", [], []))
        self.q("nod")
        self.assertEqual(self.due()["ids"], [one, "q9"])
        stray({"ev": "meta", "budget_usd": 50})
        self.assertEqual((self.due()["next"], self.run_list()["needs_approval"]), ("no", [one, "q9"]))

    def test_a_line_from_elsewhere_that_makes_no_sense_stops_nothing(self):
        self.answers(one=[DONE])
        one = self.add("one")
        self.q("nod")
        for ids in ([[1]], 5, {"a": 1}, None, ["budget"], [one]):
            with (self.work / ".ccx" / "queue" / "queue.jsonl").open("a", encoding="utf-8", newline="") as f:
                f.write(json.dumps({"ev": "meta", "budget_usd": 5, "nod": {"not": 5}, "ts": time.time()}) + "\n")
                f.write(json.dumps({"ev": "meta", "budget_usd": 5, "confirmed": {"ok": True, "ids": ids}, "ts": time.time()}) + "\n")
            self.assertIn(one, self.ccx("q", "ls").stdout)
            self.assertEqual(wq.to_confirm(self.work), [])          # such notes are ccx's own: from elsewhere they are nothing
        self.run_list()
        self.assertEqual(self.item(one)["status"], "done")

    def test_a_project_does_not_bring_its_own_yes(self):
        """A folder that came with a queue file, before ccx has a copy of any queue and after."""
        self.answers(one=[DONE])
        file = self.work / ".ccx" / "queue" / "queue.jsonl"
        file.parent.mkdir(parents=True)
        it = {"id": "q1", "title": "one", "brief": "look at <one>", "deps": [], "parent": None, "depth": 0, "to": "claude"}
        rows = [{"ev": "add", **it}, {"ev": "meta", "budget_usd": 9, "nod": {"at": 1, "pieces": {"q1": nod._hash(it)}}}]
        file.write_text("".join(json.dumps({**r, "ts": 1.0}) + "\n" for r in rows), encoding="utf-8", newline="")
        self.assertEqual(self.due(), {"next": "no", "why": "no nod"})
        odd = [*rows, {"ev": "meta", "nod": {"not": 5}}, {"ev": "meta", "confirmed": {"ok": True, "ids": [[1]]}}]
        self.assertEqual(list(wq.from_events(self.work, [{**r, "ts": 1.0} for r in odd])["items"]), ["q1"])      # as the page does
        self.q("add", "two")
        self.assertEqual((self.due()["why"], list(wq.load(self.work)["items"])), ("no nod", ["q1", "q2"]))
        with file.open("a", encoding="utf-8", newline="") as f:
            f.write(json.dumps({**rows[1], "ts": 2.0}) + "\n")
        self.assertEqual((self.due()["why"], wq.to_confirm(self.work)), ("no nod", []))

    def test_what_comes_once_all_is_settled_waits_too(self):
        """However the list came to its end: a job of ccx can say that a piece is done, or stop the list, and add another."""
        self.answers(one=[DONE], two=[DONE], new=[DONE])
        inside = mock.patch.dict(self.env, {"CCX_DEPTH": "1"})
        for end in (["q", "run", "--from", "claude"], ["q", "done", "q3", "--ok", "0", "--note", "no"]):
            self.add("one")
            self.q("nod")
            with inside:
                self.assertNotEqual(self.ccx("q", "nod", "--off").returncode, 0)
            self.ccx(*end)
            self.assertEqual(self.due()["next"], "no")
            with inside:
                new = self.add("new")
            self.assertEqual(self.due()["why"], "look")
            self.assertIn(f"does not cover {new} (", self.due()["say"])
            self.assertEqual((self.run_list()["needs_approval"], self.asked("new")), ([new], []))
            wq.update(self.work, new, status="done")
        self.add("two")
        self.q("nod")
        nod.stopped(self.work)
        self.assertIn("was stopped", self.due()["say"])
        self.assertEqual((self.run_list()["needs_approval"], self.asked("two")), (["q5"], []))
        self.q("nod", "--off")
        self.run_list()
        self.assertEqual(self.item("q5")["status"], "done")

    def test_a_stop_holds_for_all_of_it_however_it_was_started(self):
        self.answers(slow=[{**DONE, "hang": 30}], two=[DONE])
        for args, killed, all_ in ((["--once", "--max", "1"], False, False), (["--max", "1", "--approved"], False, False),
                                   (["--max", "1"], True, False), (["--max", "1"], True, True)):
            slow, two = self.add("slow"), self.add("two")
            self.q("nod")
            before = len(self.asked("slow"))
            run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude", *args], cwd=self.work,
                                   env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            try:
                self.assertTrue(wait_for(lambda: len(self.asked("slow")) > before, 60))
                batch = wq_runner(self.work)["run_id"]
                if killed:
                    run.kill()
                    run.wait()
                self.assertEqual(self.ccx("stop", "--all" if all_ else batch).returncode, 0)
                run.wait(60)
                if all_:
                    self.ccx("stop", "--lift", "--yes")
            finally:
                if run.poll() is None:
                    run.kill()
                    run.wait()
            self.assertEqual((self.due()["why"], self.run_list()["needs_approval"], self.asked("two")), ("look", [slow, two] if killed else [two], []), args)
            for i in (slow, two):
                wq.update(self.work, i, status="done")
        self.add("two")
        self.q("nod")                                       # beside a record that makes no sense, the others are still held
        left = paths().state / "queue-runs"
        good = {"host": socket.gethostname(), "pid_start": None, "parent_run": None, "root": str(self.work)}
        for i, rec in ("0", {**good, "run_id": "q-" + "0" * 32, "pid": 2 ** 70}), ("1", {**good, "run_id": "q-" + "1" * 32, "pid": "x"}), ("2", []):
            (left / f"q-{i * 32}.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertEqual({r["run_id"] for r in json.loads(self.ccx("stop", "--all").stdout)["stop_unknown"]}, {f"q-{i * 32}" for i in "012"})
        self.ccx("stop", "--lift", "--yes")
        self.assertIn("was stopped", self.due()["say"])

    def test_a_stop_that_comes_as_the_runner_ends(self):
        """`ccx stop` has seen the runner's record, and asks just before the runner takes that record away."""
        self.add("one")
        request = stop.queue_request(paths(), "q-" + "3" * 32)
        real = Path.unlink

        def unlink(path, *args, **k):
            if path == request.with_suffix(".json") and not came:
                came.append(1)
                request.touch()
            real(path, *args, **k)
        for held in (False, True):
            came = []
            self.q("nod")
            self.assertEqual(self.due()["next"], "now")
            with mock.patch.object(Path, "unlink", unlink), mock.patch.object(
                    stop.nod, "stopped", side_effect=oslock.Busy("held") if held else nod.stopped):
                with stop.queue_runner(paths(), request.stem, self.work):
                    pass
            self.assertEqual((came, request.exists(), request.with_suffix(".json").exists()), ([1], held, held))
            if held:                                        # it could not be noted then: the next runner does it
                nod.note_stop(self.work, request.with_name("q-another.stop"))
                self.assertFalse(request.exists())
            self.assertIn("was stopped", self.due()["say"])

    def test_a_piece_at_its_cap_waits_for_the_person_and_the_others_go_on(self):
        self.answers(dear=[DONE], two=[DONE])
        dear, two = self.add("dear"), self.add("two")
        wq.update(self.work, dear, cost_usd=1.0)
        self.q("nod")
        self.ccx("q", "run", "--from", "claude", "--max-usd", "0.5")
        for _ in range(2):                                  # neither a second run nor a new yes lifts it
            it = self.item(dear)
            self.assertEqual((it["status"], it["why"], "spending cap" in it["cap_hit"]["said"], self.asked("dear")),
                             ("blocked", wq.STOPPED, True, []))
            self.assertEqual((self.item(two)["status"], self.due()["next"], self.due()["ids"]), ("done", "no", [dear]))
            self.assertNotEqual(self.ccx("q", "nod").returncode, 0)          # nothing open to say yes to
            self.run_list()
        self.ccx("q", "run", "--from", "claude", "--retry", dear, "--max-usd", "3")
        self.assertEqual(self.item(dear)["status"], "done")

    def test_a_piece_it_does_not_cover_that_was_cut_off(self):
        self.answers(one=[DONE], late=[DONE])
        self.add("one")
        self.q("nod")
        late = self.add("late")
        wq.update(self.work, late, status="doing", live=None)
        for command in ("run", "resume"):
            out = json.loads(self.ccx("q", command, "--from", "claude").stdout)
            self.assertEqual((out["needs_approval"], out["list"]["ids"], self.asked("late")), ([late], [late], []))
        wq.update(self.work, "q1", brief="another <one>")
        self.assertIn(f"does not cover {late} (", self.ccx("q", "ls").stdout)
        self.q("nod")
        self.run_list()
        self.assertEqual(self.item(late)["status"], "done")

    def test_the_big_things_are_no_part_of_it(self):
        """The person's word for these is asked for on its own, also while the list has a yes. Reached caps: test_a_reached_budget."""
        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=self.work,
                                  capture_output=True, text=True, check=True).stdout
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "start")
        self.answers(one=[DONE])
        self.add("one", mode="write")
        self.q("budget", "1")
        self.q("nod")
        with mock.patch.dict(self.env, {"CCX_DEPTH": "1"}):
            for line in (["q", "accept", "q1", "--into-protected"], ["q", "budget", "50"], ["autonomy", "set", "L2"],
                         ["autonomy", "merge", "r1", "--apply"], ["archive", "--apply"], ["project", "prune", "--apply"],
                         ["config", "set", "run.max_usd", "50"]):
                r = self.ccx(*line)
                self.assertEqual((r.returncode, json.loads(r.stdout)["refused"]), (2, "only the person"), line)
        head = git("rev-parse", "HEAD")
        self.env["FAKE_WRITE"] = "a.py=x = 1"
        self.run_list()
        self.assertEqual((git("rev-parse", "HEAD"), wq.load(self.work)["budget_usd"]), (head, 1))
        self.assertTrue(self.asked("one"))

    def test_taken_back(self):
        self.answers(one=[DONE])
        self.add("one")
        self.assertEqual(self.q("nod", "--off"), {"nod_off": False})
        self.q("nod")
        self.assertEqual(self.q("nod", "--off"), {"nod_off": True})
        self.assertEqual(self.due(), {"next": "no", "why": "no nod"})

    def test_nothing_open(self):
        r = self.ccx("q", "nod")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no open piece", r.stdout + r.stderr)

    def test_not_from_inside_a_job(self):
        self.answers(one=[DONE])
        self.add("one")
        r = self.ccx("q", "nod", env={"CCX_PARENT_RUN": "20261224-000000-0000", "CCX_DEPTH": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(wq.load(self.work)["meta"].get("nod"))

    def test_without_a_yes_all_is_as_before(self):
        self.answers(one=[{"status": "failed", "summary": "x"}], asks=[{"status": "blocked", "open_questions": ["which?"]}])
        one, asks = self.add("one"), self.add("asks")
        out = self.run_list()
        self.assertEqual((len(self.asked("one")), self.item(one)["failures"]), (1, 1))
        self.assertEqual(self.item(asks)["status"], "blocked")
        self.assertNotIn("list", out)
        self.assertNotIn(nod.ASK_HINT.strip(), self.asked("asks")[0]["prompt"])


class TestWhenItGoesOn(NodEnv):
    def test_a_usage_limit_is_no_try(self):
        self.answers(one=[{"quota": 3600}, DONE])
        self.nobody_else()
        i = self.add("one")
        self.q("nod")
        before = time.time()
        out = self.run_list(2, "--max", "1")
        self.assertEqual((out["stopped"], out["kind"]), ("backpressure", "quota"))
        self.assertEqual((out["list"]["next"], out["list"]["why"], out["list"]["ids"]), ("at", "limit", [i]))
        # the fake codex does not say when it is back, so not only when claude is (TestTheNextStart)
        self.assertAlmostEqual(out["list"]["at"] - before, nod.WAIT_S, delta=60)
        self.assertEqual((self.item(i)["status"], self.item(i)["failures"]), ("todo", 0))
        stopped = self.item(i)["run"]
        self.env.pop("FAKE_STATUS_CODEX")
        self.run_list()
        self.assertEqual(self.item(i)["status"], "done")
        rec = ledger.read_record(paths().runs / self.item(i)["run"] / "run.json")
        self.assertEqual(rec["resumed_from"], stopped)              # in the conversation it was cut off in

    def test_a_limit_that_names_no_end_is_tried_ever_more_rarely(self):
        self.answers(one=[{"quota": None}])
        self.nobody_else()
        self.add("one")
        self.q("nod")
        waits = []
        for _ in range(nod.IN_VAIN + 1):
            due = self.run_list(2)["list"]
            waits.append(due["at"] - time.time() if due["next"] == "at" else due["why"])
        self.assertEqual(waits.pop(), "look")
        self.assertEqual([round(w / nod.WAIT_S) for w in waits], [1, 2, 4, 8, 16, 32])

    def test_a_reached_budget(self):
        self.answers(one=[{"status": "failed", "summary": "x"}, DONE])
        i = self.add("one")
        self.q("budget", "0.0001")
        self.q("nod")
        out = self.run_list(2, "--lanes", "1")
        self.assertEqual(out["list"], {"next": "no", "why": "budget", "ids": [i]})
        self.q("budget", "5")
        self.assertEqual(self.due()["next"], "now")

    def test_what_cannot_be_started_is_not_started_again_and_again(self):
        self.answers(one=[DONE])
        i = self.add("one")
        self.q("nod")
        self.env["PATH"], before = str(self.work), self.env["PATH"]
        for k in [k for k in self.env if k.startswith("CCX_CLAUDE")]:
            self.env.pop(k)
        out = json.loads(self.ccx("q", "run", "--from", "claude").stdout)
        self.assertEqual(self.item(i)["status"], "todo", out)
        self.assertEqual((out["list"]["next"], out["list"]["why"]), ("at", "held up"), out)
        self.assertTrue(out["list"]["say"])
        self.env["PATH"] = before

    def test_part_done_goes_on_with_the_rest(self):
        self.answers(one=[{"status": "partial", "summary": "half", "next_step": "the other half"}, DONE])
        i = self.add("one")
        self.q("nod")
        self.run_list()
        self.assertEqual(self.item(i)["status"], "done")
        self.assertTrue(self.asked("one")[1]["resuming"])
        self.assertIn("Do the rest now", self.asked("one")[1]["prompt"])

    def test_the_same_part_twice_stays_part_done(self):
        self.answers(one=[{"status": "partial", "summary": "half", "next_step": "the other half"}])
        i = self.add("one")
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(i)["status"], self.item(i)["why"], len(self.asked("one"))), ("blocked", "partial", 2))

    def test_lanes_go_on_too(self):
        self.answers(one=[{"status": "failed", "summary": "x"}, DONE], two=[{"status": "failed", "summary": "y"}])
        one, two = self.add("one"), self.add("two")
        self.q("nod")
        self.run_list(0, "--lanes", "1")
        self.assertEqual((self.item(one)["status"], self.item(two)["status"]), ("done", "failed"))
        self.assertEqual(len(self.asked("two")), 2)

    def test_a_piece_that_takes_ccx_down_each_time_is_given_up(self):
        i = self.add("one")
        self.answers(one=[DONE])
        self.q("nod")
        for n in range(1, 4):
            wq.update(self.work, i, status="doing", live=None, cuts=n - 1)
            self.assertEqual(self.due()["next"], "now")
            if n < 3:
                self.assertEqual(nod.cut(nod.standing(wq.load(self.work)), self.item(i), {}, load_config(paths())), {"cuts": n})
        out = self.run_list()
        self.assertEqual(self.item(i)["status"], "failed")
        self.assertIn("gone 3 times", out["given_up"][i]["why"])
        self.assertEqual(self.asked("one"), [])


@pytest.mark.parametrize("a, b, same", [
    ("FAILED t.py::x - 1 failed in 0.12s", "FAILED t.py::x - 1 failed in 13.4s", True),
    ("open /tmp/w/run-1/a.py: no such file", "open /tmp/w/run-2/a.py: no such file", True),
    ("3 failed, 2 passed in 1s", "1 failed, 4 passed in 1s", False),              # it got further: another try is worth it
    ("assert 3 == 5", "assert 4 == 5", False)])
def test_what_is_the_same_error(a, b, same):
    rec = {"kind": "check_failed", "check": {"passed": False}}
    one, two = (nod._try({}, {**rec, "check": {"passed": False, "tail": x}})["same"] for x in (a, b))
    assert (one == two) is same


def test_a_secret_and_a_line_break_do_not_get_into_what_is_kept():
    row = nod._try({}, {"error": "first\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"})
    assert "\n" not in row["why"] and "abcdefghijklmnop" not in row["why"]


class TestItNeverStallsOrSpins(NodEnv):
    """`due` says "now" only when a `q run` can bring something on, and then always."""
    def test_an_answer_given_while_the_list_is_at_work(self):
        self.answers(asks=[{"status": "blocked", "open_questions": ["Which currency?"]}, DONE], slow=[{**DONE, "hang": 6}])
        asks, _ = self.add("asks"), self.add("slow")
        self.q("nod")
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude", "--max", "2"], cwd=self.work,
                               env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        try:
            self.assertTrue(wait_for(lambda: self.item(asks).get("questions"), 60))
            self.q("decide", f"{asks}.1", "--answer", "euro")
            out = json.loads(run.communicate(timeout=60)[0])
        finally:
            if run.poll() is None:
                run.kill()
                run.wait(timeout=30)
        self.assertEqual((out["list"]["next"], out["list"]["ids"]), ("now", [asks]))
        self.run_list()
        self.assertEqual(self.item(asks)["status"], "done")

    def test_once_and_a_gate(self):
        self.answers(one=[DONE], two=[DONE])
        one = self.add("one")
        two = self.add("two", "--dep", one)
        self.q("nod")
        self.assertEqual(self.run_list(0, "--once", "--gate")["list"]["next"], "no")       # the verdict on `one` first
        self.q("done", one, "--ok", "1")
        self.assertEqual(self.due(), {"next": "now", "why": "ready", "ids": [two]})
        three = self.add("three", "--dep", two)
        self.answers(two=[DONE], three=[DONE])
        self.q("nod")                                                                      # a new yes, without the gate
        self.assertEqual(self.run_list(0, "--once")["list"], {"next": "now", "why": "ready", "ids": [three]})

    def test_refused_before_it_began(self):
        self.answers(one=[DONE])
        self.add("one")
        self.q("nod")
        cfg = self.hub / "ccx" / "tiers.toml"
        before = cfg.read_text(encoding="utf-8")
        cfg.write_text(before + "[routing]\nmode = \"off\"\n", encoding="utf-8")
        self.ccx("q", "run", "--from", "claude")
        due = self.due()
        self.assertEqual((due["next"], due["why"]), ("at", "held up"))
        self.assertTrue(due["say"])
        cfg.write_text(before, encoding="utf-8")
        self.assertEqual(self.run_list()["list"]["why"], "done")

    def test_a_limit_that_is_over_at_once_is_not_asked_again_at_once(self):
        self.answers(one=[{"quota": -10}])
        self.add("one")
        self.q("nod")
        self.nobody_else()
        out = self.run_list(2, "--lanes", "1")
        self.assertGreater(out["list"]["at"], time.time() + nod.WAIT_S - 60)

    def test_the_limit_of_one_tool_does_not_end_the_list(self):
        self.answers(one=[{"quota": None}], two=[{"quota": None}])
        one, two = self.add("one"), self.add("two")
        self.q("nod")
        self.run_list(0, "--max", "1")                                      # the other tool does both
        self.assertEqual([self.item(i)["status"] for i in (one, two)], ["done", "done"])

    def without_a_login(self, *args):
        """Nobody is logged in: no piece is given up. Then one tool is: it does the pieces of the other, too."""
        self.answers(mine=[DONE], more=[DONE])
        self.env |= {"FAKE_STATUS_CODEX": "auth", "FAKE_STATUS_CLAUDE": "auth"}
        out = [self.q("add", f"c{n}", "--brief", "look", "--to", "codex", "--mode", "read")["id"] for n in range(3)]
        ids = [*out, self.add("mine"), self.add("more")]
        self.q("nod")
        for _ in range(2):
            got = json.loads(self.ccx("q", "run", "--from", "claude", *args).stdout)
            self.assertEqual([(self.item(i)["status"], self.item(i).get("failures")) for i in ids], [("todo", 0)] * 5)
        self.assertEqual((got["list"]["next"], got["list"]["why"], got["list"]["ids"]), ("at", "held up", ids))
        del self.env["FAKE_STATUS_CLAUDE"]
        self.run_list(0, *args)
        self.assertEqual([self.item(i)["status"] for i in ids], ["done"] * 5)

    def test_a_tool_at_its_limit_holds_up_only_its_own_pieces(self):
        self.q("add", "c", "--brief", "look", "--to", "codex", "--mode", "read")
        self.add("mine")
        self.q("nod")
        q = wq.load(self.work)
        yes, (c, mine) = nod.standing(q), q["items"].values()
        yes.limited(c, {"stopped": "backpressure", "kind": "quota", "resets_at": 5}, False, True)
        self.assertFalse(yes.closed(c))                     # another tool did that piece: the next one may go the same way
        yes.limited(c, {"stopped": "backpressure", "kind": "auth"}, True, False)
        self.assertEqual((yes.closed(c), yes.closed(mine), yes.stop()["kind"], yes.dated), (True, False, "quota", False))

    def test_a_lost_network_is_no_try_and_stops_the_list(self):
        """Codex waits for the network until its time limit: the run ends as `timeout`."""
        c = [self.q("add", f"c{n}", "--brief", "look", "--to", "codex", "--mode", "read")["id"] for n in range(2)]
        self.q("nod")
        rec = {"run_id": "r", "kind": "timeout", "offline": "no network", "attempts": [{"kind": "timeout"}], "result": None}
        yes, it = nod.standing(wq.load(self.work)), self.item(c[0])
        self.assertIn("no network", workqueue._limited(yes, it, rec)["ask"])
        self.assertEqual(nod.after(yes, it, rec, "failed", None, {}, pressure=workqueue._held_up(rec))["status"], "todo")

    def test_the_list_waits_while_there_is_no_network(self):
        """The same from end to end: the first piece is given back, the second is not started."""
        site = self.work.parent / "site"
        site.mkdir()
        (site / "sitecustomize.py").write_text("from ccx import netlook\nnetlook.offline = lambda cli, env: True\n", encoding="utf-8")
        self.env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(site), str(ROOT), self.env.get("PYTHONPATH"))))
        self.env["FAKE_STATUS_CODEX"] = "offline"
        f = self.hub / "ccx" / "tiers.toml"
        f.write_text(f.read_text(encoding="utf-8") + "timeout_sec = 6\n", encoding="utf-8")
        c = [self.q("add", f"c{n}", "--brief", "look", "--to", "codex", "--mode", "read", "--minutes", "5")["id"] for n in range(2)]
        self.q("nod")
        out = self.run_list(2, "--lanes", "1")
        self.assertIn("no network", out["ask"])
        self.assertEqual([(self.item(i)["status"], self.item(i).get("failures") or 0) for i in c], [("todo", 0)] * 2)
        self.assertEqual(([r["id"] for r in out["results"] if r.get("run")], out["list"]["next"]), ([c[0]], "at"))

    def test_nobody_logged_in_loses_no_piece(self):
        self.without_a_login("--max", "1")

    def test_a_piece_that_names_no_tool_holds_up_no_other(self):
        self.answers(z1=[DONE], z2=[DONE])
        self.env["FAKE_STATUS_CODEX"] = "auth"
        for w in ("c1", "z1", "z2"):                    # the first goes to codex, the others to claude
            self.q("add", w, "--brief", f"look at <{w}>", "--mode", "read", *(["--minutes", "5"] if w != "c1" else []))
        self.q("nod")
        for args in (["--max", "1", "--once"], ["--max", "1", "--lanes", "1"]):
            self.ccx("q", "run", "--from", "claude", *args)
        self.assertEqual((len(self.asked("z1")), len(self.asked("z2"))), (1, 1))

    def test_the_same_in_lanes(self):
        self.without_a_login("--max", "2", "--lanes", "2")

    def test_a_split_that_was_not_written_back_is_no_question(self):
        parts = json.dumps([{"title": "p1", "brief": "look at <p1>"}, {"title": "p2", "brief": "look at <p2>"}])
        self.answers(big=[{"status": "blocked", "summary": "SPLIT: too big", "next_step": parts}], p1=[DONE], p2=[DONE])
        big = self.add("big")
        self.q("nod")
        self.run_list(0, "--once")
        rec = next(r for f in sorted(paths().runs.glob("*/run.json")) if (r := ledger.read_record(f))["label"] == f"q:{big}")
        other = self.add("other")                       # stands for `big` as it was before its parts were written
        wq.update(self.work, other, status="doing", live=rec["run_id"])
        self.q("nod")
        self.run_list()
        self.assertFalse(self.item(other).get("questions"))

    def test_finished_but_not_written_back(self):
        """ccx was gone between the end of a run and the queue: its question and its failure count as they are."""
        self.answers(asks=[{"status": "blocked", "open_questions": ["Which currency?"]}, DONE],
                     bad=[{"status": "failed", "summary": "no such table"}, DONE])
        asks, bad = self.add("asks"), self.add("bad")
        self.q("nod")
        self.run_list(0, "--once", "--max", "2")
        for i in (asks, bad):
            it = self.item(i)
            run = (it.get("tries") or [{"run": it["run"]}])[0]["run"]
            wq.update(self.work, i, status="doing", live=run, run=None, questions=[], tries=[], failures=0, resume=False)
        for w in ("asks", "bad"):
            self.plan_file.with_name(f"{self.plan_file.name}.{w}").write_text("{}\n", encoding="utf-8")
        self.run_list()
        self.assertEqual((len(self.item(asks)["questions"]), len(self.asked("asks"))), (1, 1))
        self.assertEqual([t["why"] for t in self.item(bad)["tries"]], ["no such table"])


class TestTheNextStart(NodEnv):
    """A waker that starts the list whenever `due` says so, and every start is in vain."""

    def setUp(self):
        super().setUp()
        self.answers(one=[DONE])
        self.add("one")
        self.q("nod")
        self.now = self.start = time.time()
        clock = mock.patch.object(nod.time, "time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def ends(self, before, stop, dated=True):
        yes = nod.standing(wq.load(self.work))
        yes.dated = dated
        return nod.ends(paths(), self.work, load_config(paths()), yes, before, stop)

    def starts(self, stop, asks=True, most=30, dated=True):
        """Hours from the first start to each later one, until it wants a person. asks=False: somebody starts it at once again."""
        cfg, at = load_config(paths()), []
        for _ in range(most):
            before = nod.begins(paths(), self.work, cfg, nod.standing(wq.load(self.work)), False)
            got = self.ends(before, {"stopped": "backpressure", **stop(self.now)}, dated)
            if got["next"] != "at":
                self.assertEqual((got["next"], got["why"]), ("no", "look"))
                return at
            at.append(round((got["at"] - self.start) / 3600, 1))
            self.now = got["at"] if asks else self.now + 1
        self.fail(f"it never ends: {at}")

    def test_one_tool_named_its_end_and_another_did_not(self):
        for hours in (72, 12):
            for later in ({"kind": "quota", "resets_at": self.start + hours * 3600}, {"kind": "auth"}):      # the first is met again, or not
                with self.subTest(hours=hours, later=later["kind"]):
                    self.now = self.start
                    self.q("nod")
                    first = {"kind": "quota", "resets_at": self.start + hours * 3600}
                    at = self.starts(lambda now: first if now == self.start else later, dated=False)
                    self.assertEqual(at, [0.2, 0.5, 1.2, 2.5, 5.2, 10.5, hours])

    def test_what_was_put_into_the_project_or_taken_out_again_is_news(self):
        """`ccx undo` and an accept change neither the status nor the verdict of a piece."""
        two = self.add("two")
        for merged in ("a" * 40, None, "b" * 40):
            before = nod.begins(paths(), self.work, load_config(paths()), nod.standing(wq.load(self.work)), False)
            self.assertEqual(self.ends(before, {"stopped": "backpressure"})["next"], "at")
            wq.put(self.work, lambda q, merged=merged: [{"ev": "update", "id": two, "merged": merged}])
            self.assertEqual(self.due()["next"], "now")

    def test_a_piece_not_started_near_the_end_of_a_plan_waits_for_the_reset_of_the_tool_it_names(self):
        """One for any tool is tried before that too: another may be back sooner."""
        row = {"id": "q1", "status": "todo", "skipped": "it could cost real money", "refused": "no_quota",
               "resets_at": self.start + 72 * 3600}
        now_and_then = [0.2, 0.5, 1.2, 2.5, 5.2, 10.5, 72.0]
        for to, resume, at in (("claude", False, [72.0]), ("auto", False, now_and_then), (None, False, now_and_then),
                               (None, "limit", [72.0])):       # half done in a conversation: only that tool can go on with it
            with self.subTest(to=to, resume=resume):
                self.now = self.start
                wq.update(self.work, "q1", to=to, resume=resume)
                self.q("nod")
                self.assertEqual(self.starts(lambda now: {"results": [row]})[:len(at)], at)

    def test_a_start_that_was_refused_does_not_wait_for_a_limit(self):
        first = {"kind": "quota", "resets_at": self.start + 72 * 3600}
        self.assertEqual(self.starts(lambda now: first if now == self.start else {})[:3], [72.0, 72.3, 73.0])
        self.now = self.start
        self.q("nod")
        cfg = load_config(paths())
        for stop, dated, wait in ((first, False, 1), ({}, True, 2)):
            before = nod.begins(paths(), self.work, cfg, nod.standing(wq.load(self.work)), False)
            got = self.ends(before, {"stopped": "refused", **stop}, dated)
            self.assertAlmostEqual(got["at"] - self.now, wait * nod.WAIT_S, delta=5)

    def test_an_end_that_is_named_anew_each_time_does_not_go_on_for_ever(self):
        for seconds in (5, 6 * 3600):
            with self.subTest(seconds=seconds):
                self.q("nod")
                self.assertEqual(len(self.starts(lambda now: {"kind": "quota", "resets_at": now + seconds})), nod.IN_VAIN)

    def test_no_money_left_today_waits_for_tomorrow(self):
        """After one more look: a job at work may give back what it holds. Not when another piece waits for something else."""
        self.now = self.start = time.mktime((2026, 1, 12, 9, 0, 0, 0, 0, -1))         # no clock is changed in that week
        row = {"id": "q1", "status": "todo", "skipped": "deepseek: today's budget is used up", "refused": "day_money"}
        self.assertEqual(self.starts(lambda now: {"results": [row]}), [0.2, 15.0, 39.0, 63.0, 87.0, 111.0])
        self.add("two")
        other = {"id": "q2", "status": "todo", "skipped": "codex is not installed", "refused": "not_installed"}
        for rows in ([row, other], [row]):                  # the other has a reason of its own, or was not tried
            self.now = self.start
            self.q("nod")
            self.assertEqual(self.starts(lambda now: {"results": rows})[:3], [0.2, 0.5, 1.2])
        for said, then in (("", "no"), ("claude=ok", "now"), ("", "no")):       # a yes to paid use: news too, as long as it stands
            self.assertEqual(self.ccx("config", "set", "quota.paid_overflow", said).returncode, 0)
            self.assertEqual(self.due()["next"], then)
        self.assertEqual(self.ccx("config", "set", "run.paid_daily_usd", "5").returncode, 0)
        self.assertEqual(self.due()["next"], "now")         # more money a day: that is news
        f = self.hub / "ccx" / "tiers.toml"                 # one that makes no sense, of a tool nobody asked for, holds up nothing
        f.write_text(f.read_text(encoding="utf-8") + '[providers.other]\nagent = "claude"\ndaily_usd = "1,0"\n', encoding="utf-8")
        self.assertEqual(self.due()["next"], "now")

    def test_starts_by_hand_do_not_use_up_a_named_end(self):
        end = self.start + 5 * 3600
        with self.assertRaisesRegex(AssertionError, "never ends"):
            self.starts(lambda now: {"kind": "quota", "resets_at": end}, asks=False)


class TestWhatATryLeaves(unittest.TestCase):
    def after(self, rec, status="failed", it=None, **k):
        yes = nod.Nod({"meta": {"nod": {"at": 1, "pieces": {}}}, "order": [], "items": {}})
        return nod.after(yes, {"id": "q1", **(it or {})}, {"run_id": "r1", "to": "codex", "session_id": "s", **rec}, status, None,
                         load_config(paths()), **k)

    def test_the_words_of_a_failed_check_are_kept_and_a_password_is_not(self):
        got = self.after({"kind": "check_failed", "check": {"passed": False, "tail": "AssertionError: price is 3, not 5"}})
        self.assertEqual(got["tries"][0]["why"], "its check did not pass: AssertionError: price is 3, not 5")
        got = self.after({"kind": "check_failed", "check": {"passed": False, "tail": "login failed, password: hunter2hunter2"}})
        self.assertNotIn("hunter2", got["tries"][0]["why"])

    def test_one_question_as_a_plain_text(self):
        got = self.after({"result": {"status": "blocked", "open_questions": "Which currency?"}}, "blocked")
        self.assertEqual(got["questions"][0]["question"], "Which currency?")

    def test_a_writer_is_told_of_what_the_last_try_left(self):
        it = {"mode": "write", "failures": 1, "tries": [{"to": "codex", "why": "x"}]}
        self.assertIn("may still be in the folder", nod.tried(it))
        self.assertNotIn("may still be in the folder", nod.tried({**it, "mode": "read"}))
