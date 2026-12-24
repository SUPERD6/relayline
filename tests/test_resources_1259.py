"""#1259 (experimental): pieces that name the same port, database or file do not run at the same time, in one queue,
in another project folder or in one `ccx batch`; the one that waits is told who it waits for, and goes on by itself.

Units run in this process with a throwaway hub and fake runs; the end-to-end ones use the fake CLIs. A "run in
another folder" is a claim file written by hand with another session id and the process number of a real helper
process this test started (and ends itself): ccx never ends it. No test waits a fixed time: the pause between two
looks is replaced by a function that ends the holder, so a wait that never ends fails by raising."""
import argparse
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import Env  # noqa: E402

from ccx import queue as wq, resources  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import Paths, load_config  # noqa: E402
from ccx.runners import proc_start  # noqa: E402

from test_queue_pipeline import QEnv  # noqa: E402


class Holder(Env):
    """A hub, a project folder, and a way to make 'a run in another folder' that holds some resources."""

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.other = Path(self.tmp.name) / "other-project"
        self.other.mkdir()
        self.procs = []

    def tearDown(self):
        for h in self.procs:
            if h.poll() is None:
                h.terminate()
            h.wait(timeout=30)
        super().tearDown()

    def helper(self) -> subprocess.Popen:
        """A process that only sleeps: the stand-in for another folder's ccx. This test started it and ends it."""
        h = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        self.procs.append(h)
        return h

    def claim(self, item="q1", uses=("port:3000",), pid=None, run=None, ts=None, host=None, root=None,
              state="active", key=None):
        pid = pid or self.helper().pid
        key = key or f"{item}-{uuid.uuid4().hex[:6]}"
        c = {"key": key, "session": "another-process", "pid": pid, "start": proc_start(pid),
             "host": host or socket.gethostname(), "root": str(root or self.other), "item": item,
             "uses": resources.keys(list(uses), root or self.other), "ts": ts or time.time() - 10, "run": run,
             "state": state}
        f = resources._dir(self.p) / f"{key}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(c), encoding="utf-8")
        return f

    def run_record(self, run_id, state, ccx_pid=None):
        d = self.hub / "ccx" / "runs" / run_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps({"run_id": run_id, "state": state, "ccx_pid": ccx_pid or os.getpid(),
                                                "host": socket.gethostname()}), encoding="utf-8")


