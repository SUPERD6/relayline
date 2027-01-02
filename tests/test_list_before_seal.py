"""What a review of all the code found in lists of work, before a version was frozen. Fake AI tools only."""
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx import intake, ledger, onlyperson, pipeline, pipeline_resume, queue as wq
from ccx.commands import common, workqueue
from ccx.config import Paths, load_config, paths
from test_list_judged import SUITE, ListEnv, wrote
from test_nod import DONE
from test_stop import wait_for
from test_way_unfinished_920 import DONE as BUILT, PLAN_BUILD, SOLO, run_way

FAILED = {"kind": "check_failed", "check": {"cmd": "t", "passed": False, "exit": 1}}


class TestAPieceAtWorkHasNoResultYet(ListEnv):
    def test_a_yes_to_it_is_refused_and_what_waits_for_it_does_not_start(self):
        self.answers(first=[wrote(hang=6)], after=[DONE])
        one = self.add("first")
        two = self.add("after", "--dep", one)
        run = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "run", "--from", "claude", "--max", "2"], cwd=self.work,
                               env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            wait_for(lambda: self.asked("first"), 60)
            for ok in ("1", "0"):
                out = self.ccx("q", "done", one, "--ok", ok)
                self.assertNotEqual(out.returncode, 0)
                self.assertIn(f"{one} is at work now", out.stdout + out.stderr)
            self.assertEqual((self.item(one)["status"], self.item(one).get("verdict"), self.asked("after")), ("doing", None, []))
        finally:
            run.communicate(timeout=90)
        self.assertEqual(self.state(one, two), ["done"] * 2)
        self.q("done", one, "--ok", "1")
        self.assertIs(self.item(one)["verdict"], True)

    def test_one_whose_run_was_cut_off_can_be_settled_by_hand(self):
        one = self.add("first")
        wq.update(self.work, one, status="doing", live="20260101-000000-0000")
        self.q("done", one, "--ok", "1")
        self.assertEqual(self.state(one), ["done"])

    def test_nor_does_a_list_at_work_on_other_pieces_stand_in_the_way(self):
        old = self.add("first")
        wq.update(self.work, old, status="doing", live="20260101-000000-0000")
        self.answers(other=[wrote(hang=5)])
        other = self.add("other")
        run = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "run", "--from", "claude"], cwd=self.work,
                               env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            wait_for(lambda: self.asked("other"), 60)
            out = self.ccx("q", "done", old, other, "--ok", "0")
            self.assertIn(f"{other} is at work now", out.stdout + out.stderr)
            self.assertEqual((self.item(old)["status"], self.item(old).get("verdict")), ("doing", None))      # nothing was recorded
            self.q("done", old, "--ok", "1")
            self.assertEqual(self.state(old, other), ["done", "doing"])
        finally:
            run.communicate(timeout=90)


@pytest.mark.parametrize("choice, runs", [(SOLO, [{**BUILT, **FAILED}]), (PLAN_BUILD, [{**BUILT, **FAILED}])], ids=["one", "plan"])
def test_a_way_whose_check_did_not_pass_is_not_done(tmp_path, choice, runs):
    out = run_way(tmp_path, choice, runs, review="pass")
    assert out["state"] == "failed" and "did not pass the check" in out["error"], out
    assert out["next"].startswith(f"ccx resume {out['run_id']}")


def test_a_way_whose_check_passes_after_the_fix_is_done(tmp_path):
    fixed = {**BUILT, "check": {"cmd": "t", "passed": True, "exit": 0}}
    assert run_way(tmp_path, PLAN_BUILD, [{**BUILT, **FAILED}, fixed])["state"] == "done"


# ---- the parts of a split piece ----

def split(root, n=2, deps=False, **fields):
    whole = wq.add(root, "job", "change the prices", mode="write", **fields)
    pieces = [{"title": f"part {i}", "brief": f"part {i}", "deps": [i - 1] if deps and i else []} for i in range(n)]
    return whole["id"], wq.add_split(root, wq.load(root)["items"][whole["id"]], pieces)


