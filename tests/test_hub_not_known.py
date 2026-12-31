"""While the file that says where the hub is cannot be read, no AI is started, whichever way the work comes: its caps and its
settings are in that hub, and not in the default one that ccx looks into meanwhile."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from ccx import agents, api, apiread, config, delegate, doctor, firstchange, latereview, learn, ledger, quotaprobe, stop, ui, waitlist
from ccx.commands import go_on, list_on
from test_ccx import Env
from test_mcp_jobs import JobsEnv

ROOT = Path(config.__file__).parents[1]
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


def put_away(folder: Path, to: Path) -> None:
    """Windows refuses while a file in it is open: asked again for a moment."""
    for left in range(20, -1, -1):
        try:
            return folder.rename(to)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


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
                     ("send", "--to", "codex", "--thread", "t", "--force", "hello"), ("owed", "--run"), ("fresh", "--as", "claude", "--launch")):
            with self.subTest(argv):
                self.none(*argv)
        self.assertEqual([f.name for f in (self.hub / "ccx" / "runs").iterdir()], [first])
        self.file.unlink()
        self.assertTrue(json.loads(self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look").stdout)["ok"])

    def test_nor_is_the_file_replaced_or_a_tool_wired_to_the_default_hub(self):
        for bad in (BROKEN.encode(), "hub = '/mine'\n".encode("utf-16"), b"hub = 'D:/\xce\xd2'\n"):
            self.file.write_bytes(bad)
            for argv in (("setup", "--yes"), ("setup",), ("sync", "--apply"), ("setup", "--restore", "none.zip", "--yes")):
                with self.subTest(argv, bad=bad):
                    r = self.ccx(*argv, stdin="")
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertNotIn("--force", r.stdout)
                    self.assertEqual(self.file.read_bytes(), bad)
        self.assertFalse(self.hub.exists())
        self.file.write_bytes(BROKEN.encode())
        for argv in (("setup", "--yes"), ("sync", "--apply"), ("setup", "--restore", "none.zip", "--yes")):
            r = self.ccx(*argv, stdin="")
            self.assertIn("cannot tell which hub is yours", r.stdout + r.stderr, argv)

    def test_no_setting_goes_into_the_default_hub(self):
        lines = (("config", "set", "ui.lang", "en"), ("config", "set", "run.max_usd", "3"), ("roles", "set", "reviewer", "claude"),
                 ("roles", "unset", "reviewer"), ("models", "use", "m-new", "--for", "m-old", "--agent", "claude"),
                 ("models", "back", "--agent", "claude"), ("init",), ("init", "--snapshot", "x.md", "--force"),
                 ("skills", "install", "--apply"), ("autonomy", "set", "L0"), ("ability", "set", "claude.sonnet", "test", "prefer"))
        self.file.write_text(BROKEN)
        for argv in lines:
            with self.subTest(argv):
                r = self.ccx(*argv)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertRegex(r.stdout + r.stderr, "nothing was (changed|done): ")
        self.assertFalse((self.hub / "ccx" / "settings.toml").exists() or (self.hub / "ccx" / "tiers.toml").exists() or (self.hub / "skills").exists())
        self.assertEqual(self.ccx("init", "--hub", str(self.work / "new"), "--force").returncode, 0)     # says which one is meant

    def test_nor_while_the_hub_that_the_file_names_is_not_there(self):
        """On a drive that is not connected, say. Nobody made one yet: the default one is meant, as before."""
        mine = self.work.parent.resolve() / "drive" / "my hub"         # as `init` writes it
        self.assertEqual(self.ccx("init", "--hub", str(mine)).returncode, 0)
        self.ccx("config", "set", "run.max_usd", "3")
        away = mine.parent.rename(self.work.parent / "away")
        for argv in (("run", "--to", "claude", "--model", "sonnet", "--effort", "low", *PLAIN, "look"), ("run", *ROUTED, *PLAIN, "look"),
                     ("q", "run"), ("ask", "--from", "codex", "why?")):
            with self.subTest(argv):
                self.none(*argv)
        for argv in (("config", "set", "run.max_usd", "9"), ("mem", "add", "a note"), ("mem", "verify", "1"), ("mem", "compact")):
            r = self.ccx(*argv)
            self.assertRegex(r.stdout + r.stderr, "nothing was (changed|done)", argv)
        self.assertIn("run this again", self.ccx("uninstall").stdout)
        self.assertIn(str(mine), self.ccx("doctor").stdout)
        self.assertEqual((mine.parent.exists(), (self.hub / "ccx" / "settings.toml").exists(), (self.hub / "memory" / "journal.jsonl").exists()),
                         (False, False, False))
        away.rename(mine.parent)
        self.assertTrue(json.loads(self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look").stdout)["ok"])
        self.assertEqual(len([*(mine / "ccx" / "runs").iterdir()]), 1)

    def test_a_new_one_can_be_begun_where_the_file_says(self):
        self.file.write_text(f"hub = '{self.work.parent / 'gone'}'\n")
        self.none("run", "--to", "claude", *ROUTED, *PLAIN, "look")
        self.assertEqual(self.ccx("init", "--hub", str(self.work.parent / "gone")).returncode, 0)
        self.assertTrue(json.loads(self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look").stdout)["ok"])

    def test_the_word_that_stands_for_a_folder_is_no_folder(self):
        self.assertIn("in place of FOLDER", (r := self.ccx("init", "--hub", "FOLDER")).stdout + r.stderr)
        self.assertFalse(self.file.exists())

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
        self.file.write_text(f"hub = '{self.work}'\n")                 # put right meanwhile: this one still looks into the wrong hub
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
        self.file.write_text(f"hub = '{self.work}'\n")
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
        for text in (BROKEN, f"hub = '{self.work}'\n"):                # the page was opened before it was put right
            self.file.write_text(text)
            with self.assertRaisesRegex(ValueError, "nothing was started"):
                ui.execute_chat(p, argv, self.work)
            with self.assertRaisesRegex(ValueError, "nothing was started"):
                ui.execute(p, ["ccx", "resume", "r1", "go on"], background=True)
        self.assertFalse(self.log.exists() or p.runs.exists())

    def test_what_was_open_before_makes_no_new_one_where_it_was(self):
        """The hub was moved: whether the file still names the old place or another one by now, it is not made anew."""
        mine, moved = self.work.parent / "mine", self.work.parent / "moved"
        mine.mkdir()
        self.file.write_text(f"hub = '{mine}'\n")
        p = config.paths()
        with mock.patch.dict(os.environ, config.hub_env(p)):
            config.require_hub(p)
        pages = [ui.UI(p, port=0), ui.UI(p, port=0, inside="a job opened it")]
        for page in pages:
            threading.Thread(target=page.httpd.serve_forever, daemon=True).start()
            self.addCleanup(page.httpd.server_close)
            self.addCleanup(page.httpd.shutdown)
        put_away(mine, moved)
        chat = ["ccx", "run", "--from", "user", "--cwd", str(self.work), "--mode", "read", "--", "look"]
        for text, said in ((f"hub = '{mine}'\n", str(mine)), (f"hub = '{moved}'\n", "start the program again"), ("", "start the program again")):
            with self.subTest(text):
                self.file.write_text(text)
                for start in (lambda: ui.execute_chat(p, chat, self.work), lambda: ui.execute(p, ["ccx", "verify", "r1", "--ok", "1"], background=False),
                              lambda: apiread.Seen(p).upto()):
                    with self.assertRaisesRegex((ValueError, OSError, sqlite3.Error), re.escape(said)):
                        start()
                with mock.patch.dict(os.environ, {"CCX_HUB": str(mine), "CCX_HUB_FROM": f"file:{mine}"}):       # in what it started
                    self.assertIn(said, config.hub_unknown())
                got = api.Api(p).call("look", {"trial": True}, apiread.Caller("person"))
                self.assertIn(said, got["error"]["say"])
                for page, path in ((page, path) for page in pages for path in ("/api/say/run", "/api/act/run", "/api/attach")):
                    r = urllib.request.Request(f"http://127.0.0.1:{page.httpd.server_port}{path}", b"{}", {"X-CCX-Token": page.token})
                    with self.assertRaises(urllib.error.HTTPError) as no:
                        urllib.request.urlopen(r)
                    self.assertIn(said, json.loads(no.exception.read())["error"])
        self.assertFalse(mine.exists())

    def test_what_waits_while_the_hub_is_moved_makes_no_new_one_either(self):
        mine = self.work.parent / "mine"
        (mine / "ccx").mkdir(parents=True)
        self.file.write_text(f"hub = '{mine}'\n")
        p, me = config.paths(), apiread.Caller("person")
        ledger.append_event(p, {"type": "x", "ts": time.time()})
        page = api.Api(p)
        upto, got = page.call("look", {"trial": True}, me)["data"]["upto"], []
        waits = threading.Thread(target=lambda: got.append(page.call("changes", {"trial": True, "since": upto, "wait": 20}, me)))
        waits.start()
        time.sleep(0.5)
        self.assertEqual(got, [])
        put_away(mine, self.work.parent / "moved")
        waits.join(20)
        self.assertEqual(got[0]["error"]["code"], "cannot")
        self.assertIn(str(mine), got[0]["error"]["say"])
        agents.cache_login(p, "claude", True)
        self.assertFalse(mine.exists())

    def test_nothing_goes_on_by_itself(self):
        p = config.paths()
        self.file.write_text(BROKEN)
        self.assertIn("not valid TOML", go_on._not_now(p, config.load_config(p), "claude", self.work))
        with mock.patch.object(list_on.common, "detach") as begun:
            list_on.start(p, self.work, {"root": str(self.work)}, {})
        with mock.patch.dict(os.environ, begun.call_args.args[2]), self.assertRaises(ValueError):
            config.require_hub()
        with (mock.patch.object(latereview.owed, "ids", return_value=["r1"]), mock.patch.object(latereview.owed, "on", return_value=True),
              mock.patch.object(latereview, "agent_around", return_value=False), mock.patch.object(latereview.subprocess, "run") as begun):
            (p.state / latereview.owed.FOLDER).mkdir(parents=True)
            latereview.owed.file_of(p, "r1").write_text("{}")
            self.assertFalse(latereview.kick(p))
            begun.assert_not_called()
            self.file.write_text("")
            self.assertTrue(latereview.kick(p))
            begun.assert_called_once()
        self.file.write_text(BROKEN)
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
        for argv in (("stop", "--all"), ("doctor",), ("config", "show")):                          # what looks or stops still works
            r = self.ccx(*argv)
            self.assertIn("starting no AI until that is put right", r.stderr, argv)
            self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(stop.dispatch_mark(config.paths()).exists())
        self.assertIn("gone.toml", str(self.file.readlink()))
        self.assertEqual(doctor.config_row(config.paths())[0], "FAIL")
        self.file.unlink()
        (self.hub / "ccx" / "settings.toml").symlink_to(self.work / "gone.toml")
        self.log.unlink(missing_ok=True)                             # `ccx doctor` asks each tool for its version
        self.assertEqual(self.ccx("run", "--to", "claude", *ROUTED, *PLAIN, "look").returncode, 3)
        self.assertFalse(self.log.exists())
        folder = self.work / "folder"
        folder.symlink_to(self.work / "away", target_is_directory=True)
        with mock.patch.dict(os.environ, CCX_CONFIG=str(folder / "config.toml")):
            self.assertIn("cannot be read", config.hub_unknown())

    def test_a_folder_that_cannot_hold_one_has_none(self):
        (self.work / "a file").write_text("")
        with mock.patch.dict(os.environ, CCX_CONFIG=str(self.work / "a file" / "config.toml")):
            config.require_hub()

    def test_one_that_kept_its_hub_goes_on_once_the_file_is_right_again(self):
        p = config.paths()
        self.file.write_text(BROKEN)
        with mock.patch.dict(os.environ, config.hub_env(p)):
            self.assertIn("not valid TOML", config.no_hub(p))
            self.file.write_text("")
            config.require_hub(p)

    def test_the_alarm_knows_who_named_the_hub(self):
        with mock.patch.object(waitlist.alarm, "here", return_value=True), mock.patch.object(waitlist.alarm, "put") as put:
            for env in ({}, {"CCX_HUB": str(self.hub)}):
                with mock.patch.dict(os.environ, env):
                    waitlist.arm(config.paths(), {"runs": {"r": {"at": time.time() + 60}}, "lists": {}})
        self.assertEqual(sorted({tuple(c.args[1][2:]) for c in put.call_args_list}), [(), ("named",)])
        self.file.write_text(BROKEN)
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        for more, known in (([], False), (["named"], True)):
            code = ("import sys, runpy, ccx.oslock as o, ccx.config as c\n"
                    "o.hold = lambda *a, **k: (print(c.hub_unknown() is None), sys.exit(0))\n"
                    "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")
            r = subprocess.run([sys.executable, "-c", code, go_on.__file__, str(self.hub), *more], env=self.env, capture_output=True,
                               text=True, cwd=ROOT)
            self.assertEqual(r.stdout.strip(), str(known), r.stderr)

    def test_a_fix_round_that_may_not_start_is_not_called_stopped(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)
        real = delegate.fix_request

        def broken(*a):
            self.file.write_text(BROKEN)
            return real(*a)
        with (mock.patch.dict(os.environ, {**self.env, "FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "issues,pass"}),
              mock.patch.object(delegate, "fix_request", broken)):
            rec = delegate.run(delegate.Request(to="codex", brief="change x to 2 in a.py", cwd=self.work, mode="write", model="gpt-6-luna",
                                                effort="low", fallback=False, review="on"), config.paths())
        self.assertIn("not valid TOML", rec["fix_round_not_started"])
        self.assertNotIn("stop_requested", rec)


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
        self.file.write_text(f"hub = '{self.work}'\n")
        self.assertIn("start the program again", json.dumps(late.call("run", task="add half.py", to="claude")))
        self.assertEqual(self.runs(), [])
        self.assertFalse(self.log.exists())

    def test_a_job_that_waits_for_the_person_makes_no_new_hub_either(self):
        unnamed(self)
        mine = self.top / "mine"
        mine.mkdir()
        self.file.write_text(f"hub = '{mine}'\n")
        self.env.update({"CCX_HUB": str(mine), "CCX_HUB_FROM": f"file:{mine}"})      # as ccx hands it on to what it starts
        c = self.client("write")
        asks = c.call("run", task="add half.py", to="claude")
        self.assertEqual(asks["state"], "needs the person", asks)
        self.assertEqual(c.call("show", id=asks["id"], wait=40)["state"], "needs the person")      # at once
        put_away(mine, self.top / "moved")
        for more in ({"wait": 40}, {}):
            self.assertIn(mine.name, c.call("show", fail=True, id=asks["id"], **more)["error"])
        self.assertFalse(mine.exists() or self.hub.exists())

    def test_nor_one_that_was_connected_when_the_hub_was_moved(self):
        unnamed(self)
        mine, moved = self.top / "mine", self.top / "moved"
        mine.mkdir()
        self.file.write_text(f"hub = '{mine}'\n")
        c = self.client("write")
        waits = c.begin("show", since=c.call("show")["upto"], wait=20)
        time.sleep(0.5)
        put_away(mine, moved)
        self.assertIn(mine.name, c.end(waits, fail=True)["error"])
        for text, said in ((f"hub = '{mine}'\n", mine.name), (f"hub = '{moved}'\n", "start the program again")):
            self.file.write_text(text)
            for name, more in (("run", {"task": "add half.py", "to": "claude"}), ("show", {}), ("note", {"to": "codex", "text": "hello"})):
                with self.subTest(name, text=text):
                    out = c.call(name, fail=True, **more)
                    self.assertIn(said, out["error"])
                    self.assertEqual(out.get("started"), "no" if name == "run" else None)
        self.assertFalse(mine.exists() or self.log.exists())


if __name__ == "__main__":
    unittest.main()
