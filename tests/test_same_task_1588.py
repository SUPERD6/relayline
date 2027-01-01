"""#1588: the same task started twice runs once while the first is still going. Fake CLIs only; the tests wait for a
state, with a deadline."""
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import FAKES, Env  # noqa: E402

from ccx.runners import pid_alive  # noqa: E402

RUN = ["run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off", "--mode", "read"]
BUSY = '''import os, runpy, sys, time
if "exec" in sys.argv:
    open({seen!r} + f"-{{os.getpid()}}-{{time.time_ns()}}", "x").close()      # a later one may get the number of one that ended
    end = time.monotonic() + 100
    while not os.path.exists({go!r}) and time.monotonic() < end:
        time.sleep(0.05)
sys.path.insert(0, os.path.dirname({fake!r}))
runpy.run_path({fake!r}, run_name="__main__")
'''


class Busy(Env):
    """A Codex that works until `go_file` is there."""

    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        self.go_file, seen = self.top / "go", self.top / "seen"
        fake = self.top / "busy_codex.py"
        fake.write_text(BUSY.format(seen=str(seen), go=str(self.go_file), fake=str(FAKES / "fake_codex.py")), encoding="utf-8")
        self.env |= {"CCX_CODEX_BIN": str(fake), "CCX_NO_AUTO_ARCHIVE": "1"}
        self.started = []

    def tearDown(self):
        self.go_file.touch()                                     # before the folder goes
        for p in self.started:
            p.communicate(timeout=120)
        super().tearDown()

    def start(self, *args):
        p = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *RUN, *args], cwd=self.work, text=True,
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        self.started.append(p)
        return p

    def until(self, what, deadline=40):
        end = time.monotonic() + deadline
        while time.monotonic() < end:
            if got := what():
                return got
            time.sleep(0.05)
        self.fail(f"it did not happen in {deadline} seconds\n" + self.as_it_is())

    def as_it_is(self):
        """For the log of a machine nobody can look at: what there is now, then what each command said (it is let go)."""
        out = [f"started an AI: {sorted(f.name for f in self.top.glob('seen-*'))}"]
        for d in sorted((self.hub / "ccx" / "runs").glob("*")):
            try:
                rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
                out.append(f"run {d.name}: {({k: rec.get(k) for k in ('state', 'kind', 'error')})}")
            except (OSError, ValueError, AttributeError) as e:              # none yet, or just being written
                out.append(f"run {d.name}: {e!r}, {sorted(x.name for x in d.glob('*'))}")
        was = [p.poll() for p in self.started]
        self.go_file.touch()
        for p, code in zip(self.started, was):
            try:
                said = "\n".join(x for x in p.communicate(timeout=30) if x)
            except (subprocess.TimeoutExpired, ValueError) as e:            # ValueError: read before
                said = repr(e)
            out.append(f"$ {' '.join(map(str, p.args[2:]))[:300]}\n  then: {'going on' if code is None else f'ended with {code}'}\n{said[-2000:]}")
        return "\n".join(out)

    def working(self, n=1):
        self.until(lambda: len(list(self.top.glob("seen-*"))) >= n)

    def said(self, *args):
        r = self.ccx(*RUN, *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def runs(self):
        return sorted(d.name for d in (self.hub / "ccx" / "runs").iterdir())


class TestSameTask(Busy):
    def test_the_second_one_is_told_which_run_does_it(self):
        first = self.start("look at a.py")
        self.working()
        for how in ((), ("--bg",), ("--max-usd", "3")):
            out = self.said(*how, "look at a.py")
            self.assertEqual((out["delegated"], out["same_task"]), (False, self.runs()[0]), out)
            self.assertEqual((out["run_id"], out["state"]), (out["same_task"], "running"))     # goes on with that one
            self.assertEqual(out["next"], f"ccx show {out['run_id']} --wait")
            self.assertIn("--again", out["again"])
            self.assertIn("no message comes", out["note"])
        self.assertEqual(len(self.runs()), 1)                    # nothing started, no empty folder left
        self.go_file.touch()
        self.assertEqual(json.loads(first.communicate(timeout=120)[0])["run_id"], self.runs()[0])
        self.assertTrue(self.said("look at a.py")["run_id"])     # it has ended: given again as before

    def test_one_given_again_soon_after_runs_and_is_told_which_run_did_it(self):
        self.go_file.touch()
        first = self.said("look at a.py")["run_id"]
        for how in ((), ("--bg",)):
            r = self.ccx(*RUN, *how, "look at a.py")
            self.assertNotEqual(json.loads(r.stdout)["run_id"], first, r.stderr)               # it runs
            self.assertIn(f"already ran and ended 0 min ago as run {first} (", r.stderr)
            first = json.loads(r.stdout)["run_id"]
        self.assertEqual(self.ccx("show", first, "--wait").returncode, 0)
        rec = json.loads((self.hub / "ccx" / "runs" / first / "run.json").read_text(encoding="utf-8"))
        self.until(lambda: not pid_alive(rec["ccx_pid"]))
        for other in (("--again", "look at a.py"), ("look at b.py",)):
            self.assertNotIn("already ran", self.ccx(*RUN, *other).stderr)
        for name in (self.hub / "ccx").rglob("task-locks/*.last"):                              # an hour later: not a slip
            os.utime(name, (time.time() - 3700,) * 2)
        self.assertNotIn("already ran", self.ccx(*RUN, "look at a.py").stderr)

    def test_one_that_is_then_refused_is_not_said_to_have_started(self):
        self.go_file.touch()
        self.said("look at a.py")
        self.assertEqual(self.ccx("config", "set", "security.allowed_models", "codex:gpt-none").returncode, 0)
        r = self.ccx(*RUN, "look at a.py")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(len(self.runs()), 1)
        self.assertIn("already ran", r.stderr)
        self.assertNotIn("started", r.stderr)

    def test_the_end_of_a_fix_round_is_its_end(self):
        """What is there now is the last round's, and that is the run to look at."""
        self.go_file.touch()
        first = self.said("look at a.py")["run_id"]
        rec = self.hub / "ccx" / "runs" / first / "run.json"
        old = json.loads(rec.read_text(encoding="utf-8"))
        last = rec.parent.with_name(first + "-2") / "run.json"
        last.parent.mkdir()
        last.write_text(json.dumps({**old, "run_id": last.parent.name, "review_of": first, "review_round": 1}), encoding="utf-8")
        rec.write_text(json.dumps({**old, "kind": "review_issues", "session_id": "s"}), encoding="utf-8")
        self.assertIn(f"as run {last.parent.name} (", self.ccx(*RUN, "look at a.py").stderr)

    def test_again_and_another_task_run(self):
        self.start("look at a.py")
        self.working()
        others = [("--again", "look at a.py"), ("look at b.py",), ("--label", "two", "look at a.py"),
                  ("--cwd", str(self.top), "look at a.py")]
        for o in others:
            self.start(*o)
        self.working(1 + len(others))

    def test_a_background_run_holds_it_and_a_late_one_ends_with_a_record(self):
        rid = self.said("--bg", "look at a.py")["run_id"]
        self.working()
        self.assertEqual(self.said("look at a.py")["same_task"], rid)
        late = self.hub / "ccx" / "runs" / "20260101-000000-late"      # its caller looked before the first one held it
        late.mkdir()
        (late / "bg.log").touch()
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), *RUN, "look at a.py"], cwd=self.work, text=True,
                           env={**self.env, "CCX_RUN_ID": late.name}, capture_output=True, encoding="utf-8")
        rec = json.loads((late / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["state"], rec["kind"]), ("finished", "refused"), r.stderr)
        self.assertIn(rid, rec["error"])
        self.go_file.touch()                                     # nobody waits for the detached one but this test
        self.assertEqual(self.ccx("show", rid, "--wait").returncode, 0)
        rec = json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8"))
        self.until(lambda: not pid_alive(rec["ccx_pid"]))

    def test_a_run_that_was_killed_does_not_keep_the_next_one_out(self):
        first = self.start("look at a.py")
        self.working()
        rid = self.runs()[0]
        record = self.hub / "ccx" / "runs" / rid / "run.json"
        self.until(lambda: json.loads(record.read_text(encoding="utf-8")).get("pid"))
        first.kill()
        first.wait(timeout=60)
        said = self.ccx(*RUN, "--bg", "look at a.py").stderr                    # its AI goes on: no word of going on with it
        self.assertIn(f"as run {rid}, whose ccx is gone while its AI ", said)
        self.assertNotIn("resume", said)
        self.go_file.touch()
        self.until(lambda: not pid_alive(json.loads(record.read_text(encoding="utf-8"))["pid"]))
        self.until(lambda: len(self.runs()) == 2 and self.ccx("show", self.runs()[1], "--wait").returncode == 0)
        r = self.ccx(*RUN, "--again", "look at a.py")
        self.assertTrue(json.loads(r.stdout).get("run_id"), r.stderr)

    def test_one_that_was_cut_off_is_named_with_the_way_to_go_on(self):
        self.go_file.touch()
        first = self.said("look at a.py")["run_id"]
        record = self.hub / "ccx" / "runs" / first / "run.json"
        done = json.loads(record.read_text(encoding="utf-8"))
        name = next((self.hub / "ccx").rglob("task-locks/*.last"))
        os.replace(name, name.with_suffix(".run"))                             # as a killed one leaves it, or Windows
        said = self.ccx(*RUN, "look at a.py").stderr                            # ...when the file was open just then
        self.assertIn(f"already ran and ended 0 min ago as run {first} (", said)
        self.assertNotIn("cut off", said)
        name = next((self.hub / "ccx").rglob("task-locks/*.last"))
        name.write_text(first, encoding="utf-8")
        os.replace(name, name.with_suffix(".run"))
        record.write_text(json.dumps({**done, "state": "running", "ccx_pid": 2 ** 30, "pid": None}), encoding="utf-8")
        for seen in (False, True):
            if seen:                                                           # as a look at it closes its record
                record.write_text(json.dumps({**done, "state": "interrupted", "kind": "interrupted", "ok": False}), encoding="utf-8")
                for f in (self.hub / "ccx").rglob("task-locks/*.last"):
                    f.write_text(first, encoding="utf-8")
            self.assertIn(f"was cut off, as run {first} (`ccx resume {first}`", self.ccx(*RUN, "look at a.py").stderr)

    def test_a_damaged_record_of_the_last_one_costs_no_run(self):
        self.go_file.touch()
        first = self.said("look at a.py")["run_id"]
        record = self.hub / "ccx" / "runs" / first / "run.json"
        record.write_text(json.dumps({**json.loads(record.read_text(encoding="utf-8")), "check": 3, "result": "x"}), encoding="utf-8")
        second = self.said("look at a.py")["run_id"]
        record = record.parent.with_name(second) / "run.json"
        for pid in ("x", 2 ** 70):
            done = json.loads(record.read_text(encoding="utf-8"))
            record.write_text(json.dumps({**done, "state": "running", "ccx_pid": pid}), encoding="utf-8")
            for f in (self.hub / "ccx").rglob("task-locks/*.last"):
                f.write_text(second, encoding="utf-8")
            self.assertTrue(self.said("look at a.py")["run_id"])

    def test_one_that_ends_while_the_next_waits_for_it_was_not_cut_off(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from ccx import same_task
        from ccx.commands import delegation
        from ccx.config import Paths
        p, a = Paths(self.hub), SimpleNamespace(again=False, bg=False)
        d = p.runs / "r1"
        d.mkdir(parents=True)
        write = lambda **k: (d / "run.json").write_text(json.dumps({"run_id": "r1", **k}), encoding="utf-8")  # noqa: E731
        write(state="running", ccx_pid=os.getpid())
        busy, go = threading.Event(), threading.Event()

        def first():
            with same_task.hold(p, "k") as note:
                note("r1")
                busy.set()
                go.wait(30)
                write(state="finished", ok=True, kind="ok")
        t = threading.Thread(target=first)
        t.start()
        busy.wait(30)
        real = same_task.last
        with mock.patch.object(same_task, "key", lambda *_: "k"), mock.patch.object(delegation, "_brief", lambda _: "x"), \
                mock.patch.object(same_task, "last", lambda *x: (real(*x), go.set())[0]), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, ExitStack() as held:
            self.assertFalse(delegation._still_going(p, a, held)[0])
        t.join()
        self.assertIn("already ran and ended 0 min ago as run r1 (", err.getvalue())

    def test_what_is_said_of_one_that_ended_just_then(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from ccx import same_task
        from ccx.commands import delegation
        from ccx.config import Paths
        a = SimpleNamespace(again=False, bg=False, caller="claude", grant="g1")
        with mock.patch.object(same_task, "key", lambda *_: "k"), mock.patch.object(delegation, "_brief", lambda _: "x"), \
                mock.patch.object(same_task, "hold", side_effect=same_task.Going("r1", ended=True)), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, mock.patch("sys.stderr", new_callable=io.StringIO), \
                ExitStack() as held:
            self.assertEqual(delegation._still_going(Paths(self.hub), a, held), (True, None))
        out = json.loads(out.getvalue())
        self.assertEqual((out["delegated"], out["run_id"], out["same_task"], out["state"]), (False, "r1", "r1", "finished"))
        self.assertEqual((out["why"], out["next"]), ("run r1 had this same task and ended just now; it was not given out a second time",
                                                      "ccx show r1 --wait"))

    def test_one_started_with_again_keeps_the_next_one_out(self):
        self.start("--again", "look at a.py")
        self.working()
        self.assertEqual(self.said("look at a.py")["same_task"], self.runs()[0])

    def test_a_sub_agent_is_not_told_to_wait_for_the_run_it_works_in(self):
        self.start("look at a.py")
        self.working()
        r = self.ccx(*RUN, "look at a.py", env={"CCX_DEPTH": "1", "CCX_PARENT_RUN": self.runs()[0]})
        self.assertIn("refusing to delegate from inside a sub-agent", r.stdout + r.stderr)
        self.assertNotIn("same_task", r.stdout)

    def test_other_words_of_the_person_make_it_another_task(self):
        for n in ("one", "two"):
            (self.work / n).write_text(n, encoding="utf-8")
        self.start("--user-words-file", "one", "look at a.py")
        self.working()
        self.start("--user-words-file", "two", "look at a.py")
        self.working(2)

    def test_nothing_is_left_of_a_run_that_did_not_start(self):
        r = self.ccx(*RUN, "--fork", "look at a.py")                # refused after its id was drawn
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.runs(), [])

    def test_a_run_that_stops_after_its_first_files_leaves_a_finished_record(self):
        r = self.ccx("run", "--new", "--from", "claude", "--to", "deepseek", "--model", "deepseek-flash", "--mode", "read", "a",
                     env={"DEEPSEEK_API_KEY": ""})                  # refused with its prompt already written
        self.assertNotEqual(r.returncode, 0)
        rid = self.runs()[0]
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "show", rid, "--wait"], cwd=self.work, env=self.env,
                           capture_output=True, encoding="utf-8", timeout=60)
        out = json.loads(r.stdout)
        self.assertIn("DEEPSEEK_API_KEY", json.dumps(out))
        r = self.ccx("resume", rid, "--from", "claude", "--model", "deepseek-flash", "go on")
        self.assertIn("was refused before it started", r.stdout + r.stderr)
        self.assertEqual(self.runs(), [rid])                        # and no second record of nothing

    def test_a_run_refused_with_its_settings_can_still_be_resumed(self):
        from ccx.config import Paths
        from ccx.delegate import NothingToResume, _restart_brief
        p = Paths(self.hub)
        d = p.runs / "20260101-000000-model"
        d.mkdir(parents=True)
        (d / "brief.md").write_text("look at a.py", encoding="utf-8")
        rec = {"run_id": d.name, "kind": "refused", "error": "not on the list", "mode": "read"}    # delegate.run's own
        self.assertIn("look at a.py", _restart_brief(p, rec, "go on"))
        with self.assertRaises(NothingToResume):
            _restart_brief(p, {**rec, "mode": None}, "go on")

    def test_whoever_waits_for_a_run_that_did_not_start_is_told(self):
        from types import SimpleNamespace

        from ccx.commands import delegation
        from ccx.config import Paths
        p = Paths(self.hub)
        d = p.runs / "20260101-000000-none"
        d.mkdir(parents=True)
        (d / f"waiting.{os.getpid()}").touch()
        a = SimpleNamespace(caller="claude", to="codex", tier="T1", cwd=str(self.work), label="")
        delegation._nothing_came(p, a, d.name)
        out = json.loads(self.ccx("show", d.name, "--wait").stdout)
        self.assertIn("before a sub-agent was started", json.dumps(out))
        (d / "run.json").write_text("{}", encoding="utf-8")         # a run that has its record is left alone
        delegation._nothing_came(p, a, d.name)
        self.assertEqual((d / "run.json").read_text(encoding="utf-8"), "{}")

    def test_a_dry_run_is_shown_all_the_same(self):
        self.start("look at a.py")
        self.working()
        self.assertTrue(self.said("--dry-run", "look at a.py").get("dry_run"))