class TestNames(Holder):
    def test_one_thing_one_name(self):
        base = self.work
        (base / "data").mkdir()
        same = [["port:3000", " PORT: 03000 ", "Port:3000"],
                ["db:App_Test", "db:app_test", "DB: app_test "],
                ["db:data/t.db", "db:./data/t.db", f"db:{base / 'data' / 't.db'}", "db:data//t.db"],
                ["file:src/a.py", "file:./src/a.py", f"file:{base / 'src' / 'a.py'}", "file:src\\a.py"]]
        for group in same:
            with self.subTest(group=group):
                if "\\" in group[-1] and os.name != "nt":
                    group = group[:-1]           # a backslash is a name's character outside Windows
                self.assertEqual(len({resources.norm(x, base) for x in group}), 1, group)
        self.assertNotEqual(resources.norm("port:3000", base), resources.norm("port:3001", base))
        self.assertNotEqual(resources.norm("db:a", base), resources.norm("file:a", base))
        self.assertNotEqual(resources.norm("file:a.py", base), resources.norm("file:b.py", base))

    def test_windows_spellings(self):
        if os.name != "nt":
            self.skipTest("drive letters and case folding are Windows spellings")
        self.assertEqual(resources.norm(r"file:C:\Proj\Src\A.py", self.work), resources.norm("file:c:/proj/src/a.py", self.work))
        self.assertEqual(resources.norm(r"db:C:\Proj\T.DB", self.work), resources.norm("db:c:/proj/t.db", self.work))

    def test_what_is_not_recognised_is_refused_with_how_to_write_it(self):
        for bad in ("dir:out/", "3000", "port:", "port:abc", "port:70000", "db:", "C:\\x", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                resources.norm(bad, self.work)
            self.assertIn("port:3000", str(cm.exception))
            self.assertIn("db:", str(cm.exception))
            self.assertIn("file:", str(cm.exception))


class TestInOneQueue(Holder):
    def q(self, *specs):
        root = self.work
        for i, (uses, files) in enumerate(specs):
            wq.add(root, f"t{i}", f"look at {i}", uses=uses, files=files, mode="read", to="codex")
        return wq.load(root)

    def test_same_port_different_files_do_not_run_together(self):
        q = self.q((["port:3000"], ["a.py"]), (["PORT:03000"], ["b.py"]), (["port:3001"], ["c.py"]))
        a, b, c = q["order"]
        self.assertEqual(wq.held_by(q, q["items"][b]), [a])        # b waits for a: both name port 3000
        self.assertEqual(wq.held_by(q, q["items"][c]), [])
        self.assertEqual([x["id"] for x in wq.ready(q)], [a, c])   # first in the queue goes first
        wq.update(self.work, a, status="doing")
        q = wq.load(self.work)
        self.assertEqual(wq.held_by(q, q["items"][b]), [a])        # still while it runs
        wq.update(self.work, a, status="done")
        q = wq.load(self.work)
        self.assertEqual(wq.held_by(q, q["items"][b]), [])         # its finished work is no reason to wait
        self.assertIn(b, [x["id"] for x in wq.ready(q)])

    def test_the_same_database_written_two_ways_is_one_database(self):
        q = self.q((["db:data/t.db"], None), ([f"db:{self.work / 'data' / 't.db'}"], None))
        a, b = q["order"]
        self.assertEqual(wq.held_by(q, q["items"][b]), [a])

    def test_a_failed_or_blocked_piece_holds_nothing(self):
        for st in ("failed", "blocked", "done", "dep_blocked"):
            wq.journal(self.work).unlink(missing_ok=True)         # ccx's own copy, then the project's file
            wq._file(self.work).unlink(missing_ok=True)
            q = self.q((["port:3000"], None), (["port:3000"], None))
            a, b = q["order"]
            wq.update(self.work, a, status=st)
            q = wq.load(self.work)
            self.assertEqual(wq.held_by(q, q["items"][b]), [], st)

    def test_pieces_without_uses_are_held_as_before(self):
        q = self.q((None, ["x.py"]), (None, ["x.py"]), (None, None), (["port:1"], None))
        a, b, c, d = q["order"]
        self.assertEqual(wq.held_by(q, q["items"][b]), [a])        # the old rule: a common file
        self.assertEqual(wq.held_by(q, q["items"][c]), [])
        self.assertEqual(wq.held_by(q, q["items"][d]), [])         # nothing in common

    def test_a_plan_keeps_uses_and_refuses_a_bad_one_before_adding_anything(self):
        out = wq.add_plan(self.work, {"pieces": [{"id": "a", "title": "A", "uses": ["port:3000", "db:x"]},
                                                  {"id": "b", "title": "B", "uses": "port:3000"}]})
        items = wq.load(self.work)["items"]
        self.assertEqual(items[out["added"][0]]["uses"], ["port:3000", "db:x"])
        self.assertEqual(items[out["added"][1]]["uses"], ["port:3000"])
        n = len(items)
        with self.assertRaises(ValueError) as cm:
            wq.add_plan(self.work, {"pieces": [{"id": "c", "title": "C"}, {"id": "d", "title": "D", "uses": ["dir:out"]}]})
        self.assertIn("plan task d", str(cm.exception))
        self.assertIn("port:3000", str(cm.exception))
        self.assertEqual(len(wq.load(self.work)["items"]), n)      # nothing was added

    def test_an_old_queue_file_without_the_new_fields_loads_and_is_ready(self):
        f = wq._file(self.work)
        f.parent.mkdir(parents=True)
        f.write_text('{"ev": "add", "id": "q1", "title": "t", "brief": "b", "deps": [], "parent": null, "depth": 0, '
                     '"files": ["a.py"], "ts": 1}\n{"ev": "add", "id": "q2", "title": "u", "brief": "b", "deps": [], '
                     '"parent": null, "depth": 0, "ts": 2}\n', encoding="utf-8")
        q = wq.load(self.work)
        self.assertEqual([x["id"] for x in wq.ready(q)], ["q1", "q2"])
        self.assertEqual(resources.item_keys(q["items"]["q1"], self.work), ([], None))


class TestAcrossFolders(Holder):
    def test_same_port_in_another_folder_holds_and_names_who(self):
        self.claim("q1", ["port:3000"])
        got = resources.acquire(self.p, self.work, "q7", resources.keys(["port:3000"], self.work))
        self.assertIsNone(got["key"])
        [h] = got["holders"]
        self.assertEqual((h["item"], h["project"], h["resources"]), ("q1", str(self.other), ["port:3000"]))
        self.assertEqual(got["unknown"], [])
        mine = [json.loads(f.read_text(encoding="utf-8")) for f in resources._dir(self.p).glob("*.json")
                if json.loads(f.read_text(encoding="utf-8"))["session"] == resources.SESSION]
        self.assertEqual([(c["item"], c["state"]) for c in mine], [("q7", "waiting")])    # a place in the line, no claim
        self.assertIn("q1", resources.who(h))
        self.assertIn(str(self.other), resources.who(h))

    def test_another_port_or_database_is_free_and_the_claim_is_kept_until_released(self):
        self.claim("q1", ["port:3000", "db:app"])
        got = resources.acquire(self.p, self.work, "q7", resources.keys(["port:3001", "db:other"], self.work))
        self.assertEqual((got["holders"], got["unknown"]), ([], []))
        self.assertTrue((resources._dir(self.p) / f"{got['key']}.json").exists())
        resources.release(self.p, got["key"])
        self.assertFalse((resources._dir(self.p) / f"{got['key']}.json").exists())

    def test_a_crashed_claim_for_something_else_costs_no_reading_of_run_records(self):
        """#1267 round 4: only the claims that name what is asked for are looked into; a leftover for another port
        must not make every later look slower."""
        helper = self.helper()
        self.run_record("20260101-000000-aaaa", "finished", ccx_pid=helper.pid)
        f = self.claim("q1", ["port:5432"], pid=helper.pid, run="20260101-000000-aaaa")
        helper.kill()
        helper.wait(timeout=30)
        with mock.patch.object(resources, "_chain", side_effect=AssertionError("read run records for nothing")):
            got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertIsNotNone(got["key"])
        self.assertTrue(f.exists())                                   # young: left alone

    def test_an_old_leftover_whose_process_is_certainly_gone_is_cleared_whatever_it_names(self):
        helper = self.helper()
        old = self.claim("q1", ["port:5432"], pid=helper.pid)
        young = self.claim("q2", ["port:5433"], pid=helper.pid)
        helper.kill()
        helper.wait(timeout=30)
        day = time.time() - 2 * 86400
        os.utime(old, (day, day))
        resources.holders(self.p, ["port:3000"])
        self.assertEqual((old.exists(), young.exists()), (False, True))

    def test_a_gone_process_whose_run_records_cannot_be_read_is_cleared_after_a_week(self):
        helper = self.helper()
        self.run_record("run-x", "running", ccx_pid=helper.pid)
        (self.hub / "ccx" / "runs" / "run-x" / "run.json").write_text("{torn", encoding="utf-8")
        f = self.claim("q1", ["port:3000"], pid=helper.pid, run="run-x")
        helper.kill()
        helper.wait(timeout=30)
        self.assertEqual(len(resources.holders(self.p, ["port:3000"])["unknown"]), 1)
        self.assertTrue(f.exists())                                   # a day old is not enough to be sure
        week = time.time() - 8 * 86400
        os.utime(f, (week, week))
        resources.holders(self.p, ["port:3000"])
        self.assertFalse(f.exists())

    def test_a_going_claim_holds_whatever_its_time(self):
        self.claim("q1", ["port:3000"], ts=time.time() + 3600)       # the lock orders the asking: it is going, so it holds
        got = resources.acquire(self.p, self.work, "q7", resources.keys(["port:3000"], self.work))
        self.assertIsNone(got["key"])
        self.assertEqual([h["item"] for h in got["holders"]], ["q1"])

    def test_the_piece_still_going_holds_after_its_run_is_written_finished(self):
        """#1267 P1: a review's fix round (or a retry, a resume) comes after the first run is `finished`; the piece's
        ccx process is still there, so the port stays held."""
        wanted = ["port:3000"]
        self.run_record("run-first", "finished")
        self.claim("q1", wanted, run="run-first")                    # its process is alive
        self.assertEqual([h["item"] for h in resources.holders(self.p, wanted)["holders"]], ["q1"])

    def test_with_the_process_gone_a_later_run_on_the_run_still_holds(self):
        wanted = ["port:3000"]
        helper = self.helper()
        self.run_record("20260101-000000-aaaa", "finished", ccx_pid=helper.pid)
        self.claim("q1", wanted, pid=helper.pid, run="20260101-000000-aaaa")
        helper.kill()
        helper.wait(timeout=30)                                      # the ccx that made the claim is gone
        d = self.hub / "ccx" / "runs" / "20260101-000001-bbbb"
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({"run_id": d.name, "state": "running", "ccx_pid": os.getpid(),
                                                "host": socket.gethostname(), "review_of": "20260101-000000-aaaa"}),
                                    encoding="utf-8")                # its fix round, under a ccx that is alive
        self.assertEqual([h["item"] for h in resources.holders(self.p, wanted)["holders"]], ["q1"])

    def test_an_ended_stopped_or_killed_holder_holds_nothing(self):
        wanted = ["port:3000"]
        by_file = self.claim("q1", wanted)                           # it ended: its claim is gone
        by_file.unlink()
        self.assertEqual(resources.holders(self.p, wanted), {"holders": [], "unknown": []})
        for state in ("failed", "stopped", "interrupted"):
            with self.subTest(state=state):
                helper = self.helper()
                self.run_record(f"run-{state}", state, ccx_pid=helper.pid)
                self.claim(f"q-{state}", wanted, pid=helper.pid, run=f"run-{state}")
                helper.kill()                                        # its ccx is gone, its run was left so
                helper.wait(timeout=30)
                self.assertEqual(resources.holders(self.p, wanted)["holders"], [])
        dead = self.helper()
        f = self.claim("q-killed", ["port:4000"], pid=dead.pid)
        self.assertEqual(len(resources.holders(self.p, ["port:4000"])["holders"]), 1)
        dead.kill()                                                  # the helper this test started, by its own handle
        dead.wait(timeout=30)
        self.assertEqual(resources.holders(self.p, ["port:4000"])["holders"], [])
        self.assertFalse(f.exists())                                 # certainly over: removed when found

    def test_what_cannot_be_told_is_said_and_never_blocks(self):
        wanted = ["port:3000"]
        (resources._dir(self.p)).mkdir(parents=True, exist_ok=True)
        (resources._dir(self.p) / "broken.json").write_text("{not json", encoding="utf-8")
        self.claim("q-far", wanted, host="some-other-machine")
        helper = self.helper()
        self.run_record("run-x", "running", ccx_pid=helper.pid)
        (self.hub / "ccx" / "runs" / "run-x" / "run.json").write_text("{torn", encoding="utf-8")
        self.claim("q-torn", wanted, pid=helper.pid, run="run-x")
        helper.kill()
        helper.wait(timeout=30)                                      # so the run records are what is asked
        got = resources.holders(self.p, wanted)
        self.assertEqual(got["holders"], [])
        text = " | ".join(got["unknown"])
        self.assertIn("broken.json", text)
        self.assertIn("another machine", text)
        self.assertIn("run-x", text)
        self.assertEqual(len(got["unknown"]), 3)
        got = resources.acquire(self.p, self.work, "q9", wanted)      # and a piece goes on, with its claim
        self.assertIsNotNone(got["key"])
        self.assertEqual(len(got["unknown"]), 3)

    def test_a_process_whose_start_cannot_be_read_is_unknown_and_names_the_file(self):
        f = self.claim("q1", ["port:3000"])
        with mock.patch.object(resources, "proc_start", return_value=None):
            got = resources.holders(self.p, ["port:3000"])
        self.assertEqual(got["holders"], [])
        [why] = got["unknown"]
        self.assertIn(str(f), why)
        self.assertIn("delete the file", why)

    def test_nothing_is_ended_and_the_holder_is_untouched(self):
        h = self.helper()
        self.claim("q1", ["port:3000"], pid=h.pid)

        def only_asking(pid, sig):                         # signal 0 asks whether a process is there; anything else ends it
            if sig != 0:
                raise AssertionError("ccx ended a process")

        with mock.patch("os.kill", side_effect=only_asking), \
                mock.patch("subprocess.Popen.kill", side_effect=AssertionError("kill")), \
                mock.patch("subprocess.Popen.terminate", side_effect=AssertionError("terminate")):
            got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertEqual(len(got["holders"]), 1)
        self.assertIsNone(h.poll())


