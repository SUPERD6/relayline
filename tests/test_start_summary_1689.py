"""#1689: the session start's history-wide counts and upkeep run in a small detached process with its own lock; the
hook schedules it as it begins and reads only small files (the waiting count's cache, start-summary.json). Synthetic
hubs and fake CLIs only; the processes a test starts are its own, waited for or killed by their handle."""
import io
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ability, hooktimeout, needsyou, oslock, start_summary as ss, startup_maintenance, waitcount  # noqa: E402
from ccx.commands.memory import cmd_mem  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Held(Exception):
    pass


class Base(Env):
    def setUp(self):
        super().setUp()
        os.environ["CCX_NO_START_ARCHIVE"] = "1"
        os.environ.pop("CCX_NO_START_SUMMARY", None)
        self.p = Paths(self.hub)
        rows = []
        for i in range(12):
            rid = f"r{i:03d}"
            d = self.p.runs / rid
            d.mkdir(parents=True)
            rec = {"run_id": rid, "to": "codex", "mode": "read", "cwd": str(self.work), "state": "finished", "ok": True,
                   "ts": time.time() - 90000 - i, "attempts": [{"agent": "codex", "rung": "codex:gpt-6-luna:low",
                                                                "model": "gpt-6-luna", "effort": "low"}]}
            (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            rows.append({"run_id": rid, "to": "codex", "ts": rec["ts"], "ok": True, "status": "done", "tier": "T1",
                         "rungs": ["codex:gpt-6-luna:low"]})
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.old_cwd = os.getcwd()
        os.chdir(self.work)
        self.held = []

    def tearDown(self):
        for f in self.held:
            oslock.let_go(f)
        os.chdir(self.old_cwd)
        super().tearDown()

    def start(self, peek=False) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cmd_mem(SimpleNamespace(mem_cmd="delta", as_="codex", peek=peek, full=False)), 0)
        return buf.getvalue()

    def summary(self, **change):
        s = ss.compute(self.p)
        s.update(change)
        ss.summary_file(self.p).write_text(json.dumps(s), encoding="utf-8")
        return s

    def cache(self, n, at):
        """The waiting count's cache as the process leaves it, `at` when it counted."""
        (self.p.state / waitcount.FILE).write_text(json.dumps({"n": n, "at": at, "ledger": waitcount.book(self.p)}),
                                                   encoding="utf-8")

    def errors(self):
        f = hooktimeout.error_log(self.p)
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return {(r["cmd"], r["step"]) for r in rows}

    def hold(self):
        """Hold the process's lock, as a running process does."""
        f = oslock.take(self.p.state / ss.LOCK, 0, Held)
        self.held.append(f)                          # let go in tearDown, before the hub is removed
        return f


