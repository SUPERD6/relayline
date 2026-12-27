"""Each round of an AI on a piece of a list is one of its tries, with a yes to the list or without: a stronger model's too, and
those that had ended when ccx was gone. The same error twice running ends it. Fake CLIs only."""
import json
import os
import signal
import subprocess
import sys

import pytest
from test_list_judged import ASKS, ListEnv, wrote
from test_nod import ROOT, wait_for

from ccx import ledger, nod, recover
from ccx.config import load_config, paths

FAILED = {"status": "failed", "summary": "it does not build"}
KEEP = ["--from", "claude"]
CHECK = """import os, sys, time
n = len(open("n.txt").read()) if os.path.exists("n.txt") else 0
open("n.txt", "a").write("x")
if n + 1 == int(os.environ.get("HANG_AT", "0")) and not os.path.exists("go"):
    open("pid", "w").write(str(os.getpid()))
    time.sleep(120)
sys.exit(os.environ["SAYS"].split(",")[n] or None)
"""


def others(*words):
    return [{**FAILED, "summary": f"broken {w}"} for w in words]


class TestRounds(ListEnv):
    def goes(self, yes, *more, times=6, rows=None):
        self.as_shipped()
        self.answers(one=rows or [wrote()] * 9)
        i = self.add("one", *more)
        if yes:
            self.q("nod")
        for _ in range(times):
            self.ccx("q", "run", *KEEP)
        return i

    def told(self, yes, i, n):
        self.assertEqual((len(self.asked("one")), self.item(i)["status"]), (n, "failed"), (yes, self.item(i)))
        self.assertLessEqual(len(self.item(i)["tries"]), n)

    def both(self, n, rows):
        for yes in (True, False):
            with self.subTest(yes=yes):
                self.told(yes, self.goes(yes, rows=rows), n)
                self.tearDown()
                self.setUp()

    def test_the_same_error_twice_running(self):
        self.both(2, [FAILED] * 9)

    def test_another_error_each_time(self):
        self.both(3, others("here", "tree", "leaf", "root", "bark", "twig"))

    def test_the_error_of_the_run_before_once_more_calls_no_stronger_one(self):
        for yes in (True, False):
            with self.subTest(yes=yes):
                (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\nqueue_failure_limit = 6\n", encoding="utf-8")
                self.answers(one=others("here", "tree", "tree", "leaf", "root"))
                i = self.add("one")
                if yes:
                    self.q("nod")
                for _ in range(4):
                    self.ccx("q", "run", *KEEP)
                self.told(yes, i, 3)
                self.tearDown()
                self.setUp()

    def test_a_limit_does_not_wipe_out_a_try_without_a_yes_either(self):
        self.as_shipped()
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ncrash_fallback = []\n", encoding="utf-8")
        self.nobody_else()
        self.answers(one=[x for _ in range(8) for x in (FAILED, {"quota": 0})])
        i = self.add("one")
        for _ in range(5):
            self.ccx("q", "run", *KEEP)
        self.assertEqual((self.item(i)["status"], len(self.item(i)["tries"])), ("failed", 2), self.item(i))

    def list_runs(self):
        return subprocess.Popen([sys.executable, str(ROOT / "ccx.py"), "q", "run", *KEEP], cwd=self.work, env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

    def failed_rounds(self, i, calls, *why):
        it = self.item(i)
        self.assertEqual((len(self.asked("one")), it["status"], [t["why"] for t in it["tries"]]), (calls, "failed", [f"broken {w}" for w in why]), it)

    def test_one_that_failed_before_a_question_counts(self):
        for then, calls, why in ((("tree", "leaf", "root"), 4, ("here", "tree", "leaf")), (("here", "leaf", "root"), 3, ("here", "here"))):
            with self.subTest(then=then):
                self.as_shipped()
                self.answers(one=[*others("here"), ASKS, *others(*then)])
                i = self.add("one")
                self.q("nod")
                out = self.run_list()
                self.q("decide", out["held"][i]["id"], "--answer", "euro")
                for _ in range(3):
                    self.ccx("q", "run", *KEEP)
                self.failed_rounds(i, calls, *why)
                self.tearDown()
                self.setUp()

    def test_what_the_sandbox_refused_is_not_tried_again_when_that_was_the_last(self):
        self.as_shipped()
        refused = {"status": "blocked", "summary": "broken shell", "open_questions": [], "err": "exec error: `ls` rejected: blocked by policy"}
        self.answers(one=[*others("here", "tree"), refused, *others("leaf", "root")])
        i = self.add("one")
        self.q("nod")
        for _ in range(3):
            self.ccx("q", "run", *KEEP)
        it = self.item(i)
        self.assertEqual((len(self.asked("one")), it["failures"], it["questions"][0]["question"]), (3, 2, "broken shell"), it)

    def test_one_that_failed_before_a_stop_counts(self):
        self.as_shipped()
        self.answers(one=[*others("here"), {**FAILED, "hang": 60}, *others("tree", "leaf", "root")])
        i = self.add("one")
        run = self.list_runs()
        try:
            self.assertTrue(wait_for(lambda: len(self.asked("one")) == 2, 60))
            self.ccx("stop", self.item(i)["live"])
        finally:
            run.wait(60)
        self.assertEqual((self.item(i)["status"], self.item(i)["why"], self.item(i)["failures"]), ("blocked", "stopped", 1))
        self.ccx("q", "run", "--retry", i, *KEEP)
        self.ccx("q", "run", *KEEP)
        self.failed_rounds(i, 4, "here", "tree", "leaf")

    def test_a_stop_while_the_check_runs_is_no_failed_check(self):
        i, run = self.checked(True, 1, ",,,,")
        try:
            self.assertTrue(wait_for(lambda: (self.work / "pid").exists() and (self.work / "pid").read_text(), 60))
            self.ccx("stop", self.item(i)["live"])
        finally:
            run.wait(60)
        it = self.item(i)
        self.assertEqual((it["status"], it["why"], [t["why"] for t in it["tries"]]),
                         ("blocked", "stopped", ["it had ended, but it was stopped before that was looked at"]), it)

    def test_one_that_is_blocked_is_not_given_up_for_what_failed_before(self):
        self.as_shipped()
        self.answers(one=[*others("here"), ASKS])
        i = self.add("one")
        out = self.run_list()
        self.assertEqual((self.item(i)["status"], self.item(i)["failures"], out.get("given_up")), ("blocked", 1, None), out)

    def test_ccx_killed_in_the_round_after_a_review(self):
        """What failed before the work that was reviewed counts; the round that was cut off goes on."""
        for yes in (True, False):
            with self.subTest(yes=yes):
                (self.hub / "ccx" / "tiers.toml").write_text('[review]\nmode = "on"\n', encoding="utf-8")
                self.env.update(FAKE_REVIEW="issues,pass", FAKE_REVIEW_BY="codex")
                self.project(**{"x.py": ""})
                self.answers(one=[*others("here"), wrote(write={"a.py": "1\n"}), {**wrote(write={"a.py": "2\n"}), "hang": 60}, *others("tree", "leaf", "root")])
                i = self.add("one", mode="write")
                if yes:
                    self.q("nod")
                run = self.list_runs()
                try:
                    self.assertTrue(wait_for(lambda: len(self.asked("one")) == 3, 60))
                    fix = wait_for(lambda: next((r for d in paths().runs.iterdir() if (r := ledger.look_record(d / "run.json")[0])
                                                 and r.get("review_round") and r.get("pid")), None), 30)
                finally:
                    run.kill()
                    run.wait()
                os.kill(fix["pid"], signal.SIGTERM)             # its AI, ours
                self.after(yes, i)
                self.failed_rounds(i, 5, "here", "tree", "leaf")
                self.tearDown()
                self.setUp()

    # ---------------------------------------------------------------- ccx is gone while a check runs
    def checked(self, yes, hang_at, says):
        """A list of one piece whose n-th check never comes to its end, and the `ccx q run` that works on it."""
        self.as_shipped()
        self.env.update(HANG_AT=str(hang_at), SAYS=says)
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nmode = "off"\n', encoding="utf-8")
        self.answers(one=[wrote(write={"a.py": f"{n}\n"}) for n in range(9)])
        (self.work / "chk.py").write_text(CHECK, encoding="utf-8")
        i = self.add("one", "--check", f'"{sys.executable}" chk.py', mode="write")
        if yes:
            self.q("nod")
        return i, self.list_runs()

    def cut_at(self, yes, hang_at, says):
        """ccx is killed while that check runs. -> the piece"""
        i, run = self.checked(yes, hang_at, says)
        try:
            self.assertTrue(wait_for(lambda: (self.work / "pid").exists() and (self.work / "pid").read_text(), 60))
        finally:
            run.kill()
            run.wait()
        os.kill(int((self.work / "pid").read_text()), signal.SIGTERM)          # the check it had started, ours
        (self.work / "go").write_text("", encoding="utf-8")
        self.calls = len(self.asked("one"))
        return i

    def after(self, yes, i):
        out = [self.j("q", "resume", *KEEP)]
        for _ in range(3):
            self.ccx("q", "run", *KEEP)
        return out[0], self.item(i)

    def test_a_check_cut_off_is_run_before_another_ai_is_called(self):
        """The second round ended on the error of the first: nobody is called a third time."""
        for yes in (True, False):
            with self.subTest(yes=yes):
                i = self.cut_at(yes, 2, "E one,,E one,E two,E three")
                out, it = self.after(yes, i)
                self.assertEqual((self.calls, len(self.asked("one")), it["status"]), (2, 2, "failed"), it)
                self.assertIn("its check did not pass: E one", json.dumps(out))
                self.tearDown()
                self.setUp()

    def test_what_had_been_tried_before_it_was_gone_counts(self):
        for yes in (True, False):
            with self.subTest(yes=yes):
                i = self.cut_at(yes, 2, "E one,,E two,E three,E four,E five")
                _, it = self.after(yes, i)
                self.assertEqual((len(self.asked("one")), it["status"], len(it["tries"])), (3, "failed", 3), it)
                self.tearDown()
                self.setUp()

    def test_one_whose_check_passes_after_all_goes_on(self):
        i = self.cut_at(True, 1, ",,,,")
        _, it = self.after(True, i)
        self.assertEqual((len(self.asked("one")), it["status"]), (2, "done"), it)

    def test_the_last_one_is_left_for_the_person_to_look_at(self):
        """Its check passes, but it was the last try: no AI is called again, and what to do is said."""
        for yes in (True, False):
            with self.subTest(yes=yes):
                i = self.cut_at(yes, 1, ",,,,")
                from ccx import queue as wq
                wq.update(self.work, i, failures=2, tries=[{"why": "a", "same": "a"}, {"why": "b", "same": "b"}])
                out, it = self.after(yes, i)
                self.assertEqual((len(self.asked("one")), it["status"]), (1, "failed"), it)
                self.assertIn("and its check passed", it["summary"])
                self.assertIn(f"ccx q done {i} --ok 1", json.dumps(out))
                self.assertEqual(self.ccx("q", "done", i, "--ok", "1").returncode, 0)
                self.tearDown()
                self.setUp()


def row(kind, **more):
    return {"agent": "codex", "kind": kind, "ok": kind == "ok", **more}


def said(text):
    return {"check_said": {"tail": text, "exit": 1}}


CFG = {"defaults": {"queue_failure_limit": 3}}


@pytest.mark.parametrize("attempts, n", [
    ([row("killed")], 0),                                                         # in the middle: that round goes on
    ([row("check_failed", **said("E 1")), row("killed")], 1),
    ([row("check_failed", **said("E 1")), row("killed", ended="ok")], 2),         # it had ended, ccx had not noted it
    ([row("check_failed", **said("E 1")), row("ok")], 2),
    ([row("killed", ended="quota")], 0),
    ([row("quota"), row("killed")], 0),
    ([row("ok", said={"status": "blocked", "summary": "which one?"})], 0),        # it asks, and is asked again
    ([row("killed", ended="ok", said={"status": "failed", "summary": "no"})], 1),
])
def test_the_rounds_of_a_run_that_was_cut_off(attempts, n):
    assert len(nod._ended({}, {"run_id": "r", "attempts": attempts}, None)) == n


def test_a_round_after_a_review_belongs_to_the_try_it_corrects():
    first = {"attempts": [row("check_failed", **said("E 1")), row("ok")]}
    assert len(nod._ended({}, {"attempts": [row("killed")]}, first)) == 1
    assert len(nod._ended({}, {"attempts": []}, first)) == 1                     # its AI was not started yet
    assert len(nod._ended({}, {"attempts": [row("ok", **said("E 2"))]}, first)) == 2
    ask = nod.enough({"failures": 1, "tries": [{"same": "x"}]}, CFG)
    assert not ask({"attempts": [row("ok", **said("E 2"))]}) and ask({"attempts": [row("ok", **said("E 2"))]}, first)


def test_one_that_was_written_down_before_is_not_counted_again():
    rec = {"run_id": "r", "attempts": [row("check_failed", **said("E 1")), row("killed")]}
    assert nod.cut(None, {}, rec, CFG)["failures"] == 1
    assert nod.cut(None, {"failures": 1, "tries": [{"run": "r", "same": "x"}]}, rec, CFG) == {}


def test_two_failed_checks_of_an_older_ccx_are_not_the_same_error():
    assert not nod._twice(nod._ended({}, {"attempts": [row("check_failed"), row("check_failed"), row("killed")]}, None))


def test_when_a_run_calls_no_other_ai():
    one, two = row("ok", **said("E 1")), row("ok", **said("E 2"))
    new, once = nod.enough({}, CFG), nod.enough({"failures": 1, "tries": [nod._round({}, {}, one)]}, CFG)
    assert not new({"attempts": [one]}) and new({"attempts": [one, one]}) and not new({"attempts": [one, two]})
    assert new({"attempts": [one, two, one]}) and once({"attempts": [one]}) and not once({"attempts": [two]})
    assert not once({"attempts": [row("quota"), row("auth")]})                    # those say nothing about the work
    assert once({"attempts": [two, row("error", error="gone silent")]})           # nor does one of another company go on then
    assert nod.enough({"failures": 3}, CFG)({"attempts": [one]})                  # tried once more by hand: once
    asks = {"said": {"status": "blocked", "summary": "no papers"}}                # it named a server it went without, and says the same with it
    assert new({"attempts": [row("mcp", ended="ok", **asks), row("ok", **asks)]})


@pytest.mark.parametrize("last, ended", [
    ({"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 1}}, "ok"),
    ({"type": "item.started", "item": {}}, None)])
def test_a_killed_run_says_whether_its_ai_had_ended(tmp_path, monkeypatch, last, ended):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    p = paths()
    d = p.runs / "20260101-000000-aaaa"
    d.mkdir(parents=True)
    said = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps({"status": "failed", "summary": "no"})}}
    (d / "events.0.log").write_text("\n".join(map(json.dumps, (said, last))) + "\n", encoding="utf-8")
    ledger.write_record(d, {"run_id": d.name, "state": "running", "attempts": [], "to": "codex", "mode": "read",
                            "current": {"n": 0, "agent": "codex", "cli": "codex", "model": "m", "t0": 1.0}})
    rec = recover.close_dead(p, d.name, "interrupted", "interrupted", "gone", "test", attempt_kind="killed")
    got = rec["attempts"][0]
    assert (got["kind"], got.get("ended"), (got.get("said") or {}).get("status")) == ("killed", ended, ended and "failed")