def test_the_parts_keep_what_the_piece_said_it_changes_and_uses(tmp_path):
    _, (one, two) = split(tmp_path, files=["prices.py"], uses=["port:8000"])
    q = wq.load(tmp_path)
    assert [(q["items"][i]["files"], q["items"][i]["uses"]) for i in (one, two)] == [(["prices.py"], ["port:8000"])] * 2
    assert [it["id"] for it in wq.ready(q)] == [one]                      # one after the other


def test_a_piece_that_waits_for_the_split_one_does_not_hold_its_parts(tmp_path):
    whole = wq.add(tmp_path, "job", "change the prices", mode="write", files=["prices.py"])["id"]
    later = wq.add(tmp_path, "later", "change them again", mode="write", files=["prices.py"], deps=[whole])["id"]
    one, two = wq.add_split(tmp_path, wq.load(tmp_path)["items"][whole], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    for now, then in ((one, two), (two, later)):
        assert [it["id"] for it in wq.ready(wq.load(tmp_path))] == [now]
        wq.update(tmp_path, now, status="done")
        wq.settle(tmp_path)
        assert [it["id"] for it in wq.ready(wq.load(tmp_path))] == [then]


@pytest.mark.parametrize("system, platform, same", [("nt", "win32", True), ("posix", "darwin", True), ("posix", "linux", False)])
def test_two_names_of_one_file(system, platform, same):
    a, b = {"files": ["src/A.py"]}, {"files": [".\\src\\a.py"]}
    with patch.object(wq, "os", types.SimpleNamespace(**{**vars(os), "name": system})), patch.object(wq.sys, "platform", platform):
        assert wq.overlaps(a, b) is same
        assert wq.overlaps(a, {"files": ["./src//A.py"]})


def test_the_parts_use_one_cap_together(tmp_path):
    whole, (one, two, three) = split(tmp_path, 3)
    now = lambda i: round(wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][i], 10), 4)   # noqa: E731
    wq.update(tmp_path, whole, cost_usd=1)
    assert [now(i) for i in (one, two, three)] == [3, 3, 3]                # 9 are left
    wq.update(tmp_path, one, status="doing", cap_now=3)
    assert now(two) == 3
    wq.update(tmp_path, one, status="done", cost_usd=0.4)                  # what it did not use is there for the others
    assert now(two) == 4.3
    wq.update(tmp_path, two, status="todo", cost_usd=4.3)                  # and all that it had is used
    assert now(three) == 2.15
    wq.update(tmp_path, three, status="done", cost_usd=4.3)
    assert now(two) == 4.3                                                 # nothing is left: no more than it has cost


def test_parts_that_come_one_after_the_other_leave_each_other_the_rest(tmp_path):
    for fields in ({"deps": True}, {"files": ["prices.py"]}):
        _, (one, two) = split(tmp_path, **fields)
        assert wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][one], 10) == 10
        wq.update(tmp_path, one, status="done", cost_usd=6)
        assert wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][two], 10) == 4


def test_a_part_that_was_given_more_by_hand_takes_nothing_from_the_others(tmp_path):
    whole, (one, two) = split(tmp_path, max_usd=2)
    wq.update(tmp_path, one, status="done", cost_usd=9, cap_own=True, max_usd=9)
    assert wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][two], None) == 1


def test_a_part_that_was_given_less_by_hand_is_paid_from_what_they_share(tmp_path):
    whole, (one, two) = split(tmp_path, deps=True, max_usd=10)
    may = lambda i: wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][i], None)   # noqa: E731
    wq.update(tmp_path, one, status="done", cost_usd=8, cap_own=True, cap_within=True, max_usd=9)
    assert (may(one), may(two)) == (9, 2)
    wq.update(tmp_path, two, status="done", cost_usd=1.5)
    assert may(one) == 8.5                                                 # nor more than is left, when it goes on once more
    wq.update(tmp_path, two, cost_usd=2)
    assert may(one) == 8
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [{"title": "a", "brief": "a", "deps": []}])     # and so do parts of it
    part = next(i for i, it in wq.load(tmp_path)["items"].items() if it.get("parent") == one)
    wq.update(tmp_path, two, cost_usd=1)
    assert may(part) == 1
    wq.update(tmp_path, part, status="done", cost_usd=0.5)
    assert may(two) == 1.5