class TestTakingTurns(Holder):
    def test_two_folders_asking_at_once_one_goes(self):
        """#1267 P2: reading everyone, deciding and writing one's own is one step under a lock."""
        wanted, seen = ["port:3000"], []
        real = resources.holders

        def spy(*a, **k):
            try:                                   # while ccx reads everyone's claims, can anyone else take the lock?
                f = resources.oslock.take(resources._dir(self.p) / ".lock", 0.0, RuntimeError)
            except RuntimeError:
                seen.append("held")
            else:
                resources.oslock.let_go(f)
                seen.append("free")
            return real(*a, **k)

        with mock.patch.object(resources, "holders", spy):
            got = resources.acquire(self.p, self.work, "q1", wanted)
        self.assertEqual(seen, ["held"])
        self.assertIsNotNone(got["key"])
        f = resources.oslock.take(resources._dir(self.p) / ".lock", 0.0, RuntimeError)   # and it is let go afterwards
        resources.oslock.let_go(f)

    def test_when_the_lock_cannot_be_had_it_is_said_and_there_is_no_promise(self):
        with mock.patch.object(resources.oslock, "take", side_effect=resources.oslock.Unlockable("no locks here")):
            got = resources.acquire(self.p, self.work, "q1", ["port:3000"])
        self.assertIsNotNone(got["key"])                              # not stalled
        [why] = got["unknown"]
        self.assertIn("no locks here", why)
        self.assertIn("cannot promise", why)

    def test_a_lock_kept_by_another_process_is_said_after_a_short_wait(self):
        with mock.patch.object(resources, "LOCK_WAIT", 0.0):
            f = resources.oslock.take(resources._dir(self.p) / ".lock", 0.0, RuntimeError)
            try:
                code = ("import sys; sys.path.insert(0, %r); from pathlib import Path; from ccx import resources; "
                        "from ccx.config import Paths; resources.LOCK_WAIT = 0.0; "
                        "g = resources.acquire(Paths(Path(%r)), Path(%r), 'q2', ['port:3000']); "
                        "print(g['unknown'])" % (str(Path(__file__).resolve().parent.parent), str(self.hub), str(self.other)))
                r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env)
            finally:
                resources.oslock.let_go(f)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("could not be locked", r.stdout)


