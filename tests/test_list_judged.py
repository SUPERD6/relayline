"""A list of work is judged by what happened to each piece (the full review of 2026-12-25, group C): a question is not a
lack of strength, pieces that share a folder do not fail each other's check, an AI that is still at work gets no second one
beside it, a usage limit is no failed try, and why a try came to nothing is what went wrong. Fake AI tools only."""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _own_procs import end_own, is_own
from ccx import ledger, nod, queue as wq
from ccx.config import load_config, paths
from ccx.runners import group_left, pid_alive, unreaped
from test_ccx import ROOT
from test_nod import DONE, NodEnv
from test_stop import wait_for

ASKS = {"status": "blocked", "summary": "stuck", "open_questions": ["Which currency do the prices have?"]}
SUITE = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'


def end_group(pid: int) -> None:
    """What this test's fake AI left behind (tests/fakes/fake_list.py "leave"): in the group of its number."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def wrote(summary="written", **k):
    return {"status": "done", "summary": summary, **k}


class ListEnv(NodEnv):
    def tearDown(self):
        """An AI that is still at work ends before its folder is deleted: Windows deletes none that a program is in."""
        recs = [r for d in paths().runs.glob("*") if (r := ledger.look_record(d / "run.json")[0]) and r.get("pid")]
        for rec in recs:
            end_own(rec["pid"], rec.get("pid_start"))
        wait_for(lambda: not any(pid_alive(r["pid"]) and not unreaped(r["pid"]) and is_own(r["pid"], r.get("pid_start")) for r in recs), 30)
        super().tearDown()

    def as_shipped(self):
        """No setting of its own: also the climb to a stronger model, and other tools that go on."""
        (self.hub / "ccx" / "tiers.toml").unlink()

    def project(self, **files):
        for name, text in {".gitignore": "__pycache__/\nplan.json\n", **files}.items():
            (self.work / name).write_text(text, encoding="utf-8", newline="")
        self.git_init()
        for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "files"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)

    def writes(self, word, *args):
        return self.add(word, "--check", SUITE, *args, mode="write")

    def state(self, *ids):
        items = wq.load(self.work)["items"]
        return [items[i]["status"] for i in ids]

    def together(self, one, two, *, calls=(1, 1)):
        """Compare the fakes' answer intervals. Run timestamps include setup before the attempt (#2298)."""
        intervals = {}
        for i, n in zip((one, two), calls, strict=True):
            item = self.item(i)
            if not item.get("run"):
                return False
            run, _ = ledger.look_record(paths().runs / item["run"] / "run.json")
            attempts = (run or {}).get("attempts")
            try:
                row = json.loads(Path(f"{self.plan_file}.{item['title']}.interval").read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError):
                return False
            if not isinstance(attempts, list) or not attempts or not isinstance(attempts[-1], dict):
                return False
            dispatch = attempts[-1].get("dispatch_id")
            if not isinstance(dispatch, str) or not dispatch or not isinstance(row, dict):
                return False
            if row.get("dispatch_id") != dispatch or type(row.get("call")) is not int or row["call"] != n:
                return False
            start, end = row.get("start_ns"), row.get("end_ns")
            if type(start) is not int or type(end) is not int:
                return False
            intervals[dispatch] = (start, end)
        if len(intervals) != 2:
            return False
        (a, a_end), (b, b_end) = intervals.values()
        return max(a, b) < min(a_end, b_end)


