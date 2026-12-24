"""#592: `ccx setup --advanced` can install the relayo plugin (claude / codex) after a yes; the one-question path and
--yes never do. Fake CLIs only (tests/fakes), never a real CLI, the network or the real home."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from test_ccx import Env

from ccx import __version__, plugintag, setup

TAG = f"v{__version__}"
REAL_IN_CHECKOUT = plugintag._in_source_checkout        # setUp patches the module attribute


class SetupPlugin(Env):
    def setUp(self):
        super().setUp()
        os.environ["FAKE_LOG"] = str(self.log)          # setup runs the fakes in-process: they log through os.environ
        p = mock.patch.object(plugintag, "_in_source_checkout", lambda: False)   # the tests run from a git checkout
        p.start()
        self.addCleanup(p.stop)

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
            ["plugin", "install", "relayo", "--marketplace", f"SUPERD6/relayo#{TAG}", "--json"],
            ["plugin", "marketplace", "add", f"SUPERD6/relayo@{TAG}"],
            ["plugin", "add", "relayo@relayo"]])
        self.assertIn("claude: plugin installed", out)
        self.assertNotIn("note:", out)
        self.assertIn("codex: plugin installed", out)
        # `ccx sync` then sees the plugin enabled and steps aside, as it always did (no double wiring)
        self.assertIn("(skip) Claude hooks: the relayo plugin runs them", out)
        self.assertIn("Make these changes?", "|".join(asked))      # the answers above line up with the questions
        self.assertNotIn("Run one tiny real task", out)

    def test_no_installs_nothing_and_prints_the_commands(self):
        rc, asked, out = self.run_setup(["", "y", "n", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.plugin_calls(), [])
        self.assertIn(f"claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}", out)
        self.assertIn(f"codex plugin marketplace add SUPERD6/relayo@{TAG}", out)
        self.assertIn("skipped — run the commands above yourself", out)

    def test_failure_only_prints_the_manual_command_and_setup_goes_on(self):
        os.environ["FAKE_PLUGIN"] = "fail"
        self.addCleanup(os.environ.pop, "FAKE_PLUGIN", None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: plugin install failed (Error: could not reach github.com)", out)
        self.assertIn("codex: plugin install failed", out)
        self.assertIn("to try by hand, in order:", out)
        self.assertIn(f"    claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}", out)
        self.assertNotIn("&&", out.split("plugin install failed")[1])
        self.assertIn("[5/7] Health check", out)               # setup ran to the end
        self.assertNotIn("plugin installed", out)

    def test_already_enabled_is_not_installed_again(self):
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayo@relayo": True}}), encoding="utf-8")
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: the relayo plugin is already enabled", out)
        self.assertEqual(self.plugin_calls(), [c for c in self.plugin_calls() if c[:2] != ["plugin", "install"]])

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
        self.assertIn(f"claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}", out.getvalue())
        self.assertEqual(self.plugin_calls(), [])

    # #686: pinned to the tag of this version; a missing tag or an earlier unpinned marketplace falls back, loudly
    def test_commands_are_pinned_to_the_release_tag(self):
        self.assertEqual(setup.release_tag(), TAG)
        self.assertEqual(setup.plugin_commands("claude"),
                         [["plugin", "install", "relayo", "--marketplace", f"SUPERD6/relayo#{TAG}", "--json"]])
        self.assertEqual(setup.plugin_commands("codex")[0], ["plugin", "marketplace", "add", f"SUPERD6/relayo@{TAG}"])
        self.assertEqual(setup.plugin_commands("codex", pinned=False), setup.PLUGIN_COMMANDS["codex"])

    def test_dev_and_prerelease_versions_are_not_pinned(self):
        for v in ("0.9.0.dev1", "0.9.0rc1", "0.9"):
            with mock.patch("ccx.__version__", v):
                self.assertIsNone(setup.release_tag(), v)
                self.assertEqual(setup.plugin_commands("claude"), setup.PLUGIN_COMMANDS["claude"], v)

    def test_missing_tag_falls_back_to_the_default_branch_and_says_so(self):
        os.environ["FAKE_PLUGIN"] = "nopin"
        self.addCleanup(os.environ.pop, "FAKE_PLUGIN", None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.plugin_calls(), [
            ["plugin", "install", "relayo", "--marketplace", f"SUPERD6/relayo#{TAG}", "--json"],
            ["plugin", "install", "relayo", "--marketplace", "SUPERD6/relayo", "--json"],
            ["plugin", "marketplace", "add", f"SUPERD6/relayo@{TAG}"],
            ["plugin", "add", "relayo@relayo"],             # fails: the pinned marketplace was never added
            ["plugin", "marketplace", "add", "SUPERD6/relayo"],
            ["plugin", "add", "relayo@relayo"]])
        self.assertIn("claude: plugin installed", out)
        self.assertIn("codex: plugin installed", out)
        self.assertEqual(out.count(f"note: not pinned to {TAG}"), 2)
        self.assertIn("installed from the default branch", out)

    def test_earlier_unpinned_marketplace_is_reported_not_passed_as_pinned(self):
        os.environ["FAKE_PLUGIN"] = "exists"
        self.addCleanup(os.environ.pop, "FAKE_PLUGIN", None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("codex: plugin installed", out)
        self.assertIn(f"note: not pinned to {TAG} (the pinned marketplace add was refused: Error: marketplace "
                      "'relayo' is already added", out)
        self.assertIn("codex plugin marketplace remove relayo", out)
        self.assertEqual([c for c in self.plugin_calls() if c[:3] == ["plugin", "marketplace", "add"]],
                         [["plugin", "marketplace", "add", f"SUPERD6/relayo@{TAG}"]])    # not re-run unpinned


    def test_claude_with_an_earlier_unpinned_marketplace_falls_back_and_says_so(self):
        os.environ["FAKE_PLUGIN"] = "exists"
        self.addCleanup(os.environ.pop, "FAKE_PLUGIN", None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual([c for c in self.plugin_calls() if c[:2] == ["plugin", "install"]], [
            ["plugin", "install", "relayo", "--marketplace", f"SUPERD6/relayo#{TAG}", "--json"],
            ["plugin", "install", "relayo", "--marketplace", "SUPERD6/relayo", "--json"]])
        self.assertIn(f"note: not pinned to {TAG}", out)
        self.assertIn("claude plugin marketplace remove relayo", out)

    def test_a_timeout_does_not_fall_back(self):
        with mock.patch.object(setup, "_run_plugin_cmds", return_value=("timed out after 300 s", "")) as run:
            self.assertEqual(setup._install_plugin("claude"), ("timed out after 300 s", ""))
        run.assert_called_once()                               # no second 300 s wait

    # #686 follow-up: an enabled plugin is not touched, but the user is told where it stands
    def write_claude_marketplace(self, ref, version="0.8.1"):
        d = self.home_claude / "plugins"
        d.mkdir(parents=True, exist_ok=True)
        src = {"source": "github", "repo": "SUPERD6/relayo", **({"ref": ref} if ref else {})}
        (d / "known_marketplaces.json").write_text(json.dumps({"relayo": {"source": src}}), encoding="utf-8")
        (d / "installed_plugins.json").write_text(json.dumps(
            {"version": 2, "plugins": {"relayo@relayo": [{"scope": "user", "version": version}]}}), encoding="utf-8")
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayo@relayo": True}}), encoding="utf-8")

    def test_enabled_plugin_pinned_to_an_old_tag_gets_the_switch_commands_and_no_install(self):
        self.write_claude_marketplace("v0.0.1")
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: the plugin is pinned to v0.0.1 (version 0.8.1)", out)
        self.assertIn("`plugin update` stays on v0.0.1", out)
        self.assertIn("claude plugin marketplace remove relayo", out)
        self.assertIn(f"claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}", out)
        self.assertIn("2 commands", out)
        self.assertNotIn(["plugin", "install", "relayo", "--marketplace", f"SUPERD6/relayo#{TAG}", "--json"],
                         self.plugin_calls())                  # nothing is removed or installed for the user

    def test_enabled_plugin_pinned_to_the_current_tag_says_nothing_more(self):
        self.write_claude_marketplace(TAG, __version__)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertIn("claude: the relayo plugin is already enabled", out)
        self.assertNotIn("is pinned to", out)
        self.assertNotIn("follows the repository's default branch", out)

    def test_enabled_unpinned_plugin_gets_an_optional_pin_note(self):
        self.write_claude_marketplace(None)
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertIn("claude: the plugin follows the repository's default branch", out)
        self.assertIn("Optional: to pin it", out)
        self.assertIn(f"SUPERD6/relayo#{TAG}", out)

    def test_codex_pinned_to_an_old_tag_names_the_three_commands(self):
        (self.home_codex / "config.toml").write_text(
            '[marketplaces.relayo]\nsource_type = "git"\nref = "v0.0.1"\n'
            '[plugins."relayo@relayo"]\nenabled = true\n', encoding="utf-8")
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertIn("codex: the plugin is pinned to v0.0.1", out)
        self.assertIn("3 commands", out)
        self.assertIn("codex plugin marketplace remove relayo", out)
        self.assertIn(f"codex plugin marketplace add SUPERD6/relayo@{TAG}", out)

    def test_unreadable_records_are_skipped_without_an_error(self):
        d = self.home_claude / "plugins"
        d.mkdir(parents=True, exist_ok=True)
        (d / "known_marketplaces.json").write_text("{not json", encoding="utf-8")
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayo@relayo": True}}), encoding="utf-8")
        (self.home_codex / "config.toml").write_text("[[[", encoding="utf-8")
        from ccx.sync import plugin_pins
        self.assertEqual(plugin_pins(), {})
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("claude: the relayo plugin is already enabled", out)
        self.assertNotIn("is pinned to", out)

    # source checkouts, dev / pre-release / .post / local versions are never pinned, and setup says why
    def test_not_pinned_for_source_checkouts_and_odd_versions(self):
        for v in ("0.9.0.dev1", "0.9.0rc1", "0.8.2.post1", "0.8.2+local"):
            with mock.patch("ccx.__version__", v):
                self.assertIsNone(setup.release_tag(), v)
                self.assertIn("not a plain release number", setup.unpinned_reason())
        with mock.patch.object(plugintag, "_in_source_checkout", lambda: True):
            self.assertIsNone(setup.release_tag())
            self.assertIn("source checkout", setup.unpinned_reason())
            self.assertEqual(setup.plugin_commands("claude"), setup.PLUGIN_COMMANDS["claude"])
            rc, asked, out = self.run_setup(["", "y", "n", "y", "n", "n"], advanced=True)
            self.assertIn("the plugin will not be pinned to a tag: this ccx runs from a source checkout", out)


    # Codex half-way: `marketplace remove` done, the add not yet (the plugin stays enabled, the marketplace is gone)
    def test_codex_enabled_but_marketplace_record_gone_gets_the_finishing_commands(self):
        (self.home_codex / "config.toml").write_text('[plugins."relayo@relayo"]\nenabled = true\n', encoding="utf-8")
        from ccx.sync import plugin_pins
        self.assertEqual(plugin_pins()["codex"], {"ref": None, "version": None, "missing": True, "name": "relayo"})
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertIn("codex: the relayo plugin is enabled but its marketplace record is gone", out)
        self.assertIn(f"    codex plugin marketplace add SUPERD6/relayo@{TAG}", out)
        self.assertIn("    codex plugin add relayo@relayo", out)
        self.assertNotIn(["plugin", "add", "relayo@relayo"], self.plugin_calls())      # setup only prints
        with mock.patch.object(plugintag, "_in_source_checkout", lambda: True):                   # no tag: the plain form
            note = setup.plugin_pin_note("codex", {"codex": {"ref": None, "version": None, "missing": True}})
        self.assertIn("    codex plugin marketplace add SUPERD6/relayo\n", note + "\n")

    # a marketplace that is only *named* relayo, from a fork or a local path, is not ours to advise about
    def test_foreign_marketplace_named_relayo_is_ignored(self):
        from ccx.sync import plugin_pins
        d = self.home_claude / "plugins"
        d.mkdir(parents=True, exist_ok=True)
        for src in ({"source": "github", "repo": "someone/relayo", "ref": "v0.0.1"},
                    {"source": "directory", "path": "C:\\work\\relayo"}):
            (d / "known_marketplaces.json").write_text(json.dumps({"relayo": {"source": src}}), encoding="utf-8")
            self.assertNotIn("claude", plugin_pins(), src)
        (d / "known_marketplaces.json").write_text(json.dumps(
            {"relayo": {"source": {"source": "git", "url": "https://github.com/SUPERD6/relayo.git"}}}), encoding="utf-8")
        self.assertIsNone(plugin_pins()["claude"]["ref"])
        (self.home_codex / "config.toml").write_text(
            '[marketplaces.relayo]\nsource_type = "git"\nsource = "https://github.com/someone/relayo.git"\n'
            'ref = "v0.0.1"\n[plugins."relayo@relayo"]\nenabled = true\n', encoding="utf-8")
        self.assertNotIn("codex", plugin_pins())
        (self.home_codex / "config.toml").write_text(
            '[marketplaces.relayo]\nsource_type = "git"\nsource = "https://github.com/SUPERD6/relayo.git"\n'
            'ref = "v0.0.1"\n', encoding="utf-8")
        self.assertEqual(plugin_pins()["codex"]["ref"], "v0.0.1")

    # installed before the rename (#1384), as relayline@relayline from SUPERD6/relayline: still found, and told how
    # to move over to relayo
    def test_install_under_the_old_name_is_found_and_gets_move_over_steps(self):
        from ccx.sync import plugin_names, plugin_pins, plugin_tools
        d = self.home_claude / "plugins"
        d.mkdir(parents=True, exist_ok=True)
        (d / "known_marketplaces.json").write_text(json.dumps(
            {"relayline": {"source": {"source": "github", "repo": "SUPERD6/relayline", "ref": "v0.8.2"}}}),
            encoding="utf-8")
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayline@relayline": True}}), encoding="utf-8")
        (self.home_codex / "config.toml").write_text(
            '[marketplaces.relayline]\nsource_type = "git"\nsource = "https://github.com/SUPERD6/relayline.git"\n'
            'ref = "v0.8.2"\n[plugins."relayline@relayline"]\nenabled = true\n', encoding="utf-8")
        self.assertEqual(plugin_names(), {"claude": ["relayline"], "codex": ["relayline"]})
        self.assertEqual(plugin_tools(), {"claude", "codex"})
        pins = plugin_pins()
        self.assertEqual((pins["claude"]["name"], pins["claude"]["ref"]), ("relayline", "v0.8.2"))
        self.assertEqual((pins["codex"]["name"], pins["codex"]["ref"]), ("relayline", "v0.8.2"))
        claude = setup.plugin_pin_note("claude", pins)
        self.assertIn("installed under its old name relayline", claude)
        self.assertIn("    claude plugin marketplace remove relayline\n", claude)
        self.assertIn(f"claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}", claude)
        codex = setup.plugin_pin_note("codex", pins).splitlines()
        steps = [c.strip() for c in codex[1:]]
        self.assertEqual(steps[:2], ["codex plugin remove relayline@relayline", "codex plugin marketplace remove relayline"])
        self.assertEqual(steps[2:], [f"codex plugin marketplace add SUPERD6/relayo@{TAG}", "codex plugin add relayo@relayo"])
        rc, asked, out = self.run_setup(["", "y", "y", "y", "n", "n"], advanced=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("codex: the plugin is installed under its old name relayline", out)
        self.assertNotIn(["plugin", "add", "relayo@relayo"], self.plugin_calls())      # setup only prints

    def test_both_names_enabled_are_both_found_the_new_one_first(self):
        from ccx.sync import plugin_names
        (self.home_claude / "settings.json").write_text(json.dumps(
            {"enabledPlugins": {"relayline@relayline": True, "relayo@relayo": True}}), encoding="utf-8")
        self.assertEqual(plugin_names(), {"claude": ["relayo", "relayline"]})
        (self.home_claude / "settings.json").write_text(json.dumps(
            {"enabledPlugins": {"relayline@relayline": True, "relayo@relayo": False}}), encoding="utf-8")
        self.assertEqual(plugin_names(), {"claude": ["relayline"]})

    # the new plugin added beside the old one: the old one goes, nothing is installed again
    def test_both_names_enabled_get_the_commands_that_drop_the_old_one(self):
        both = ["relayo", "relayline"]
        claude = [c.strip() for c in plugintag.plugin_name_note("claude", both).splitlines()]
        self.assertIn("enabled twice", claude[0])
        self.assertEqual(claude[1:], ["claude plugin marketplace remove relayline"])
        codex = [c.strip() for c in plugintag.plugin_name_note("codex", both).splitlines()]
        self.assertEqual(codex[1:], ["codex plugin remove relayline@relayline", "codex plugin marketplace remove relayline"])

    # `claude plugin install relayline --marketplace SUPERD6/relayline` (README of 0.8.2) run after the rename: Claude
    # Code records relayline@relayo, seen with 2.1.358. The marketplace to remove is then the one named relayo.
    def test_the_old_install_command_run_after_the_rename_is_found_too(self):
        from ccx.sync import plugin_names, plugin_pins
        d = self.home_claude / "plugins"
        d.mkdir(parents=True, exist_ok=True)
        (d / "known_marketplaces.json").write_text(json.dumps(
            {"relayo": {"source": {"source": "github", "repo": "SUPERD6/relayline"}}}), encoding="utf-8")
        (d / "installed_plugins.json").write_text(json.dumps(
            {"plugins": {"relayline@relayo": [{"version": "0.9.0"}]}}), encoding="utf-8")
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayline@relayo": True}}), encoding="utf-8")
        pins = plugin_pins()
        self.assertEqual(pins["claude"], {"ref": None, "version": "0.9.0", "name": "relayo"})
        steps = [c.strip() for c in plugintag.plugin_name_note("claude", plugin_names()["claude"], pins).splitlines()]
        self.assertIn("under its old name relayline", steps[0])
        self.assertEqual(steps[1:], ["claude plugin marketplace remove relayo",
                                     f"claude plugin install relayo --marketplace SUPERD6/relayo#{TAG}"])

    def test_codex_old_name_half_way_also_removes_the_old_plugin(self):
        note = setup.plugin_pin_note("codex", {"codex": {"ref": None, "version": None, "missing": True,
                                                         "name": "relayline"}})
        self.assertIn("the relayline plugin is enabled but its marketplace record is gone", note)
        self.assertIn("    codex plugin remove relayline@relayline\n", note)
        self.assertIn("    codex plugin add relayo@relayo", note)

    def test_a_branch_ref_does_not_claim_that_update_stays(self):
        note = setup.plugin_pin_note("claude", {"claude": {"ref": "main", "version": "0.8.1"}})
        self.assertIn("pinned to main (version 0.8.1), which is not a release tag", note)
        self.assertNotIn("stays", note)
        self.assertIn(f"#{TAG}", note)
        self.assertIn("stays on v0.0.1", setup.plugin_pin_note("claude", {"claude": {"ref": "v0.0.1", "version": None}}))

    # the real source-checkout test, with temporary directories (everywhere else it is mocked)
    def test_source_checkout_detection(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as t:
            t = Path(t).resolve()
            for name in ("dir", "file", "grand", "none"):
                (t / name / "x" / "ccx").mkdir(parents=True)
            (t / "dir" / "x" / ".git").mkdir()                       # a clone
            (t / "file" / "x" / ".git").write_text("gitdir: ../elsewhere", encoding="utf-8")   # a worktree
            (t / "grand" / ".git").mkdir()                            # only two levels above the package
            cache = t / "plugins" / "cache" / "relayo" / "relayo" / "0.8.2"
            (cache / "ccx").mkdir(parents=True)
            (cache / ".git").mkdir()                                  # Codex's plugin cache copy carries a .git
            self.assertTrue(REAL_IN_CHECKOUT(t / "dir" / "x" / "ccx"))
            self.assertTrue(REAL_IN_CHECKOUT(t / "file" / "x" / "ccx"))
            self.assertFalse(REAL_IN_CHECKOUT(t / "grand" / "x" / "ccx"))
            self.assertFalse(REAL_IN_CHECKOUT(cache / "ccx"))
            self.assertFalse(REAL_IN_CHECKOUT(t / "none" / "x" / "ccx"))


if __name__ == "__main__":
    unittest.main()
