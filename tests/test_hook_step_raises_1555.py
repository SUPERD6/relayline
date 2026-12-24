"""#1555: a session start marks a handoff as shown once its text is saved for a cut-off hook; when a later step raises,
that text is printed all the same, with a time limit and without one."""
import contextlib
import io
import json
import os
from unittest import mock

from ccx import hookbudget, hooktimeout, start_summary as ss, takeover
from test_hook_errors import Hooks, SECRET, boom

NOTE = "parser half done; run the tests next"


class TestWithALimit(Hooks):
    LIMIT = "20"

    def setUp(self):
        super().setUp()
        os.environ["CCX_HOOK_TIMEOUT_S"] = self.LIMIT
        self.make_project()

    def start(self, me, cid="c1"):
        given = {"session_id": cid, "conversationId": cid, "source": "startup", "cwd": str(self.work)}
        with mock.patch.object(takeover, "_hook_input", lambda: given):          # it reads a real stdin only
            return self.hook("mem", "delta", "--as", me, stdin=json.dumps(given))

    def test_a_later_step_that_raises_hides_no_handoff(self):
        for me in ("claude", "codex", "antigravity"):
            with self.subTest(me):
                self.forget()
                self.assertEqual(self.hook("handoff", "--by", "gemini", "--to", me, NOTE)[0], 0)
                with mock.patch.object(takeover, "start_line", boom):
                    rc, out, err = self.start(me)
                self.assertEqual(rc, 0, out + err)
                self.assertIn(NOTE, out)
                if me != "antigravity":                              # its start is caught one level further in
                    self.assertIn("a step of this hook failed (RuntimeError)", err)
                self.assertNotIn(SECRET, out + err)
                self.assertIn(("mem delta", "RuntimeError"), [(r["cmd"], r["type"]) for r in self.records()])
                if me == "antigravity":
                    self.assertIn(NOTE, json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"])
                self.assertNotIn(NOTE, self.start(me, "c2")[1])                      # told once

    def test_with_nothing_saved_the_error_comes_out_as_before(self):
        with mock.patch.object(ss, "load", boom):
            rc, out, err = self.start("claude")
        self.assertEqual((rc, json.loads(out)["ok"]), (3, False), out + err)

    def test_what_a_command_printed_before_it_failed_is_not_said_twice(self):
        def fn():
            hookbudget.checkpoint("saved")
            print("printed")
            raise SystemExit(4)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            hooktimeout.run("turn", fn, self.p)
        self.assertEqual(out.getvalue(), "printed\n")


class TestWithoutALimit(TestWithALimit):
    LIMIT = "0"


def test_without_a_limit_no_step_has_a_share_of_it():
    """`[hooks] timeout_s = 0` means no limit: a slow count is not cut off."""
    now = [0.0]
    with hookbudget.using(hookbudget.Budget(0, lambda: now[0])), hookbudget.within(0.6):
        now[0] = 5.0
        hookbudget.check()