class TestAnswerOverlap(ListEnv):
    def setUp(self):
        super().setUp()
        self.ids = []
        for word in ("one", "two"):
            i = wq.add(self.work, word, word)["id"]
            self.ids.append(i)
            wq.update(self.work, i, run=word)
            (paths().runs / word).mkdir(parents=True)
        self.record("one", 0, (6, 14))

    def record(self, word, ts, interval=None, **extra):
        attempt = {"seconds": 8, "dispatch_id": word}
        (paths().runs / word / "run.json").write_text(json.dumps({"ts": ts, "attempts": [attempt]}), encoding="utf-8")
        if interval:
            start, end = interval
            row = {"call": 1, "dispatch_id": word, "start_ns": start * 10**9, "end_ns": end * 10**9, **extra}
            Path(f"{self.plan_file}.{word}.interval").write_text(json.dumps(row), encoding="utf-8")

    def test_setup_before_the_first_answer_does_not_hide_overlap(self):
        self.record("two", 12, (12, 20))  # the first run began at 0, but its eight seconds of work began at 6
        self.assertTrue(self.together(*self.ids))

    def test_overlapping_runs_are_not_enough(self):
        for interval in (None, (15, 23), (14, 22), (10, 10)):
            with self.subTest(interval=interval):
                self.record("two", 1, interval)
                self.assertFalse(self.together(*self.ids))

    def test_another_dispatch_or_call_cannot_stand_in(self):
        for other in ({"dispatch_id": "old"}, {"call": 2}, {"call": True}, {"call": 1.0}):
            with self.subTest(other=other):
                self.record("two", 1, (7, 15), **other)
                self.assertFalse(self.together(*self.ids))

    def test_a_broken_attempt_cannot_prove_overlap(self):
        self.record("two", 1, (7, 15))
        for record in (None, [], {}, {"attempts": []}, {"attempts": [None]}, {"attempts": [{"dispatch_id": []}]}):
            with self.subTest(record=record):
                (paths().runs / "two" / "run.json").write_text(json.dumps(record), encoding="utf-8")
                self.assertFalse(self.together(*self.ids))


class TestAQuestionIsForThePerson(ListEnv):
    def test_no_stronger_model_is_told_to_finish_first(self):
        self.as_shipped()
        self.answers(asks=[ASKS, wrote("in euro")])
        i = self.add("asks")
        self.q("nod")
        out = self.run_list()
        self.assertEqual(out["held"][i]["question"], "Which currency do the prices have?")
        self.assertEqual(len(self.asked("asks")), 1)
        self.q("decide", out["held"][i]["id"], "--answer", "euro")
        self.run_list()
        self.assertEqual(self.item(i)["status"], "done")
        self.assertIn("euro", self.asked("asks")[1]["prompt"])

    def test_blocked_without_a_question_still_climbs(self):
        self.as_shipped()
        self.answers(hard=[{"status": "blocked", "summary": "too hard for me", "open_questions": []}, DONE])
        i = self.add("hard")
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(i)["status"], len(self.asked("hard"))), ("done", 2))
        self.assertIn("stronger model", self.asked("hard")[1]["prompt"])

    def test_where_nobody_was_promised_an_answer_the_stronger_one_is_told_the_question(self):
        self.as_shipped()
        self.answers(asks=[ASKS, ASKS])
        out = self.j("run", "--to", "claude", "--mode", "read", "look at <asks>")
        second = self.asked("asks")[1]["prompt"]
        self.assertIn("Which currency do the prices have?", second)
        self.assertIn("do not guess", second)
        self.assertIn("Which currency", json.dumps(out))


    def test_nor_in_the_fix_of_what_a_review_found(self):
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nmode = "on"\n', encoding="utf-8")
        self.env.update(FAKE_REVIEW="issues,pass", FAKE_REVIEW_BY="codex")
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(asks=[wrote(write={"a.py": "1\n"}), ASKS, wrote("in euro", write={"a.py": "2\n"})])
        i = self.writes("asks")
        self.q("nod")
        out = self.run_list()
        self.assertIn("held", out)
        self.assertEqual(out["held"][i]["question"], "Which currency do the prices have?")
        self.assertEqual(len(self.asked("asks")), 2)