class TestTheHook(Base):
    def test_with_the_process_the_hook_walks_no_history(self):
        with mock.patch.object(ss, "schedule", return_value=True) as sched, \
             mock.patch.object(ability, "_stat", wraps=ability._stat) as stat, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts:
            self.start()
        sched.assert_called_once()
        verdicts.assert_not_called()                 # the process does the upkeep, not the hook
        self.assertEqual(stat.call_count, 0)

    def test_the_process_does_the_upkeep_and_writes_the_counts(self):
        self.cache(42, time.time())                  # young: still counted again (the next start reads it)
        with mock.patch.object(ability, "_stat", wraps=ability._stat) as stat:
            self.assertEqual(ss.main([str(self.hub)]), 0)
        self.assertGreaterEqual(stat.call_count, 12 * 2)
        s = ss.load(self.p)
        self.assertNotIn("waiting", s)               # one place for that number: its cache
        self.assertEqual(s["projects"]["n"], 0)
        self.assertEqual(waitcount.cached(self.p, 60)[0], needsyou.waiting(self.p))
        self.assertFalse(ss.busy(self.p))

    def test_main_s_new_upkeep_moves_with_it_and_stays_out_of_the_hook(self):
        from ccx import newmodels
        startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)          # due
        with mock.patch.object(ss, "schedule", return_value=True), \
             mock.patch.object(newmodels, "check_later") as models, \
             mock.patch.object(startup_maintenance, "_prune_now_readers") as prune:
            self.start()
            models.assert_not_called()                # the hook only schedules the archive worker
            prune.assert_not_called()
            startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
            self.assertEqual(ss.main([str(self.hub)]), 0)
            models.assert_called_once()               # the new-models check and, when due, the now-readers cleanup
            prune.assert_called_once()
            self.assertEqual(ss.main([str(self.hub)]), 0)
            self.assertEqual(prune.call_count, 1)     # not due again within 10 minutes

    def test_counts_only_does_no_upkeep(self):
        with mock.patch.object(ability, "_stat", wraps=ability._stat) as stat, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts:
            startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)       # due: still not done here
            self.assertEqual(ss.main([str(self.hub), "--counts-only"]), 0)
        verdicts.assert_not_called()
        self.assertEqual(stat.call_count, 0)
        self.assertIn("projects", ss.load(self.p))
        self.assertIsNotNone(waitcount.cached(self.p, 60))

    def test_a_cached_count_is_read_not_counted_and_says_when(self):
        at = time.time() - 120
        self.cache(3, at)
        with mock.patch.object(ss, "schedule", return_value=True), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=AssertionError("counted at start")):
            out = self.start()
        self.assertIn("3 item(s) wait for you", out)
        self.assertIn("counted " + ss.clock(at), out)

    def test_a_count_over_ten_minutes_old_is_counted_on_the_spot_process_or_not(self):
        for off in (False, True):
            with self.subTest(process_off=off):
                if off:
                    os.environ["CCX_NO_START_SUMMARY"] = "1"
                self.cache(3, time.time() - waitcount.WAITING_TTL_S - 5)    # the process did not refresh it
                with mock.patch.object(ss, "schedule", return_value=True), \
                     mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(6))) as counted:
                    out = self.start(peek=True)
                counted.assert_called_once()
                self.assertIn("6 item(s)", out)

    def test_a_new_run_folder_alone_is_not_counted_again(self):
        self.cache(3, time.time())
        time.sleep(0.05)
        (self.p.runs / "r998").mkdir()               # a run just started: running, not counted (#1520's key)
        with mock.patch.object(ss, "schedule", return_value=True), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=AssertionError("counted at start")):
            self.assertIn("3 item(s)", self.start())

    def test_a_changed_ledger_is_counted_on_the_spot(self):
        self.cache(3, time.time())
        time.sleep(0.05)
        with open(self.p.ledger, "a", encoding="utf-8") as f:      # a run ended or was judged since
            f.write(json.dumps({"run_id": "r999", "to": "codex", "ts": time.time()}) + "\n")
        with mock.patch.object(ss, "schedule", return_value=True), \
             mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(7))) as counted:
            out = self.start()
        counted.assert_called_once()
        self.assertIn("7 item(s)", out)

    def test_the_project_count_is_read_until_the_catalog_changes(self):
        cat = self.p.state / "projects.json"
        cat.write_text(json.dumps({"projects": [{"name": "a", "path": str(self.work)}]}), encoding="utf-8")
        at = time.time() - 60
        self.summary(projects={"n": 99, "at": at, "key": ss.projects_key(self.p)})
        with mock.patch.object(ss, "schedule", return_value=True):
            self.assertIn("99 projects, counted " + ss.clock(at), self.start(peek=True))
            time.sleep(0.05)
            cat.write_text(json.dumps({"projects": [{"name": "a", "path": str(self.work)},
                                                    {"name": "b", "path": str(self.work)}]}), encoding="utf-8")
            self.assertIn("2 projects", self.start(peek=True))      # a scan since: counted on the spot

    def test_a_too_old_summary_is_counted_on_the_spot_and_the_upkeep_left_to_the_process(self):
        old = time.time() - ss.STALE_S - 5
        self.summary(at=old, projects={"n": 99, "at": old})
        from ccx import projects
        startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
        with mock.patch.object(ss, "schedule", return_value=True) as sched, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts, \
             mock.patch.object(projects, "load", wraps=projects.load) as load:
            out = self.start()
        load.assert_called()
        verdicts.assert_not_called()                 # the first start after a long break: the coldest disk
        sched.assert_called_once_with(self.p, counts_only=False, s=mock.ANY)     # the process does the upkeep
        self.assertNotIn("99 projects", out)
        self.assertIn("the background start count is from " + ss.clock(old) + ", over 6 hours old; this start "
                      "counted the projects itself]", out)       # the waiting count's cache was young: not counted

    def test_a_process_that_left_without_writing_hands_the_upkeep_back_and_is_said(self):
        self.summary(at=time.time() - 600)
        then = time.time() - ss.LATE_S - 5
        ss.scheduled_file(self.p).write_text("1", encoding="utf-8")
        os.utime(ss.scheduled_file(self.p), (then, then))
        with mock.patch.object(ss, "schedule", return_value=True) as sched, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts:
            startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
            out = self.start()
        verdicts.assert_called_once()                # done in the hook, as before #1689
        sched.assert_called_once_with(self.p, counts_only=True, s=mock.ANY)
        self.assertIn("left without a result", out)
        self.assertNotIn("counted", out.split("background start count")[1])    # both numbers were young

    def test_a_slow_process_is_left_alone_not_reported_late(self):
        self.summary(at=time.time() - 600)
        then = time.time() - ss.LATE_S - 5            # scheduled long ago, still holding its lock
        ss.scheduled_file(self.p).write_text("1", encoding="utf-8")
        os.utime(ss.scheduled_file(self.p), (then, then))
        self.hold()
        self.assertTrue(ss.busy(self.p))
        with mock.patch.object(ss, "subprocess") as sp, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts:
            startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
            out = self.start()
        sp.Popen.assert_not_called()                 # no second one
        verdicts.assert_not_called()                 # nor the upkeep beside it
        self.assertNotIn("left without a result", out)
        self.assertIn("begun at " + ss.clock(then) + " is still running; none started this time]", out)

    def test_switched_off_the_hook_does_it_all_as_before(self):
        self.summary()
        os.environ["CCX_NO_START_SUMMARY"] = "1"
        self.assertEqual(ss.load(self.p), {})        # an old summary is not used either
        startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)      # the upkeep is due again
        with mock.patch.object(ss, "subprocess") as sp, \
             mock.patch.object(ability, "_stat", wraps=ability._stat) as stat:
            self.assertFalse(ss.schedule(self.p))
            self.start()
        sp.Popen.assert_not_called()
        self.assertGreaterEqual(stat.call_count, 12 * 2)

    def test_peek_starts_nothing(self):
        with mock.patch.object(ss, "subprocess") as sp:
            self.start(peek=True)
        sp.Popen.assert_not_called()