def test_nor_do_the_parts_of_one_that_was_given_less(tmp_path):
    whole, (one, two) = split(tmp_path, max_usd=10)
    may = lambda i: wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][i], None)   # noqa: E731
    wq.update(tmp_path, one, status="doing", cap_own=True, cap_within=True, max_usd=4)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    a, b = (k["id"] for k in wq.children(wq.load(tmp_path), one))
    assert (may(a), may(b)) == (2, 2)
    for i in (a, b):
        wq.update(tmp_path, i, status="doing", cap_now=2)
    assert may(two) == 6                                                   # they hold what they may still spend
    wq.update(tmp_path, a, cap_now=4)
    wq.update(tmp_path, b, status="todo")
    wq.update(tmp_path, two, status="done", cost_usd=10)
    q = wq.load(tmp_path)
    assert wq.used_up(q, q["items"][b], None)["id"] == whole               # the other is only held by the part at work
    wq.update(tmp_path, two, status="todo", cost_usd=0)
    wq.update(tmp_path, a, status="done", cost_usd=12, cap_own=True, cap_within=False, max_usd=12)       # a person gave this one more
    assert may(two) > 3
    q = wq.load(tmp_path)
    assert wq.used_up(q, q["items"][b], None)["id"] == one
    wq.update(tmp_path, two, status="done", cost_usd=10)
    q = wq.load(tmp_path)
    assert may(b) == wq.LEAST_CAP and wq.used_up(q, q["items"][b], None)["id"] == whole      # what it is told to raise


def test_a_part_whose_cost_is_not_known_has_used_its_share(tmp_path):
    _, (one, two) = split(tmp_path, max_usd=4)
    wq.update(tmp_path, one, status="done", cost_usd=0.1, cost_unknown=True, cap_now=2)
    assert wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][two], None) == 2


def test_nor_one_whose_own_parts_do_not_say(tmp_path):
    _, (one, two) = split(tmp_path, max_usd=4)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [{"title": "a", "brief": "a", "deps": []}])
    part = next(i for i, it in wq.load(tmp_path)["items"].items() if it.get("parent") == one)
    wq.update(tmp_path, part, status="done", cost_usd=0.1, cost_unknown=True)
    wq.update(tmp_path, one, status="done")
    assert wq.may_cost(wq.load(tmp_path), wq.load(tmp_path)["items"][two], None) == 2


def test_a_part_that_was_split_again_holds_nothing_back(tmp_path):
    """Its parts, and the ones beside it, use what is left of the one cap; nobody is told that it is used up."""
    whole, (one, two) = split(tmp_path, files=["prices.py"], max_usd=10)
    wq.update(tmp_path, one, status="doing", cap_now=10)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one] | {"cost_usd": 0.5}, [
        {"title": x, "brief": x, "deps": []} for x in "ab"], cost_usd=0.5)
    q = wq.load(tmp_path)
    first, second = (k["id"] for k in wq.children(q, one))
    assert [wq.may_cost(q, q["items"][i], None) for i in (two, first, second)] == [9.5] * 3       # one after the other
    wq.update(tmp_path, first, status="done", cost_usd=4)
    q = wq.load(tmp_path)
    assert [wq.may_cost(q, q["items"][i], None) for i in (two, second)] == [5.5] * 2