class TestOneFolder(ListEnv):
    def three(self, *args, runs=1, git=True):
        """`a` changes the project folder; `b` and `c` go on from it. `c` writes its test first, so the whole suite is red
        for a while."""
        if git:
            self.project(**{"conftest.py": ""})
        else:
            (self.work / "conftest.py").write_text("", encoding="utf-8")
        self.answers(
            a=[wrote(write={"base.py": "K = 1\n", "test_base.py": "from base import K\n\n\ndef test():\n    assert K == 1\n"})],
            b=[wrote(hang=1, then={"b.py": "from base import K\n", "test_b.py": "from b import K\n\n\ndef test():\n    assert K == 1\n"})],
            c=[wrote(write={"test_c.py": "from c import L\n\n\ndef test():\n    assert L == 2\n"}, hang=6,
                     then={"c.py": "from base import K\nL = K + 1\n"})])
        a = self.writes("a")
        ids = [a, *(self.writes(w, "--dep", a) for w in "bc")]
        self.q("nod")
        for _ in range(runs):
            out = self.run_list(0, *args)
        self.assertEqual(self.state(*ids), ["done"] * 3, out)
        self.assertEqual([len(self.asked(w)) for w in "abc"], [1, 1, 1])
        self.assertNotIn("shared_folder", out)

    def test_pieces_that_share_a_folder_take_turns(self):
        self.three()

    def test_the_same_in_lanes(self):
        self.three("--lanes", "2")

    def test_the_same_with_once(self):
        self.three("--once", runs=2)

    def test_the_same_outside_git(self):
        self.three(git=False)

    def beside_a_check(self, *args):
        """A piece that only reads has the whole suite as its check, and that is red while the other one writes."""
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(c=[wrote(write={"test_c.py": "from c import L\n"}, hang=6, then={"c.py": "L = 1\n"})], r=[wrote("read", write={}, hang=2)])
        ids = [self.writes("c"), self.add("r", "--check", SUITE)]
        self.q("nod")
        self.run_list(0, *args)
        self.assertEqual(self.state(*ids), ["done"] * 2)
        self.assertEqual(len(self.asked("r")), 1)

    def test_nobody_writes_beside_a_check(self):
        self.beside_a_check()

    def test_nor_in_lanes(self):
        self.beside_a_check("--lanes", "2")

    def test_a_check_that_began_first_is_not_disturbed_either(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(r=[wrote("read", write={}, hang=5)], c=[wrote(write={"test_c.py": "from c import L\n"}, hang=10, then={"c.py": "L = 1\n"})])
        ids = [self.add("r", "--check", SUITE), self.writes("c")]
        self.q("nod")
        self.run_list()
        self.assertEqual(self.state(*ids), ["done"] * 2)
        self.assertEqual(len(self.asked("r")), 1)

    def answered(self, *args):
        """Both asked something in a folder that was not clean; now it is, and they go on where they began."""
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        (self.work / "mine.py").write_text("1\n", encoding="utf-8")
        self.answers(a=[ASKS, wrote(write={"test_a.py": "from a import L\n"}, hang=6, then={"a.py": "L = 1\n"})],
                     b=[ASKS, wrote(write={"test_b.py": "from b import L\n"}, hang=2, then={"b.py": "L = 1\n"})])
        ids = [self.writes(w) for w in "ab"]
        self.q("nod")
        held = self.run_list(0, *args)["held"]
        for command in (["add", "mine.py"], ["commit", "-qm", "mine"]):
            subprocess.run(["git", *command], cwd=self.work, env=self.env, check=True, capture_output=True)
        for i in ids:
            self.q("decide", held[i]["id"], "--answer", "euro")
        self.run_list(0, *args)
        self.assertEqual(self.state(*ids), ["done"] * 2)
        self.assertEqual([len(self.asked(w)) for w in "ab"], [2, 2])

    def test_two_that_go_on_after_a_commit(self):
        self.answered()

    def test_and_in_lanes(self):
        self.answered("--lanes", "2")

    def test_a_new_one_after_it_in_its_lane_gets_a_copy_all_the_same(self):
        """The lane offers it the session of the piece before, which works in the project folder."""
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        (self.work / "mine.py").write_text("1\n", encoding="utf-8")
        self.answers(first=[ASKS], a=[ASKS, wrote(write={"a.py": "1\n"})],
                     c=[wrote(write={"test_c.py": "from c import L\n"}, hang=12, then={"c.py": "L = 1\n"})],
                     b=[ASKS, wrote(write={"b.py": "1\n"}, hang=5)])
        first = self.add("first")
        a, c, b = self.writes("a"), self.writes("c", "--dep", first), self.writes("b")
        self.q("nod")
        held = self.run_list(0)["held"]
        for command in (["add", "mine.py"], ["commit", "-qm", "mine"]):
            subprocess.run(["git", *command], cwd=self.work, env=self.env, check=True, capture_output=True)
        for i in (first, a, b):
            self.q("decide", held[i]["id"], "--answer", "euro")
        self.q("done", first, "--ok", "1")
        self.run_list(0, "--lanes", "2")
        self.assertEqual(self.state(a, b, c), ["done"] * 3)
        self.assertEqual([len(self.asked(w)) for w in "abc"], [2, 2, 1])
        self.assertTrue(self.item(c)["worktree"])

    def test_checks_do_not_wait_for_each_other(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(r0=[wrote("read", write={}, beside=["r1", 1])], r1=[wrote("read", write={}, beside=["r0", 1])])
        ids = [self.add(w, "--check", SUITE) for w in ("r0", "r1")]
        self.q("nod")
        self.run_list(0, "--lanes", "2")
        self.assertTrue(self.together(*ids))

    def test_a_clean_project_still_gives_each_its_own_copy(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(b=[wrote(write={"b.py": "1\n"}, hang=2)], c=[wrote(write={"c.py": "1\n"}, hang=2)])
        ids = [self.writes(w) for w in "bc"]
        self.q("nod")
        self.run_list()
        self.assertEqual(self.state(*ids), ["done"] * 2)
        self.assertTrue(all(self.item(i)["worktree"] for i in ids))


class TestStillAtWork(ListEnv):
    """`ccx q run` is gone (its window was closed), the AI it started is not."""

    def cut_off(self, yes=True, ignored="", **more):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n",
                        ".gitignore": f"__pycache__/\nplan.json\n{ignored}\n"})
        self.answers(slow=[wrote(write={"half.py": "1\n"}, hang=120, **more), wrote(write={"whole.py": "1\n"})],
                     other=[wrote(write={"other.py": "1\n"})])
        slow = self.writes("slow")
        if yes:
            self.q("nod")
        return slow, self.killed(slow, wrote="half.py")[0]

    def killed(self, *ids, wrote="", first_calls=()):
        """`ccx q run` ends once the AI of each of these pieces is at work; their records."""
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude"], cwd=self.work,
                               env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

        def begun():
            recs = [ledger.look_record(paths().runs / str(self.item(i).get("live")) / "run.json")[0] or {} for i in ids]
            if not (self.work / wrote).exists() or not all(r.get("session_id") and r.get("pid") for r in recs):
                return None
            # The session starts before the fake counts the first answer. A restart must take the next one (#2209).
            if not first_calls:
                return recs
            for word, rec in zip(first_calls, recs, strict=True):
                try:
                    calls = self.asked(word)
                except (OSError, json.JSONDecodeError):
                    return None                            # still writing the call
                if not calls or calls[0]["sid"] != rec["session_id"]:
                    return None
            return recs
        try:
            recs = wait_for(begun, 60)
        finally:
            run.kill()
            run.wait(timeout=30)
        self.assertTrue(recs, "they never got to work")
        return recs

    def goes_on_later(self, slow, rec, command):
        end_own(rec["pid"], rec.get("pid_start"))
        self.assertTrue(wait_for(lambda: ledger.look_record(paths().runs / rec["run_id"] / "run.json")[0], 5))
        self.q(command, "--from", "claude")
        self.assertEqual(self.item(slow)["status"], "done")
        first, second = self.asked("slow")
        self.assertEqual((second["resuming"], second["sid"]), (True, first["sid"]))
        self.assertFalse(self.item(slow).get("failures"))

    def test_no_second_one_beside_it(self):
        slow, rec = self.cut_off()
        other = self.writes("other")                    # it would write in the same folder, which is not clean now
        self.q("nod")
        began = time.monotonic()
        out = self.run_list()
        self.assertLess(time.monotonic() - began, 110)
        self.assertEqual(self.state(slow, other), ["doing", "todo"])
        self.assertEqual((len(self.asked("slow")), self.asked("other")), (1, []))
        said = next(r for r in out["results"] if r["id"] == slow)["skipped"]
        self.assertIn(f"ccx stop {rec['run_id']}", said)
        self.assertIn("ccx q resume", said)
        self.assertEqual((out["list"]["next"], out["list"]["why"]), ("at", "held up"))
        self.assertIn(slow, next(r for r in out["results"] if r["id"] == other)["skipped"])
        self.goes_on_later(slow, rec, "run")
        self.assertEqual(self.item(other)["status"], "done")

    @pytest.mark.skipif(os.name == "nt", reason="a process group is how what it left is found here")
    def test_what_only_a_program_it_left_behind_keeps_can_be_finished_as_the_answer_says(self):
        slow, rec = self.cut_off(leave=120)
        self.finished_as_told(slow, rec)
        self.assertEqual(self.state(slow), ["done"])
        self.assertEqual(len(self.asked("slow")), 2)

    def finished_as_told(self, piece, rec):
        self.addCleanup(end_group, rec["pid"])
        # The session begins before the fake starts the program that it leaves behind (#2365).
        self.assertTrue(wait_for(lambda: group_left(rec["pid"]), 30), "it never started the program it leaves behind")
        os.kill(rec["pid"], signal.SIGKILL)
        wait_for(lambda: not pid_alive(rec["pid"]), 30)
        said = next(r for r in self.run_list()["results"] if r["id"] == piece)["skipped"]
        self.assertEqual(self.state(piece), ["doing"])
        go_on, done = re.search(r"`ccx (resume .+? --not-agent \d+)`.* `ccx (q .*?done .+?)`", said).groups()
        self.j(*go_on.split(), "go on")
        return self.j(*done.split())

    @pytest.mark.skipif(os.name == "nt", reason="a process group is how what it left is found here")
    def test_and_in_a_copy_of_its_own_the_work_is_still_to_be_landed(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(one=[wrote(hang=120, leave=120), wrote(write={"one.py": "1\n"})], two=[wrote(write={"two.py": "1\n"}, hang=20)],
                     after=[wrote(write={"after.py": "1\n"})])
        one, two = self.writes("one"), self.writes("two")
        after = self.writes("after", "--dep", one)
        self.q("nod")
        rec = self.killed(one, two)[0]
        said = self.finished_as_told(one, rec)
        self.assertIn(f"ccx q accept {one}", json.dumps(said))
        self.run_list()
        self.assertEqual((self.state(after), self.asked("after")), (["todo"], []))
        self.q("accept", one, "--into-protected")
        self.assertTrue((self.work / "one.py").exists())
        self.run_list()
        self.assertEqual(self.state(one, after), ["done"] * 2)

    def test_in_a_clean_project_the_other_one_gets_its_own_copy(self):
        for lanes in ((), ("--lanes", "2")):
            with self.subTest(lanes):
                slow, rec = self.cut_off(ignored="half.py") if not lanes else (slow, rec)
                other = self.writes("other")
                self.q("nod")
                self.run_list(0, *lanes)
                self.assertEqual(self.state(slow, other), ["doing", "done"])
                self.assertTrue(self.item(other)["worktree"])

    def test_those_in_copies_of_their_own_are_in_nobodys_way(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(one=[wrote(hang=120), wrote(write={"one.py": "1\n"}, beside=["new", 1])], two=[wrote(hang=120)],
                     new=[wrote(write={"new.py": "1\n"}, beside=["one", 2])])
        one, two = self.writes("one"), self.writes("two")
        self.q("nod")
        recs = self.killed(one, two, first_calls=("one", "two"))
        end_own(recs[0]["pid"], recs[0].get("pid_start"))
        (self.work / "mine.py").write_text("1\n", encoding="utf-8")         # no copy for a new one
        new = self.writes("new")
        self.q("nod")
        self.run_list()
        self.assertEqual(self.state(one, two, new), ["done", "doing", "done"])
        self.assertTrue(self.together(one, new, calls=(2, 1)))

    def test_a_start_that_does_not_take_it_up_names_it(self):
        """Without a yes too: two never write in one folder at once, so the other one waits and the answer says for whom."""
        slow, rec = self.cut_off(yes=False)
        other = self.writes("other")
        out = self.run_list()
        self.assertEqual(self.state(slow, other), ["doing", "todo"])
        self.assertIn(f"the AI of {slow} is still at work", next(r for r in out["results"] if r["id"] == other)["skipped"])

    def test_the_same_in_lanes(self):
        slow, rec = self.cut_off()
        other = self.writes("other")
        self.q("nod")
        self.run_list(0, "--lanes", "2")
        self.assertEqual(self.state(slow, other), ["doing", "todo"])
        self.assertEqual((len(self.asked("slow")), self.asked("other")), (1, []))

    def test_the_same_without_a_yes(self):
        slow, rec = self.cut_off(yes=False)
        self.q("resume", "--from", "claude")
        self.assertEqual((self.item(slow)["status"], len(self.asked("slow"))), ("doing", 1))
        self.goes_on_later(slow, rec, "resume")

    def test_gone_on_with_by_hand_is_no_failed_try(self):
        """The conversation of a piece that waits is taken by somebody's own `ccx resume`."""
        self.answers(asks=[ASKS, wrote(hang=120), DONE])
        i = self.add("asks")
        self.q("nod")
        out = self.run_list()
        self.q("decide", out["held"][i]["id"], "--answer", "euro")
        byhand = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "resume", self.item(i)["run"], "go on with <asks>"],
                                  cwd=self.work, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL)
        try:
            self.assertTrue(wait_for(lambda: len(self.asked("asks")) == 2, 60))
            said = self.run_list()["results"][0]["skipped"]
            self.assertIn("still working in that session", said)
            self.assertEqual((self.item(i)["status"], self.item(i)["resume"]), ("todo", "answer"))
            self.assertFalse(self.item(i).get("failures"))
            self.assertEqual(len(self.asked("asks")), 2)
        finally:
            for rec in (r for d in paths().runs.iterdir() if (r := ledger.look_record(d / "run.json")[0]) and r.get("state") == "running"):
                end_own(rec["pid"], rec.get("pid_start"))
            byhand.wait(timeout=60)


class TestALimitIsNoTry(ListEnv):
    def test_without_a_yes_too(self):
        self.project()
        self.nobody_else()
        self.answers(a=[wrote(write={"half_a.txt": "1\n"}, quota=3600), *[{"quota": 3600}] * 3, wrote(write={"a.txt": "1\n"})],
                     b=[wrote(write={"half_b.txt": "1\n"}, quota=3600), *[{"quota": 3600}] * 3, wrote(write={"b.txt": "1\n"})])
        ids = [self.add(w, mode="write") for w in "ab"]
        self.run_list(2)
        trees = [self.item(i)["worktree"] for i in ids]
        for _ in range(3):
            self.run_list(2, "--max", "2")
        self.assertEqual(self.state(*ids), ["todo"] * 2)
        self.assertFalse(any(self.item(i).get("failures") for i in ids))
        self.run_list()
        self.assertEqual([self.item(i)["worktree"] for i in ids], trees)            # where the half of it is
        for tree, w in zip(trees, "ab"):
            self.assertTrue(all((Path(tree) / f"{x}{w}.txt").exists() for x in ("half_", "")))

    def test_a_new_copy_is_told_where_the_old_one_is(self):
        self.project()
        self.nobody_else()
        self.answers(a=[wrote(write={"half_a.txt": "1\n"}, quota=3600), wrote(write={"a.txt": "1\n"})],
                     b=[wrote(write={"half_b.txt": "1\n"}, quota=3600), wrote(write={"b.txt": "1\n"})])
        ids = [self.add(w, mode="write") for w in "ab"]
        self.run_list(2)
        old = self.item(ids[0])
        self.assertTrue(old["worktree"])
        wq.update(self.work, ids[0], resume=False)              # it had no conversation to go on in
        self.assertIn(ids[0], [u["id"] for u in wq.unfinished(wq.load(self.work))])
        self.run_list(0, "--max", "1")
        told = self.asked("a")[1]["prompt"]
        self.assertIn(old["worktree"], told)
        self.assertIn(old["branch"], told)
        self.assertNotIn("may still be in the folder", told)
        self.assertEqual([b["branch"] for b in self.item(ids[0])["left_branches"]], [old["branch"]])

    def test_one_at_its_limit_does_not_keep_the_others_waiting(self):
        self.nobody_else()
        self.answers(a=[{"quota": 3600}], b=[DONE])
        a = self.add("a")
        self.run_list(2, "--max", "1")
        b = self.add("b")
        self.run_list(2, "--max", "1")
        self.assertEqual(self.state(a, b), ["todo", "done"])

    def test_the_last_failure_names_the_command_that_tries_again(self):
        self.answers(bad=[{"status": "failed", "summary": f"no {w}"} for w in ("roof", "wall", "door")])
        i = self.add("bad")
        for _ in range(3):
            out = self.run_list()
        self.assertEqual(self.item(i)["status"], "failed")
        self.assertIn(f"ccx q run --retry {i} --force --reason", out["results"][0]["try_again"])


class TestSevenPiecesAsShipped(ListEnv):
    """The main exam of the yes, with no setting of its own: climbing, other tools that go on, reviews and three at a time are on."""

    def test_seven_pieces_one_yes(self):
        self.as_shipped()
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"        # versions of one length in one second: a .pyc would pass for the next (#2066)
        self.project(**{"conftest.py": ""})
        good = "from {0} import f\n\n\ndef test():\n    assert f() == 1\n"

        def module(name, body="    return 1", **k):
            return wrote(f"{name} is there", write={f"{name}.py": f"def f():\n{body}\n", f"test_{name}.py": good.format(name)}, **k)

        def wrong(name, *bodies):              # as real workers do: each says that all is well
            return [module(name, b) for b in bodies]
        half = {"test_slow.py": good.format("slow")}
        self.answers(
            base=[module("base")], after=[module("after")],
            asks=[{**ASKS, "write": {"asked.txt": "so far\n"}}, module("asks")],
            flaky=[*wrong("flaky", "    return 2", "    return 3"), module("flaky")],
            hopeless=wrong("hopeless", *(f"    raise KeyError('reason {x}')" for x in "abcdefgh")),
            slow=[wrote(write=half, hang=60), wrote(write={"slow.py": "def f():\n    return 1\n"})],
            last=[module("last")])
        only = f"{SUITE} test_{{0}}.py".format
        ids = {"base": self.add("base", "--check", only("base"), mode="write")}
        for w in ("after", "asks", "flaky", "hopeless", "slow", "last"):
            ids[w] = self.add(w, "--check", only(w), "--dep", ids["slow" if w == "last" else "base"], mode="write")
        self.assertEqual(self.q("nod")["nod"], list(ids.values()))

        # the window is closed while `slow` is at work, and the AI goes down with it
        run = subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", "--from", "claude"], cwd=self.work,
                               env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

        def begun():
            rec = ledger.look_record(paths().runs / str(self.item(ids["slow"]).get("live")) / "run.json")[0] or {}
            return self.asked("slow") and rec.get("session_id") and rec.get("pid") and rec
        rec = wait_for(begun, 120)
        run.kill()
        run.wait(timeout=30)
        self.assertTrue(rec, "slow never got to work")
        end_own(rec["pid"], rec.get("pid_start"))

        out = self.run_list()                            # nobody says yes again
        self.assertEqual({w: self.item(i)["status"] for w, i in ids.items()}, {
            "base": "done", "after": "done", "asks": "todo", "flaky": "done", "hopeless": "failed", "slow": "done", "last": "done"}, out)
        self.assertEqual({w: len(self.asked(w)) for w in ("base", "after", "asks", "slow", "last")},
                         {"base": 1, "after": 1, "asks": 1, "slow": 2, "last": 1})      # nothing done twice
        self.assertTrue(self.asked("slow")[1]["resuming"])
        self.assertEqual(out["held"][ids["asks"]]["question"], "Which currency do the prices have?")
        given_up = out["given_up"][ids["hopeless"]]
        self.assertEqual(given_up["tries"], 3)
        self.assertIn("KeyError", given_up["why"])
        self.assertEqual((out["list"]["next"], out["list"]["why"]), ("no", "question"))
        self.assertNotIn("shared_folder", out)

        self.q("decide", out["held"][ids["asks"]]["id"], "--answer", "euro")
        out = self.run_list()
        self.assertEqual((self.item(ids["asks"])["status"], len(self.asked("asks"))), ("done", 2))
        self.assertEqual((out["list"]["why"], out["list"]["ids"]), ("look", [ids["hopeless"]]))
        (self.work / "test_hopeless.py").unlink()
        whole = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=self.work, capture_output=True, text=True)
        self.assertEqual(whole.returncode, 0, whole.stdout)