class TestLine(Holder):
    def test_a_waiting_piece_keeps_its_place_and_a_later_one_cannot_pass_it(self):
        """#1267 P3: B asked first, C asked later; when the holder ends B goes, C does not slip in front."""
        wanted = ["port:3000"]
        f = self.claim("q1", wanted)
        with mock.patch.object(resources, "SESSION", "b-process"):
            b1 = resources.acquire(self.p, self.work, "qB", wanted)
        self.assertIsNone(b1["key"])
        first = next(json.loads(x.read_text(encoding="utf-8"))["ts"] for x in resources._dir(self.p).glob("*.json")
                     if json.loads(x.read_text(encoding="utf-8")).get("item") == "qB")
        with mock.patch.object(resources, "SESSION", "c-process"):
            c1 = resources.acquire(self.p, self.other, "qC", wanted)
        self.assertEqual(c1["key"], None)
        self.assertEqual({h["item"] for h in c1["holders"]}, {"q1", "qB"})        # C waits behind B too
        f.unlink()                                                   # the holder ends
        with mock.patch.object(resources, "SESSION", "c-process"):
            c2 = resources.acquire(self.p, self.other, "qC", wanted)
        self.assertEqual([h["item"] for h in c2["holders"]], ["qB"])             # still B first
        with mock.patch.object(resources, "SESSION", "b-process"):
            b2 = resources.acquire(self.p, self.work, "qB", wanted)             # asking again does not move its time
        self.assertIsNotNone(b2["key"])
        again = next(json.loads(x.read_text(encoding="utf-8"))["ts"] for x in resources._dir(self.p).glob("*.json")
                     if json.loads(x.read_text(encoding="utf-8")).get("item") == "qB")
        self.assertEqual(again, first)

    def test_the_earliest_waiter_is_not_held_by_the_ones_behind_it_so_nobody_waits_for_each_other(self):
        wanted, t0 = ["port:3000"], time.time()
        self.claim("qB", wanted, state="waiting", ts=t0 - 100, key="b-key")
        self.claim("qC", ["port:3000", "db:x"], state="waiting", ts=t0 - 50, key="c-key")
        with mock.patch.object(resources, "SESSION", "a-process"):
            got = resources.acquire(self.p, self.work, "qA", wanted)     # asks now: behind both
            self.assertEqual({h["item"] for h in got["holders"]}, {"qB", "qC"})
        # B's own turn: only the earlier waiting records and the going claims count, C and A (later) do not
        b = resources.holders(self.p, wanted, waiting_before=(t0 - 100, "b-key"))
        self.assertEqual(b["holders"], [])
        c = resources.holders(self.p, wanted, waiting_before=(t0 - 50, "c-key"))
        self.assertEqual([h["item"] for h in c["holders"]], ["qB"])      # C waits for B, B never for C

    def test_a_waiting_record_of_a_gone_process_counts_for_nothing(self):
        wanted = ["port:3000"]
        helper = self.helper()
        self.claim("qB", wanted, pid=helper.pid, state="waiting", ts=time.time() - 100)
        helper.kill()
        helper.wait(timeout=30)
        got = resources.acquire(self.p, self.work, "qC", wanted)
        self.assertIsNotNone(got["key"])

    def test_this_runs_waiting_records_end_with_it(self):
        self.claim("q1", ["port:3000"])
        resources.acquire(self.p, self.work, "q7", ["port:3000"])
        resources.drop_waiting(self.p)
        self.assertEqual([c for c in resources._dir(self.p).glob("*.json")
                          if json.loads(c.read_text(encoding="utf-8"))["session"] == resources.SESSION], [])

    def test_old_left_overs_are_cleaned_after_a_day_or_a_week_and_never_a_live_one(self):
        d = resources._dir(self.p)
        d.mkdir(parents=True, exist_ok=True)
        old = time.time() - 8 * 86400
        tmp = d / "x.json.123.tmp"
        broken = d / "broken.json"
        tmp.write_text("{", encoding="utf-8")
        broken.write_text("{", encoding="utf-8")
        far = self.claim("far", ["port:1"], host="elsewhere", ts=old)
        live = self.claim("live", ["port:1"], ts=old)               # old, but its process is there
        for f in (tmp, broken, far, live):
            os.utime(f, (old, old))
        resources.holders(self.p, ["port:1"])
        self.assertEqual([f.exists() for f in (tmp, broken, far, live)], [False, False, False, True])
        young = d / "y.json.1.tmp"
        young.write_text("{", encoding="utf-8")
        resources.holders(self.p, ["port:1"])
        self.assertTrue(young.exists())

    def test_taking_a_claim_writes_nothing_into_the_process_environment(self):
        """#1267 round 3: the environment is copied into every sub-agent this process starts, a sibling's included;
        a claim key put there made a sibling's helper take other pieces' claims for its own."""
        before = dict(os.environ)
        got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertIsNotNone(got["key"])
        self.assertEqual(dict(os.environ), before)
        resources.release(self.p, got["key"])
        self.assertEqual(dict(os.environ), before)

    def test_a_claim_is_waited_for_even_by_a_process_that_knows_nothing_of_who_made_it(self):
        self.claim("q1", ["port:3000"], key="whoever")
        got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertIsNone(got["key"])
        self.assertEqual([h["item"] for h in got["holders"]], ["q1"])
        self.assertEqual(got["unknown"], [])

    def test_the_claims_are_read_and_judged_in_one_step_but_the_run_records_are_read_before_it(self):
        """#1267 round 3: the lock is held for reading claims only; the run records (many, slow) are read before it."""
        helper = self.helper()
        self.run_record("20260101-000000-aaaa", "finished", ccx_pid=helper.pid)
        self.claim("q1", ["port:3000"], pid=helper.pid, run="20260101-000000-aaaa")
        helper.kill()
        helper.wait(timeout=30)
        seen = []
        real = resources._chain

        def spy(p, run):
            try:
                f = resources.oslock.take(resources._dir(self.p) / ".lock", 0.0, RuntimeError)
            except RuntimeError:
                seen.append("under the lock")
            else:
                resources.oslock.let_go(f)
                seen.append("free")
            return real(p, run)

        with mock.patch.object(resources, "_chain", spy):
            got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertIsNotNone(got["key"])
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"free"})

    def test_a_claim_certainly_over_is_removed_when_it_is_found(self):
        helper = self.helper()
        f = self.claim("q1", ["port:3000"], pid=helper.pid)
        helper.kill()
        helper.wait(timeout=30)
        self.assertEqual(resources.holders(self.p, ["port:3000"])["holders"], [])
        self.assertFalse(f.exists())                                  # not left for a day

    def test_a_thousand_run_records_do_not_stretch_the_time_the_lock_is_kept(self):
        helper = self.helper()
        self.run_record("20260101-000000-aaaa", "finished", ccx_pid=helper.pid)
        for i in range(1000):
            self.run_record(f"20260102-{i:06d}-bbbb", "finished")
        self.claim("q1", ["port:3000"], pid=helper.pid, run="20260101-000000-aaaa")
        helper.kill()
        helper.wait(timeout=30)
        spans = []
        real = resources._locked

        @contextlib.contextmanager
        def timed(p):
            with real(p) as why:
                t0 = time.monotonic()
                try:
                    yield why
                finally:
                    spans.append(time.monotonic() - t0)

        with mock.patch.object(resources, "_locked", timed):
            got = resources.acquire(self.p, self.work, "q7", ["port:3000"])
        self.assertIsNotNone(got["key"])
        print(f"\nlock kept {spans[0] * 1000:.1f} ms with 1001 run records", file=sys.stderr)
        self.assertLess(spans[0], 0.5)


