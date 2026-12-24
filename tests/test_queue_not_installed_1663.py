"""#1663: a queue piece or a discussion that names an AI without a program on this machine: the piece stays as it was,
with no try used up, a one-time yes is not used up, and no turn of the discussion is paid for."""
import json
import os
from unittest import mock

from ccx import delegate
from ccx.commands import workqueue
from ccx.config import load_config
from ccx.delegate import NotInstalled
from test_available import claude_quota
from test_grants_dispatch_1358 import DispatchEnv, wq
from test_not_installed_1658 import TestNotInstalled as _Missing

SAID = "gemini CLI not found on PATH"
without = _Missing.without
del _Missing


class TestNotHere(DispatchEnv):
    without = without

    def piece(self, name, to="gemini", **extra):
        return wq.add(self.work, name, f"inspect {name}", to=to, mode="read", minutes=5, **extra)["id"]

    def left_alone(self, i, before):
        now = wq.load(self.work)["items"][i]
        self.assertEqual((now["status"], now.get("failures"), now.get("run"), now.get("live")),
                         (before["status"], before.get("failures"), before.get("run"), before.get("live")))
        self.assertIn(SAID, now["summary"])

    def test_the_piece_stays_as_it_was_and_the_others_run(self):
        for lanes in ((), ("--lanes", "1")):
            with self.subTest(lanes=lanes):
                no, ok = self.piece("no"), self.piece("ok", to="codex")
                before, asked = wq.load(self.work)["items"][no], len(self.calls())
                for _ in range(4):                               # more often than the tries a piece has
                    r = self.ccx("q", "run", "--from", "claude", *lanes, env=self.without("gemini"))
                    row = [x for x in json.loads(r.stdout)["results"] if x["id"] == no][0]
                    self.assertEqual((row["refused"], row["status"]), ("not_installed", "todo"))
                    self.assertIn(SAID, row["skipped"])
                self.left_alone(no, before)
                self.assertEqual(wq.load(self.work)["items"][ok]["status"], "done")
                self.assertEqual({c["agent"] for c in self.calls()[asked:]}, {"codex"})
                out = self.q("run", "--from", "claude", *lanes)                       # installed by now
                self.assertEqual([(x["id"], x["status"]) for x in out["results"]], [(no, "done")])

    def test_no_run_folder_is_left(self):
        self.piece("no")
        self.ccx("q", "run", "--from", "claude", env=self.without("gemini"))
        runs = self.hub / "ccx" / "runs"
        self.assertEqual([d.name for d in runs.iterdir()] if runs.is_dir() else [], [])

    def test_a_rung_that_took_its_place_is_not_here_either(self):
        """run() itself says it: the one asked for is here, but not what would be used in its place."""
        i = self.piece("no", to="codex")
        before = wq.load(self.work)["items"][i]
        gone = mock.patch.object(workqueue, "run", side_effect=NotInstalled(SAID))
        with mock.patch.dict(os.environ, self.env), gone:
            row = workqueue._one(wq.load(self.work)["items"][i], self.work, "claude", self.p, load_config(self.p))
        self.assertEqual((row["refused"], row["status"], row["skipped"]), ("not_installed", "todo", SAID))
        self.left_alone(i, before)
        self.assertEqual(list((self.hub / "ccx" / "runs").iterdir()), [])

    def test_so_when_run_had_written_the_prompt_already(self):
        """run() finds it out while it plans, after it wrote the prompt: its folder is not empty."""
        i = self.piece("no", to="codex")
        before = wq.load(self.work)["items"][i]
        gone = mock.patch.object(delegate, "first_plan", side_effect=NotInstalled(SAID))
        with mock.patch.dict(os.environ, self.env), gone:
            for _ in range(4):
                row = workqueue._one(wq.load(self.work)["items"][i], self.work, "claude", self.p, load_config(self.p))
                self.assertEqual((row.get("refused"), row["status"]), ("not_installed", "todo"), row)
        self.left_alone(i, before)
        self.assertTrue(list((self.hub / "ccx" / "runs").glob("*/prompt.md")))

    def test_a_yes_for_the_batch_is_not_used_up(self):
        self.piece("no")
        argv = self.batch()
        gid = self.issue(argv)
        out = self.run_it(argv, gid, env=self.without("gemini"))
        self.assertEqual((out["delegated"], out["refused"]), (False, "not_installed"), out)
        self.assertIn(SAID, out["why"])
        self.assertEqual(self.row(gid)["state"], "approved")
        self.assertEqual([x["status"] for x in self.run_it(argv, gid)["results"]], ["done"])
        self.assertEqual(self.row(gid)["state"], "done")

    def not_used_up(self, to, refused, says):
        self.piece("no", to=to)
        argv = self.batch()
        gid = self.issue(argv)
        out = self.run_it(argv, gid)
        self.assertEqual((out["delegated"], out["refused"]), (False, refused), out)
        self.assertIn(says, out["why"])
        self.assertEqual(self.row(gid)["state"], "approved")

    def test_nor_for_one_that_would_go_on_for_money(self):
        with mock.patch.dict(os.environ, self.env):
            claude_quota(0.9, paid=True)
        self.not_used_up("claude", "no_quota", "could cost real money")

    def test_a_piece_for_whoever_can_take_it_starts(self):
        self.piece("any", to="auto")
        argv = self.batch()
        self.assertEqual([x["status"] for x in self.run_it(argv, self.issue(argv))["results"]], ["done"])

    def test_nor_for_a_module_that_is_off(self):
        self.not_used_up("demo", "module", "modules.on")

    def test_a_yes_for_the_batch_is_not_used_up_on_a_nearly_full_disk(self):
        self.piece("ok", to="codex")
        argv = self.batch()
        gid = self.issue(argv)
        limits = self.hub / "ccx" / "tiers.toml"
        limits.write_text("[run]\nmin_free_mb = 1000000000\n", encoding="utf-8")
        out = self.run_it(argv, gid)
        self.assertEqual((out["delegated"], out["refused"]), (False, "disk_full"), out)
        self.assertIn("more must be free", out["why"])
        self.assertEqual((self.row(gid)["state"], self.calls()), ("approved", []))
        limits.unlink()
        self.assertEqual([x["status"] for x in self.run_it(argv, gid)["results"]], ["done"])

    def test_a_yes_is_used_when_one_piece_can_start(self):
        self.piece("no")
        self.add("ok")
        argv = self.batch()
        gid = self.issue(argv)
        out = self.run_it(argv, gid, env=self.without("gemini"))
        self.assertEqual(sorted(x["status"] for x in out["results"]), ["done", "todo"], out)
        self.assertEqual(self.row(gid)["state"], "done")

    def test_a_discussion_does_not_begin(self):
        for extra in ((), ("--bg",), ("--dry-run",)):
            with self.subTest(extra=extra):
                r = self.ccx("discuss", "--with", "codex,gemini", "--confirmed", *extra, "which way?",
                             env=self.without("gemini"))
                self.assertEqual(r.returncode, 3, r.stdout)
                self.assertIn(SAID, json.loads(r.stdout)["error"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.j("discuss", "--list")["discussions"], [])
