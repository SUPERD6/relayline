"""One task at a time whoever gives it out, writers in one folder take turns, each start of an AI is a try, and records
that cannot be read are said to be so. Fake CLIs only."""
import json
import subprocess
import sys
import threading
import time

from test_list_judged import SUITE, ListEnv, wrote
from test_same_job import CHECKPOINT
from test_same_task_1588 import Busy

from ccx import folderhold, ledger, queue as wq, queueruns, same_task
from ccx.config import paths

FAILED = {"status": "failed", "summary": "it does not build"}
KEEP = ["--from", "claude"]
GIVEN = ["run", *KEEP, "--to", "codex", "--mode", "read", "--minutes", "60", "--review", "off"]


class TestEachStartIsATry(ListEnv):
    """A piece the person said yes to is tried three times, and twice with the same end; a stronger model is a start too."""

    def tried(self, rows, *more):
        self.as_shipped()
        self.answers(one=rows)
        i = self.add("one", *more)
        self.q("nod")
        self.ccx("q", "run", *KEEP)
        self.ccx("q", "run", *KEEP)
        return len(self.asked("one")), self.item(i)

    def test_the_same_end_twice(self):
        n, it = self.tried([FAILED] * 9)
        self.assertEqual((n, it["status"]), (2, "failed"), it)

    def test_three_other_ends(self):
        n, it = self.tried([{**FAILED, "summary": f"broken {w}"} for w in ("here", "tree", "leaf", "root", "bark", "twig")])
        self.assertEqual((n, it["status"]), (3, "failed"), it)

    def test_a_check_that_says_the_same_twice(self):
        n, it = self.tried([wrote()] * 9, "--mode", "write", "--check", "python -c \"import sys; sys.exit('E assert 1 == 2')\"")
        self.assertEqual((n, it["status"]), (2, "failed"), it)

    def test_a_stronger_one_that_does_it(self):
        n, it = self.tried([FAILED, wrote()])
        self.assertEqual((n, it["status"]), (2, "done"), it)


class TestOneTaskAtATime(Busy):
    TASK = {"to": "codex", "minutes": 60, "mode": "read", "review": "off", "brief": "look at a.py"}

    def plan(self, *tasks):
        f = self.top / "plan.json"
        f.write_text(json.dumps({"tasks": list(tasks)}), encoding="utf-8")
        return "batch", str(f), *KEEP

    def go(self, *args):
        p = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *(args if len(args) > 1 else [*GIVEN, *args])], cwd=self.work,
                             env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        self.started.append(p)
        return p

    def out(self, *args, code=0):
        r = self.ccx(*args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def listed(self):
        return self.out("q", "add", "look", "--brief", "look at a.py", "--to", "codex", "--mode", "read")["id"]

    def test_batch_and_list_beside_a_run(self):
        first = self.go("look at a.py")
        self.working()
        rid = self.runs()[0]
        for more in ((), ("--lanes", "1")):
            row, = self.out(*self.plan({"id": "x", **self.TASK}), *more, code=2)["results"]
            self.assertEqual((row["ok"], row["same_task"]), (False, rid), row)
            self.assertIn(f"ccx show {rid} --wait", row["skipped"])
        i = self.listed()
        row, = json.loads(self.ccx("q", "run", *KEEP).stdout)["results"]
        self.assertEqual((row["id"], row["same_task"]), (i, rid), row)
        it = wq.load(self.work)["items"][i]
        self.assertEqual((it["status"], it.get("live"), it.get("tries")), ("todo", None, None), it)
        self.assertEqual(self.runs(), [rid])                     # nothing started, no empty folder left
        self.go_file.touch()
        first.communicate(timeout=120)
        # it has ended: given again as before, and each says which run did it
        out = self.out(*self.plan({"id": "x", **self.TASK}))
        self.assertIn(rid, out["done_before"]["x"])
        second = out["results"][0]["run_id"]
        row, = self.out("q", "run", *KEEP)["results"]
        self.assertIn(second, row["done_before"])
        self.assertEqual((row["status"], len(self.runs())), ("done", 3), row)
        self.assertIn(row["run"], self.out(*GIVEN, "--bg", "look at a.py")["done_before"])

    def test_a_run_beside_a_batch_and_a_list(self):
        for n, start in enumerate((self.plan({"id": "x", **self.TASK}), ("q", "run", *KEEP)), 1):
            if n == 2:
                self.listed()
            self.go_file.unlink(missing_ok=True)
            p = self.go(*start)
            self.working(n)
            out = self.out(*GIVEN, "look at a.py")
            self.assertEqual((out["delegated"], out["same_task"]), (False, self.runs()[-1]), out)
            self.go_file.touch()
            self.assertEqual(p.wait(120), 0)
        self.assertEqual(len(self.runs()), 2)

    def test_twice_in_one_plan_is_meant(self):
        self.go_file.touch()
        for more in ((), ("--lanes", "1"), ("--merge",)):
            before = len(list(self.top.glob("seen-*")))
            out = self.out(*self.plan({"id": "x", **self.TASK}, {"id": "y", **self.TASK}), *more)
            self.assertEqual([r["ok"] for r in out["results"]], [True, True], out)
            self.assertGreater(len(list(self.top.glob("seen-*"))), before)


    def test_a_step_of_a_long_task(self):
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        self.go_file.touch()
        one = self.out(*GIVEN, "--task", task, "--step", "1", "look at a.py")["run_id"]
        self.go_file.unlink()
        f = self.hub / "ccx" / "runs" / one / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "kind": "interrupted"}), encoding="utf-8")
        both = [self.go("task", "resume", task) for _ in range(2)]
        self.until(lambda: any(x.poll() is not None for x in both))
        late, = [x for x in both if x.poll() is not None]
        self.assertIn(f"step 1 of {task} right now", "".join(late.communicate()))
        self.assertNotEqual(late.returncode, 0)
        self.working(2)
        self.assertEqual(len(self.runs()), 2)
        r = self.ccx("task", "resume", task)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.go_file.touch()
        both.remove(late)
        self.assertEqual(both[0].wait(100), 0)
        self.assertEqual(len(self.runs()), 2)

    def test_a_step_that_is_being_run_already(self):
        """Given out by `ccx run --task`, and no session yet: it is no less at work."""
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        self.go(*GIVEN, "--task", task, "--step", "1", "look at a.py")
        self.working()
        r = self.ccx("task", "resume", task)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(self.runs()[0], r.stdout + r.stderr)
        self.assertEqual(len(self.runs()), 1)


