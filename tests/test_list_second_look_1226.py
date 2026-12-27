"""What was left of the queue's mended faults: two pieces that wait for each other over a file, one file under two names,
the same work written down twice, and a step taken over while its run is still being prepared. Fake CLIs only."""
import json
import os
import random
import subprocess
import sys
import time
from contextlib import ExitStack
from unittest.mock import patch

import pytest

from ccx import cli, delegate, queue as wq, runners, same_task
from ccx.commands import delegation
from ccx.config import Paths, paths
from ccx.ledger import write_record
from test_queue_budget_held_1571 import Loops
from test_queue_pipeline import QEnv
from test_same_job import CHECKPOINT
from test_same_task_1588 import Busy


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


def test_a_name_no_file_can_have(root):
    assert not wq.clash({"files": ["a\0b"]}, {"files": ["a"]}, root)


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

    def test_one_that_was_stopped_is_not_in_the_way(self):
        wq.update(self.work, self.q(*self.ONE)["id"], status="blocked", why=wq.STOPPED)
        self.assertNotIn("already_queued", self.q(*self.ONE))

    def test_what_waits_for_a_confirmation_takes_no_piece_in(self):
        """It may be refused later: then the person's own piece would be gone with it. Nor does a broken line there stop anything."""
        mine = {"title": self.ONE[1], "brief": self.ONE[1], "mode": "read", "to": "codex"}
        for more in ({"deps": []}, {"deps": 7}, {"deps": [1, "q1"]}):
            with patch.object(wq, "load", lambda root, load=wq.load, **kw: {**load(root, **kw), "taken": {
                    "q9": {"ev": "add", "id": "q9", "parent": None, "depth": 0, **mine, **more}}}):
                self.assertNotIn("already_queued", wq.add(self.work, once=True, **mine))
            wq.update(self.work, max(self.items()), status="done")

    def test_a_plan_that_tells_them_apart_by_what_the_queue_drops(self):
        x = {"brief": "review x", "mode": "read"}
        out = self.q("add", "--plan", self.file({"tasks": [{**x, "model": "a"}, {**x, "model": "b"}]}))
        self.assertEqual(len(out["added"]), 2)

        again = self.q("add", "--plan", self.file({"tasks": [{**x, "model": "a"}, {**x, "model": "b"}]}))
        self.assertEqual((again["added"], sorted(again["already_queued"])), ([], sorted(out["added"])))
        y = {"brief": "review y", "mode": "read"}
        plan = self.file({"tasks": [{**y, "model": "a"}, {**y, "model": "a"}, {**y, "model": "b"}]})
        self.assertEqual(len(self.q("add", "--plan", plan)["added"]), 2)
        self.assertEqual(self.q("add", "--plan", plan)["added"], [])

    def test_a_part_named_twice_is_one_part(self):
        whole = wq.add(self.work, "all", "all", mode="read", budget_usd=1.0)
        same = {"title": "a", "brief": "do a", "deps": []}
        ids = wq.add_split(self.work, whole, [same, {**same}, {"title": "b", "brief": "do b", "deps": [1]}])
        items = self.items()
        self.assertEqual((ids[0], len(set(ids)), len(items)), (ids[1], 2, 3))
        self.assertEqual((items[ids[2]]["deps"], items[ids[0]]["budget_usd"]), ([ids[0]], 0.5))
        whole = wq.add(self.work, "more", "more", mode="read", budget_usd=1.2)
        ids = wq.add_split(self.work, whole, [{**same, "deps": [1]}, {"title": "b", "brief": "do b", "deps": []}, {**same, "deps": [1]}])
        self.assertEqual({i: self.items()[i]["budget_usd"] for i in ids}, {i: 0.4 for i in ids})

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


class TestWritersTakeTurnsInLanes(Loops):
    def test_without_a_yes_and_without_a_budget(self):
        """The three have nothing in common but the folder, which is not in git: no copy for any of them."""
        ids = [wq.add(self.root, "t", str(n), mode="write", to=to)["id"] for n, to in ((1, "codex"), (2, "claude"), (3, "codex"))]
        for how in ("waves", "refill"):
            self.peak = 0
            self.run_queue(how)
            self.assertEqual((self.peak, len(self.started)), (1, 3), how)
            self.started.clear()
            for i in ids:
                wq.update(self.root, i, status="todo")

    def test_readers_with_a_check_go_beside_a_writer_as_before(self):
        self.together = range(1, 3)
        wq.add(self.root, "t", "1", mode="write")
        wq.add(self.root, "t", "2", mode="read", check="echo ok")
        self.run_queue()
        self.assertEqual(self.peak, 2)