def test_what_is_typed_for_the_list_is_one_cap_however_often_it_was_split(tmp_path):
    whole, (one, two) = split(tmp_path)
    wq.update(tmp_path, one, status="doing", cap_now=0)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    wq.typed_for_list(tmp_path, 3, None, lambda q, parts: len(parts) == 3)
    q = wq.load(tmp_path)
    assert (q["items"][whole]["cap_of"], q["items"][one].get("cap_of")) == (3, None)
    assert [wq.may_cost(q, it, 50) for it in q["items"].values() if it.get("part") and it["id"] != one] == [1] * 3


def test_a_part_with_its_own_cap_keeps_it_under_a_higher_one_for_the_list(tmp_path):
    whole, (one, two) = split(tmp_path)
    wq.update(tmp_path, one, max_usd=3, cap_own=True, cap_at=100)
    for typed, own, other in ((20, 3, 10), (2, 2, 1), (0, 3, 0)):
        wq.typed_for_list(tmp_path, typed, None, lambda q, parts: True)
        q = wq.load(tmp_path)
        assert [wq.may_cost(q, q["items"][i], 1) for i in (one, two)] == [own, other]
    wq.update(tmp_path, one, cap_at=time.time() + 9)                           # named after the list
    wq.typed_for_list(tmp_path, 2, None, lambda q, parts: True)
    q = wq.load(tmp_path)
    assert wq.may_cost(q, q["items"][one], 1) == 3


def test_a_cap_for_one_part_is_compared_with_what_it_has_now(tmp_path):
    whole, (one, two) = split(tmp_path)
    cfg = {"run": {"max_usd": 10}}
    wq.typed_for_list(tmp_path, 2, None, lambda q, parts: True)
    wq.update(tmp_path, one, status="done", cost_usd=0.5)
    for fields in ({}, {"max_usd": 0}, {"max_usd": 10}):
        wq.update(tmp_path, two, **fields)
        q = wq.load(tmp_path)
        assert [onlyperson.lifts(q, [q["items"][two]], usd, cfg, alone=True) for usd in (1.5, 9, 0)] == [False, True, True]


def test_one_begun_by_an_older_ccx_keeps_the_cap_that_was_typed(tmp_path):
    _, (one, two) = split(tmp_path)
    wq.update(tmp_path, one, max_usd=5)
    for fields in ({}, {"cap_now": 5, "cost_usd": 1}, {"status": "split"}):          # not begun here, tried again, split again
        wq.update(tmp_path, one, **fields)
        q = wq.load(tmp_path)
        assert [wq.shared_cap(q, q["items"][i], None) for i in (one, two)] == [5, None]
    kid, = wq.add_split(tmp_path, q["items"][one], [{"title": "a", "brief": "a", "deps": []}])
    q = wq.load(tmp_path)
    assert wq.shared_cap(q, q["items"][kid], None) == 5


@pytest.mark.parametrize("cap, was, now", [(0, {"max_usd": 0.5}, 0.5), (10, {"max_usd": 1, "cap_share": 5}, 1), (10, {"max_usd": 5, "cap_share": 5}, 10)])
def test_a_lower_one_typed_under_an_older_ccx_holds(tmp_path, cap, was, now):
    whole, (one, _) = split(tmp_path)
    wq.update(tmp_path, whole, max_usd=cap)
    wq.update(tmp_path, one, **was)
    q = wq.load(tmp_path)
    assert wq.shared_cap(q, q["items"][one], None) == now


def test_a_higher_cap_for_parts_that_failed_is_seen_too(tmp_path, monkeypatch):
    whole, (one, two) = split(tmp_path)
    wq.typed_for_list(tmp_path, 2, None, lambda q, parts: True)
    wq.update(tmp_path, one, status="done")
    wq.update(tmp_path, two, status="failed")
    monkeypatch.setattr("ccx.queuerules.root_of", lambda a: tmp_path)
    monkeypatch.setattr("ccx.config.load_config", lambda p: {"run": {}})
    assert [onlyperson._lifts(types.SimpleNamespace(max_usd=x, retry=None)) for x in (20, 0, 2, 1)] == [True, True, False, False]