class TestWritersTakeTurns(ListEnv):
    def batch(self, *more):
        f = self.hub / "plan.json"
        f.write_text(json.dumps({"tasks": [
            {"id": w, "to": "claude", "minutes": 60, "mode": "write", "review": "off", "brief": f"look at <{w}>", "cwd": str(self.work)}
            for w in ("one", "two")]}), encoding="utf-8")
        self.answers(one=[wrote(hang=2, write={"one.txt": "1"})], two=[wrote(hang=2, write={"two.txt": "2"})])
        r = self.ccx("batch", str(f), "--from", "codex", *more)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(len(out["results"]), 2, out)
        recs = [ledger.load_run(paths(), x["run_id"]) for x in out["results"]]
        (a, a_end), (b, b_end) = [(x["ts"], x["ts"] + x["attempts"][-1]["seconds"]) for x in recs]
        return out, a < b_end and b < a_end

    def test_one_after_the_other_in_a_folder_with_uncommitted_work(self):
        self.project(**{"a.py": "x = 1\n"})
        (self.work / "wip.txt").write_text("not committed", encoding="utf-8")
        for more in ((), ("--lanes", "2")):
            out, together = self.batch(*more)
            self.assertFalse(together, out)
            self.assertIn("one after the other", out["shared_folder"]["why"])
            self.assertEqual([(self.work / n).read_text() for n in ("one.txt", "two.txt")], ["1", "2"])
            for n in ("one.txt", "two.txt"):
                (self.work / n).unlink()

    def test_at_once_with_a_copy_each(self):
        self.project(**{"a.py": "x = 1\n"})
        out, together = self.batch()
        self.assertTrue(together, out)
        self.assertNotIn("shared_folder", out)

    def test_a_folder_in_it_is_the_same_place(self):
        self.project(**{"a.py": "x = 1\n"})
        (self.work / "sub").mkdir()
        turns = folderhold.Turns()
        self.assertIs(turns.of(self.work), turns.of(self.work / "sub"))
        self.assertIsNot(turns.of(self.work), turns.of(self.hub))


class TestARecordThatCannotBeRead(ListEnv):
    def test_a_damaged_one_is_named(self):
        self.answers(one=[wrote()])
        i = self.add("one")
        self.run_list()
        it = self.item(i)
        rec = paths().runs / it["run"] / "run.json"
        for text in ("{ half", "[]"):
            rec.write_text(text, encoding="utf-8")
            unread: list[str] = []
            self.assertEqual(queueruns.item_runs(paths(), self.work, it, unread), [])
            self.assertEqual(unread, [it["run"]])
        rec.unlink()
        unread = []
        queueruns.item_runs(paths(), self.work, it, unread)
        self.assertEqual(unread, [])                             # a folder without one never got that far


class TestTheHold(ListEnv):
    def test_shared_in_one_process_and_let_go_at_the_end(self):
        p, name, held = paths(), "k", []
        with same_task.hold_here(p, name, "r1"), same_task.hold_here(p, name, "r2"):
            t = threading.Thread(target=lambda: held.append(same_task.last(p, name)))
            t.start()
            t.join(20)
            with self.assertRaises(same_task.Going) as e, same_task.hold(p, name):
                pass
            self.assertEqual(e.exception.run_id, "r1")
        self.assertEqual(held[0][0], "r1")
        with same_task.hold(p, name):
            pass
        self.assertLess(time.time() - same_task.last(p, name)[1], 60)
        self.assertTrue(SUITE)
