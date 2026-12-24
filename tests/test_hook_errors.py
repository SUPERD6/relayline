"""#971: a hook step that failed and was swallowed, or damaged records a hook skipped, leave one line in
ccx/hook-errors.jsonl (time, command, step, type name, count; never words, records or paths), and `ccx doctor` counts
them. Only a hook command records, so these tests go through `cli.main` (or hooktimeout.run, which it calls), with a
time limit above 0 so the command runs in the hook's worker thread, as it does for real."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from test_ccx import Env, ROOT
from ccx import (archive_worker, board, cli, context, delegate, hookbudget, hooktimeout, learn, memory, memsuggest,
                 needsyou, project, projects, queue, relay_hint, startup_maintenance, wake)
from ccx import commands
from ccx.ability import _lock
from ccx.commands import memory as cmd_memory
from ccx.config import Paths
from ccx.doctor import shown_rows

FIELDS = {"at", "cmd", "step", "type", "n"}
SECRET = "SECRET-TOKEN C:\\private\\notes.txt"
NOTE = {"seq": 1, "by": "codex", "topic": "api", "text": "a good note"}
MSG = {"id": 1, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": "hello"}


class Stdin(io.StringIO):
    def isatty(self):
        return False


def boom(*a, **k):
    raise RuntimeError(SECRET)


def write(f, recs):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")


class Hooks(Env):
    def setUp(self):
        super().setUp()
        os.environ["CCX_HOOK_TIMEOUT_S"] = "20"      # conftest sets 0, which skips the worker thread and its budget
        os.environ.pop("CCX_NO_BENCH_REFRESH", None)  # the maintenance code runs; nothing is started (below)
        os.environ["CCX_NO_START_SUMMARY"] = "1"      # #1689: the upkeep steps run in the hook, as they record here;
        #                                               test_start_summary_1689 records them from the process
        cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, cwd)
        self.p = Paths(self.hub)

        real = subprocess.Popen

        class Child:
            def __init__(self, *a, **k):
                pass

            def wait(self, *a, **k):
                return 0

        class Popen(real):                           # a detached worker (its output thrown away) is not started
            def __new__(cls, args, *a, **k):
                if k.get("stdout") == subprocess.DEVNULL:
                    return Child()
                return super().__new__(cls)

        patch = mock.patch.object(subprocess, "Popen", Popen)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        os.chdir(ROOT)                               # Windows cannot remove the folder we are in
        super().tearDown()

    def hook(self, *argv, stdin=None):
        """(exit code, stdout, stderr) of one ccx command, run as `ccx` runs it."""
        if stdin is None:
            stdin = json.dumps({"session_id": "s1", "cwd": str(self.work), "prompt": "hi"})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", Stdin(stdin)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def records(self):
        f = hooktimeout.error_log(self.p)
        if not f.exists():
            return []
        return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]

    def what(self):
        return [(r["cmd"], r["step"], r["type"], r["n"]) for r in self.records()]

    def forget(self):
        hooktimeout.error_log(self.p).unlink(missing_ok=True)
        startup_maintenance.stamp_file(self.p).unlink(missing_ok=True)      # #1288: the upkeep is due again at the next start
        (self.p.state / "waiting-count.json").unlink(missing_ok=True)       # #1520: count the waiting items again

    def make_project(self):
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        project.init(self.work)

    def enable_relay(self):
        rc, out, err = self.hook("config", "set", "relay.enabled", "true")
        self.assertEqual(rc, 0, out + err)


class TestWhatIsRecorded(Hooks):
    TURN = ("turn", "--as", "claude")
    DELTA = ("mem", "delta", "--as", "claude")

    def test_the_long_conversation_hint(self):
        with mock.patch.object(context, "hint", boom):
            rc, out, err = self.hook(*self.TURN)
        self.assertEqual((rc, err), (0, "ccx turn: long-conversation hint skipped (RuntimeError)\n"), out)
        [rec] = self.records()
        self.assertEqual(set(rec), FIELDS)
        self.assertEqual(self.what(), [("turn", "long-conversation hint", "RuntimeError", 1)])
        state, detail = hooktimeout.errors_row(self.p)
        self.assertEqual(state, "info")
        self.assertIn("1 in 7 days (turn 1)", detail)
        self.assertIn("long-conversation hint RuntimeError ×1", detail)
        self.assertIn("`ccx mem delta --as claude --peek`", detail)
        self.assertNotIn("SECRET", hooktimeout.error_log(self.p).read_text(encoding="utf-8"))
        self.assertNotIn("private", detail)

    def test_the_whole_turn(self):
        with mock.patch.object(wake, "take", boom):
            got = self.hook(*self.TURN)
        self.assertEqual(got, (0, "", ""))
        self.assertEqual(self.what(), [("turn", "whole turn: ccx.commands.board:turn_output", "RuntimeError", 1)])

    def test_a_frame_with_no_module_name_does_not_break_the_turn(self):
        odd: dict = {"__name__": 5}
        exec("def take(*a, **k):\n    raise RuntimeError('x')\n", odd)
        with mock.patch.object(wake, "take", odd["take"]):
            self.assertEqual(self.hook(*self.TURN), (0, "", ""))
        self.assertEqual(self.what(), [("turn", "whole turn: ccx.commands.board:turn_output", "RuntimeError", 1)])

    def test_a_hook_input_that_is_not_json(self):
        self.assertEqual(self.hook(*self.TURN, stdin="{nope")[0], 0)
        self.assertEqual(self.hook("lead", "--hint", stdin="{nope")[0], 0)
        self.assertEqual(self.what(), [("turn", "hook input", "JSONDecodeError", 1),
                                       ("lead --hint", "hook input", "JSONDecodeError", 1)])

    def test_the_legacy_hint_hook(self):
        with mock.patch.object(context, "hint", boom):
            self.assertEqual(self.hook("lead", "--hint"), (0, "", ""))
        self.assertEqual(self.what(), [("lead --hint", "long-conversation hint", "RuntimeError", 1)])

    def test_the_shared_document_and_project_notes(self):
        self.make_project()
        for step, target, name in (("shared document", board, "context_changes"),
                                   ("project notes", project, "delta_text")):
            with self.subTest(step=step):
                self.forget()
                board.post(self.work, "codex", "claude", "hello " + step, via="codex")
                with mock.patch.object(target, name, boom):
                    rc, out, _ = self.hook(*self.TURN)
                self.assertEqual(rc, 0)
                self.assertIn("hello " + step, out)
                self.assertEqual(self.what(), [("turn", step, "RuntimeError", 1)])

    def test_each_session_start_step(self):
        self.make_project()
        broken = self.work.parent / "broken-skills"
        script = broken / "task-checkpoint" / "scripts" / "checkpoint.py"
        script.parent.mkdir(parents=True)
        script.write_text("def main(argv):\n    raise SystemExit(2)\n", encoding="utf-8")
        for step, target, name, kind in (
                ("memory suggestions", memsuggest, "ranked", "RuntimeError"),
                ("work queue", queue, "unfinished_line", "RuntimeError"),
                ("waiting items", needsyou, "waiting_runs", "RuntimeError"),
                ("project catalog", projects, "load", "RuntimeError"),
                ("unfinished tasks", cmd_memory, "data_dir", "SystemExit"),
                ("implicit verdicts", delegate, "soft_verdicts", "RuntimeError"),
                ("archive scheduling", archive_worker, "schedule", "RuntimeError"),
                ("project catalog refresh", projects, "refresh_later", "RuntimeError"),
                ("benchmark refresh", learn, "refresh_benchmarks_later", "RuntimeError")):
            with self.subTest(step=step):
                self.forget()
                fake = (lambda *a: broken) if name == "data_dir" else boom
                with mock.patch.object(target, name, fake), contextlib.ExitStack() as also:
                    if name == "load":                   # the refresh step reads the catalog too: leave it out here
                        also.enter_context(mock.patch.object(projects, "refresh_later", lambda *a: False))
                    self.assertEqual(self.hook(*self.DELTA)[0], 0)
                self.assertEqual(self.what(), [("mem delta", step, kind, 1)])

    def test_the_relay_packet_hint(self):
        self.make_project()
        self.enable_relay()
        with mock.patch.object(relay_hint, "pending", boom):
            self.assertEqual(self.hook(*self.DELTA)[0], 0)
        self.assertEqual(self.what(), [("mem delta", "relay packet hint", "RuntimeError", 1)])

    def test_damaged_notes_are_counted_in_one_line(self):
        self.make_project()
        write(project.ProjectPaths(self.work).memory / "journal.jsonl",
              [NOTE, {"seq": 2, "by": "codex"}, {"seq": 3, "by": "codex"}])
        rc, out, err = self.hook(*self.TURN)
        self.assertIn("a good note", out)
        self.assertEqual(err, "ccx: 2 damaged memory notes were skipped (KeyError)\n")
        self.assertEqual(self.what(), [("turn", "damaged memory note", "KeyError", 2)])

    def test_a_damaged_board_message(self):
        self.make_project()
        write(self.work / ".ccx" / "board.jsonl", [MSG, {"id": 2, "from": "codex", "to": "claude"}])
        self.assertIn("hello", self.hook(*self.TURN)[1])
        self.assertEqual(self.what(), [("turn", "damaged board message", "KeyError", 1)])

    def test_damaged_run_notices_but_not_stale_ones(self):
        good = {"run_id": "r", "ts": time.time(), "lead": "claude", "lead_session": None, "line": "done"}
        notices = self.p.state / "wake"
        notices.mkdir(parents=True)
        for text, kind in (("{", "JSONDecodeError"), ("[]", "ValueError"), (json.dumps({**good, "ts": "x"}),
                           "ValueError"), (json.dumps({**good, "cwd": 5}), "TypeError")):
            with self.subTest(text=text):
                self.forget()
                (notices / "n.json").write_text(text, encoding="utf-8")
                self.assertEqual(self.hook(*self.TURN)[0], 0)
                self.assertFalse((notices / "n.json").exists())
                self.assertEqual(self.what(), [("turn", "damaged run notice", kind, 1)])
        self.forget()
        (notices / "n.json").write_text(json.dumps({**good, "ts": time.time() - wake.KEEP_SEC - 60}),
                                        encoding="utf-8")
        self.assertEqual(self.hook(*self.TURN), (0, "", ""))
        self.assertFalse((notices / "n.json").exists())
        self.assertEqual(self.records(), [])

    def test_a_command_that_is_not_a_hook_records_nothing(self):
        self.make_project()
        write(self.work / ".ccx" / "board.jsonl", [MSG, {"id": 2, "from": "codex", "to": "claude"}])
        rc, out, err = self.hook("board", "--as", "claude")
        self.assertEqual(rc, 0)
        self.assertIn("damaged board message", err)
        self.assertFalse(hooktimeout.error_log(self.p).exists())


class TestHealthyHooksRecordNothing(Hooks):
    """A hook with nothing wrong must leave no line, or `ccx doctor` would report on every session."""

    def run_all(self):
        transcript = self.work.parent / "lead.jsonl"
        for tokens in (10, 400_000):                 # a short conversation, then one that gets the hint
            write(transcript, [{"type": "assistant", "message": {"id": f"m{tokens}", "model": "claude-x",
                               "usage": {"input_tokens": tokens, "output_tokens": 1}}}])
            stdin = json.dumps({"session_id": f"s{tokens}", "cwd": str(self.work), "prompt": "hi",
                                "transcript_path": str(transcript)})
            argvs = [("turn", "--as", a) for a in ("claude", "codex", "deepseek", "dsh")]
            argvs += [("mem", "delta", "--as", a) for a in ("claude", "codex", "dsh")]
            argvs += [("lead", "--hint"), ("lead", "--hint", "--as", "codex")]
            for argv in argvs:
                for given in (stdin, ""):
                    with self.subTest(argv=argv, stdin=bool(given)):
                        rc, _, err = self.hook(*argv, stdin=given)
                        self.assertEqual((rc, err), (0, ""))
                        self.assertEqual(self.records(), [])

    def test_an_empty_hub_and_no_project(self):
        self.run_all()

    def test_a_set_up_hub_and_a_project(self):
        self.make_project()
        memory.add(self.p, "a healthy note", "codex", "preference")
        board.post(self.work, "codex", "claude", "hello", via="codex")
        self.run_all()

    def test_without_the_checkpoint_skill(self):
        with mock.patch.object(cmd_memory, "data_dir", lambda name: self.work.parent / "no-skills"):
            self.run_all()

    def test_with_relay_on_outside_a_git_repository(self):
        self.enable_relay()
        self.run_all()

    def test_with_relay_on_in_a_project(self):
        self.make_project()
        self.enable_relay()
        self.run_all()


class TestTheLog(Hooks):
    def inside(self, fn, timeout=None):
        """fn() with the context a hook command has."""
        return hooktimeout.run("turn", lambda: fn() or 0, self.p, timeout)

    def one(self):
        self.inside(lambda: hooktimeout.note("KeyError", "a step"))

    def test_nothing_outside_a_hook(self):
        hooktimeout.note(RuntimeError("x"), "a step")
        self.assertFalse(hooktimeout.error_log(self.p).exists())

    def test_a_full_log_takes_no_more_until_all_of_it_is_old(self):
        f = hooktimeout.error_log(self.p)
        f.parent.mkdir(parents=True, exist_ok=True)
        full = "x" * hooktimeout.ERROR_LOG_CAP + "\n"
        f.write_text(full, encoding="utf-8")
        before = f.stat().st_size
        self.one()
        self.assertEqual(f.stat().st_size, before)
        old = time.time() - 8 * 86400
        os.utime(f, (old, old))
        self.one()
        self.assertEqual(self.what(), [("turn", "a step", "KeyError", 1)])

    def test_the_doctor_row_says_when_the_log_is_full(self):
        self.one()
        with mock.patch.object(hooktimeout, "ERROR_LOG_CAP", 10):
            self.assertIn("Log full: counts are a lower bound.", hooktimeout.errors_row(self.p)[1])
        self.assertNotIn("Log full", hooktimeout.errors_row(self.p)[1])

    def test_a_log_that_cannot_be_written_changes_nothing(self):
        with mock.patch.object(context, "hint", boom):
            with mock.patch.object(hooktimeout, "note", lambda *a, **k: None):
                without = self.hook("turn", "--as", "claude")
            hooktimeout.error_log(self.p).mkdir(parents=True)
            self.assertEqual(self.hook("turn", "--as", "claude"), without)
        self.assertEqual(hooktimeout.errors_row(self.p), ("ok", "none in 7 days"))

    def test_a_lock_held_elsewhere_drops_the_line_and_goes_on(self):
        with _lock(self.p, name="hook-errors.lock"):
            t0 = time.monotonic()
            self.one()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertFalse(hooktimeout.error_log(self.p).exists())

    def test_the_hooks_own_control_flow_is_not_swallowed(self):
        for stop in (hookbudget.Exhausted, KeyboardInterrupt):
            with self.subTest(stop=stop.__name__), mock.patch("ccx.oslock.wait_lock", side_effect=stop):
                with self.assertRaises(stop):
                    self.inside(lambda: hooktimeout.note("KeyError", "a step"), timeout=0)

    def test_hooks_writing_at_once_lose_nothing(self):
        self.one()                                   # the lock file exists, as after any earlier error
        # the children wait for the lock as long as it takes: on a loaded CI machine a holder can be suspended for
        # longer than the 0.2 s note() allows, and a line dropped for that reason is not what this test is about
        code = ("import sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "from ccx import hooktimeout, oslock\n"
                "real = oslock.wait_lock\n"
                "oslock.wait_lock = lambda p, *, name, timeout: real(p, name=name, timeout=30)\n"
                "from ccx.config import paths\n"
                "p = paths()\n"
                "while time.time() < float(sys.argv[1]):\n"
                "    pass\n"
                "hooktimeout.run('turn', lambda: hooktimeout.note('KeyError', 'a step') or 0, p, 0)\n")
        start = str(time.time() + 3)
        children = [subprocess.Popen([sys.executable, "-c", code, start], env=dict(os.environ)) for _ in range(4)]
        self.assertEqual([c.wait(timeout=60) for c in children], [0, 0, 0, 0])
        self.assertEqual(len(self.records()), 5)

    def test_damaged_lines_never_break_doctor(self):
        f = hooktimeout.error_log(self.p)
        f.parent.mkdir(parents=True)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
        good = {"at": now, "cmd": "turn", "step": "a step", "type": "KeyError", "n": 2}
        lines = [json.dumps(x) for x in (good, {**good, "at": old}, {**good, "at": "2026-01-01"}, {**good, "at": 5},
                                         [1], "text", {"at": now}, {**good, "n": "7", "step": 3, "type": ["x"]},
                                         {**good, "n": -4, "step": "\ud800 line\nbreak"})]
        f.write_bytes(b"\xff\xfe not json\n" + "\n".join(lines).encode() + b'\n{"at": "half')
        state, detail = hooktimeout.errors_row(self.p)
        self.assertEqual(state, "info")
        self.assertIn("5 in 7 days (? 1, turn 4)", detail)
        detail.encode("utf-8")
        self.assertNotIn("\n", detail)
        self.assertEqual(hooktimeout.doctor_row(self.p)[0], "ok")      # the timeout row reads its own file

    def test_doctor_shows_the_row_only_when_there_is_something_and_still_passes(self):
        def doctor():
            return self.ccx("doctor", env={"CCX_NO_BENCH_REFRESH": "1"})
        clean = doctor()
        self.assertNotIn("hook errors", clean.stdout)
        self.one()
        r = doctor()
        self.assertRegex(r.stdout, r"hook errors +info +1 in 7 days \(turn 1\): a step KeyError")
        self.assertEqual(r.returncode, clean.returncode)
        self.assertEqual(shown_rows([("hook errors", "ok", "none in 7 days")], False), [])
