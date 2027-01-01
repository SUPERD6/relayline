"""One task at a time whoever gives it out, writers in one folder take turns, each start of an AI is a try, and records
that cannot be read are said to be so. Fake CLIs only."""
import json
import subprocess
import sys
import threading
import time
from dataclasses import replace
from unittest import mock

from test_list_judged import SUITE, ListEnv, wrote
from test_same_job import CHECKPOINT
from test_same_task_1588 import Busy

from ccx import cli, delegate, folderhold, learn, ledger, nod, plan as plan_mod, queue as wq, queueruns, same_task
from ccx.commands import delegation
from ccx.config import load_config, paths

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


    def test_as_many_stronger_ones_as_there_are_tries_left(self):
        self.answers(one=[{**FAILED, "summary": f"broken {w}"} for w in ("here", "tree", "leaf", "root")])
        self.as_shipped()
        self.assertEqual(self.ccx("config", "set", "defaults.max_escalations", "3").returncode, 0)
        i = self.add("one")
        self.q("nod")
        self.ccx("q", "run", *KEEP)
        models = [(a["model"], a["effort"]) for d in sorted(paths().runs.iterdir()) for a in ledger.load_run(paths(), d.name)["attempts"]]
        self.assertEqual((len(models), len(set(models)), self.item(i)["status"]), (3, 3, "failed"), models)

    def test_what_a_run_and_the_round_after_its_review_may_still_start(self):
        """Both together no more than there are tries left; and it never goes back to a weaker model."""
        req = delegate.Request(brief="b", to="claude", check=None, escalate=2)
        rec = {"run_id": "r", "review": {"issues": ["x"]}, "attempts": [{"rung": "claude:a:low"}, {"rung": "claude:a:low"}, {"rung": "claude:b:low"}]}
        self.assertEqual([delegate.fix_request(replace(req, escalate=n), rec).escalate for n in (2, 1, True, False, None)], [1, 0, True, False, None])
        yes, cfg = object(), {"defaults": {"max_escalations": 2, "queue_failure_limit": 3}}
        kw = {"to": "claude", "model": "a", "effort": "low", "route": {"rung": "claude:a:low", "ladder": ["claude:b:low", "claude:c:high"]}}
        self.assertEqual(nod.last_start(paths(), {}, kw, cfg), {**kw, "escalate": 2})
        now = nod.last_start(paths(), {"failures": 1, "tries": [{"rung": "claude:b:low"}]}, kw, cfg)
        self.assertEqual((now["model"], now["escalate"]), ("b", 1))
        plan = plan_mod._plan(delegate.Request(brief="b", **now), paths(), load_config(paths()), 1)
        self.assertEqual([x["rung"] for x in plan], ["claude:b:low", "claude:c:high"])      # as a fix round and an answer go on, too

    def test_one_that_climbed_past_its_first_ladder_does_not_go_down_again(self):
        self.as_shipped()
        cfg, low = load_config(paths()), "claude:haiku:low"
        up = learn.ladder_after(paths(), low, 9)
        route = {"rung": low, "ladder": up[:1]}
        for n, rung in enumerate(up[:-1]):
            _, model, effort = rung.split(":")
            req = delegate.Request(brief="b", to="claude", model=model, effort=effort, route={**route})
            self.assertEqual([x["rung"] for x in plan_mod._plan(req, paths(), cfg, 1)], up[n:n + 2])
        kw = {"to": "claude", "model": "haiku", "effort": "low", "route": route}
        now = nod.last_start(paths(), {"failures": 2, "tries": [{"rung": up[1]}]}, kw, cfg)
        self.assertEqual((f"claude:{now['model']}:{now['effort']}", now["escalate"]), (up[1], 0))
        self.assertEqual(nod.last_start(paths(), {"failures": 2, "tries": [{"rung": "codex:x:low"}]}, kw, cfg), {**kw, "escalate": 0})

    def test_a_limit_after_a_try_does_not_wipe_it_out(self):
        for said, starts in ((lambda n: "the same", 2), (lambda n: f"broken {'abcdefgh'[n]}", 3)):
            with self.subTest(starts=starts):
                self.as_shipped()
                (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ncrash_fallback = []\n", encoding="utf-8")
                self.nobody_else()
                word = f"w{starts}"
                self.answers(**{word: [x for n in range(8) for x in ({**FAILED, "summary": said(n)}, {"quota": 1})]})
                i = self.add(word)
                self.q("nod")
                for _ in range(5):
                    self.ccx("q", "run", *KEEP)
                    time.sleep(1.2)                                 # the limit is over
                it = self.item(i)
                self.assertEqual((it["status"], len(it["tries"])), ("failed", starts), it)

    def test_a_long_word_of_the_same_end_is_the_same(self):
        n, it = self.tried([{**FAILED, "summary": "it does not build " * 60}] * 9)
        self.assertEqual((n, it["status"]), (2, "failed"), it)

    def test_what_is_no_try_and_what_belongs_to_one(self):
        yes, it, cfg = object(), {"id": "q1", "failures": 0}, load_config(paths())
        end = lambda kind, why, m="m": {"kind": kind, "agent": "claude", "model": m, "error": why, "rung": m}      # noqa: E731
        rec = {"run_id": "r", "to": "claude", "kind": "failed", "error": "c", "attempts": [end("model", "not for you"), end("failed", "c")]}
        self.assertEqual(nod.after(yes, it, rec, "failed", None, cfg)["failures"], 1)
        first = {"attempts": [end("failed", "a"), end("ok", None)]}              # climbed once; the round after its review is no try of its own
        self.assertEqual(nod.after(yes, it, {**rec, "review_of": "r0"}, "failed", None, cfg, fixed=first)["failures"], 2)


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
        last = self.out(*GIVEN, "--bg", "look at a.py")
        self.assertIn(row["run"], last["done_before"])
        # the folder goes next: nothing may still write in it (#2365)
        self.assertEqual(self.out("show", last["run_id"], "--wait", "60")["status"], "done")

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

    def test_twice_in_one_plan_is_once_unless_it_says_again(self):
        self.go_file.touch()
        for more in ((), ("--lanes", "1"), ("--merge",)):
            before = len(list(self.top.glob("seen-*")))
            out = self.out(*self.plan({"id": "x", **self.TASK}, {"id": "y", **self.TASK}), *more)
            self.assertEqual((len(out["results"]), out["done_once"]["ids"]), (1, {"y": "x"}), out)
            out = self.out(*self.plan({"id": "x", **self.TASK}, {"id": "y", **self.TASK, "again": True}), *more)
            self.assertNotIn("done_once", out)
            self.assertEqual([r["ok"] for r in out["results"]], [True, True], out)
            self.assertGreater(len(list(self.top.glob("seen-*"))), before)


    def test_merged_ones_leave_out_what_somebody_else_does(self):
        small = {"to": "codex", "tier": "T1", "mode": "write", "minutes": 2, "review": "off"}         # these are merged
        self.go("run", *KEEP, *[f"--{k}={v}" for k, v in small.items()], "write b.py")
        self.working()
        rid = self.runs()[0]
        tasks = [{"id": x, **small, "brief": f"write {x}.py"} for x in "abc"]
        p = self.go(*self.plan(*tasks), "--merge")
        self.working(2)
        self.go_file.touch()
        out = json.loads(p.communicate(timeout=100)[0])
        a, b, c = out["results"]
        self.assertEqual((b.get("same_task"), "same_task" in a, "same_task" in c), (rid, False, False), out)
        self.assertEqual(json.dumps(out["merged"]).count('"b"'), 0, out["merged"])

    def test_the_answer_of_one_waited_for_names_it_too(self):
        self.go_file.touch()
        first = self.out(*GIVEN, "look at a.py")["run_id"]
        self.assertIn(first, self.out(*GIVEN, "--bg", "--wait", "60", "look at a.py")["done_before"])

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

    def test_merged_ones_keep_their_turn_until_their_follow_ups_are_over(self):
        self.project(**{"a.py": "x = 1\n"})
        at, seen = [], []

        def does(r, p):
            at.append(r.label)
            seen.append(len(at))
            time.sleep(0.3)
            at.remove(r.label)
            return {"run_id": r.run_id, "cwd": str(self.work), "attempts": []}

        def follow(rec, rs, ts, p, cfg):
            does(rs[0], p)
            return {"merged": {"run_id": rec["run_id"]}, "offline": None, "results": [{"ok": True} for _ in rs]}
        tasks = [{"id": f"{x}{n}", "to": "codex", "minutes": 60, "mode": "write", "review": "off", "brief": f"write {x}{n}", "cwd": str(self.work),
                  "worktree": False} for x in "ab" for n in (1, 2)]
        f = self.hub / "plan.json"
        f.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        with mock.patch.object(delegation, "run", does), mock.patch.object(delegation.merge, "finish", follow), \
                mock.patch.object(delegation.merge, "groups", lambda pairs, cfg: [[0, 1], [2, 3]]), mock.patch.object(delegation, "_out"):
            delegation.cmd_batch(cli.build_parser().parse_args(["batch", str(f), *KEEP, "--merge"]))
        self.assertEqual((len(seen), max(seen)), (4, 1))

    def test_one_that_waited_does_not_start_once_there_is_no_network(self):
        self.project(**{"a.py": "x = 1\n"})
        (self.work / "wip.txt").write_text("not committed", encoding="utf-8")
        f = self.hub / "plan.json"
        f.write_text(json.dumps({"tasks": [{"id": w, "to": "claude", "minutes": 60, "mode": "write", "review": "off", "brief": f"write {w}",
                                            "cwd": str(self.work)} for w in ("one", "two")]}), encoding="utf-8")
        for more, end in ((("--lanes", "2"), {"kind": "env"}), ((), {"offline": True}), (("--merge",), {"offline": True})):
            asked = []

            def does(r, p):
                asked.append(r.label)
                time.sleep(0.3)
                return {"run_id": r.run_id, "to": r.to, "tier": "T1", "cwd": str(self.work), "attempts": [], "ok": False, **end}
            with mock.patch.object(delegation, "run", does), mock.patch.object(delegation, "_out") as out, \
                    mock.patch.object(delegation.merge, "groups", lambda pairs, cfg: [[0], [1]]):
                delegation.cmd_batch(cli.build_parser().parse_args(["batch", str(f), *KEEP, *more]))
            rows = out.call_args[0][0]["results"]
            self.assertEqual((len(asked), sum("nothing new was started" in r.get("skipped", "") for r in rows)), (1, 1), (more, rows))

    def test_at_once_with_a_copy_each(self):
        self.project(**{"a.py": "x = 1\n"})
        out, together = self.batch()
        self.assertTrue(together, out)
        self.assertNotIn("shared_folder", out)

    def test_a_folder_in_it_is_the_same_place(self):
        self.project(**{"a.py": "x = 1\n"})
        (self.work / "sub").mkdir()
        self.assertFalse(self.at_once(self.work, self.work / "sub"))
        self.assertTrue(self.at_once(self.work, self.hub))

    def test_nor_do_two_work_in_one_folder_and_the_one_around_it_without_git(self):
        (one := self.hub / "plain" / "in").mkdir(parents=True)
        self.assertFalse(self.at_once(one.parent, one))
        self.assertFalse(self.at_once(one, one.parent))

    def at_once(self, one, two):
        turns = folderhold.Turns()
        ready, entered = threading.Event(), threading.Event()

        # Root discovery may be slow. Only decide after the other writer either
        # enters the folder or actually waits for the first writer to leave.
        wait = turns.free.wait

        def waiting(timeout=None):
            ready.set()
            return wait(timeout)

        def other():
            with turns.of(two):
                entered.set()
                ready.set()

        t = threading.Thread(target=other)
        with mock.patch.object(turns.free, "wait", waiting):
            with turns.of(one):
                t.start()
                observed = ready.wait(20)
                both = entered.is_set()
            t.join(20)
        self.assertTrue(observed, "other writer neither entered nor waited")
        self.assertFalse(t.is_alive())
        self.assertTrue(entered.is_set())
        return both


class TestARecordThatCannotBeRead(ListEnv):
    def test_a_damaged_one_is_named(self):
        self.answers(one=[wrote()])
        i = self.add("one")
        self.run_list()
        it = self.item(i)
        rec = paths().runs / it["run"] / "run.json"
        for text, live, named in (('{"label": "q:q1", "half', None, True), ("[]", it["run"], True), ("{ half", None, False)):
            rec.write_text(text, encoding="utf-8")               # the last: of other work, and damaged for ever
            unread: list[str] = []
            self.assertEqual(queueruns.item_runs(paths(), self.work, {**it, "live": live}, unread), [])
            self.assertEqual(unread, [it["run"]] if named else [], text)
        rec.unlink()
        unread = []
        queueruns.item_runs(paths(), self.work, it, unread)
        self.assertEqual(unread, [])                             # a folder without one never got that far


class TestALaterTryIsTheSameTask(ListEnv):
    def test_also_after_it_worked_in_a_copy(self):
        self.project(**{"a.py": "x = 1\n"})
        failed = [{**FAILED, "summary": f"broken {w}", "write": {"w.txt": "1"}} for w in ("here", "tree", "leaf")]
        self.answers(one=failed, two=[wrote(beside=["one", 3], write={"two.txt": "2"})])       # at work until the last try of "one"
        i, _ = self.add("one", "--mode", "write"), self.add("two", "--mode", "write")
        self.q("nod")
        self.ccx("q", "run", *KEEP)
        self.ccx("q", "run", *KEEP)
        self.assertEqual(len(self.asked("one")), 3)
        self.assertTrue(self.item(i)["worktree"])
        self.assertEqual(len(list((paths().state / "task-locks").glob("*.lock"))), 2, "one for each of the two pieces")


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