class TestTheProcess(Base):
    def test_a_second_one_leaves_while_the_first_holds_the_lock(self):
        self.hold()
        with mock.patch.object(ss, "compute", side_effect=AssertionError("ran beside another")):
            self.assertEqual(ss.run(self.p), 0)
        self.assertFalse(ss.summary_file(self.p).exists())

    def test_it_waits_a_moment_for_its_lock_and_leaves_quietly_when_another_has_it(self):
        import threading
        f = self.hold()
        threading.Timer(0.2, oslock.let_go, (f,)).start()     # a start that looked whether it is busy
        self.held.remove(f)
        self.assertEqual(ss.main([str(self.hub), "--counts-only"]), 0)
        self.assertTrue(ss.summary_file(self.p).exists())
        ss.summary_file(self.p).unlink()
        self.hold()                                   # another one, for longer than LOCK_WAIT_S
        t = time.monotonic()
        self.assertEqual(ss.main([str(self.hub), "--counts-only"]), 0)
        self.assertGreaterEqual(time.monotonic() - t, ss.LOCK_WAIT_S - 0.05)
        self.assertFalse(ss.summary_file(self.p).exists())
        self.assertEqual(self.errors(), set())       # by design, not an error

    def test_temporary_files_a_process_that_gave_up_left_are_removed(self):
        self.p.state.mkdir(parents=True, exist_ok=True)
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=ROOT)   # a live writer
        try:
            self._sweep_with(live)
        finally:
            live.kill()
            live.wait(timeout=30)

    def _sweep_with(self, live):
        old, young = time.time() - ss.TMP_KEEP_S - 60, time.time() - 60
        dead = 2147480000        # never given out: a low number may be, before the sweep looks (#2011)
        from ccx.runners import pid_alive
        self.assertFalse(pid_alive(dead))
        files = {}
        for name, at in ((f"start-summary.json.{dead}.tmp", young),      # its writer is dead
                         (f"waiting-count.json.{live.pid}.tmp", old),    # over an hour: its pid was reused
                         (f"start-summary.json.{live.pid}.tmp", young),  # a live writer's
                         (f"other.json.{dead}.tmp", old)):                # not the process's file
            files[name] = self.p.state / name
            files[name].write_text("{", encoding="utf-8")
            os.utime(files[name], (at, at))
        self.assertEqual(ss.main([str(self.hub), "--counts-only"]), 0)
        self.assertEqual(sorted(n for n, f in files.items() if f.exists()),
                         sorted([f"other.json.{dead}.tmp", f"start-summary.json.{live.pid}.tmp"]))

    def test_its_own_lock_not_the_archive_lock(self):
        from ccx import sessionguard
        with sessionguard.lock(self.p, timeout=1):     # an archive worker busy: the summary is still made
            self.assertEqual(ss.run(self.p), 0)
        self.assertTrue(ss.summary_file(self.p).exists())

    def test_a_failing_step_is_recorded_for_doctor_and_the_rest_still_written(self):
        with mock.patch("ccx.delegate.soft_verdicts", side_effect=RuntimeError("fixture")), \
             mock.patch.object(needsyou, "waiting_runs", side_effect=RuntimeError("fixture")):
            self.assertEqual(ss.main([str(self.hub)]), 0)
        self.assertIn("projects", ss.load(self.p))
        self.assertIsNone(waitcount.cached(self.p, 3600))
        self.assertEqual(self.errors(), {("start summary", "implicit verdicts"), ("start summary", "waiting items")})

    def test_files_it_cannot_write_are_recorded(self):
        with mock.patch.object(ss, "write", side_effect=PermissionError("fixture")):
            self.assertEqual(ss.main([str(self.hub), "--counts-only"]), 0)
        self.assertFalse(ss.summary_file(self.p).exists())
        self.assertEqual(self.errors(), {("start summary", "waiting items"), ("start summary", "start summary file")})

    def test_what_it_raises_is_recorded(self):
        with mock.patch.object(ss, "run", side_effect=RuntimeError("fixture")):
            self.assertEqual(ss.main([str(self.hub)]), 1)
        self.assertEqual(self.errors(), {("start summary", "start summary")})

    def test_a_stuck_one_gives_up_and_the_next_start_takes_over(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from ccx import start_summary as ss; "
                "ss.DEADLINE_S = 1; ss.compute = lambda p, counts_only=False: time.sleep(120); "
                "sys.exit(ss.main(sys.argv[2:]))")
        child = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(self.hub)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            for _ in range(400):                      # it takes the lock first
                if ss.busy(self.p):
                    break
                time.sleep(0.05)
            self.assertTrue(ss.busy(self.p))
            self.assertEqual(child.wait(timeout=60), 3)    # left at its deadline, not after the 120 s
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=30)
            child.stderr.close()
        self.assertIn(("start summary", "start summary deadline"), self.errors())
        self.assertFalse(ss.busy(self.p))            # its lock went with it
        then = time.time() - ss.LATE_S - 5           # the start that scheduled it, a while ago
        ss.scheduled_file(self.p).write_text(str(child.pid), encoding="utf-8")
        os.utime(ss.scheduled_file(self.p), (then, then))
        with mock.patch.object(ss, "schedule", return_value=True) as sched, \
             mock.patch("ccx.delegate.soft_verdicts") as verdicts:
            startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
            out = self.start()
        verdicts.assert_called_once()
        sched.assert_called_once_with(self.p, counts_only=True, s=mock.ANY)
        self.assertIn("left without a result", out)

    def test_a_young_summary_is_not_made_again(self):
        self.summary()
        with mock.patch.object(ss, "subprocess") as sp:
            self.assertTrue(ss.schedule(self.p))
        sp.Popen.assert_not_called()

    def scheduled(self, counts_only):
        """schedule() for real; its process, by its handle, waited for. Returns the argv it was started with."""
        children, argv = [], []
        real = subprocess.Popen

        def start(a, *rest, **k):
            child = real(a, *rest, **k)
            children.append(child)
            argv.append(list(a))
            return child
        with mock.patch.object(ss.subprocess, "Popen", start):
            self.assertTrue(ss.schedule(self.p, counts_only=counts_only))
        self.assertEqual(len(children), 1)
        self.assertEqual(ss.scheduled_file(self.p).read_text(encoding="utf-8"), str(children[0].pid))
        try:
            self.assertEqual(children[0].wait(timeout=60), 0)
        finally:
            if children[0].poll() is None:
                children[0].kill()
                children[0].wait(timeout=30)
        return argv[0]

    def test_scheduled_for_real_it_writes_the_summary(self):
        argv = self.scheduled(False)
        self.assertEqual(argv[1:3], ["-c", ss.BOOT])
        s = ss.load(self.p)
        self.assertIn("projects", s)
        self.assertEqual(waitcount.cached(self.p, 60)[0], needsyou.waiting(self.p))
        self.assertTrue(startup_maintenance.stamp_file(self.p).exists())      # it did the upkeep
        self.assertIsNone(ss.late(self.p, s))
        self.assertEqual(self.errors(), set())

    def test_scheduled_for_real_counts_only_does_no_upkeep(self):
        startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)
        argv = self.scheduled(True)
        self.assertEqual(argv[-1], "--counts-only")
        self.assertIn("projects", ss.load(self.p))
        self.assertEqual(waitcount.cached(self.p, 60)[0], needsyou.waiting(self.p))
        self.assertFalse(startup_maintenance.stamp_file(self.p).exists())     # the hook did it, not this one
        self.assertEqual(self.errors(), set())

    PROBE = ("import json\nprint(json.dumps({'path': sys.path, 'ccx': start_summary.__file__, "
             "'queue': __import__('queue').__file__, 'futures': bool(__import__('concurrent.futures'))}))\n")

    def boot(self, pythonpath=None, root=ROOT, code=None, cap=hooktimeout.ERROR_LOG_CAP, shadow=True, *rest):
        """BOOT's start in a child as schedule() makes it (its working folder the state folder), ending in a report
        of what it imported instead of the process itself."""
        argv, env = ss.command(self.p)
        self.assertEqual(argv[1:6], ["-c", ss.BOOT, str(ROOT), str(hooktimeout.error_log(self.p)),
                                     str(hooktimeout.ERROR_LOG_CAP)])                  # the cap note() keeps
        self.assertEqual(env.get("PYTHONPATH"), os.environ.get("PYTHONPATH"))    # left as it is
        env.pop("PYTHONPATH", None)
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        self.p.state.mkdir(parents=True, exist_ok=True)
        shadow_file = self.p.state / "queue.py"     # a file in the working folder must not hide the stdlib's
        if shadow:
            shadow_file.write_text("raise ImportError('a file in the state folder')\n", encoding="utf-8")
        else:
            shadow_file.unlink(missing_ok=True)
        r = subprocess.run([sys.executable, "-c", code or ss.BOOT_PREP + self.PROBE, str(root),
                            str(hooktimeout.error_log(self.p)), str(cap), *rest], cwd=self.p.state, env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r

    def report(self, **k):
        r = self.boot(**k)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        here = str(ROOT.resolve())
        self.assertNotIn("", got["path"])           # the state folder is not searched
        on_path = [str(Path(x).resolve()) for x in got["path"]].count(here)
        given = k.get("pythonpath") and str(Path(self.p.state, k["pythonpath"]).resolve()) == here
        got["inserted"] = on_path > (1 if given else 0) and str(Path(got["path"][0]).resolve()) == here
        self.assertEqual(Path(got["ccx"]).resolve(), (ROOT / "ccx" / "start_summary.py").resolve())
        self.assertNotIn(str((ROOT / "ccx").resolve()), [str(Path(x).resolve()) for x in got["path"] if x])
        import sysconfig
        self.assertEqual(Path(got["queue"]).resolve().parent, Path(sysconfig.get_paths()["stdlib"]).resolve())
        self.assertTrue(got["futures"])
        return got

    def test_a_checkout_gets_its_parent_put_first(self):
        got = self.report()
        if not got["inserted"]:              # an editable install of this checkout: found as it is, rightly
            self.skipTest("this checkout is installed in this Python")
        self.assertTrue(got["inserted"])

    def test_a_wheel_install_is_imported_as_it_is(self):
        """The child finds this copy by itself (as an installed wheel, here through PYTHONPATH): sys.path untouched,
        so a site-packages parent never goes before the standard library."""
        got = self.report(pythonpath=str(ROOT))
        self.assertFalse(got["inserted"])
        self.assertEqual([str(Path(x).resolve()) for x in got["path"] if x].count(str(ROOT.resolve())), 1)

    def test_a_relative_pythonpath_is_judged_where_the_child_runs(self):
        """`.` found ccx in the starting process's folder, not in the child's (the state folder)."""
        got = self.report(pythonpath=".", shadow=False)    # `.` asks for that folder: a file there is the person's
        if not got["inserted"]:              # an editable install of this checkout: found as it is, rightly
            self.skipTest("this checkout is installed in this Python")
        argv, env = ss.command(self.p, counts_only=True)
        env["PYTHONPATH"] = "."
        r = subprocess.run(argv, cwd=self.p.state, env=env, capture_output=True, text=True, encoding="utf-8",
                           timeout=60)                 # the real start, end to end
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("projects", ss.load(self.p))
        self.assertEqual(self.errors(), set())

    def test_a_failed_import_is_recorded_for_doctor(self):
        bad = self.hub.parent / "broken-copy"
        (bad / "ccx").mkdir(parents=True, exist_ok=True)
        (bad / "ccx" / "__init__.py").write_text("raise ModuleNotFoundError('fixture')\n", encoding="utf-8")
        r = self.boot(root=bad, code=ss.BOOT)          # a copy whose import fails, put first since it is not found
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.errors(), {("start summary", "start summary import")})
        row = json.loads(hooktimeout.error_log(self.p).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["type"], row["n"]), ("ModuleNotFoundError", 1))
        size = hooktimeout.error_log(self.p).stat().st_size
        r = self.boot(root=bad, code=ss.BOOT, cap=size)  # full: failing again adds nothing
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(hooktimeout.error_log(self.p).stat().st_size, size)