def test_a_part_that_gets_a_cap_of_its_own_from_outside_is_told(tmp_path):
    _, (one, _) = split(tmp_path, max_usd=2)
    was = workqueue._money(tmp_path)
    assert not workqueue._more(was, workqueue._money(tmp_path))
    wq.update(tmp_path, one, cap_own=True, max_usd=2)
    assert workqueue._more(was, workqueue._money(tmp_path))
    wq.update(tmp_path, one, cap_within=True)                              # paid from what they share
    within = workqueue._money(tmp_path)
    assert not workqueue._more(was, within)
    wq.update(tmp_path, one, cap_within=False)
    more = workqueue._money(tmp_path)
    assert workqueue._more(within, more) and workqueue._more(more, within)       # the others' shares are divided in another way then


def test_the_usual_cap_is_one_for_parts_of_parts_too(tmp_path):
    whole, (one, two) = split(tmp_path)
    wq.update(tmp_path, whole, cost_usd=1)
    wq.update(tmp_path, one, status="doing", cap_now=4.5)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [{"title": x, "brief": x, "deps": []} for x in "ab"], cost_usd=0.5)
    wq.update(tmp_path, two, status="done", cost_usd=1)
    q = wq.load(tmp_path)
    assert [wq.may_cost(q, k, 10) for k in wq.children(q, one)] == [3.75] * 2
    assert not onlyperson.lifts(q, wq.children(q, one), 5, {"run": {"max_usd": 10}})


def test_parts_of_parts_whose_cost_is_not_known_leave_the_last_one_its_share(tmp_path):
    whole, (one, two) = split(tmp_path)
    wq.typed_for_list(tmp_path, 8, None, lambda q, parts: True)
    wq.add_split(tmp_path, wq.load(tmp_path)["items"][one], [
        {"title": x, "brief": x, "deps": [0] if x == "b" else []} for x in "ab"], cost_unknown=True)
    q = wq.load(tmp_path)
    a, b = (k["id"] for k in wq.children(q, one))
    for i in (two, a):
        wq.update(tmp_path, i, status="done", cost_unknown=True)
    q = wq.load(tmp_path)
    assert wq.may_cost(q, q["items"][b], None) == 2


def test_a_piece_put_under_a_part_by_hand_does_not_take_its_share(tmp_path):
    _, (one, two) = split(tmp_path, max_usd=4)
    wq.add(tmp_path, "more", "more", parent=two)
    q = wq.load(tmp_path)
    assert wq.may_cost(q, q["items"][one], None) == 2


def test_what_did_not_start_is_not_said_to_go_on(tmp_path):
    with pytest.raises(OSError), patch("ccx.config.ccx_argv", lambda: [str(tmp_path / "gone")]):
        common.detach(["now"], tmp_path / "x.log", {}, lone=True)