class TestHold(unittest.TestCase):
    def setUp(self):
        import tempfile
        from types import SimpleNamespace
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p = SimpleNamespace(state=Path(t.name), runs=Path(t.name) / "runs")

    def test_of_many_at_once_one_gets_it(self):
        from ccx import same_task
        got, turned, gate = [], [], threading.Barrier(6)

        def one():
            gate.wait()
            try:
                with same_task.hold(self.p, "k") as note:
                    note("r1")
                    got.append(1)
                    while len(turned) < 5:
                        time.sleep(0.01)
            except same_task.Going as e:
                turned.append(e.run_id)
        ts = [threading.Thread(target=one) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        self.assertEqual((len(got), turned), (1, ["r1"] * 5))

    def test_one_that_asks_before_the_holder_has_a_name_waits_for_it(self):
        from ccx import same_task
        turned = []

        def ask():
            try:
                with same_task.hold(self.p, "k"):
                    pass
            except same_task.Going as e:
                turned.append(e.run_id)
        with same_task.hold(self.p, "k") as note:
            t = threading.Thread(target=ask)
            t.start()
            time.sleep(same_task.WAIT_S + 0.5)                   # it has given up on the lock and looks for the name
            note("r1")
            t.join(60)
        self.assertEqual(turned, ["r1"])

    def gives_up_as_it_ends(self, name="k", record=True, then=lambda: None, **how):
        """What the next one gets when run r1 ends at the very moment it gives up waiting: the Going, or None (it holds the task)."""
        from ccx import oslock, same_task
        first, real, left = same_task.hold(self.p, name), oslock.take, [1]
        first.__enter__()("r1")
        if record:
            (self.p.runs / "r1").mkdir(parents=True, exist_ok=True)
            (self.p.runs / "r1" / "run.json").write_text("{}", encoding="utf-8")

        def take(lock, wait, held):
            if not left:
                return real(lock, wait, held)
            left.clear()
            first.__exit__(None, None, None)
            then()
            raise held()
        with mock.patch.object(oslock, "take", take):
            try:
                with same_task.hold(self.p, name, **how):
                    return None
            except same_task.Going as e:
                return e

    def test_one_that_gives_up_as_the_holder_ends_is_told_which_run_had_it(self):
        from ccx import same_task
        for n, (before, how) in enumerate(((None, {}), ("r0", {}), ("r0", {"at_once": True}))):
            with self.subTest(before=before, **how):
                if before:
                    with same_task.hold(self.p, f"k{n}") as note:
                        note(before)
                e = self.gives_up_as_it_ends(f"k{n}", **how)
                self.assertEqual((e.run_id, str(e)), ("r1", "run r1 had this same task and ended just now"))

    def test_one_that_was_turned_down_before_it_ran_leaves_the_task_to_the_next(self):
        self.assertIsNone(self.gives_up_as_it_ends(record=False))

    def test_a_third_one_that_has_it_by_then_is_the_one_named(self):
        from ccx import same_task
        third, note, real = same_task.hold(self.p, "k"), [], time.sleep

        def sleep(seconds):                                      # it takes its name a moment after the task
            if note:
                note.pop()("r3")
            real(seconds)
        try:
            with mock.patch.object(same_task.time, "sleep", sleep):
                e = self.gives_up_as_it_ends(then=lambda: note.append(third.__enter__()))
        finally:
            third.__exit__(None, None, None)
        self.assertEqual((e.run_id, str(e)), ("r3", "run r3 is doing this same task right now"))

    def test_a_name_that_could_not_be_read_at_first_is_not_taken_for_a_new_one(self):
        from ccx import same_task
        with same_task.hold(self.p, "k") as note:
            note("r0")
        real, first = Path.read_text, [1]

        def read(f, *a, **k):
            if f.suffix == ".last" and first:
                first.clear()
                raise PermissionError(13, "Permission denied")
            return real(f, *a, **k)
        with same_task.hold(self.p, "k"), mock.patch.object(Path, "read_text", read), mock.patch.object(same_task, "WAIT_S", 0.1), \
                mock.patch.object(same_task, "NAME_S", 0.2), self.assertRaises(same_task.Going) as e, same_task.hold(self.p, "k"):
            pass
        self.assertIsNone(e.exception.run_id)

    def test_an_older_run_is_not_named_for_a_holder_without_a_name(self):
        from ccx import same_task
        with same_task.hold(self.p, "k") as note:
            note("r0")
        with same_task.hold(self.p, "k"), mock.patch.object(same_task, "WAIT_S", 0.1), \
                mock.patch.object(same_task, "NAME_S", 0.2), self.assertRaises(same_task.Going) as e, same_task.hold(self.p, "k"):
            pass
        self.assertIsNone(e.exception.run_id)

    def test_where_nothing_can_be_locked_the_run_goes_on(self):
        from ccx import same_task
        (self.p.state / "task-locks").write_text("a file in its place", encoding="utf-8")
        with same_task.hold(self.p, "k") as note:
            note("r1")

    def test_an_error_inside_lets_go_and_is_passed_on(self):
        from ccx import same_task
        with self.assertRaises(KeyError), same_task.hold(self.p, "k"):
            raise KeyError
        with same_task.hold(self.p, "k") as note:
            note("r1")
        self.assertEqual(sorted(f.name for f in (self.p.state / "task-locks").iterdir()), ["k.last", "k.lock"])
        self.assertEqual(same_task.last(self.p, "k")[0], "r1")


if __name__ == "__main__":
    unittest.main()