class TestCounts(Base):
    def test_clock(self):
        now = time.time()
        self.assertEqual(ss.clock(now), time.strftime("%H:%M", time.localtime(now)))
        self.assertEqual(ss.clock(now - 3 * 86400), time.strftime("%m-%d %H:%M", time.localtime(now - 3 * 86400)))

    def test_a_broken_summary_counts_as_none(self):
        for bad in ("not json", "[]", json.dumps({"v": 99, "at": time.time()}), json.dumps({"v": 1, "at": "x"}),
                    json.dumps({"v": 1, "at": time.time() + 3600}), "[" * 100000):
            ss.summary_file(self.p).write_text(bad, encoding="utf-8")
            self.assertEqual(ss.load(self.p), {})

    def test_a_bad_waiting_cache_is_counted_again(self):
        for c in ({"n": "3"}, {"n": -1}, {"n": True}, {"n": 3, "at": time.time() + 3600}, {"n": 3, "ledger": [1, 0]}):
            with self.subTest(c=c), mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(5))):
                (self.p.state / waitcount.FILE).write_text(
                    json.dumps({"at": time.time(), "ledger": waitcount.book(self.p), **c}), encoding="utf-8")
                self.assertEqual(waitcount.waiting_count(self.p)[0], 5)

    def test_a_busy_lock_is_seen_and_a_free_one_left_free(self):
        self.assertFalse(ss.busy(self.p))
        self.assertFalse(ss.busy(self.p))            # the check itself does not keep it
        self.hold()
        self.assertTrue(ss.busy(self.p))

    def test_a_lock_held_long_after_the_last_process_had_to_give_up_is_another_start_not_a_process(self):
        then = time.time() - ss.DEADLINE_S - ss.SCHEDULE_GAP_S - 5
        ss.scheduled_file(self.p).write_text("1", encoding="utf-8")
        os.utime(ss.scheduled_file(self.p), (then, then))
        self.hold()                                  # as another start's `busy` holds it for a moment
        self.assertFalse(ss.busy(self.p))
        os.utime(ss.scheduled_file(self.p))
        self.assertTrue(ss.busy(self.p))             # scheduled just now: that one is counting
