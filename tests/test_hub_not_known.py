"""While the file that says where the hub is cannot be read, no AI is started, whichever way the work comes: its caps and its
settings are in that hub, and not in the default one that ccx looks into meanwhile."""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from ccx import config, firstchange, latereview, learn, quotaprobe, stop, ui
from ccx.commands import go_on, list_on
from test_ccx import Env
from test_mcp_jobs import JobsEnv

BROKEN = "hub = [\n"
ROUTED = ("--files", "3", "--coupling", "cross", "--clarity", "goal", "--force")
PLAIN = ("--mode", "read", "--review", "off", "--from", "codex")


def unnamed(test) -> None:
    """Nobody names the hub to what `test` starts: the file does, or the default one is meant."""
    home = Path(test.tmp.name) / "home"
    home.mkdir()
    test.env.update(HOME=str(home), USERPROFILE=str(home), HOMEDRIVE="", HOMEPATH="")
    del test.env["CCX_HUB"]
    del os.environ["CCX_HUB"]
    os.environ.update(HOME=str(home), USERPROFILE=str(home))
    test.file, test.hub = Path(test.env["CCX_CONFIG"]), home / ".ccx-hub"


class TestTheCommands(Env):
    def setUp(self):
        super().setUp()
        unnamed(self)

    def none(self, *argv, stdin=None):
        """The command says why, and no AI was called."""
        self.log.unlink(missing_ok=True)
        r = self.ccx(*argv, stdin=stdin)
        self.assertEqual(self.calls() if self.log.exists() else [], [], argv)
        self.assertIn("cannot tell which hub is yours", r.stdout + r.stderr, argv)
        self.assertNotEqual(r.returncode, 0, argv)

    def test_no_command_starts_one(self):
        first = json.loads(self.ccx("run", "--to", "claude", "--force", *PLAIN, "look").stdout)["run_id"]   # no file: the default hub
        self.assertTrue(self.calls())
        self.ccx("q", "add", "look here", "--mode", "read")
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": "a", "brief": "look", "mode": "read", "files": 3, "coupling": "cross"}]}))
        self.file.write_text(BROKEN)
        for argv in (("run", "--to", "claude", "--model", "sonnet", "--effort", "low", *PLAIN, "look"),
                     ("run", "--to", "claude", *ROUTED, *PLAIN, "look"), ("run", *ROUTED, *PLAIN, "look"),
                     ("run", "--b", "4", "--force", *PLAIN, "look"), ("run", *ROUTED, *PLAIN, "--bg", "look"),
                     ("run", *ROUTED, *PLAIN, "--dry-run", "look"), ("batch", str(plan), "--from", "codex"),
                     ("ask", "--from", "codex", "why?"), ("discuss", "--with", "codex,claude", "--confirmed", "x?"),
                     ("way", "--yes", "look"),
                     ("resume", first, "go on"), ("resume", first, "go on", "--bg"), ("q", "run"),
                     ("send", "--to", "codex", "--thread", "t", "--force", "hello"), ("owed", "--run")):
            with self.subTest(argv):
                self.none(*argv)
        self.assertEqual([f.name for f in (self.hub / "ccx" / "runs").iterdir()], [first])
        self.file.unlink()
        self.assertTrue(json.loads(self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look").stdout)["ok"])

    def test_a_hub_that_is_named_is_known(self):
        self.file.write_text(BROKEN)
        r = self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look", env={"CCX_HUB": str(self.work.parent / "named")})
        self.assertTrue(json.loads(r.stdout)["ok"], r.stdout)

    def test_nor_with_settings_of_the_hub_that_cannot_be_read(self):
        for name in ("tiers.toml", "settings.toml"):
            f = self.hub / "ccx" / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("[run\nmax_usd = 1\n")
            for argv in (("--to", "claude", "--model", "sonnet", "--effort", "low"), ROUTED):
                r = self.ccx("run", *argv, *PLAIN, "look")
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertFalse(self.log.exists(), (name, argv))
            f.unlink()


class TestWhatCcxPassesOn(Env):
    """ccx names the hub to what it starts, and to itself: that is not somebody's word."""

    def setUp(self):
        super().setUp()
        unnamed(self)

    def test_what_picks_the_model_leaves_it_unknown(self):
        self.file.write_text(BROKEN)
        p = config.paths()
        learn._load.cache_clear()
        self.addCleanup(learn._load.cache_clear)
        learn.module(p, "routing")
        self.assertEqual(os.environ["CCX_HUB"], str(self.hub))
        with self.assertRaisesRegex(ValueError, "nothing was started"):
            stop.dispatch_guard(config.paths())
        self.file.write_text("hub = '/elsewhere'\n")                 # put right meanwhile: this one still looks into the wrong hub
        with self.assertRaisesRegex(ValueError, "start the program again"):
            config.require_hub()
        with mock.patch.dict(os.environ, CCX_HUB="/named"):          # said since
            config.require_hub()

    def test_what_is_started_can_still_tell(self):
        p = config.paths()
        for text, known in (("", True), (BROKEN, False)):
            self.file.write_text(text)
            for q in (p, config.paths()):
                with mock.patch.dict(os.environ, config.hub_env(q)):
                    self.assertEqual(config.hub_unknown() is None, known, (text, q))
        guessed = config.paths()
        self.file.write_text("hub = '/elsewhere'\n")
        with mock.patch.dict(os.environ, config.hub_env(guessed)):
            self.assertIn("start the program again", config.hub_unknown())
        with mock.patch.dict(os.environ, CCX_HUB="/named"):
            named = config.hub_env(config.paths())
        with mock.patch.dict(os.environ, named):
            self.file.write_text(BROKEN)
            config.require_hub()

    def test_the_page_starts_none(self):
        self.file.write_text(BROKEN)
        p = config.paths()
        argv = ["ccx", "run", "--from", "user", "--cwd", str(self.work), "--mode", "read", "--", "look"]
        for text in (BROKEN, "hub = '/elsewhere'\n"):                # the page was opened before it was put right
            self.file.write_text(text)
            with self.assertRaisesRegex(ValueError, "nothing was started"):
                ui.execute_chat(p, argv, self.work)
        self.assertFalse(self.log.exists() or p.runs.exists())

    def test_nothing_goes_on_by_itself(self):
        p = config.paths()
        self.file.write_text(BROKEN)
        self.assertIn("not valid TOML", go_on._not_now(p, config.load_config(p), "claude", self.work))
        with mock.patch.object(list_on.common, "detach") as begun:
            list_on.start(p, self.work, {"root": str(self.work)}, {})
        with mock.patch.dict(os.environ, begun.call_args.args[2]), self.assertRaises(ValueError):
            config.require_hub()
        self.assertFalse(latereview.kick(p))
        with self.assertRaisesRegex(ValueError, "nothing was started"):
            latereview.pay_all(p, config.load_config(p))

    def test_nor_a_small_question_about_what_is_left(self):
        self.file.write_text(BROKEN)
        p = config.paths()
        self.assertIn("not started", quotaprobe._probe_agent(p, "claude")["skipped"])
        self.assertFalse(self.log.exists())

    def test_a_link_to_a_place_that_is_away_is_not_no_file(self):
        try:
            self.file.symlink_to(self.work / "gone.toml")
        except OSError:
            self.skipTest("no links here")
        self.assertIn("cannot be read", config.hub_unknown())


class TestConnected(JobsEnv):
    def test_a_program_that_is_connected_starts_none(self):
        unnamed(self)
        firstchange.agree(self.repo, hub=self.hub)
        c = self.client("write")
        self.file.write_text(BROKEN)
        for more in ({"to": "claude"}, {}, {"to": "claude", "plan_only": True}):
            out = c.call("run", task="add half.py", **more)
            self.assertIn("cannot tell which hub is yours", json.dumps(out), more)
        late = self.client("write")                                  # started while it cannot be read, put right later
        self.file.write_text("hub = '/elsewhere'\n")
        self.assertIn("start the program again", json.dumps(late.call("run", task="add half.py", to="claude")))
        self.assertEqual(self.runs(), [])
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