class TestTheUsualCap(ListEnv):
    def test_a_higher_one_later_is_the_persons_and_the_same_one_is_not(self):
        """Each part has a share of what was typed; what is typed then is compared with that, not with the share."""
        kids, _, _ = self.halves("--max-usd=1")
        for k in kids:
            wq.update(self.work, k, status="todo")
        (q, items), cfg = self.list(kids), load_config(paths())
        self.assertLess(max(it["cap_now"] for it in items), 1)
        self.assertEqual([onlyperson.lifts(q, items, usd, cfg) for usd in (0.7, 1, 1.5, 20, 0)], [False, False, True, True, True])
        waits = self.hub / "ccx" / "only-person"
        self.env["CCX_LEAD"] = "claude"                      # an AI types it: it waits for the person
        self.q("run", "--from", "claude", "--max-usd", "1")
        self.assertEqual(list(waits.glob("*.json*")), [])
        for k in kids:
            wq.update(self.work, k, status="todo")
        self.q("run", "--from", "claude", "--max-usd", "20", code=2)
        self.assertEqual(len(list(waits.glob("*.json*"))), 1)

    def again(self, kids, *typed):
        for k in kids:
            wq.update(self.work, k, status="todo")
        self.run_list(0, *typed)
        return [round(ledger.load_run(paths(), self.item(k)["run"]).get("max_usd_cap") or 0, 1) for k in kids]

    def test_what_was_typed_holds_until_something_else_is(self):
        kids, _, _ = self.halves("--max-usd=6")
        self.assertEqual(self.again(kids), [3, 3])                    # the setting says 1
        self.assertEqual(self.again(kids, "--max-usd=0"), [0, 0])      # no limit for the list is none for a part
        self.assertEqual(self.again(kids), [0, 0])                    # and stays so
        self.assertFalse(onlyperson.lifts(*self.list(kids), 20, load_config(paths())))
        self.assertEqual(self.again(kids[:1], "--max-usd=2"), [2])     # the other one has ended, and cost next to nothing
        self.assertEqual(self.again(kids), [1, 1])                    # typed while only one was open: for both

    def list(self, kids):
        q = wq.load(self.work)
        return q, [q["items"][k] for k in kids]

    def test_a_list_that_goes_on_by_itself_raises_no_cap_typed_since(self):
        kids, _, _ = self.halves("--max-usd=20")
        then = time.time()
        self.assertEqual(self.again(kids[:1], "--max-usd=2"), [2])
        for k in kids:
            wq.update(self.work, k, status="todo")
        cfg = load_config(paths())
        self.assertFalse(onlyperson.lifts(*self.list(kids), 20, cfg, then))       # the line from before is said again
        self.assertTrue(onlyperson.lifts(*self.list(kids), 20, cfg, time.time() + 5))
        got = []

        def ran(req, p, **k):
            got.append(req.max_usd)
            raise ValueError("far enough")
        with patch.object(workqueue, "run", ran), patch.dict(os.environ, self.env):
            for k in kids:
                workqueue._one(self.item(k), self.work, "claude", paths(), cfg, max_usd=20, cap_since=then)
        self.assertEqual([round(x, 1) for x in got], [1, 1])

    def test_all_of_them_know_what_was_typed_when_one_began(self):
        kids, _, _ = self.halves("--max-usd=6")
        one, two = kids
        wq.update(self.work, one, cost_usd=2)
        wq.update(self.work, two, max_usd=None, cap_now=None)          # as one that has not begun yet
        self.assertEqual(self.again([two]), [4])

    def test_a_piece_begun_without_a_limit_leaves_its_parts_one_for_all(self):
        kids, _, _ = self.halves()
        wq.update(self.work, self.item(kids[0])["parent"], max_usd=0)
        self.assertEqual(self.again(kids), [0, 0])
        self.assertEqual(self.again(kids, "--max-usd=2"), [1, 1])

    def test_what_was_typed_is_kept_also_when_no_part_began(self):
        kids, _, _ = self.halves("--max-usd=6")
        for k in kids:
            wq.update(self.work, k, status="todo")
        workqueue._keep_typed(types.SimpleNamespace(max_usd=2), self.work, load_config(paths()), None)
        self.assertEqual(self.again(kids), [1, 1])

    def test_a_cap_taken_out_of_the_settings_holds_no_part_any_more(self):
        kids, _, _ = self.halves()
        f = self.hub / "ccx" / "tiers.toml"
        f.write_text(f.read_text(encoding="utf-8").replace("max_usd = 1", "max_usd = 0"), encoding="utf-8")
        self.assertEqual(self.again(kids), [0, 0])

    def test_who_named_a_share_is_kept_for_what_goes_on_by_hand(self):
        """A share of what somebody named counts as named (0, too), one of the settings does not: those are read anew."""
        kids, _, _ = self.halves()
        for typed in ((), ("--max-usd=6",), ("--max-usd=0",)):
            self.again(kids, *typed)
            for k in kids:
                rec = ledger.load_run(paths(), self.item(k)["run"])
                self.assertEqual((rec.get("caps_given") or [], rec.get("caps_named") or []), (["max_usd"] * bool(typed),) * 2)

    def test_one_that_waits_for_money_held_by_another_is_not_stopped(self):
        kids, _, _ = self.halves("--max-usd=6")
        one, two = kids
        wq.update(self.work, one, status="doing", cap_now=6)
        wq.update(self.work, two, status="todo", cost_usd=0)
        with patch.dict(os.environ, self.env):
            out = workqueue._one(self.item(two), self.work, "claude", paths(), load_config(paths()))
        self.assertIn("still at work", out["skipped"])
        self.assertEqual(self.state(two), ["todo"])

    def test_one_that_is_typed_for_the_list_takes_its_place(self):
        kids, spent, caps = self.halves("--max-usd=20")
        self.assertLessEqual(sum(caps) + spent, 20.0001)
        self.assertGreater(min(caps), 5)

    def test_it_is_for_the_whole_piece_and_not_for_each_part(self):
        kids, spent, caps = self.halves()
        self.assertLessEqual(sum(caps) + spent, 1.0001)
        self.assertGreater(min(caps), 0.3)

    def halves(self, *typed):
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write("[run]\nmax_usd = 1\n")
        parts = json.dumps([{"title": "p1", "brief": "small one"}, {"title": "p2", "brief": "small two"}])
        i = self.q("add", "one", "--brief", "look at BIG", "--to", "claude", "--mode", "read")["id"]
        self.answers(nothing=[DONE])
        self.env.update(FAKE_SPLIT_IF="BIG", FAKE_NEXT_STEP=parts)
        if typed:                                        # said when it is split already
            self.run_list(0, "--once")
        self.run_list(0, *typed)
        kids = [k for k, it in wq.load(self.work)["items"].items() if it.get("parent") == i]
        self.assertEqual(self.state(*kids), ["done"] * 2)
        caps = [ledger.load_run(paths(), self.item(k)["run"])["max_usd_cap"] for k in kids]
        return kids, self.item(i)["cost_usd"], caps