UNITTEST = ("E{0}\n======\nERROR: test_a (t.T.test_a)\n------\nTraceback (most recent call last):\n  File \"/w/{1}/t.py\", line 5, in test_a\n"
            "    self.assertEqual(f(2), 4)\n{0}\n\n------\nRan 2 tests in 0.00{1}s\n\nFAILED (errors=1)\n")
GO = "--- FAIL: TestA (0.0{1}s)\n    m_test.go:3: {0}\nFAIL\nFAIL\tm\t0.01{1}s\nFAIL\n"
CARGO = ("---- t::a stdout ----\n\nthread 't::a' (1904{1}) panicked at src/lib.rs:2:39:\n{0}\nnote: run with `RUST_BACKTRACE=1` environment "
         "variable to display a backtrace\n\n\nfailures:\n    t::a\n\ntest result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 "
         "filtered out; finished in 0.0{1}s\n\nerror: test failed, to rerun pass `--lib`\n")
NODE = ("not ok 1 - doubles\n  ---\n  duration_ms: 1.36{1}\n  error: '{0}'\n  code: 'ERR_TEST_FAILURE'\n  stack: |-\n    Test.run (node:internal/"
        "test_runner/test:1047:25)\n  ...\n1..1\n# tests 1\n# pass 0\n# fail 1\n# todo 0\n# duration_ms 50.3{1}\n")