class Loop(Holder):
    """workqueue._refill / _waves with the work itself replaced: what runs, in which order, who waited."""

    def setUp(self):
        super().setUp()
        self.order = []
        self.pauses = 0
        self.events = {}
        self.gates = {}                                   # id -> the id it waits to see started before it ends

    def event(self, i):
        return self.events.setdefault(i, threading.Event())

    def fake_one(self, it, root, caller, p, cfg, warm=None, got=None, worktree=False, user_force=False):
        self.order.append(("start", it["id"]))
        self.event(it["id"]).set()
        if it["id"] in self.gates:
            self.assertTrue(self.event(self.gates[it["id"]]).wait(30), "the other piece never started")
        threading.Event().wait(0.1)                   # a window in which a second one would overlap if the code let it
        wq.update(root, it["id"], status="done", summary="ok")
        self.order.append(("end", it["id"]))
        resources.release(p, (got or {}).get("claim"))
        return {"id": it["id"], "status": "done"}

    def drive(self, fn=None, lanes=False, once=False, width=2):
        a = argparse.Namespace(once=once, gate=False)
        done, report = [], resources.Report("test")
        cfg = load_config(self.p)
        with mock.patch.object(workqueue, "_one", self.fake_one), mock.patch.object(resources, "pause", fn or self.boom):
            run = workqueue._waves if lanes else workqueue._refill
            args = (a, self.work, "x", self.p, cfg, width) + ((1,) if lanes else ()) + (done,)
            stop = run(*args, report=report)
        return done, stop, report

    def boom(self):
        self.pauses += 1
        raise AssertionError("it waited with nothing to wait for")

    def add(self, *specs):
        return [wq.add(self.work, f"t{i}", f"look at {i}", uses=u, files=f, mode="read", to="codex")["id"]
                for i, (u, f) in enumerate(specs)]


class TestRunLoop(Loop):
    def test_same_port_runs_one_after_the_other_in_queue_order(self):
        a, b, c = self.add((["port:3000"], ["a.py"]), (["PORT:03000"], ["b.py"]), (["port:3001"], ["c.py"]))
        self.gates[a] = c                                              # a ends only once c has started
        done, stop, report = self.drive()
        self.assertIsNone(stop)
        self.assertEqual(sorted(r["id"] for r in done), [a, b, c])
        pos = {e: i for i, e in enumerate(self.order)}
        self.assertLess(pos[("end", a)], pos[("start", b)])            # b started only after a ended
        self.assertLess(pos[("start", c)], pos[("end", a)])            # an unrelated piece did not wait
        out = report.out(lambda i: wq.load(self.work)["items"][i]["status"] != "todo")
        self.assertEqual(out["waited"][b]["for"][0]["item"], a)
        self.assertEqual(out["waited"][b]["for"][0]["resources"], ["port:3000"])
        self.assertEqual(out["waited"][b]["then"], "started")
        self.assertNotIn(c, out["waited"])

    def test_same_port_with_warm_lanes_too(self):
        a, b = self.add((["port:3000"], None), (["port:3000"], None))
        done, stop, report = self.drive(lanes=True)
        pos = {e: i for i, e in enumerate(self.order)}
        self.assertLess(pos[("end", a)], pos[("start", b)])
        self.assertEqual([r["id"] for r in done], [a, b])

    def test_a_clash_with_another_folder_waits_and_goes_on_when_it_ends(self):
        (b,) = self.add((["port:3000"], None))
        holder_file = self.claim("q1", ["port:3000"])
        def end_it():
            self.pauses += 1
            self.assertLessEqual(self.pauses, 3)
            holder_file.unlink()                                       # it ended: its claim is gone
        done, stop, report = self.drive(end_it)
        self.assertEqual(self.pauses, 1)
        self.assertEqual([r["id"] for r in done], [b])
        out = report.out(lambda i: wq.load(self.work)["items"][i]["status"] != "todo")
        [h] = out["waited"][b]["for"]
        self.assertEqual((h["item"], h["project"]), ("q1", str(self.other)))
        self.assertEqual(out["waited"][b]["then"], "started")
        self.assertNotIn("gave_up", out)

    def test_it_goes_on_however_the_holder_ends(self):
        # (name, what its run record says at the start, what it says when the holder ends, claim knows the run)
        cases = [("failed", "running", "failed", True), ("stopped", "running", "stopped", True),
                 ("killed", "running", "running", True), ("killed before its run began", "running", "running", False),
                 ("run finished but its process is still there", "finished", "finished", True)]
        for how, start, end, knows in cases:
            with self.subTest(how=how):
                wq.journal(self.work).unlink(missing_ok=True)         # ccx's own copy, then the project's file
                wq._file(self.work).unlink(missing_ok=True)
                self.order.clear()
                (b,) = self.add((["port:3000"], None))
                helper = self.helper()
                run = f"run-{len(how)}"
                self.run_record(run, start, ccx_pid=helper.pid)
                f = self.claim("q1", ["port:3000"], pid=helper.pid, run=run if knows else None)
                self.pauses = 0

                def end_it():
                    self.pauses += 1
                    self.assertLessEqual(self.pauses, 3)
                    self.run_record(run, end, ccx_pid=helper.pid)
                    helper.kill()                                       # the ccx that made the claim is gone
                    helper.wait(timeout=30)

                done, stop, report = self.drive(end_it)
                self.assertEqual([r["id"] for r in done], [b])
                self.assertEqual(self.pauses, 1)                        # it did wait (a finished run is not the end)
                f.unlink(missing_ok=True)

    def test_a_holder_that_never_ends_is_not_waited_for_forever(self):
        (b,) = self.add((["port:3000"], None))
        self.claim("q1", ["port:3000"])
        calls = []
        with mock.patch.object(resources, "WAIT_MAX", -1):
            done, stop, report = self.drive(lambda: calls.append(1))
        self.assertEqual((done, calls), ([], []))
        self.assertEqual(wq.load(self.work)["items"][b]["status"], "todo")   # left for a later `q run`
        out = report.out(lambda i: False)
        self.assertEqual(out["gave_up"]["ids"], [b])
        then = out["waited"][b]["then"]
        self.assertIn("gave up", then)                                  # never "still waiting" next to gave_up
        self.assertIn("not started", then)
        self.assertNotIn("still waiting", then)
        self.assertNotIn("by itself", json.dumps(out))

    def test_a_held_piece_asks_again_while_other_pieces_are_still_running(self):
        """#1267 round 3: the holder in another folder left while a local piece was still running; the held piece
        used to be asked about again only when that local piece ended."""
        a, b = self.add((None, None), (["port:3000"], None))
        f = self.claim("q1", ["port:3000"])
        self.gates[a] = b                                              # a ends only once b has started
        threading.Timer(0.3, f.unlink).start()
        with mock.patch.object(resources, "POLL", 0.05):
            done, stop, report = self.drive()
        self.assertEqual(sorted(r["id"] for r in done), [a, b])

    def test_a_held_piece_gives_up_its_place_once_the_round_starts_with_lanes(self):
        a, b = self.add((None, None), (["port:3000"], None))
        self.claim("q1", ["port:3000"])
        seen = []
        real = self.fake_one

        def look(it, *args, **kw):
            seen.append([c for c in resources._dir(self.p).glob("*.json")
                         if json.loads(c.read_text(encoding="utf-8"))["session"] == resources.SESSION])
            return real(it, *args, **kw)

        self.fake_one = look
        done, stop, report = self.drive(lambda: None, lanes=True, once=True)
        self.assertEqual([r["id"] for r in done], [a])
        self.assertEqual(seen, [[]])                                   # b does not sit in the line while a runs

    def test_a_full_house_does_not_keep_the_place_of_a_piece_that_could_not_start_anyway(self):
        """#1267 round 4: b is held by another folder, a fills the only slot; b is no longer asked about, so its place
        in the line goes too (it used to stay and hold back later pieces of other folders)."""
        b, a = self.add((["port:3000"], None), (None, None))
        self.claim("q1", ["port:3000"])
        seen = []
        real = self.fake_one

        def look(it, *args, **kw):
            if it["id"] == a:
                threading.Event().wait(0.6)                           # a few rounds of asking go by
                seen.append([json.loads(c.read_text(encoding="utf-8"))["item"]
                             for c in resources._dir(self.p).glob("*.json")
                             if json.loads(c.read_text(encoding="utf-8"))["session"] == resources.SESSION])
            return real(it, *args, **kw)

        self.fake_one = look
        with mock.patch.object(resources, "POLL", 0.05), mock.patch.object(resources, "WAIT_MAX", 1.0):
            done, stop, report = self.drive(lambda: threading.Event().wait(0.05), width=1, once=False)
        self.assertEqual(seen, [[]])                                  # was [b]: it kept its place the whole time

    def test_giving_up_twice_keeps_both_lots(self):
        report = resources.Report("t")
        report.give_up(["q2"])
        report.give_up(["q3", "q2"])
        self.assertEqual(report.gave_up, ["q2", "q3"])

    def test_the_two_hours_are_waiting_added_up_not_the_clock_since_the_first_wait(self):
        report = resources.Report("t")
        clock = iter([0.0, 5.0, 100.0, 100.0 + 3.0, 100.0 + 3.0 + 10000.0])
        stub = types.SimpleNamespace(monotonic=lambda: next(clock))        # only this module's clock, not the process's
        with mock.patch.object(resources, "time", stub), mock.patch.object(resources, "pause", lambda: None):
            self.assertTrue(report.pause())                            # waited 5 s
            self.assertTrue(report.pause())                            # waited 3 s more (the 95 s between were work)
            self.assertAlmostEqual(report.waited_s, 8.0)

    def test_once_does_not_wait_and_does_not_say_it_will(self):
        (b,) = self.add((["port:3000"], None))
        self.claim("q1", ["port:3000"])
        done, stop, report = self.drive(once=True)                      # boom() would raise if it waited
        self.assertEqual(done, [])
        out = report.out(lambda i: False)
        then = out["waited"][b]["then"]
        self.assertIn("not started", then)
        self.assertIn("run `ccx q run` again later", then)
        self.assertNotIn("by itself", json.dumps(out))
        self.assertNotIn("gave_up", out)

    def test_a_declared_piece_beside_an_undeclared_one_is_told_so_on_its_own_receipt_only(self):
        a, b = self.add((["port:3000"], None), (None, None))
        done, stop, report = self.drive()
        self.assertEqual(sorted(r["id"] for r in done), [a, b])
        out = report.out()
        self.assertIn("1 other piece going at the same time did not say what they use", out["unknown"][a]["why"][0])
        self.assertNotIn(b, out["unknown"])
        self.assertNotIn("waited", out)


    def test_unknown_does_not_hold_and_is_said(self):
        (b,) = self.add((["port:3000"], None))
        resources._dir(self.p).mkdir(parents=True)
        (resources._dir(self.p) / "torn.json").write_text("[", encoding="utf-8")
        done, stop, report = self.drive()
        self.assertEqual([r["id"] for r in done], [b])
        out = report.out()
        self.assertNotIn("waited", out)
        self.assertIn("torn.json", out["unknown"][b]["why"][0])
        self.assertIn("started without waiting", out["unknown"][b]["meaning"])

    def test_a_piece_that_names_nothing_is_never_looked_at(self):
        self.add((None, None), (None, ["a.py"]))
        (resources._dir(self.p)).mkdir(parents=True)
        (resources._dir(self.p) / "torn.json").write_text("[", encoding="utf-8")
        with mock.patch.object(resources, "acquire", side_effect=AssertionError("looked")):
            done, stop, report = self.drive()
        self.assertEqual(len(done), 2)
        self.assertEqual(report.out(), {})                              # nothing to say: nothing added

    def test_an_unreadable_uses_in_an_old_file_is_said_not_fatal(self):
        (b,) = self.add((["port:3000"], None))
        wq.update(self.work, b, uses=["dir:out/"])
        done, stop, report = self.drive()
        self.assertEqual([r["id"] for r in done], [b])
        self.assertIn("dir:out/", report.out()["unknown"][b]["why"][0])


