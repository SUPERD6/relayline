"""A parent waits for its parts, so a part cannot also wait for its parent (#2152)."""
from copy import deepcopy

import pytest
from test_queue_pipeline import QEnv

from ccx import queue as wq


@pytest.mark.parametrize("parent, deps", [("q1", ["q1"]), ("q3", ["q4", "q1"]), ("3", ["1"])])
def test_refuse_an_ancestor_before_changing_the_queue(parent, deps):
    q = {"items": {}}
    wq.new_item(q, "top", "top")
    wq.new_item(q, "middle", "middle", parent="q1")
    wq.new_item(q, "bottom", "bottom", parent="q2")
    wq.new_item(q, "other", "other")
    before = deepcopy(q)
    with pytest.raises(ValueError, match="q1"):
        wq.new_item(q, "child", "child", parent=parent, deps=deps)
    assert q == before


def test_sibling_dependency_and_retry(tmp_path):
    wq.add(tmp_path, "top", "top")
    wq.add(tmp_path, "first", "first", parent="q1")
    second = wq.add(tmp_path, "second", "second", parent="1", deps=["2"], request_id="part")
    assert (second["parent"], second["depth"], second["deps"]) == ("q1", 1, ["q2"])
    again = wq.add(tmp_path, "second", "second", parent="q1", deps=["q2"], request_id="part")
    assert again["already_queued"] and again["id"] == second["id"]
    assert wq.load(tmp_path)["order"] == ["q1", "q2", "q3"]


def test_an_old_parent_loop_ends_the_search():
    q = {"items": {}}
    wq.new_item(q, "a", "a")
    wq.new_item(q, "b", "b", parent="q1")
    q["items"]["q1"]["parent"] = "q2"
    wq.new_item(q, "other", "other")
    assert wq.new_item(q, "part", "part", parent="q2", deps=["q3"])["id"] == "q4"


@pytest.mark.parametrize("parent, where", [("q1", "items"), ("1", "items"), ("1", "taken")])
def test_retry_of_an_old_request_returns_the_existing_piece(parent, where):
    q = {"items": {}, "taken": {}}
    wq.new_item(q, "top", "top")
    # Before #2152 even an invalid request could have been recorded, with the parent as typed.
    q[where]["q2"] = {"id": "q2", "title": "x", "brief": "x", "parent": parent, "depth": 1 if parent == "q1" else 0,
                      "deps": ["q1"], "request_id": "old",
                      "request_digest": wq.request_digest(["x", "x", ["q1"], parent, {}])}
    again = wq.new_item(q, "x", "x", parent=parent, deps=["1"], request_id="old")
    assert again["already_queued"] and again["id"] == "q2"
    assert bool(again.get("to_confirm")) == (where == "taken")
    assert list(q["items"]) == ["q1", "q2"]


def test_a_short_parent_in_an_old_row_still_counts():
    q = {"items": {}}
    wq.new_item(q, "top", "top")
    wq.new_item(q, "middle", "middle")
    q["items"]["q2"]["parent"] = "1"
    with pytest.raises(ValueError, match="q1"):
        wq.new_item(q, "child", "child", parent="q2", deps=["q1"])


class TestCommand(QEnv):
    def test_repeat_an_old_piece_without_a_request_id(self):
        self.q("add", "top")
        # An older q add --parent 1 wrote the number literally, with depth zero.
        wq.put(self.work, lambda q: [{"ev": "add", "id": "q2", "title": "child", "brief": "child",
                                     "parent": "1", "depth": 0, "deps": []}])
        files = (wq._file(self.work), wq.journal(self.work))
        before = [f.read_bytes() for f in files]
        for parent in ("1", "q1"):
            same = self.q("add", "child", "--parent", parent)
            self.assertEqual((same["id"], same.get("already_queued")), ("q2", True))
            self.assertEqual((same["parent"], same["depth"]), ("1", 0))
            self.assertEqual([f.read_bytes() for f in files], before)
        extra = self.q("add", "child", "--parent", "1", "--again")
        self.assertEqual((extra["id"], extra["parent"], extra["depth"]), ("q3", "q1", 1))
        self.assertEqual(wq.load(self.work)["order"], ["q1", "q2", "q3"])

    def test_refused_add_writes_neither_copy(self):
        self.q("add", "top")
        self.q("add", "middle", "--parent", "q1")
        files = (wq._file(self.work), wq.journal(self.work))
        before = [f.read_bytes() for f in files]
        for parent, dep, ancestor in [("q2", "q2", "q2"), ("2", "1", "q1")]:
            r = self.ccx("q", "add", "child", "--parent", parent, "--dep", dep)
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn(ancestor, r.stdout + r.stderr)
            self.assertEqual([f.read_bytes() for f in files], before)