# ---- the docs stage of `ccx way --preset`, and the intake ----

SEATS = {"plan": "read", "build": "write", "review": "read", "docs": "write"}
PRESET = {"presets": {"t": {"stages": [{"kind": k, "use": "codex:gpt-6.1-sol:low"} for k in SEATS]}}}


class DocsStage:
    """`ccx way --preset` in a real git folder with a stand-in for the AI; `docs`: what each docs run does."""
    def __init__(self, tmp, *docs):
        self.p, self.cwd, self.left, self.asked = Paths(tmp / "hub"), tmp / "w", list(docs), []
        self.cwd.mkdir()
        (self.cwd / "a.py").write_text("x = 1\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "a.py"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a"]):
            subprocess.run(["git", *args], cwd=self.cwd, check=True)

    def runner(self, **req):
        stage, rid, status = req["pipeline"]["stage"], req["run_id"], "done"
        if stage == "docs":
            do = self.left.pop(0)
            if isinstance(do, Exception):
                raise do
            status = do(self.cwd)
        self.asked.append(stage)
        summary = "REVIEW: pass" if stage == "review" else "s"
        rec = {"run_id": rid, "to": "codex", "tier": "T2", "cwd": str(self.cwd), "status": status, "ok": status == "done",
               "kind": "ok", "state": "finished", "planned_first_rung": "codex:x:low", "rung_why": "", "pipeline": req["pipeline"],
               "result": {"status": status, "summary": summary, "files_changed": [], "open_questions": ["[step] a"]},
               "attempts": [{"ae_usd": 0.01, "started_at": 1, "kind": "ok"}], "session_id": f"s-{stage}", "mode": req["mode"]}
        (self.p.runs / rid).mkdir(parents=True, exist_ok=True)
        ledger.write_record(self.p.runs / rid, rec)
        return rec

    def go(self):
        return pipeline.run(self.p, PRESET, pipeline.Lineup("t", self.cwd, "claude", tuple(
            pipeline.Seat(k, m, "T2", "test", "codex", "gpt-6.1-sol", "low") for k, m in SEATS.items()), (), ()),
            "change x", runner=self.runner)

    def on(self, wid):
        return pipeline_resume.resume(self.p, PRESET, wid, yes=True, runner=self.runner)


