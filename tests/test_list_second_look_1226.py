"""What was left of the queue's mended faults: two pieces that wait for each other over a file, one file under two names,
the same work written down twice, and a step taken over while its run is still being prepared. Fake CLIs only."""
import json
import os
import random
import subprocess
import sys

import pytest

from ccx import delegate, queue as wq, runners
from ccx.config import Paths
from ccx.ledger import write_record
from test_queue_pipeline import QEnv


@pytest.fixture
def root(tmp_path):
    (tmp_path / "p").mkdir()
    return tmp_path / "p"


def drained(root, split=(), most=60):
    """Every piece done one after another, as `ccx q run` would with a place for each; the ones named in `split` are split."""
    order = []
    for _ in range(most):
        can = wq.ready(wq.load(root))
        if not can:
            break
        for a in can:
            assert not any(wq.clash(a, b, root) for b in can if b["id"] != a["id"]), "two for one file at once"
        it = can[0]
        if it["title"] in split:
            wq.add_split(root, it, [{"title": f"{it['title']}{n}", "brief": "part", "deps": []} for n in (1, 2)])
        else:
            wq.update(root, it["id"], status="done")
            order.append(it["title"])
        wq.close_parents(root)
    left = [i["title"] for i in wq.load(root)["items"].values() if i["status"] != "done"]
    assert not left, f"nothing can start any more: {left} after {order}"
    return order


@pytest.mark.parametrize("what", [{"files": ["a.py"]}, {"uses": ["port:3000"]}])
def test_a_piece_split_in_front_of_two_others_does_not_stop_the_list(root, what):
    a = wq.add(root, "A", "A", mode="write", **what)["id"]
    wq.add(root, "B", "B", mode="write", deps=[a], **what)
    wq.add(root, "C", "C", mode="write", **what)
    assert drained(root, split=("A",)) == ["A1", "A2", "B", "C"]          # the parts stand where the piece stood


def test_parts_that_are_split_again(root):
    a = wq.add(root, "A", "A", mode="write", files=["a.py"])["id"]
    wq.add(root, "B", "B", mode="write", files=["a.py"], deps=[a])
    wq.add(root, "C", "C", mode="write", files=["a.py"])
    assert drained(root, split=("A", "A1", "C")) == ["A11", "A12", "A2", "B", "C1", "C2"]


def test_a_piece_that_waits_for_a_later_one(root):
    """No split here: the first waits for the last, and one between them has the same file."""
    for x in "XYZ":
        wq.add(root, x, x, files=["a.py"])
    wq.update(root, "q1", deps=["q3"])
    assert drained(root) == ["Z", "X", "Y"]


def test_no_list_waits_for_itself():
    """Many lists made up at random: files, ports, an order, pieces that are split."""
    rnd = random.Random(5)

    def piece(i, **more):
        return {"id": i, "title": i, "brief": i, "status": "todo", "deps": [], "parent": None, "depth": 0, **more}
    for _ in range(300):
        names = [f"q{n + 1}" for n in range(rnd.randint(3, 8))]
        items = {i: piece(i, files=rnd.sample("abc", rnd.randint(0, 2)), uses=rnd.choice([[], ["port:1"]])) for i in names}
        q, line, splits = {"items": items, "order": names, "meta": {}, "root": os.getcwd()}, rnd.sample(names, len(names)), 0
        for n, i in enumerate(line):
            items[i]["deps"] = rnd.sample(line[:n], min(n, rnd.choice([0, 0, 1, 2])))
        while can := wq.ready(q):
            it = rnd.choice(can)
            it["status"] = "done"
            if splits < 4 and rnd.random() < 0.35:
                it["status"], splits, parts = "split", splits + 1, [f"q{len(names) + n}" for n in (1, 2)]
                items |= {i: piece(i, files=it["files"], uses=it["uses"], parent=it["id"]) for i in parts}
                names += parts
            for p in reversed(names):
                if items[p]["status"] == "split" and all(k["status"] == "done" for k in items.values() if k["parent"] == p):
                    items[p]["status"] = "done"
        assert {it["status"] for it in items.values()} == {"done"}, items


def test_a_circle_in_an_old_file_ends(root):
    a, b = wq.add(root, "A", "A", files=["a"])["id"], wq.add(root, "B", "B", files=["a"])["id"]
    wq.update(root, a, deps=[b])
    wq.update(root, b, deps=[a], parent=a)
    assert set(wq.in_line(wq.load(root))) == {a, b}


@pytest.mark.parametrize("one, two, same", [
    ("src/F.py", "{root}/src/F.py", True), ("./src/../src/F.py", "{root}/src//F.py", True), ("src/F.py", "{link}/src/F.py", True),
    ("src/F.py", "{root}/src/G.py", False), ("src/F.py", "{root}/../src/F.py", False)])