PYTEST = "    def test_a():\n>       assert f(2) == 4\nE       {0}\n\nt.py:3: AssertionError\nFAILED t.py::test_a - {0}\n1 failed in 0.0{1}s\n"


@pytest.mark.parametrize("output", [UNITTEST, GO, CARGO, NODE, PYTEST], ids=["unittest", "go", "cargo", "node", "pytest"])
def test_the_same_error_and_another_one(output):
    """As these programs print it (seen 2026-12-25: Python 3.13, go 1.27, cargo, node 22)."""
    first, again, other = (nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": output.format(e, n)}})
                           for e, n in (("KeyError: price", 1), ("KeyError: price", 2), ("OSError: disk is gone", 1)))
    assert first["same"] == again["same"] != other["same"]
    assert "KeyError: price" in first["why"] and "OSError: disk is gone" in other["why"]


def test_output_cut_off_in_a_line_is_still_the_same_error():
    long = "x" * 900 + "\n" + GO.format("got 1", 1)
    one, two = (nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": t[-800:], "tail_cut": True}})
                for t in (long, long.replace("0.01s", "0.013s")))
    assert one["same"] == two["same"]


def test_one_long_line_that_says_it_all():
    """pytest with CI=1 does not shorten its last lines, so nothing else may be left of the output."""
    one, two = (nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": (
        f"FAILED t.py::test_a - ValueError: {w * 200}\n1 failed in 0.01s\n")[-800:]}}) for w in ("price ", "disk "))
    assert one["same"] != two["same"]
    assert "price price" in one["why"] and "disk disk" in two["why"]


