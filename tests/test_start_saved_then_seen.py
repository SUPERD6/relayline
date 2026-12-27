"""A session start cut off at its time limit loses no note (#2016), and one that notices by itself that its time is
over leaves a line in the log too, with the parts it left out and the tool it ran for (#2017)."""
import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import ROOT, Env  # noqa: E402

from ccx import hookbudget, hooktimeout, memory, project, start_notice  # noqa: E402
from ccx.commands import memory as start  # noqa: E402
from ccx.commands.board import TURN_PARTS  # noqa: E402
from ccx.config import Paths  # noqa: E402

HUB_NOTE, PROJECT_NOTE = "a note for every project", "a note for this project"


class Start(Env):
    def setUp(self):
        super().setUp()
        project.init(self.work)
        memory.add(Paths(self.hub), HUB_NOTE, "codex")
        memory.add(project.ProjectPaths(self.work), PROJECT_NOTE, "codex")

    def begin(self, patch: str = "", limit: str = "0") -> str:
        """What one start of Claude prints, with `patch` run in its process first."""
        support = self.work.parent / "support"
        support.mkdir(exist_ok=True)
        (support / "sitecustomize.py").write_text(
            f"import sys, time\nsys.path.insert(0, {str(ROOT)!r})\n{patch}", encoding="utf-8")
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", "claude"], cwd=self.work,
                           # no process of its own for the counts: one left by a start that is cut off could still
                           # write while the test's folder is deleted
                           env={**self.env, "PYTHONPATH": str(support), "CCX_HOOK_TIMEOUT_S": limit,
                                "CCX_NO_START_SUMMARY": "1"}, input="{}",
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def logged(self) -> list[dict]:
        f = hooktimeout.log_file(Paths(self.hub))
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def stands_still(module: str, name: str) -> str:
    """The real function does its work, leaves the file `stood-still` in the hub, then never comes back."""
    return (f"import os\nfrom pathlib import Path\nimport ccx.{module} as m\nreal = m.{name}\n"
            f"def still(*a, **k):\n    real(*a, **k)\n    (Path(os.environ['CCX_HUB']) / 'stood-still').touch()\n"
            f"    time.sleep(60)\nm.{name} = still\n")


class TestNoNoteIsLost(Start):
    def test_cut_off_after_the_notes_were_read(self):
        out = self.begin(stands_still("memory", "delta"), "4")
        self.assertTrue((self.hub / "stood-still").exists())   # or the notes were not read yet, and nothing is tested
        self.assertNotIn(HUB_NOTE, out)
        out = self.begin()
        self.assertIn(HUB_NOTE, out)
        self.assertIn(PROJECT_NOTE, out)
        out = self.begin()                                     # shown once, once only
        self.assertNotIn(HUB_NOTE, out)
        self.assertNotIn(PROJECT_NOTE, out)

    def test_cut_off_after_the_project_notes_were_read(self):
        out = self.begin(stands_still("project", "delta_text"), "6")
        self.assertTrue((self.hub / "stood-still").exists())
        self.assertIn(HUB_NOTE, out)                           # saved before that, so it is printed and marked
        self.assertNotIn(PROJECT_NOTE, out)
        out = self.begin()
        self.assertNotIn(HUB_NOTE, out)
        self.assertIn(PROJECT_NOTE, out)
        self.assertNotIn(PROJECT_NOTE, self.begin())

    def test_a_lock_that_is_busy_at_the_marking_costs_a_repeat_not_the_start(self):
        out = self.begin("import ccx.memory as m\ndef busy(*a):\n    raise m.Busy('held')\nm._seen_up_to = busy\n")
        self.assertIn(HUB_NOTE, out)
        self.assertIn(PROJECT_NOTE, out)
        out = self.begin()
        self.assertIn(HUB_NOTE, out)
        self.assertIn(PROJECT_NOTE, out)
        errors = [r["step"] for r in hooktimeout.recent_errors(Paths(self.hub))]
        self.assertEqual(errors, ["marking notes as seen"] * 2)

    def test_the_mark_never_goes_back(self):
        p, later, newer = Paths(self.hub), [], []
        self.assertEqual(len(memory.delta(p, "claude", later=later)), 1)
        memory.add(p, "one more", "codex")
        self.assertEqual(len(memory.delta(p, "claude", later=newer)), 2)       # another start, a moment later
        memory.mark_seen(newer)
        memory.mark_seen(later)
        self.assertEqual(later, [])
        self.assertEqual(memory.delta(p, "claude"), [])

    def test_a_look_marks_nothing(self):
        later = []
        memory.delta(Paths(self.hub), "claude", advance=False, later=later)
        self.assertEqual(later, [])