def test_a_file_relative_and_absolute(root, one, two, same):
    link = root.parent / "l"
    if "{link}" in two:
        try:
            link.symlink_to(root, target_is_directory=True)
        except OSError:
            pytest.skip("no links here")
    for spelled in (two, two.replace("/", os.sep)):
        a, b = {"files": [one]}, {"files": [spelled.format(root=root, link=link)]}
        assert wq.clash(a, b, root) is wq.clash(b, a, str(root)) is same


def test_the_list_keeps_them_apart(root):
    wq.add(root, "A", "A", files=["a.py"])
    wq.add(root, "B", "B", files=[str(root / "a.py")])
    assert [i["title"] for i in wq.ready(wq.load(root))] == ["A"]


class TestTheSameWorkTwice(QEnv):
    ONE = ("add", "look at a.txt", "--mode", "read", "--to", "codex")

    def test_it_is_in_the_list_once(self):
        first, second = self.q(*self.ONE), self.q(*self.ONE, "--minutes", "9")
        self.assertEqual((second["id"], second["already_queued"]), (first["id"], True))
        self.assertIn("--again", second["why"])
        self.assertNotIn("twin", second)
        self.assertEqual(len(self.items()), 1)

    def test_who_says_so_gets_two(self):
        ids = {self.q(*self.ONE)["id"], self.q(*self.ONE, "--again")["id"], self.q(*self.ONE, "--request-id", "mine")["id"]}
        self.assertEqual(len(ids), 3)

    def test_other_work_is_added(self):
        a = self.q(*self.ONE)["id"]
        for more in (("--dep", a), ("--check", "echo ok"), ("--brief", "and b.txt"), ("--parent", a)):
            self.assertNotIn("already_queued", self.q(*self.ONE, *more), more)
        self.assertNotIn("already_queued", self.q(*self.ONE[:-1], "claude"))

    def test_done_work_may_be_asked_for_again(self):
        self.q(*self.ONE)
        self.q("run")
        self.assertNotIn("already_queued", self.q(*self.ONE))

    def test_in_a_plan(self):
        x = {"brief": "do x", "mode": "read"}
        plan = {"tasks": [{"id": "a", **x}, {"id": "b", **x}, {"id": "c", "brief": "after b", "deps": ["b"]},
                          {"id": "d", **x, "deps": ["c"]}, {"id": "e", **x, "again": True}]}
        for more in ((), ("--request-id", "p1")):
            out = self.q("add", "--plan", self.file(plan), *more)
            ids = out["ids"]
            self.assertEqual(ids["a"], ids["b"])
            self.assertEqual((len(set(ids.values())), len(out["added"]), out["already_queued"]), (4, 4, [ids["a"]]))
            self.assertEqual(self.items()[ids["c"]]["deps"], [ids["a"]])
            self.assertIn(f"b is {ids['a']}", " ".join(out["warnings"]))
            for i in self.items():
                wq.update(self.work, i, status="done")
        self.assertEqual(self.q("add", "--plan", self.file(plan), "--request-id", "p1")["added"], [])

    def test_the_whole_plan_again(self):
        plan = {"tasks": [{"brief": "do x"}, {"brief": "do y"}]}
        self.q("add", "--plan", self.file(plan))
        self.assertEqual(self.q("add", "--plan", self.file(plan))["added"], [])
        self.assertEqual(len(self.q("add", "--plan", self.file(plan), "--again")["added"]), 2)

    def file(self, plan):
        f = self.hub / "plan.json"
        f.write_text(json.dumps(plan), encoding="utf-8")
        return str(f)


def test_a_run_that_is_still_being_prepared_is_at_work(tmp_path):
    """Its record names neither its ccx process nor its AI until that one starts."""
    p = Paths(tmp_path / "hub")
    other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        by = {"pid": other.pid, "start": runners.proc_start(other.pid), "host": runners.socket.gethostname()}
        rec = {"run_id": "20261226-000000-aaaa", "state": "running", "started_by": by, "cwd": str(tmp_path), "mode": "read"}
        write_record(p.runs / rec["run_id"], rec)
        with pytest.raises(delegate.SessionBusy, match="aaaa is still working"):
            delegate.refuse_if_busy(p, rec)
        write_record(p.runs / rec["run_id"], {**rec, "started_by": {**by, "host": "elsewhere"}})
        delegate.refuse_if_busy(p, rec)
        write_record(p.runs / rec["run_id"], rec)
    finally:
        other.communicate(b"\n")
    delegate.refuse_if_busy(p, rec)
