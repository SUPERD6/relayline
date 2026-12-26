"""Small faults of a list of work that the reviews of `batch/list-judged` left over (#2053). Fake AI tools only."""
import base64
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from _own_procs import end_own
from ccx import ledger, nod, queue as wq
from ccx.commands import workqueue
from ccx.config import paths
from ccx.transcript import without_keys
from ccx.workspace import worktree_path
from test_list_judged import ASKS, SUITE, ListEnv, TestStillAtWork, wrote
from test_nod import DONE

ISSUES = '[review]\nmode = "on"\n'


class TestWhereAPieceGoesOn(ListEnv):
    killed = TestStillAtWork.killed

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
        self.assertEqual([self.asked(w)[1]["resuming"] for w in ("one", "two")], [False, True])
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
        self.assertTrue(Path(self.item(one)["worktree"], "one.py").exists())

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


@pytest.mark.parametrize("kind", ["", "RSA ", "EC ", "OPENSSH ", "ENCRYPTED "])
@pytest.mark.parametrize("before", ["", "E       ", "+", "   12 | ", "> ", "\t", "key: ", "[2026-12-26 10:00:00] "])
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\\n", "\n\n"])
def test_of_a_key_without_its_end_nothing_is_left(kind, before, newline):
    rnd = random.Random(kind + before + newline)
    for size in (30, 48, 100, 700):
        body = base64.b64encode(rnd.randbytes(size)).decode()
        for width in (64, 70, 76, 10_000):
            lines = [body[n:n + width] for n in range(0, len(body), width)]
            whole = newline.join([HEAD.format(kind), *(before + x for x in lines)])
            for cut in (0, 3, 17):
                left = without_keys(f"cat key.pem\n{whole[:len(whole) - cut]}\n\nAssertionError: the price is wrong")
                for x in lines:
                    assert not any(x[n:n + 6] in left for n in range(0, max(1, len(x) - 5 - cut))), (size, width, cut, left)
                assert left.startswith("cat key.pem\n[redacted]") and left.endswith("AssertionError: the price is wrong")


def test_a_key_in_code_and_with_its_header():
    body = base64.b64encode(random.Random(1).randbytes(144)).decode()
    lines = [body[n:n + 64] for n in range(0, len(body), 64)]
    for text in ("".join([f'"{HEAD.format("")}\\n"', *(f'\n    "{x}\\n"' for x in lines)]),
                 HEAD.format("RSA ") + "\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0123456789ABCDEF0123456789ABCDEF\n\n" + "\n".join(lines)):
        left = without_keys(text)
        assert not any(x[n:n + 6] in left for x in lines for n in range(0, len(x) - 5)), left


def test_a_long_text_takes_no_time():
    for x in ("a " * 100_000, "A1 " * 60_000, "\\n" * 100_000, ("a" * 15 + "\n") * 10_000, "/a" * 100_000):
        without_keys(HEAD.format("") + x)