class TestTheLog(Start):
    def run_hook(self, fn, as_="codex"):
        clock = mock.Mock(return_value=0.0)
        # a machine that needs 5 s for this must fail the test, not end the whole test run with exit code 0
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(hooktimeout.os, "_exit", side_effect=AssertionError("cut off")):
            self.assertEqual(hooktimeout.run("mem delta", lambda: fn(clock) or 0, Paths(self.hub), 5, clock=clock, as_=as_), 0)
        return out.getvalue()

    def test_a_hook_that_stops_by_itself_is_logged_with_what_it_left_out(self):
        def hook(clock):
            hookbudget.plan("one", "two", "three", "four")
            hookbudget.part("one")
            hookbudget.hints(["[one]"], "claude")
            hookbudget.part("two")
            clock.return_value = 5.0
            hookbudget.hints(["[one]", "[two]"], "claude")
        self.assertEqual(self.run_hook(hook), "[one]\n\n[two]\n")
        [rec] = self.logged()
        self.assertEqual({k: rec[k] for k in ("cmd", "as", "left_out", "by_itself", "limit_s")},
                         {"cmd": "mem delta", "as": "codex", "left_out": ["three", "four"], "by_itself": True, "limit_s": 5})
        state, said = hooktimeout.doctor_row(Paths(self.hub))
        self.assertEqual(state, "WARN")
        self.assertIn("1 in 7 days (mem delta --as codex 1)", said)
        self.assertIn("left out (if they had anything to say): three, four.", said)

    def test_a_part_that_was_not_saved_is_left_out(self):
        def hook(clock):
            hookbudget.plan("one", "two")
            hookbudget.part("one")
            hookbudget.hints(["[one]"], "claude")
            hookbudget.part("two")
            clock.return_value = 5.0
            hookbudget.check()
        self.run_hook(hook)
        self.assertEqual(self.logged()[0]["left_out"], ["two"])
        self.assertTrue(self.logged()[0]["step"].endswith("?"))           # no step of ccx in this made-up hook

    def test_the_line_says_what_was_printed_not_what_began_after_it(self):
        budget = hookbudget.Budget(0)
        with hookbudget.using(budget):
            hookbudget.plan("one", "two", "three")
            hookbudget.part("one")
            hookbudget.hints(["[one]"], "claude")
            budget.take()                                      # the runner prints; the hook is still working
            hookbudget.part("three")
        self.assertEqual(budget.left_out(), ["two", "three"])

    def test_the_step_is_never_only_a_lambda(self):
        def save(clock):
            def late(now, on_saved=None):
                clock.return_value = 5.0
                hookbudget.hints(now, "claude", on_saved)
            # as in the command itself: the lambda belongs to a ccx module
            keep = eval("lambda now, then=None: late(now, then)", {"__name__": "ccx.made_up", "late": late})
            start_notice.carry_on(Paths(self.hub), "claude", self.work, [], keep, root=lambda: None, handoff=None,
                                  hook=dict)
        self.run_hook(save)
        self.assertEqual(self.logged()[0]["step"], "ccx.start_notice:keep")

    def test_a_hook_in_time_or_without_named_parts(self):
        self.run_hook(lambda clock: hookbudget.hints(["[x]"], "claude"))
        self.assertEqual(self.logged(), [])

        def hook(clock):
            clock.return_value = 5.0
            hookbudget.check()
        self.run_hook(hook, None)
        self.assertIsNone(self.logged()[0]["left_out"])
        self.assertNotIn("left out", hooktimeout.doctor_row(Paths(self.hub))[1])

    def test_lines_of_an_older_ccx_are_still_counted(self):
        self.run_hook(lambda clock: setattr(clock, "return_value", 5.0) or hookbudget.check())
        f = hooktimeout.log_file(Paths(self.hub))
        rec = self.logged()[0]
        old = {k: rec[k] for k in ("at", "cmd", "elapsed_s", "limit_s", "step")}
        f.write_text(json.dumps({**rec, "left_out": []}) + "\n", encoding="utf-8")
        self.assertIn("s; nothing left out. Limit", hooktimeout.doctor_row(Paths(self.hub))[1])
        damaged = {**rec, "cmd": ["x"], "as": {}, "left_out": [1, None]}
        f.write_text("".join(json.dumps(x) + "\n" for x in (rec, damaged, old)), encoding="utf-8")
        said = hooktimeout.doctor_row(Paths(self.hub))[1]
        self.assertIn("3 in 7 days (? 1, mem delta 1, mem delta --as codex 1); last mem delta at ", said)

    def test_a_real_start_that_is_cut_off_says_which_tool_and_what_is_missing(self):
        self.begin(stands_still("project", "delta_text"), "6")
        [rec] = self.logged()
        self.assertEqual((rec["cmd"], rec["as"], rec["by_itself"]), ("mem delta", "claude", False))
        self.assertEqual(rec["left_out"], list(start.START_PARTS[start.START_PARTS.index("project notes"):]))

    def test_a_slim_start_cut_off_early_names_only_its_own_parts(self):
        self.ccx("config", "set", "lead.slim_context", "true")
        self.begin(stands_still("start_summary", "load"), "4")
        self.assertEqual(self.logged()[0]["left_out"], list(start.SLIM_PARTS))


class TestThePlansAreTrue(Start):
    """Every part named in a plan begins, in that order: a plan that lags behind the code would name wrong parts."""

    def begun(self, *args, env=None) -> list[str]:
        from ccx import cli
        seen, real = [], hookbudget.part
        given = {"conversationId": "c-1", "cwd": str(self.work)}
        with mock.patch.dict(os.environ, {**self.env, "CCX_HOOK_TIMEOUT_S": "0", **(env or {})}), \
                mock.patch.object(hookbudget, "part", lambda name: (seen.append(name), real(name))), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(given))), \
                mock.patch("ccx.takeover._hook_input", return_value=given), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.chdir(self.work):
            self.assertEqual(cli.main(list(args)), 0)
        return seen

    def test_a_full_start(self):
        self.assertEqual(self.begun("mem", "delta", "--as", "claude", "--full"), list(start.START_PARTS))

    def test_a_slim_start(self):
        with mock.patch("ccx.lead_slim.minimal_context_on", return_value=True):
            self.assertEqual(self.begun("mem", "delta", "--as", "claude"), list(start.SLIM_PARTS))

    def test_a_tool_that_cannot_lead(self):
        said = self.begun("mem", "delta", "--as", "antigravity")
        self.assertEqual([x for x in said if x in start_notice.PARTS], list(start_notice.PARTS))

    def test_a_turn(self):
        with mock.patch("ccx.now_hook.enabled", return_value=True), mock.patch("ccx.now_hook.append"):
            self.assertEqual(self.begun("turn", "--as", "claude"), list(TURN_PARTS))
