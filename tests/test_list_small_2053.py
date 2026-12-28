"""Small faults of a list of work that the reviews of `batch/list-judged` left over (#2053). Fake AI tools only."""
import base64
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import test_list_judged
from _own_procs import end_own
from ccx import ledger, nod, queue as wq, workspace
from ccx.commands import workqueue
from ccx.config import paths
from ccx.fixrounds import FIX_ROUND_STEP
from ccx.transcript import without_keys
from ccx.workspace import run_check, worktree_path
from test_list_judged import ASKS, SUITE, ListEnv, wrote
from test_nod import DONE
from test_stop import wait_for

ISSUES = '[review]\nmode = "on"\n'


class TestWhereAPieceGoesOn(ListEnv):
    killed = test_list_judged.TestStillAtWork.killed

    def two(self, **answers):
        """Two that write, each in a copy of its own."""
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(**answers)
        ids = [self.writes(w) for w in answers]
        self.q("nod")
        return ids

    def test_after_an_answer_that_was_not_for_it(self):
        ids = self.two(one=[wrote(write={}), wrote(write={"one.py": "1\n"}, hang=5)], two=[wrote(write={}), wrote(write={"two.py": "1\n"}, hang=5)])
        self.env["FAKE_RECEIPT"] = json.dumps({"task_id": ids[0], "dispatch_id": "an older one"})
        out = self.run_list()
        self.assertEqual([r.get("why") for r in out["results"]], ["stale_receipt"] * 2)
        copies = [ledger.load_run(paths(), self.item(i)["run"])["cwd"] for i in ids]
        self.assertEqual([self.item(i).get("worktree") for i in ids], copies)
        del self.env["FAKE_RECEIPT"]
        (self.work / "mine.py").write_text("1\n", encoding="utf-8")          # from now on who begins shares the project folder
        self.run_list()
        self.assertEqual(self.state(*ids), ["done"] * 2)
        self.assertEqual([ledger.load_run(paths(), self.item(i)["run"])["cwd"] for i in ids], copies)
        self.assertTrue(self.together(*ids))

    def copy_deleted(self, *args):
        one, two = self.two(one=[wrote(hang=120), wrote(write={"one.py": "1\n"})], two=[wrote(hang=120), wrote(write={"two.py": "1\n"})])
        recs = self.killed(one, two)
        for rec in recs:
            end_own(rec["pid"], rec.get("pid_start"))
        shutil.rmtree(recs[0]["cwd"])
        out = self.run_list(0, *args)
        self.assertEqual(self.state(one, two), ["done"] * 2, out)
        self.assertEqual([len(self.asked(w)) for w in ("one", "two")], [2, 2])
        self.assertEqual([self.asked(w)[1]["resuming"] for w in ("one", "two")], [False, True], self.item(two).get("tries"))
        self.assertFalse(self.item(one).get("tries") or self.item(one).get("failures"))
        self.assertNotIn("could not start", json.dumps(out))
        self.assertTrue(self.item(one)["worktree"])
        self.assertNotEqual(self.item(one)["worktree"], recs[0]["cwd"])

    def test_it_had_finished_and_its_copy_was_deleted_before_that_was_written_down(self):
        """What it changed is gone with the copy: neither done, nor an error of the whole `ccx q run`."""
        one, two = self.two(one=[wrote(write={"one.py": "1\n"})], two=[wrote(write={"two.py": "1\n"})])
        self.run_list()
        run, copy = self.item(one)["run"], self.item(one)["worktree"]
        wq.update(self.work, one, status="doing", live=run, run=None, worktree=None, branch=None)
        shutil.rmtree(copy)
        self.run_list()
        self.assertEqual((self.state(one, two), len(self.asked("one"))), (["done"] * 2, 2))
        self.assertTrue((self.work / "one.py").exists())                       # nobody beside it now, so it worked here

    def test_it_was_ended_at_its_cap_and_its_copy_was_deleted(self):
        one, two = self.two(one=[wrote(write={"one.py": "1\n"})], two=[wrote(write={"two.py": "1\n"})])
        self.run_list()
        run, copy = self.item(one)["run"], self.item(one)["worktree"]
        file = paths().runs / run / "run.json"
        rec = json.loads(file.read_text(encoding="utf-8"))
        rec.update(max_usd={"cap": 1.0, "spent": 1.2}, ok=False, kind="max_usd", result=None)
        file.write_text(json.dumps(rec), encoding="utf-8")
        wq.update(self.work, one, status="doing", live=run, run=None, worktree=None, branch=None)
        shutil.rmtree(copy)
        self.run_list()
        self.assertEqual(self.item(one)["why"], wq.STOPPED)
        self.assertIn("spending cap", self.item(one)["cap_hit"]["said"])

    def test_a_removed_copy_does_not_reverse_a_model_refusal(self):
        self.removed_after_refusal(stopped=False)

    def test_a_stop_still_allows_a_named_restart_after_a_model_refusal(self):
        self.removed_after_refusal(stopped=True)

    def removed_after_refusal(self, stopped):
        one, two = self.two(one=[wrote(write={"one.py": "1\n"})], two=[wrote(write={"two.py": "1\n"})])
        self.run_list()
        run, copy = self.item(one)["run"], self.item(one)["worktree"]
        rec = ledger.load_run(paths(), run)
        rec.update(ok=False, kind="review_issues", model_allowlist={"step": FIX_ROUND_STEP, "action": "stop"})
        if stopped:
            rec["stop_requested"] = True
            self.assertTrue(rec.get("session_id"))
        ledger.write_record(paths().runs / run, rec)
        wq.update(self.work, one, status="doing", live=run, run=None, worktree=None, branch=None, cost_usd=0)
        self.assertEqual(Path(copy).resolve(), Path(rec["cwd"]).resolve())
        self.assertTrue(Path(copy).resolve().is_relative_to(self.work.parent.resolve()))
        shutil.rmtree(copy)
        self.run_list()
        self.assertEqual((self.state(one, two), len(self.asked("one"))), (["blocked" if stopped else "failed", "done"], 1))
        self.assertEqual(self.item(one)["run"], run)
        self.assertFalse((self.work / "one.py").exists())
        if stopped:
            self.assertTrue(wq.is_stopped(self.item(one)))
            self.q("run", "--retry", one)
            self.assertEqual(len(self.asked("one")), 2)
            self.assertFalse(self.asked("one")[1]["resuming"])

    def test_its_copy_was_deleted(self):
        self.copy_deleted()

    def test_its_copy_was_deleted_in_lanes(self):
        self.copy_deleted("--lanes", "2")


