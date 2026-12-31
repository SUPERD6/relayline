"""`ccx discuss --b` is `--bg` written short (#2331): it goes to the background once, and the detached half holds the discussion.
Nothing is really detached here: each start is noted and played by hand, a few times at most, so a chain without end ends."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

from ccx import cli, discuss
from ccx.config import ccx_argv
from test_discuss import DiscussEnv

MOST = 4                    # starts played by hand before a chain counts as one without end


class TestShortBg(DiscussEnv):
    def setUp(self):
        super().setUp()
        self.started, self.held, real = [], [], subprocess.Popen

        def popen(argv, *args, **kw):
            if list(argv[:len(ccx_argv())]) != ccx_argv():
                return real(argv, *args, **kw)
            self.started.append((list(argv[len(ccx_argv()):]), kw["env"]))
            return mock.Mock(pid=os.getpid())

        def run(p, question, names, **kw):
            self.held.append((question, kw["did"], os.environ.get("CCX_DISCUSS_ID")))
            return {"id": kw["did"], "state": "done", "question": question, "roles": {}, "turns": [], "usd": 0.0}
        for patch in (mock.patch.object(subprocess, "Popen", popen), mock.patch.object(discuss, "run", run),
                      mock.patch.object(discuss, "view", dict)):
            patch.start()
            self.addCleanup(patch.stop)

    def main(self, argv, env):
        said = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", ["ccx", *argv]), \
                contextlib.redirect_stdout(said), contextlib.chdir(self.work):
            code = cli.main()
        self.assertEqual(code, 0, said.getvalue())

    def play(self, *argv):
        """The command as typed, then each start it leaves behind."""
        self.main(argv, self.env)
        n = 0
        while n < len(self.started) < MOST:
            args, env = self.started[n]
            n += 1
            self.main(args, env)

    def test_the_short_form_goes_to_the_background_once(self):
        for switch in "--bg", "--b":
            for before in ((), ("--",)) if sys.version_info >= (3, 13) else ((),):        # it passes over one before the command
                with self.subTest(switch=switch, before=before):
                    self.started.clear(), self.held.clear()
                    self.play(*before, "discuss", switch, "--with", "codex,claude", "which lock?")
                    self.assertEqual(len(self.started), 1, [x for x, _ in self.started])
                    [(question, did, left)] = self.held
                    self.assertEqual((question, did), ("which lock?", self.started[0][1]["CCX_DISCUSS_ID"]))
                    self.assertIsNone(left, "an AI in the discussion would take its own for this one")

    def test_the_words_of_the_question_stay(self):
        """Also those that are written like the switch, in quotes or after `--`."""
        for words in (["why does --b start --bg ?"], ["--", "why", "does", "--b", "start", "--bg", "?"]):
            for switch in "--bg", "--b":
                with self.subTest(words=words, switch=switch):
                    self.started.clear(), self.held.clear()
                    self.play("discuss", switch, "--with", "codex,claude", *words)
                    self.assertEqual((len(self.started), [x[0] for x in self.held]), (1, ["why does --b start --bg ?"]))

    def test_b_of_a_run_is_how_hard_it_is_and_stays(self):
        self.main(["run", "--from", "claude", "--to", "codex", "--b", "4", "--bg", "--force", "--mode", "read", "say what it does"], self.env)
        [(args, _)] = self.started
        a = cli.parse(args)
        self.assertEqual((a.b, a.bg, a.brief), (4, False, ["say what it does"]))

    def test_b_of_a_resume_is_refused_and_starts_nothing(self):
        """It may stand for more than one option there."""
        with self.assertRaises(SystemExit) as said, contextlib.redirect_stderr(io.StringIO()):
            self.main(["resume", "20260101-000000-abcd", "--b", "go on"], self.env)
        self.assertEqual((said.exception.code, self.started), (2, []))


if __name__ == "__main__":
    unittest.main()