def test_a_secret_in_a_long_line_is_not_cut_out_of_sight():
    token = "ghp_" + "aB3dE6gH9k" * 4
    for before in range(190, 250, 6):
        why = nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": "x" * before + f" {token} refused\n"}})["why"]
        assert token[:8] not in why, before


def test_errors_that_end_alike():
    one, two = (nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": f"{x}\n" + "then the same\n" * 30}})
                for x in ("cannot open the price list", "no such column: price"))
    assert one["why"] == two["why"] and one["same"] != two["same"]


def test_what_is_no_summary_is_kept():
    for said in ("tests failed: expected 4 rows, got 5", "Time 3 is not a valid hour", "note: file not found: 3"):
        assert not nod.SUMMARY.fullmatch(said)
    for said in ("Tests:       1 failed, 1 total", "Time:        0.512 s", "Test Files  1 failed (1)", "   Start at  12:00:01",
                 "   Duration  300ms (transform 20ms)", "=== short test summary info ===", "2 failed, 1 passed in 0.31s"):
        assert nod.SUMMARY.fullmatch(said), said


def test_a_check_that_ends_with_nothing_but_a_summary():
    row = nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": "Ran 2 tests in 0.001s\n\nFAILED (errors=2)"}})
    assert "FAILED (errors=2)" in row["why"]


def test_a_failed_review_says_what_it_found():
    def after(kind, found, it):
        rec = {"run_id": "r1", "to": "codex", "session_id": "s", "kind": kind, "result": {"status": "done", "summary": "all good"},
               "review": {"verdict": "issues", "issues": [found]}}
        return {**it, **nod.after(nod.Nod({"meta": {"nod": {"at": 1, "pieces": {}}}, "order": [], "items": {}}), it, rec, "failed", None,
                                  load_config(paths()))}
    it = after("review_failed", "[must] pay.py:3 adds the wrong column", {"id": "q1", "mode": "write"})
    assert it["tries"][0]["why"] == "the review found: [must] pay.py:3 adds the wrong column"
    assert "wrong column" in nod.tried(it)
    assert after("review_failed", "[must] pay.py:9 loses a cent", it)["status"] == "todo"          # not the same one twice