@pytest.mark.parametrize("location", ["outside", "inside"])
def test_a_project_that_is_a_copy_itself_is_no_copy_of_the_piece(tmp_path, monkeypatch, location):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    project, other = (worktree_path(tmp_path / "repo", x, location) for x in ("lead", "piece"))
    for d in (project, other):
        d.mkdir(parents=True)
    monkeypatch.setattr("ccx.lanes.commit_block", lambda rec: "abc")
    monkeypatch.setattr("ccx.workspace._git", lambda cwd, *args: (0, "ccx/piece"))
    assert workqueue._tree_fields({"cwd": str(project), "mode": "write"}, project) == ({"worktree": None, "branch": None, "verdict": None}, None)
    assert workqueue._tree_fields({"cwd": str(other), "mode": "write"}, project)[1] == "abc"


def test_ccx_own_folder_lies_in_any_folder():
    state = {"head": "a", "untracked": [".ccx/a", "app/.ccx/b", '".ccx/\\303\\274"', "x.ccx/c", "new.py"]}
    assert workspace._but_own(state)["untracked"] == ["x.ccx/c", "new.py"]


class TestTurns(ListEnv):
    def test_checks_that_come_later_do_not_overtake_one_that_writes(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(**{f"r{n}": [wrote("read", write={}, hang=h)] for n, h in enumerate((1, 5, 5, 5, 1))}, w=[wrote(write={"w.py": "1\n"})])
        early = [self.add(w, "--check", SUITE) for w in ("r0", "r1")]
        w = self.writes("w")
        late = [self.add(w, "--check", SUITE) for w in ("r2", "r3", "r4")]
        self.q("nod")
        self.run_list(0, "--max", "2")
        self.assertEqual(self.state(*early, w, *late), ["done"] * 6)
        began = {i: ledger.load_run(paths(), self.item(i)["run"])["ts"] for i in (*early, w, *late)}
        self.assertLess(began[w], min(began[i] for i in late))


@pytest.mark.skipif(os.name == "nt", reason="there the Job Object ends all of it")
class TestWhatATryThatWasEndedLeftRunning(ListEnv):
    """An AI met its time limit; a command it had begun in a session of its own still writes in its folder."""
    def begin(self, *others, yes=True):
        (self.hub / "ccx" / "tiers.toml").write_text(
            "[defaults]\nauto_escalate = false\ncapacity_fallback = false\ncrash_fallback = []\ntimeout_sec = 10\n", encoding="utf-8")
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(slow=[wrote(write={"half.py": "1\n"}, apart=[str(self.go), "late.py"], hang=120), wrote(write={"whole.py": "1\n"})],
                     **{w: [wrote(write={f"{w}.py": "1\n"})] for w in others})
        ids = [self.writes(w) for w in ("slow", *others)]
        if yes:
            self.q("nod")
        return ids

    @property
    def go(self):
        """Once this file is there, what was left behind writes and ends."""
        return self.work.parent / "go"

    def tearDown(self):
        self.go.write_text("", encoding="utf-8")
        super().tearDown()

    def waits(self, slow, out):
        self.assertEqual((len(self.asked("slow")), self.item(slow)["status"]), (1, "todo"), out)
        said = [r["skipped"] for r in out["results"] if r["id"] == slow and "skipped" in r]
        self.assertRegex(said[-1], r"(?i)python\S* \(\d+\)")
        self.assertIn("`ccx q run` goes on once it has ended", said[-1])

    def ends(self, folder=None):
        self.go.write_text("", encoding="utf-8")
        self.assertTrue(wait_for((Path(folder or self.work) / "late.py").exists, 60))
        time.sleep(1)

    def test_nobody_writes_beside_it(self):
        for lanes in ((), ("--lanes", "2")):
            with self.subTest(lanes):
                if lanes:
                    self.tearDown()
                    self.setUp()
                slow, other = self.begin("other")
                (self.work / "mine.py").write_text("1\n", encoding="utf-8")             # so no copies: they share the folder
                out = self.run_list(0, "--max", "1", *lanes)
                self.waits(slow, out)
                self.assertEqual((self.state(other), self.asked("other")), (["todo"], []))
                self.assertFalse((self.work / "late.py").exists())
                self.waits(slow, self.run_list(0, *lanes))                        # the next `ccx q run` sees it too
                self.assertEqual((self.due()["next"], self.due()["why"]), ("at", "held up"))
                self.ends()
                self.run_list(0, *lanes)
                self.assertEqual(self.state(slow, other), ["done"] * 2)
                self.assertEqual(len(self.asked("slow")), 2)

    def test_in_its_own_copy_only_itself_waits(self):
        slow, other = self.begin("other")
        self.answers(**json.loads(self.plan_file.read_text(encoding="utf-8").replace('"<', '"').replace('>"', '"')), reads=[DONE])
        self.waits(slow, self.run_list())
        self.assertEqual(self.state(other), ["done"])
        reads = self.add("reads", "--check", SUITE)                            # a check, but nobody writes where it looks
        self.q("nod")
        self.waits(slow, self.run_list())
        self.assertEqual(self.state(reads), ["done"])
        self.ends(ledger.load_run(paths(), self.item(slow)["run"])["cwd"])
        self.run_list()
        self.assertEqual(self.state(slow), ["done"])

    def test_without_a_yes_too(self):
        slow, = self.begin(yes=False)
        self.run_list()
        self.waits(slow, self.run_list())
        self.ends()
        self.run_list()
        self.assertEqual(self.state(slow), ["done"])

    def test_nor_after_a_stronger_model_had_answered(self):
        """The first attempt of the run came to nothing without an answer and left a program, the second said that it failed."""
        self.as_shipped()
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(slow=[wrote(write={"half.py": "1\n"}, apart=[str(self.go), "late.py"], vanish=True),
                           {"status": "failed", "summary": "no luck"}, {"status": "failed", "summary": "no luck"}, wrote(write={"a.py": "1\n"})])
        slow = self.writes("slow")
        self.q("nod")
        out = self.run_list()
        self.assertEqual(len({r["prompt"] for r in self.asked("slow")}), len(self.asked("slow")))
        self.assertIn("goes on once it has ended", json.dumps(out))
        self.assertEqual(self.state(slow), ["todo"])

    def test_a_server_of_the_one_that_answered_does_not_count_for_the_one_before_it(self):
        self.as_shipped()
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(slow=[wrote(vanish=True), {"status": "failed", "summary": "no luck", "late": 2, "apart": [str(self.go), "late.py"]}, wrote(write={"a.py": "1\n"})])
        slow = self.writes("slow")
        self.q("nod")
        self.run_list()
        self.assertEqual((self.state(slow), len(self.asked("slow"))), (["done"], 3))
        self.assertFalse((self.work / "late.py").exists())

    def test_a_server_left_by_one_that_had_answered_holds_nobody_up(self):
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n"})
        self.answers(fails=[{"status": "failed", "summary": "no luck", "apart": [str(self.go), "late.py"]}, wrote(write={"a.py": "1\n"})])
        i = self.writes("fails")
        self.q("nod")
        self.run_list()
        self.assertEqual((self.state(i), len(self.asked("fails"))), (["done"], 2))
        self.assertFalse((self.work / "late.py").exists())


class TestAQuestionBeforeItsCheck(ListEnv):
    PART = {**ASKS, "status": "partial", "write": {"a.py": "1\n"}}

    def begin(self, first, **files):
        self.project(**{"conftest.py": "", "test_x.py": "from pathlib import Path\n\n\ndef test():\n    assert Path('b.py').exists()\n", **files})
        self.answers(asks=[first, wrote(write={"b.py": "1\n"})])
        return self.writes("asks")

    def test_under_a_yes_it_goes_to_the_person(self):
        for first in (self.PART, {**self.PART, "status": "blocked"}):
            for more in ("", "[dispatch]\ncheap_first = true\n"):
                with self.subTest(first["status"], more=more):
                    self.tearDown()
                    self.setUp()
                    self.as_shipped()
                    (self.hub / "ccx" / "tiers.toml").write_text(more, encoding="utf-8")
                    i = self.begin(first)
                    self.q("nod")
                    out = self.run_list()
                    self.assertEqual(out["held"][i]["question"], "Which currency do the prices have?")
                    self.assertEqual((len(self.asked("asks")), self.item(i).get("failures") or 0), (1, 0))
                    self.assertEqual(next(r for r in out["results"] if r["id"] == i)["status"], "blocked")
                    self.q("decide", out["held"][i]["id"], "--answer", "euro")
                    self.run_list()
                    self.assertEqual(self.state(i), ["done"])

    def test_else_the_stronger_one_is_told_it(self):
        self.as_shipped()
        self.begin(self.PART)
        self.j("run", "--to", "claude", "--mode", "write", "--check", SUITE, "look at <asks>")
        self.assertIn("Which currency do the prices have?", self.asked("asks")[1]["prompt"])


class TestOneMoreTry(ListEnv):
    def test_named_by_the_person_it_has_one_whatever_ends_the_next_run(self):
        self.nobody_else()
        no = [{"status": "failed", "summary": f"reason {x}"} for x in "abc"]
        self.answers(hard=[*no, {"quota": None}, DONE])
        i = self.add("hard")
        self.q("nod")
        self.run_list()
        self.assertEqual(self.state(i), ["failed"])
        self.run_list(2, "--retry", i, "--force", "--reason", "the key is there now")
        self.assertEqual((self.state(i), len(self.asked("hard"))), (["todo"], 4))
        self.run_list()
        self.assertEqual((self.state(i), len(self.asked("hard"))), (["done"], 5))

    def test_and_no_second_one(self):
        self.answers(hard=[{"status": "failed", "summary": f"reason {x}"} for x in "abcdefg"])
        i = self.add("hard")
        self.q("nod")
        self.run_list()
        self.run_list(0, "--retry", i, "--force", "--reason", "the key is there now")
        self.run_list()
        self.assertEqual((self.state(i), len(self.asked("hard"))), (["failed"], 4))


@pytest.mark.parametrize("kinds,result,until", [
    (["timeout"], None, "~"), (["timeout"], {"status": "done"}, "~"), (["error", "ok"], {"status": "failed"}, "t2"), (["quota"], None, None),
    (["quota", "ok"], {"status": "failed"}, None), (["ok"], {"status": "failed"}, None), (["error", "timeout", "ok"], {"status": "failed"}, "t3")])
def test_until_when_what_it_began_counts(kinds, result, until):
    rec = {"kind": kinds[-1], "result": result, "attempts": [{"kind": k, "started_at": f"t{n}"} for n, k in enumerate(kinds, 1)]}
    assert workqueue._cut_short(rec) == until


def same(one, two):
    return nod._try({}, one)["same"] == nod._try({}, two)["same"]


def test_what_a_review_said_only_in_its_summary_counts():
    one, two = ({"kind": "review_failed", "review": {"issues": [], "summary": f"REVIEW: issues in {f}"}} for f in ("the price", "the customer"))
    assert not same(one, two) and same(one, dict(one))
    assert "the price" in nod._try({}, one)["why"]


def test_two_long_outputs_that_begin_differently(tmp_path):
    def ended(first, rest):
        (tmp_path / "t.py").write_text(f"print({first!r}); print({rest!r}, end=''); raise SystemExit(1)", encoding="utf-8")
        got = run_check(f'"{sys.executable}" t.py', tmp_path)
        assert not got["passed"]
        return {"kind": "check_failed", "check": got}
    rest = "\n".join(["assert price"] * 70)
    whole = [ended(x, rest[:799 - len(x)]) for x in ("KeyError: 'price'", "ValueError: 'x'")]
    assert [len(x["check"]["tail"]) for x in whole] == [800, 800] and not any("tail_cut" in x["check"] for x in whole)
    assert not same(*whole)
    cut = [ended(x, "x" * n + "\n" + rest[:750]) for x, n in (("one", 300), ("two", 310))]
    assert all(x["check"]["tail_cut"] for x in cut) and same(*cut)


def test_a_go_package_from_the_cache_is_no_other_error():
    tail = "ok  \texample.com/a\t{}\n--- FAIL: TestB (0.00s)\n    b_test.go:7: got 2, want 3\nFAIL\nFAIL\texample.com/b\t0.004s\nFAIL\n"
    one, two = ({"kind": "check_failed", "check": {"passed": False, "tail": tail.format(x)}} for x in ("0.012s", "(cached)"))
    assert same(one, two)


class TestTheAnswerGoesToTheRightOne(ListEnv):
    def test_a_split_is_not_offered_to_a_stronger_model(self):
        self.as_shipped()
        parts = json.dumps([{"title": "p1", "brief": "look at <p1>"}, {"title": "p2", "brief": "look at <p2>"}])
        self.answers(big=[{"status": "blocked", "summary": "SPLIT: too big", "next_step": parts, "open_questions": []}], p1=[DONE], p2=[DONE])
        self.add("big")
        self.q("nod")
        self.run_list()
        self.assertEqual([len(self.asked(w)) for w in ("big", "p1", "p2")], [1, 1, 1])

    def answered_after(self, ignored, change):
        """The review finds something, the fix of it asks, the person answers, and meanwhile `change` happened."""
        (self.hub / "ccx" / "tiers.toml").write_text(ISSUES, encoding="utf-8")
        self.env.update(FAKE_REVIEW="issues,pass", FAKE_REVIEW_BY="codex")
        self.project(**{"conftest.py": "", "test_x.py": "def test():\n    pass\n", ".gitignore": f"__pycache__/\nplan.json\n{ignored}"})
        self.answers(asks=[wrote(write={"a.py": "1\n"}), ASKS, wrote("in euro", write={"a.py": "2\n"})])
        i = self.writes("asks")
        self.q("nod")
        held = self.run_list()["held"][i]
        change()
        self.q("decide", held["id"], "--answer", "euro")
        return i, self.run_list()

    def test_what_ccx_writes_for_itself_is_no_change(self):
        (i, _) = self.answered_after("", lambda: (self.work / ".ccx" / "queue" / "note.json").write_text("{}", encoding="utf-8"))
        self.assertIn(".ccx/", subprocess.run(["git", "status", "--porcelain"], cwd=self.work, capture_output=True, text=True).stdout)
        self.assertEqual(self.state(i), ["done"])

    def test_what_is_still_open_is_said(self):
        i, out = self.answered_after(".ccx/\n", lambda: (self.work / "mine.py").write_text("1\n", encoding="utf-8"))
        self.assertEqual(self.state(i), ["unverified"])
        row = next(r for r in out["results"] if r["id"] == i)
        self.assertTrue(row["open_issues"]["issues"], row)


HEAD = "-----BEGIN {}PRIVATE KEY-----"
PREFIXES = ["", "E       ", "+", "   12 | ", "    12\t", "> ", "\t", "key: ", "[2026-12-26 10:00:00] ", "2026-12-26T10:00:00.1234567Z ", "stdout: ",
            "web-1  | ", "ERROR ", "Error: ", "[Worker] ", "Out | ", "12: "]


def lines_of(size, width, seed=1):
    body = base64.b64encode(random.Random(f"{size}{seed}").randbytes(size)).decode()
    return [body[n:n + width] for n in range(0, len(body), width)]


def shown(lines, text, least=6):
    """Pieces of a key that are still to be read in the text."""
    return [x[n:n + least] for x in lines for n in range(0, max(1, len(x) - least + 1)) if x[n:n + least] in text]


def test_two_errors_that_name_a_key_are_two():
    for text in ("ValueError: no {} after " + HEAD.format("") + " in {} of the settings", HEAD.format("RSA ") + "\n{} was not found\n1 failed: {}",
                 "E  assert '" + HEAD.format("") + "' in text\nE  {} missing from /srv/App1/keys/{}.txt"):
        one, two = (text.format(w, w) for w in ("price", "customer"))
        assert without_keys(one) != without_keys(two)
        assert "price" in without_keys(one).split("[redacted]", 1)[1]
    for text in ("\n2 FAILED", " in T1\n", "\n\nprice is not a number"):
        assert without_keys(HEAD.format("") + text) == "[redacted]" + text
    first, other = (nod._try({}, {"kind": "check_failed", "check": {"passed": False, "tail": HEAD.format("") + f" was expected, but {w}\n"}})
                    for w in ("the file is empty", "it cannot be opened"))
    assert first["same"] != other["same"]


@pytest.mark.parametrize("before", PREFIXES)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\\n", "\n\n"])
def test_of_a_key_without_its_end_nothing_is_left(before, newline):
    for size in (30, 48, 100, 700):
        for width in (64, 70, 76, 10_000):
            lines = lines_of(size, width)
            whole = newline.join([HEAD.format("RSA "), *(before + x for x in lines)])
            for cut in (0, 3, 17):
                left = without_keys(f"cat key.pem\n{whole[:len(whole) - cut]}\n\nAssertionError: the price is wrong")
                assert not shown(lines, left), (size, width, cut, left)
                assert left.startswith("cat key.pem\n[redacted]") and left.endswith("AssertionError: the price is wrong")


@pytest.mark.parametrize("before", PREFIXES)
@pytest.mark.parametrize("kind,head", [("PRIVATE KEY", []), ("RSA PRIVATE KEY", ["Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,0123456789ABCDEF0123456789ABCDEF", ""]),
                                       ("PGP PRIVATE KEY BLOCK", [""]), (
    "PGP PRIVATE KEY BLOCK", ["Comment: Fingerprint:\t0123456789ABCDEF0123456789ABCDEF01234567", ""]), ("PGP PRIVATE KEY BLOCK", ["Version: GnuPG v2", "Comment: made by hand", ""])])
def test_nor_where_every_line_has_something_before_it(before, kind, head):
    """The blank line and the headers of a key too. A long key counts as cut off although its last line is there."""
    for size, end in ((700, False), (9000, True)):
        lines = lines_of(size, 64)
        rows = [f"-----BEGIN {kind}-----", *head, *lines, *([f"-----END {kind}-----"] if end else [])]
        left = without_keys("\n".join(before + x for x in rows) + "\n\nAssertionError: the price is wrong")
        assert not shown(lines, left), left[:300]
        assert left.endswith("AssertionError: the price is wrong")


def test_a_key_in_code_on_one_line_and_in_narrow_lines():
    lines = lines_of(148, 64)
    for text in ("".join([f'"{HEAD.format("")}\\n"', *(f'\n    "{x}\\n"' for x in lines)]), f"{HEAD.format('')} {' '.join(lines)} was not accepted",
                 f"{HEAD.format('')},{','.join(lines)}",
                 f"{HEAD.format('')} Proc-Type: 4,ENCRYPTED DEK-Info: AES-128-CBC,0123456789ABCDEF0123456789ABCDEF {' '.join(lines)} was not accepted"):
        assert not shown(lines, without_keys(text)), without_keys(text)
    for name in ("L{}: ", "Task{}: ", "L{} | "):         # another one before each line, and a blank line first
        rows = [name.format(i + 10) + x for i, x in enumerate([HEAD.format(""), "", *lines])]
        assert not shown(lines, without_keys("\n".join(rows))), without_keys("\n".join(rows))
    for before in PREFIXES:
        lines = lines_of(148, 24)
        left = without_keys("\n".join(before + x for x in [HEAD.format(""), *lines]))
        assert not shown(lines, left), left


def test_the_words_after_a_key_that_is_not_there_stay():
    """After its first line, indented as it is, the first word may be a short key's; what follows is what the program said."""
    left = without_keys("  " + HEAD.format("") + "\n  Done\n  Retrying\n  Failed\n  Stopped")
    assert left.endswith("  Retrying\n  Failed\n  Stopped"), left


def test_a_long_text_takes_no_time():
    began, key = time.perf_counter(), "\n" + lines_of(48, 64)[0] + "\n"
    for x in ("a " * 100_000, "A1 " * 60_000, "\\n" * 100_000, ("a" * 15 + "\n") * 10_000, "/a" * 100_000, "1234567890123456 " * 12_000,
              "wordy 1234567890123456 " * 9_000, (HEAD.format("") + " ") * 8_000, key + "wordy 1234567890123456 " * 9_000, key + "- " * 100_000 + "a", "\nA1" * 60_000, ("A1" * 20 + "\n") * 5_000):
        without_keys(HEAD.format("") + x)
    assert time.perf_counter() - began < 20
