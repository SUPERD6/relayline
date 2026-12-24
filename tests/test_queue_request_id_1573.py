"""`ccx q add --request-id KEY`: the same request asked again adds nothing twice (#1573). No agent is started."""
import json
import threading

import pytest

from ccx import queue as wq
from ccx.grant_dispatch import fingerprint
from test_queue_pipeline import QEnv


@pytest.fixture
def root(tmp_path):
    return tmp_path


def ids(root):
    return wq.load(root)["order"]


def test_the_same_request_gives_the_same_piece(root):
    first = wq.add(root, "a", "do a", to="codex", check="x", request_id="job-1")
    again = wq.add(root, "a", "do a", to="codex", check="x", request_id="job-1")
    assert again == {**wq.load(root)["items"]["q1"], "already_queued": True} and first["id"] == again["id"]
    wq.update(root, "q1", status="done", run="r1", cost_usd=1)
    assert wq.add(root, "a", "do a", to="codex", check="x", request_id="job-1")["status"] == "done"
    assert ids(root) == ["q1"]


@pytest.mark.parametrize("change", [{"to": "claude"}, {"budget_usd": 1}, {"deps": ["q1"]}, {"brief": "do b"}])
def test_the_same_id_for_other_work_is_refused(root, change):
    wq.add(root, "zero", "zero")
    wq.add(root, "a", "do a", request_id="job-1")
    with pytest.raises(ValueError, match=r"'job-1' was used for other work \(q2, 'a'\); nothing was added"):
        wq.add(root, **{"title": "a", "brief": "do a", "request_id": "job-1", **change})
    assert ids(root) == ["q1", "q2"]


def test_without_an_id_nothing_changes(root):
    for _ in range(2):
        it = wq.add(root, "a", "do a")
        assert "already_queued" not in it and "request_id" not in it
    assert ids(root) == ["q1", "q2"]


@pytest.mark.parametrize("bad", ["", "a b", "#x", "issue#12", "-x", "a/b", "x" * 65, "a\n", "键"])
def test_an_id_that_cannot_be_used(root, bad):
    with pytest.raises(ValueError, match="use 1 to 64"):
        wq.add(root, "a", "do a", request_id=bad)
    with pytest.raises(ValueError, match="use 1 to 64"):
        wq.add_plan(root, [{"brief": "x"}], request_id=bad)
    assert ids(root) == []


def test_many_at_once_add_one(root):
    got = []
    ts = [threading.Thread(target=lambda: got.append(wq.add(root, "a", "do a", request_id="k")["id"])) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got == ["q1"] * 8 and ids(root) == ["q1"]


PLAN = {"tasks": [{"id": "b", "brief": "do b", "deps": ["a"]}, {"id": "a", "brief": "do a"}, {"brief": "do c"}]}


def test_a_plan_asked_again_adds_nothing(root):
    first = wq.add_plan(root, PLAN, request_id="plan-1")
    again = wq.add_plan(root, json.loads(json.dumps(PLAN)), request_id="plan-1")
    assert "already_queued" not in first and again["ids"] == first["ids"]
    assert (again["added"], again["already_queued"]) == ([], first["added"])
    assert len(ids(root)) == 3


def test_a_plan_cut_off_half_way_is_completed(root):
    wq.add_plan(root, PLAN, request_id="plan-1")
    for f, keep in ((wq.journal(root), 2), (wq._file(root), 1)):        # ccx's own copy has a line more, on top
        # as a version that wrote piece by piece left it (#1639), or a cut-off write
        f.write_bytes(b"".join(f.read_bytes().splitlines(keepends=True)[:keep]))
    assert ids(root) == ["q1"]
    out = wq.add_plan(root, PLAN, request_id="plan-1")
    assert out["already_queued"] == ["q1"] and out["ids"] == {"b": "q2", "a": "q1"} and len(ids(root)) == 3
    assert wq.load(root)["items"]["q2"]["deps"] == ["q1"]


def test_another_plan_or_piece_with_the_id_of_a_plan_is_refused_whole(root):
    wq.add_plan(root, PLAN, request_id="plan-1")
    changed = {"tasks": [*PLAN["tasks"], {"id": "d", "brief": "do d"}]}
    for call in (lambda: wq.add_plan(root, changed, request_id="plan-1"),
                 lambda: wq.add(root, "a", "do a", request_id="plan-1")):
        with pytest.raises(ValueError, match="was used for other work"):
            call()
    assert len(ids(root)) == 3


def test_asking_again_does_not_change_what_a_batch_was_approved_for(root):
    wq.add(root, "a", "do a", request_id="k")
    before = fingerprint(wq.load(root)["items"]["q1"])
    wq.update(root, "q1", status="doing")
    wq.add(root, "a", "do a", request_id="k")
    assert fingerprint(wq.load(root)["items"]["q1"]) == before


def test_what_counts_as_the_same_piece(root):
    wq.add(root, "zero", "zero")
    wq.add(root, "a", "do a", deps=["1"], request_id="k")
    assert wq.add(root, "a", "do a", deps=["q1"], budget_usd=None, request_id="k")["id"] == "q2"
    with pytest.raises(ValueError, match="other work"):
        wq.add(root, "a", "do a", deps=["1"], parent="q1", request_id="k")


def test_two_of_the_same_plan_at_once(root):
    got = []
    ts = [threading.Thread(target=lambda: got.append(wq.add_plan(root, PLAN, request_id="p")["ids"])) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got == [got[0]] * 4 and len(ids(root)) == 3


def test_a_plan_whose_ids_look_like_queue_ids_gives_no_new_warning(root):
    plan = [{"id": "q1", "brief": "do a"}, {"id": "q2", "brief": "do b", "deps": ["q1"]}]
    first = wq.add_plan(root, plan, request_id="p")
    again = wq.add_plan(root, plan, request_id="p")
    assert "warnings" not in first and "warnings" not in again and again["ids"] == first["ids"]


class TestCommand(QEnv):
    def test_the_command_line(self):
        first = self.q("add", "look at a", "--request-id", "r1", "--check", "python -V")
        again = self.q("add", "look at a", "--request-id", "r1", "--check", "python -V")
        self.assertEqual((first["id"], again["id"], again["already_queued"]), ("q1", "q1", True))
        r = self.ccx("q", "add", "look at b", "--request-id", "r1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("was used for other work", r.stdout + r.stderr)
        f = self.work / "plan.json"
        f.write_text(json.dumps(PLAN), encoding="utf-8")
        self.assertEqual(len(self.q("add", "--plan", str(f), "--request-id", "p1")["added"]), 3)
        self.assertEqual(self.q("add", "--plan", str(f), "--request-id", "p1")["added"], [])
        self.assertEqual(len(self.items()), 4)