class TestListing(Holder):
    def test_ls_says_who_a_waiting_piece_waits_for(self):
        a, b = [wq.add(self.work, f"t{i}", "x", uses=["port:3000"], mode="read")["id"] for i in range(2)]
        q = wq.load(self.work)
        said = resources.words(self.p, self.work, q, q["items"][b], wq)
        self.assertIn(f"waits for {a}", said)
        self.assertIn("port:3000", said)
        self.assertEqual(resources.words(self.p, self.work, q, q["items"][a], wq), "")     # the first one is free
        self.claim("q9", ["port:3000"])
        said = resources.words(self.p, self.work, q, q["items"][a], wq)
        self.assertIn("q9", said)
        self.assertIn(str(self.other), said)

    def test_ls_says_cannot_tell(self):
        (b,) = [wq.add(self.work, "t", "x", uses=["port:3000"], mode="read")["id"]]
        self.claim("q9", ["port:3000"], host="elsewhere")
        q = wq.load(self.work)
        self.assertIn("cannot tell", resources.words(self.p, self.work, q, q["items"][b], wq))


class TestBatch(Holder):
    def drive(self, tasks, run_one, width=3):
        reqs = [type("R", (), {"label": t["id"]})() for t in tasks]
        for t in tasks:
            t.setdefault("cwd", str(self.work))
        with mock.patch.object(resources, "pause", self.boom):
            return resources.run_gated(self.p, tasks, reqs, run_one, width)

    def boom(self):
        raise AssertionError("it waited with nothing to wait for")

    def test_same_uses_run_in_plan_order_and_say_so(self):
        order, c_started = [], threading.Event()

        def run_one(r):
            order.append(("start", r.label))
            if r.label == "c":
                c_started.set()
            if r.label == "a":
                self.assertTrue(c_started.wait(30), "c never started")      # a ends only once c has started
            threading.Event().wait(0.1)
            order.append(("end", r.label))
            return {"run_id": r.label}

        tasks = [{"id": "a", "uses": ["port:3000"]}, {"id": "b", "uses": ["port:3000"]}, {"id": "c"}]
        recs, clash = self.drive(tasks, run_one)
        self.assertEqual([r["run_id"] for r in recs], ["a", "b", "c"])
        pos = {e: i for i, e in enumerate(order)}
        self.assertLess(pos[("end", "a")], pos[("start", "b")])
        self.assertLess(pos[("start", "c")], pos[("end", "a")])
        self.assertEqual(clash["waited"]["b"]["for"][0]["item"], "a")
        self.assertEqual(clash["waited"]["b"]["for"][0]["resources"], ["port:3000"])
        self.assertNotIn("c", clash["waited"])
        self.assertFalse(list(resources._dir(self.p).glob("*.json")))          # claims are released

    def test_no_uses_means_no_change(self):
        recs, clash = self.drive([{"id": "a"}, {"id": "b"}], lambda r: {"run_id": r.label})
        self.assertEqual((len(recs), clash), (2, {}))

    def test_a_bad_uses_stops_before_anything_runs(self):
        ran = []
        with self.assertRaises(ValueError):
            self.drive([{"id": "a", "uses": ["port:3000"]}, {"id": "b", "uses": ["dir:out"]}],
                       lambda r: ran.append(r) or {})
        self.assertEqual(ran, [])

    def test_waits_for_another_folder_and_goes_on(self):
        f = self.claim("q1", ["port:3000"])
        n = []

        def end_it():
            n.append(1)
            f.unlink()

        with mock.patch.object(resources, "pause", end_it):
            recs, clash = resources.run_gated(self.p, [{"id": "a", "uses": ["port:3000"], "cwd": str(self.work)}],
                                              [type("R", (), {"label": "a"})()], lambda r: {"run_id": "a"}, 2)
        self.assertEqual((len(n), recs), (1, [{"run_id": "a"}]))
        self.assertEqual(clash["waited"]["a"]["for"][0]["item"], "q1")

    def test_batch_gives_up_after_the_same_two_hours_and_lists_what_did_not_run(self):
        """#1267: no waiting without end; tasks not run are said so, the ones that could run did."""
        self.claim("q1", ["port:3000"])
        tasks = [{"id": "a", "uses": ["port:3000"], "cwd": str(self.work)}, {"id": "b", "cwd": str(self.work)}]
        reqs = [type("R", (), {"label": t["id"]})() for t in tasks]
        with mock.patch.object(resources, "WAIT_MAX", -1), mock.patch.object(resources, "pause", self.boom):
            recs, clash = resources.run_gated(self.p, tasks, reqs, lambda r: {"run_id": r.label}, 2)
        self.assertEqual(recs[1], {"run_id": "b"})
        self.assertEqual(recs[0]["label"], "a")
        self.assertFalse(recs[0]["ok"])
        self.assertIn("not run", recs[0]["skipped"])
        self.assertEqual(clash["gave_up"]["ids"], ["a"])
        self.assertIn("gave up", clash["waited"]["a"]["then"])
        self.assertEqual([c for c in resources._dir(self.p).glob("*.json")
                          if json.loads(c.read_text(encoding="utf-8"))["session"] == resources.SESSION], [])

    def test_giving_up_leaves_the_tasks_that_only_waited_for_a_free_place(self):
        """#1267 round 4: only the task another folder holds is given up; c, which only waited for a free place,
        still runs."""
        self.claim("q1", ["port:3000"])
        tasks = [{"id": "a", "uses": ["port:3000"], "cwd": str(self.work)}, {"id": "b", "cwd": str(self.work)},
                 {"id": "c", "cwd": str(self.work)}]
        reqs = [type("R", (), {"label": t["id"]})() for t in tasks]
        with mock.patch.object(resources, "WAIT_MAX", -1), mock.patch.object(resources, "POLL", 0.05), \
                mock.patch.object(resources, "pause", self.boom):
            recs, clash = resources.run_gated(self.p, tasks, reqs, lambda r: {"run_id": r.label}, 1)
        self.assertEqual([r.get("run_id") for r in recs], [None, "b", "c"])
        self.assertEqual(clash["gave_up"]["ids"], ["a"])

    def test_a_full_house_withdraws_the_place_of_a_held_task(self):
        tasks = [{"id": "a", "uses": ["port:3000"], "cwd": str(self.work)}, {"id": "b", "cwd": str(self.work)}]
        reqs = [type("R", (), {"label": t["id"]})() for t in tasks]
        foreign = self.claim("q1", ["port:3000"])
        seen = []

        def run_one(r):
            if r.label == "b":
                threading.Event().wait(0.6)                           # a is asked about again meanwhile
                seen.append([json.loads(c.read_text(encoding="utf-8"))["item"]
                             for c in resources._dir(self.p).glob("*.json")
                             if json.loads(c.read_text(encoding="utf-8"))["session"] == resources.SESSION])
                foreign.unlink()                                      # the other folder is done: a can go
            return {"run_id": r.label}

        with mock.patch.object(resources, "POLL", 0.05), mock.patch.object(resources, "WAIT_MAX", 60):
            recs, _ = resources.run_gated(self.p, tasks, reqs, run_one, 1)
        self.assertEqual(seen, [[]])                                  # a (not asked, no slot) held no place
        self.assertEqual([r["run_id"] for r in recs], ["a", "b"])

    def test_looking_at_the_queue_removes_nothing_only_a_start_cleans_up(self):
        """#1267 round 4: `ccx q ls` reads; the claims of finished pieces are cleared by `acquire` only."""
        helper = self.helper()
        gone = self.claim("q1", ["port:3000"], pid=helper.pid)
        helper.kill()
        helper.wait(timeout=30)
        old = self.claim("q2", ["port:9"], pid=self.helper().pid)
        for f in (gone, old):
            os.utime(f, (time.time() - 3 * 86400,) * 2)
        wq.add(self.work, "t", "look", uses=["port:3000"], mode="read", to="codex")
        q = wq.load(self.work)
        it = q["items"][q["order"][0]]
        resources.words(self.p, self.work, q, it, wq)
        self.assertTrue(gone.exists() and old.exists())
        resources.holders(self.p, ["port:3000"], clean=False)
        self.assertTrue(gone.exists() and old.exists())
        resources.holders(self.p, ["port:3000"])
        self.assertFalse(gone.exists())

    def test_batch_receipt_keeps_the_plan_order_when_the_first_task_did_not_run(self):
        from ccx import cli
        self.claim("q1", ["port:3000"])
        plan = {"tasks": [{"id": "a", "to": "codex", "tier": "T1", "mode": "read", "brief": "look at a",
                           "uses": ["port:3000"]},
                          {"id": "b", "to": "codex", "tier": "T1", "mode": "read", "brief": "look at b"}]}
        f = self.work / "plan.json"
        f.write_text(json.dumps(plan), encoding="utf-8")
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(resources, "WAIT_MAX", -1), \
                mock.patch.object(resources, "pause", self.boom), contextlib.redirect_stdout(buf):
            code = cli.main(["batch", str(f), "--from", "claude"])
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual([r.get("label") or r.get("id") for r in out["results"]][0], "a")
        self.assertIn("skipped", out["results"][0])
        self.assertEqual(len(out["results"]), 2)

    def test_a_declared_task_beside_an_undeclared_one_says_so(self):
        recs, clash = self.drive([{"id": "a", "uses": ["port:3000"]}, {"id": "b"}], lambda r: {"run_id": r.label})
        self.assertIn("did not say what they use", clash["unknown"]["a"]["why"][0])
        self.assertNotIn("b", clash.get("unknown", {}))


