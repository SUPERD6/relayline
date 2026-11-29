"""#592: `ccx setup --advanced` can install the relayline plugin (claude / codex) after a yes; the one-question path and
--yes never do. Fake CLIs only (tests/fakes), never a real CLI, the network or the real home."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from test_ccx import Env

from ccx import setup


class SetupPlugin(Env):
    def setUp(self):
        super().setUp()
        os.environ["FAKE_LOG"] = str(self.log)          # setup runs the fakes in-process: they log through os.environ

    def run_setup(self, answers, **kw):
        asked, it = [], iter(answers)

        def fake_input(prompt=""):
            asked.append(prompt)
            try:
                return next(it)
            except StopIteration:
                raise EOFError

        out = io.StringIO()
        with mock.patch("builtins.input", fake_input), mock.patch.object(setup.sys.stdin, "isatty", lambda: True), \
                redirect_stdout(out):
            rc = setup.run(**kw)
        return rc, asked, out.getvalue()

    def plugin_calls(self):
        return [c["argv"] for c in self.calls() if c["argv"][:1] == ["plugin"]]

    # advanced answers: hub location, create hub, plugin, wire, notes scan, selftest
    def test_yes_installs_for_both_tools_with_the_checked_commands(self):
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.plugin_calls(), [
            ["plugin", "install", "relayline", "--marketplace", "SUPERD6/relayline", "--json"],
            ["plugin", "marketplace", "add", "SUPERD6/relayline"],
            ["plugin", "add", "relayline@relayline"]])
        self.assertIn("claude: plugin installed", out)
        self.assertIn("codex: plugin installed", out)
        # `ccx sync` then sees the plugin enabled and steps aside, as it always did (no double wiring)
        self.assertIn("(skip) Claude hooks: the relayline plugin runs them", out)
        self.assertIn("Make these changes?", "|".join(asked))      # the answers above line up with the questions
        self.assertNotIn("Run one tiny real task", out)

    def test_no_installs_nothing_and_prints_the_commands(self):
        rc, asked, out = self.run_setup(["", "y", "n", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.plugin_calls(), [])
        self.assertIn("claude plugin install relayline --marketplace SUPERD6/relayline", out)
        self.assertIn("skipped — run the commands above yourself", out)

    def test_failure_only_prints_the_manual_command_and_setup_goes_on(self):
        os.environ["FAKE_PLUGIN"] = "fail"
        self.addCleanup(os.environ.pop, "FAKE_PLUGIN", None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: plugin install failed (Error: could not reach github.com)", out)
        self.assertIn("codex: plugin install failed", out)
        self.assertIn("to try by hand, in order:", out)
        self.assertIn("    claude plugin install relayline --marketplace SUPERD6/relayline", out)
        self.assertNotIn("&&", out.split("plugin install failed")[1])
        self.assertIn("[5/7] Health check", out)               # setup ran to the end
        self.assertNotIn("plugin installed", out)

    def test_already_enabled_is_not_installed_again(self):
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayline@relayline": True}}), encoding="utf-8")
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: the relayline plugin is already enabled", out)
        self.assertNotIn(["plugin", "install", "relayline", "--marketplace", "SUPERD6/relayline", "--json"],
                         self.plugin_calls())

    def test_one_question_path_and_yes_never_install(self):
        rc, asked, out = self.run_setup(["y"])
        self.assertEqual((rc, len(asked)), (0, 1), out)
        self.assertEqual(self.plugin_calls(), [])
        rc, asked, out = self.run_setup([], yes=True)
        self.assertEqual((rc, asked), (0, []), out)
        self.assertEqual(self.plugin_calls(), [])

    def test_not_on_a_terminal_lists_the_commands_and_changes_nothing(self):
        out = io.StringIO()
        with mock.patch.object(setup.sys.stdin, "isatty", lambda: False), redirect_stdout(out):
            rc = setup.run()
        self.assertEqual(rc, 0)
        self.assertIn("claude plugin install relayline --marketplace SUPERD6/relayline", out.getvalue())
        self.assertEqual(self.plugin_calls(), [])


if __name__ == "__main__":
    unittest.main()