class TestAStepThatIsBeingPrepared(Busy):
    def test_while_its_copy_is_made(self):
        """No record of it yet, and an earlier run of the step was cut off: that one is not begun anew beside it."""
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        more = ["--from", "claude", "--to", "codex", "--minutes", "60", "--review", "off", "--task", task, "--step", "1"]
        self.go_file.touch()
        r = self.ccx("run", *more, "--mode", "read", "look at a.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        f = next((self.hub / "ccx" / "runs").glob("*/run.json"))
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "kind": "interrupted"}), encoding="utf-8")
        seen = len(list(self.top.glob("seen-*")))
        with delegation.step_held(paths(), task, 1, self.work, "20261226-000000-aaaa"):        # what `ccx run --task` does first
            r = self.ccx("task", "resume", task)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"step 1 of {task} right now, run 20261226-000000-aaaa", r.stdout + r.stderr)
        self.assertEqual(len(list(self.top.glob("seen-*"))), seen)

    def cut_off(self):
        """A task whose first step was begun and cut off, and what `ccx run` was given for it."""
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        more = ["--from", "claude", "--to", "codex", "--minutes", "60", "--review", "off", "--mode", "read", "--task", task, "--step", "1"]
        self.go_file.touch()
        self.assertEqual(self.ccx("run", *more, "look at a.py").returncode, 0)
        f = next((self.hub / "ccx" / "runs").glob("*/run.json"))
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "kind": "interrupted"}), encoding="utf-8")
        self.go_file.unlink()
        for f in self.top.glob("seen-*"):
            f.unlink()
        return task, more

    def test_nothing_starts_beside_the_one_who_goes_on_with_it(self):
        """The other way round: that one does the whole step, so a run of it is no other part."""
        task, more = self.cut_off()
        at_work = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "task", "resume", task], cwd=self.work, env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.started.append(at_work)
        self.working()
        for how in ([], ["--bg"]):
            r = self.ccx("run", *more, *how, "look at a.py")
            out = json.loads(r.stdout)
            self.assertIs(out["delegated"], False, out)
            self.assertIn("--again", out["again"])
            self.assertTrue((self.hub / "ccx" / "runs" / out["same_task"] / "run.json").exists())
        plan = self.top / "plan.json"
        one = {"brief": "look at b.py", "mode": "read", "to": "codex", "task": task, "step": 1, "review": "off", "minutes": 60}
        plan.write_text(json.dumps({"tasks": [one]}), encoding="utf-8")
        self.assertIn("same_task", json.loads(self.ccx("batch", str(plan), "--from", "claude").stdout)["results"][0])
        first = next(d.name for d in (self.hub / "ccx" / "runs").iterdir() if d.name != out["same_task"] and (d / "run.json").exists())
        for how in ([], ["--bg"]):
            r = self.ccx("resume", first, *how, "go on")
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(len(list(self.top.glob("seen-*"))), 1)
        with patch.dict(os.environ, {**self.env, "CCX_PARENT_RUN": out["same_task"]}), delegation.step_held(paths(), task, 1, self.work, "r2"):
            pass                                                     # what its own sub-agent gives out is part of it
        with patch.dict(os.environ, {**self.env, "CCX_PARENT_RUN": first}), self.assertRaises(same_task.Going):
            with delegation.step_held(paths(), task, 1, self.work, "r2"):
                pass
        self.go_file.touch()
        r = self.ccx("run", *more, "--again", "look at a.py")
        self.assertEqual((r.returncode, len(list(self.top.glob("seen-*")))), (0, 2), r.stdout + r.stderr)
        self.assertEqual(at_work.wait(timeout=60), 0)
        self.assertEqual([d.name for d in (self.hub / "ccx" / "runs").iterdir() if not any(d.iterdir())], [])

    def test_no_agent_session_yet_and_gone_on_with_by_either_command(self):
        """Then no session is taken that would keep the two apart."""
        task, _ = self.cut_off()
        f = next((self.hub / "ccx" / "runs").glob("*/run.json"))
        with patch.dict(os.environ, self.env), same_task.hold(paths(), delegation._step_key(task, 1, self.work)) as note:
            note("r2")
            r = self.ccx("resume", f.parent.name, "go on")
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn("`ccx show r2 --wait`", r.stdout + r.stderr)
            for how in ([], ["--bg"]):
                r = self.ccx("run", "--after", f.parent.name, "--from", "claude", *how, "go on")
                self.assertEqual(json.loads(r.stdout).get("same_task"), "r2", r.stdout + r.stderr)
        self.assertEqual([d.name for d in f.parent.parent.iterdir() if not any(d.iterdir())], [])
        self.assertEqual(list(self.top.glob("seen-*")), [])

    def test_one_that_has_begun_is_not_pushed_out_by_who_asks_to_go_on(self):
        """Who only looks lets go of the step at once, also when the run has not said its name yet: else both are turned away."""
        task, more = self.cut_off()
        with patch.dict(os.environ, self.env), same_task.hold(paths(), delegation._step_key(task, 1, self.work, 1)):
            asks = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "task", "resume", task], cwd=self.work, env=self.env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.started.append(asks)
            with patch.object(same_task, "WAIT_S", 0.7):                  # less than a run waits, more than a look takes
                while asks.poll() is None:
                    with same_task.hold(paths(), delegation._step_key(task, 1, self.work)):
                        pass
                    time.sleep(0.02)
        self.assertNotEqual(asks.returncode, 0)

    def test_a_resumed_run_of_it_says_which_run_it_is(self):
        task, _ = self.cut_off()
        first = next((self.hub / "ccx" / "runs").glob("*/run.json")).parent.name
        at_work = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "resume", first, "go on"], cwd=self.work, env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.started.append(at_work)
        self.working()
        r = self.ccx("task", "resume", task)
        run = next(d.name for d in (self.hub / "ccx" / "runs").iterdir() if d.name != first and (d / "run.json").exists())
        self.assertIn(f"right now, run {run}", r.stdout + r.stderr)
        self.go_file.touch()
        self.assertEqual(at_work.wait(timeout=60), 0)

    def test_the_second_of_two_parts_is_seen_when_the_first_has_ended(self):
        task, _ = self.cut_off()
        self.go_file.touch()
        with patch.dict(os.environ, self.env), ExitStack() as one, same_task.hold(paths(), delegation._step_key(task, 1, self.work, 1)) as note:
            note("r1")
            one.enter_context(delegation.step_held(paths(), task, 1, self.work, "r2"))
            r = self.ccx("task", "resume", task)
            self.assertIn("right now, run r1", r.stdout + r.stderr)
        with patch.dict(os.environ, self.env), same_task.hold(paths(), delegation._step_key(task, 1, self.work, 2)) as note:
            note("r2")                                               # the first one is over
            r = self.ccx("task", "resume", task)
        self.assertIn("right now, run r2", r.stdout + r.stderr)
        self.assertEqual(list(self.top.glob("seen-*")), [])

    def test_from_a_folder_of_the_project_and_inside_a_run(self):
        task, _ = self.cut_off()
        (self.work / "sub").mkdir()
        self.go_file.touch()
        for where, more in ((self.work / "sub", {}), (self.work, {"CCX_PARENT_RUN": "r1"})):
            with patch.dict(os.environ, {**self.env, **more}), delegation.step_held(paths(), task, 1, where, "r2"):
                r = self.ccx("task", "resume", task)
            self.assertIn("right now, run r2", r.stdout + r.stderr)
        self.assertEqual(list(self.top.glob("seen-*")), [])

    def test_a_run_of_it_holds_it(self):
        with patch.object(delegation, "step_held", side_effect=RuntimeError("asked")) as asked, patch.dict(os.environ, self.env):
            for args in (["run", "--from", "claude", "--to", "codex", "--mode", "read", "--task", "t", "--step", "2", "look"],):
                with self.assertRaisesRegex(RuntimeError, "asked"):
                    args = cli.build_parser().parse_args(args)
                    args.fn(args)
            self.assertEqual(asked.call_args.args[1:3], ("t", 2))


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