class TestTheDocsStage(ListEnv):
    def folder(self):
        tools = patch.dict(os.environ, self.env)             # the fake ones, to be found from here
        tools.start()
        self.addCleanup(tools.stop)
        (self.work.parent / "way").mkdir()
        return self.work.parent / "way"

    def test_a_docs_stage_that_did_half_of_it_goes_on_after_its_files_were_put_back(self):
        def half(cwd):
            (cwd / "a.py").write_text("x = 9\n", encoding="utf-8")
            return "partial"

        def rest(cwd):
            (cwd / "README.md").write_text("x\n", encoding="utf-8")
            return "done"
        way = DocsStage(self.folder(), half, rest)
        out = way.go()
        assert (out["state"], out["stopped_at"]) == ("failed", "docs"), out
        (way.cwd / "a.py").write_text("x = 1\n", encoding="utf-8")
        out = way.on(out["pipeline"])
        assert (out["state"], way.asked.count("docs"), way.asked.count("build")) == ("done", 2, 1), out

    def test_a_docs_stage_that_could_not_start_starts_later(self):
        def write(cwd):
            (cwd / "README.md").write_text("x\n", encoding="utf-8")
            return "done"
        way = DocsStage(self.folder(), OSError("no space left"), write)
        out = way.go()
        assert (out["state"], out["stopped_at"]) == ("failed", "docs"), out
        out = way.on(out["pipeline"])
        assert (out["state"], way.asked.count("docs")) == ("done", 1), out


def test_a_look_at_the_intake_takes_nothing_back(tmp_path):
    p, r = Paths(tmp_path), "o/tasks"
    issue = {"number": 1, "title": "t", "body": "b", "author": {"login": "me"}, "url": "u"}
    seen, go = threading.Event(), threading.Event()

    def issues(repo, label):
        if threading.current_thread().name == "list":
            seen.set()
            assert go.wait(20)
        return [issue]
    with patch.multiple(intake, _issues=issues, _where=lambda p, t: None), \
            patch.multiple(intake.ghpriv, check_private=lambda *a: None, login=lambda: "me"):
        look = threading.Thread(target=intake.scan, args=(p, r, "ccx-task", False), name="list")
        look.start()
        assert seen.wait(20)
        assert [x["number"] for x in intake.scan(p, r, "ccx-task", True)["new"]] == [1]
        go.set()
        look.join(20)
        assert intake.pending(p) == 1
        assert intake.scan(p, r, "ccx-task", True)["new"] == []


def test_an_answer_to_the_question_before_is_none_to_the_one_asked_meanwhile(tmp_path):
    p, r = Paths(tmp_path), "o/tasks"
    me = {"author": {"login": "me"}}
    issue = {"number": 1, "title": "t", "body": "b", "url": "u", **me}
    first = [{**me, "body": f"{intake.TAG} delete tmp?"}, {**me, "body": "yes"}]

    def comments(repo, number):
        intake._note(p, r, 1, status="waiting", question="push to main?", asked="later", replies=None)     # another pull took it
        return first
    with patch.multiple(intake, _issues=lambda *a: [issue], _where=lambda p, t: None, _comments=comments), \
            patch.multiple(intake.ghpriv, check_private=lambda *a: None, login=lambda: "me"):
        intake.scan(p, r, "ccx-task", True)
        intake._note(p, r, 1, status="waiting", question="delete tmp?", asked="before", replies=None)
        out = intake.scan(p, r, "ccx-task", True)
        assert (out["answered"], [x["question"] for x in out["waiting"]]) == ([], ["push to main?"])