class TestEndToEnd(QEnv):
    """The real command with the fake CLIs (agent: codex, so nothing here needs Claude)."""

    def claim_elsewhere(self, uses, host=None):
        other = Path(self.tmp.name) / "other-project"
        other.mkdir(exist_ok=True)
        helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        self.addCleanup(lambda: (helper.poll() is None and helper.terminate(), helper.wait(timeout=30)))
        key = uuid.uuid4().hex[:8]
        f = self.hub / "ccx" / "resources" / f"{key}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"key": key, "session": "another", "pid": helper.pid, "start": proc_start(helper.pid),
                                 "host": host or socket.gethostname(), "root": str(other), "item": "q1",
                                 "uses": resources.keys(uses, other), "ts": time.time() - 5, "run": None}), encoding="utf-8")
        return helper, f

    def test_no_declaration_the_receipt_is_what_it_was(self):
        self.q("add", "a", "--brief", "look at a", "--minutes", "5")
        out = self.q("run")
        self.assertEqual(set(out), {"results", "open", "spent_usd", "tree"})

    def test_declared_but_no_clash_adds_nothing_and_leaves_no_claim(self):
        self.plan({"pieces": [{"id": "a", "title": "look at a", "minutes": 5, "uses": ["port:3000"], "to": "codex"}]})
        out = self.q("run")
        self.assertEqual(set(out), {"results", "open", "spent_usd", "tree"})
        self.assertEqual(out["results"][0]["status"], "done")
        self.assertEqual(list((self.hub / "ccx" / "resources").glob("*.json")), [])

    def test_an_old_queue_file_runs(self):
        f = self.work / ".ccx" / "queue" / "queue.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"ev": "add", "id": "q1", "title": "old", "brief": "look at it", "deps": [],
                                 "parent": None, "depth": 0, "to": "codex", "minutes": 5, "ts": 1}) + "\n", encoding="utf-8")
        out = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [("q1", "done")])
        self.assertEqual(set(out), {"results", "open", "spent_usd", "tree"})

    def test_two_pieces_same_port_in_a_queue_run_in_order_and_the_receipt_says_who_waited(self):
        ids = self.plan({"pieces": [
            {"id": "a", "title": "look at a", "minutes": 5, "uses": ["port:3000"], "files": ["a.py"], "to": "codex"},
            {"id": "b", "title": "look at b", "minutes": 5, "uses": ["PORT:3000"], "files": ["b.py"], "to": "codex"}]})["ids"]
        ls = self.ccx("q", "ls").stdout
        self.assertIn(f"waits for {ids['a']} (port:3000)", ls)
        self.assertIn("resource_clash", self.q("ls", "--long"))
        out = self.q("run", "--max", "2")
        self.assertEqual([r["id"] for r in out["results"]], [ids["a"], ids["b"]])
        self.assertEqual(out["resource_clash"]["waited"][ids["b"]]["for"][0]["item"], ids["a"])
        self.assertEqual(out["resource_clash"]["waited"][ids["b"]]["then"], "started")

    def test_a_torn_claim_is_said_as_unknown_and_the_piece_runs(self):
        self.plan({"pieces": [{"id": "a", "title": "look at a", "minutes": 5, "uses": ["port:3000"], "to": "codex"}]})
        d = self.hub / "ccx" / "resources"
        d.mkdir(parents=True)
        (d / "torn.json").write_text("{", encoding="utf-8")
        out = self.q("run")
        self.assertEqual(out["results"][0]["status"], "done")
        [why] = list(out["resource_clash"]["unknown"].values())
        self.assertIn("torn.json", why["why"][0])

    def test_another_folder_holds_the_port_then_it_ends_and_the_piece_goes_on(self):
        ids = self.plan({"pieces": [{"id": "a", "title": "look at a", "minutes": 5, "uses": ["port:3000"],
                                     "to": "codex"}]})["ids"]
        helper, claim = self.claim_elsewhere(["port:3000"])
        self.assertIn("waits for q1", self.ccx("q", "ls").stdout)
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "q", "run"], cwd=self.work, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        timer = threading.Timer(60, proc.kill)                          # no hang when it never says anything
        timer.start()
        self.addCleanup(timer.cancel)
        said = proc.stderr.readline()                                   # until it says it waits
        self.assertIn(f"{ids['a']} waits for q1", said)
        self.assertIn("port:3000", said)
        self.assertIn("starts by itself", said)
        self.assertEqual(self.calls(), [])                              # not started while the other holds the port
        self.assertIsNone(helper.poll())                                # and the other is untouched
        helper.kill()                                                   # the other's process is gone (killed)
        helper.wait(timeout=30)
        out, err = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, 0, err)
        out = json.loads(out)
        self.assertEqual([(r["id"], r["status"]) for r in out["results"]], [(ids["a"], "done")])
        self.assertEqual(out["resource_clash"]["waited"][ids["a"]]["then"], "started")
        self.assertFalse(claim.exists())                                # its process is gone: the file went with it

    def test_batch_same_uses_runs_in_order_and_the_receipt_says_so(self):
        plan = {"tasks": [{"id": "a", "to": "codex", "tier": "T1", "mode": "read", "brief": "look at a",
                           "uses": ["port:3000"]},
                          {"id": "b", "to": "codex", "tier": "T1", "mode": "read", "brief": "look at b",
                           "uses": ["port:3000"]}]}
        f = self.work / "plan.json"
        f.write_text(json.dumps(plan), encoding="utf-8")
        out = json.loads(self.ccx("batch", str(f), "--from", "claude").stdout)
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["resource_clash"]["waited"]["b"]["for"][0]["item"], "a")
        plain = {"tasks": [{"id": "a", "to": "codex", "tier": "T1", "mode": "read", "brief": "look at a"}]}
        f.write_text(json.dumps(plain), encoding="utf-8")
        self.assertNotIn("resource_clash", json.loads(self.ccx("batch", str(f), "--from", "claude").stdout))
