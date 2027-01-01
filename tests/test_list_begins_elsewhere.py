"""A list with a standing yes: a piece that names a tool whose plan is nearly used up begins on another one, as it would go on
there had the limit come while it was at work; and `ccx q ls` says which limit it waits for when nobody else can (fakes only)."""

import json
import subprocess
import time
from unittest import mock

from ccx import delegate, ledger, nod, queue as wq, quotaprobe
from ccx.commands import workqueue
from ccx.config import load_config, paths
from ccx.plan import NoRungLeft
from ccx.request import Request
from test_nod import DONE, NodEnv
from test_paid_overflow import claude_quota, codex_quota


class TestBeginsElsewhere(NodEnv):
    def setUp(self):
        super().setUp()
        codex_quota(100, paid=True)
        self.env.pop("FAKE_STATUS_CODEX", None)

    def piece(self, *args):
        self.answers(one=[DONE])
        return self.q("add", "one", "--brief", "look at <one>", "--to", "codex", "--mode", "read", *args)["id"]

    def record(self, i):
        return ledger.load_run(paths(), self.item(i)["run"])

    def test_it_begins_on_another_tool_and_the_receipt_says_so(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        self.q("nod")
        self.run_list()
        rec = self.record(i)
        self.assertEqual((self.item(i)["status"], self.item(i)["agent"], rec["requested_agent"]), ("done", "claude", "codex"))
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude"])
        self.assertIn("codex was passed over", rec["passed_over"][0])
        self.assertEqual(self.due()["why"], "done")

    def test_without_the_yes_it_waits_as_before(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        row = self.run_list()["results"][0]
        self.assertEqual((row["refused"], self.item(i)["status"], self.asked("one")), ("no_quota", "todo", []))

    def test_a_tool_that_does_not_start_is_not_given_it(self):
        claude_quota(0.1, paid=False)
        i = self.piece()
        broken = self.hub / "broken.py"                    # there, but it does not even say its version
        broken.write_text("raise SystemExit(1)\n", encoding="utf-8")
        self.env["CCX_CLAUDE_BIN"] = str(broken)
        self.q("nod")
        self.assertEqual(self.run_list()["results"][0]["refused"], "no_quota")
        self.assertEqual((self.item(i)["status"], self.asked("one")), ("todo", []))

    def test_as_shipped(self):
        (self.hub / "ccx" / "tiers.toml").unlink()
        claude_quota(0.1, paid=False)
        i = self.piece()
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(i)["status"], self.item(i)["agent"]), ("done", "claude"))

    def test_each_tool_that_is_waited_for_is_named(self):
        claude_quota(1.0, paid=True)
        self.answers(one=[DONE], two=[DONE])
        for word, to in ("one", "codex"), ("two", "claude"):
            self.q("add", word, "--brief", f"look at <{word}>", "--to", to, "--mode", "read")
        self.q("nod")
        self.run_list()
        said = self.ccx("q", "ls").stdout.split("waits for a usage limit")[1]
        self.assertIn("codex: not started", said)
        self.assertIn("claude: not started", said)

    def test_a_limit_met_at_work_is_named_too(self):
        claude_quota(0.1, paid=False)
        self.nobody_else()
        self.answers(two=[{"quota": 3 * 3600}, DONE])
        self.q("add", "two", "--brief", "look at <two>", "--to", "claude", "--mode", "read")
        self.q("nod")
        self.run_list(2)
        self.assertRegex(self.ccx("q", "ls").stdout, r"waits for a usage limit to end .*claude.* met a usage limit")

    def test_one_met_at_work_and_one_not_started_are_both_named(self):
        claude_quota(1.0, paid=False)
        self.nobody_else()
        self.answers(one=[DONE], two=[{"quota": 3 * 3600}, DONE])
        for word, to in ("one", "codex"), ("two", "claude"):
            self.q("add", word, "--brief", f"look at <{word}>", "--to", to, "--mode", "read")
        self.q("nod")
        self.run_list(2)
        self.assertEqual(self.asked("one"), [])
        said = self.ccx("q", "ls").stdout.split("waits for a usage limit")[1]
        self.assertRegex(said, r"claude.* met a usage limit.*codex: not started")

    def test_two_limits_met_at_work_are_both_named(self):
        self.piece()
        self.q("nod")
        p, cfg = paths(), load_config(paths())
        yes = nod.standing(wq.load(self.work))
        before = nod.begins(p, self.work, cfg, yes, False)
        for tool in "codex", "claude":
            yes.limited({"to": tool}, {"kind": "quota", "resets_at": time.time() + 3600, "ask": f"{tool} met a usage limit"}, True, True)
        said = nod.ends(p, self.work, cfg, yes, before, yes.stop())
        self.assertIn("codex met a usage limit; claude met a usage limit", json.dumps(said))

    def test_a_piece_that_waits_for_a_drive_is_not_said_to_wait_for_the_limit(self):
        one = self.piece()
        two = self.q("add", "two", "--brief", "look at <two>", "--to", "codex", "--mode", "read")["id"]
        self.q("nod")
        p, cfg = paths(), load_config(paths())
        yes = nod.standing(wq.load(self.work))
        nod.ends(p, self.work, cfg, yes, nod.begins(p, self.work, cfg, yes, False), {"stopped": "no folder", "ask": "E: is not there", "results": [
            {"id": one, "skipped": "codex: not started, its plan is nearly used up", "resets_at": time.time() + 3600},
            {"id": two, "skipped": "E: is not there", "refused": "no_folder"}]})
        line = next(x for x in self.ccx("q", "ls").stdout.splitlines() if "waits for a usage limit" in x)
        self.assertTrue(line.startswith(f"{one} waits"), line)
        self.assertIn("E: is not there; codex: not started, its plan is nearly used up", line)

    def test_a_tool_that_is_not_signed_in_is_not_said_to_be_at_a_limit(self):
        rec = {"run_id": "r", "kind": "auth", "attempts": [{"agent": "claude", "kind": "quota", "retry_after": 9.0}, {"agent": "codex", "kind": "auth"}]}
        noted = []
        yes = mock.Mock(limited=lambda it, stop, *a: noted.append(stop["ask"]))
        workqueue._limited(yes, {"id": "q1"}, rec)
        self.assertIn("claude met a usage limit; codex is not signed in", noted[0])

    def test_nobody_else_can_and_the_list_says_what_it_waits_for(self):
        claude_quota(1.0, paid=True)
        i = self.piece()
        self.q("nod")
        self.run_list()
        self.assertEqual((self.item(i)["status"], self.asked("one"), self.due()["why"]), ("todo", [], "limit"))
        said = self.ccx("q", "ls").stdout
        self.assertIn(f"{i} waits for a usage limit to end", said)
        self.assertRegex(said.split("waits for a usage limit")[1], r"\(until .*\d\d:\d\d.*\)\. Then: ccx q --cwd .* run --bg\. .*codex")


class TestWhoIsAsked(NodEnv):
    """delegate.first_plan itself, for a job that names codex, with codex near the end of a plan that goes on for money."""
    def setUp(self):
        super().setUp()
        codex_quota(100, paid=True)
        claude_quota(0.1, paid=False)

    def first(self, **kw):
        req = Request(**{"brief": "look", "to": "codex", "mode": "read", "cwd": self.work, "caller": "claude", "start_elsewhere": True, **kw})
        try:
            return delegate.first_plan(req, paths(), load_config(paths()), 0)[0][0]["agent"]
        except NoRungLeft:
            return "waits"

    def test_who_has_to_wait_all_the_same(self):
        for mode in "read", "write":
            self.assertEqual(self.first(mode=mode), "claude")
        self.assertEqual(self.first(resume_run="x", continued=True), "claude")                  # a new task in a conversation that is warm
        for kw in {"fallback": False}, {"pinned": True}, {"resume_run": "x"}, {"only_there": "its session is there"}, {"start_elsewhere": False}:
            with self.subTest(kw):
                self.assertEqual(self.first(**kw), "waits")

    def test_one_that_would_be_stopped_before_it_begins_is_not_asked(self):
        """The piece would count as failed, and it only waits."""
        noted = []

        def why_not(kind, *a, note=True, **k):
            noted.append(note)
            return delegate.repofiles.Stop("look first") if kind == "claude" else None
        with mock.patch.object(delegate.repofiles, "why_not", why_not):
            self.assertEqual(self.first(), "waits")
        self.assertEqual(set(noted), {False})                   # only considered: nothing is put before the person for it
        with mock.patch.object(delegate, "_module_refused", lambda req, to, *a: "no" if to == "claude" else None):
            self.assertEqual(self.first(), "waits")

    def test_nor_one_whose_settings_differ_where_the_work_begins(self):
        """Somebody may have to look at them first; what is in the folder now does not say so."""
        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.work, check=True, capture_output=True, text=True).stdout.strip()
        if not (self.work / ".git").exists():
            git("init", "-q")
        git("commit", "-qm", "init", "--allow-empty")
        git("branch", "same")
        (self.work / "sub" / ".claude").mkdir(parents=True)
        (self.work / "sub" / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
        git("add", "sub/.claude/settings.json")
        tree = git("write-tree")
        git("branch", "other", git("commit-tree", tree, "-p", "HEAD", "-m", "settings"))
        git("rm", "-qrf", "sub")
        for name, then in ("same", "claude"), ("other", "waits"), ("gone", "waits"):
            with self.subTest(name):
                self.assertEqual(self.first(mode="write", worktree=True, from_branch=name), then)

    def test_what_the_other_one_said_hours_ago_is_asked_again(self):
        with mock.patch.object(quotaprobe, "maybe_refresh", lambda p, cfg, who, *a: who == ["claude"] and claude_quota(1.0, paid=True)):
            self.assertEqual(self.first(), "waits")

    def test_the_next_one_is_asked_when_the_first_cannot(self):
        real, asked = delegate._fallback_plan, []

        def pick(*a, exclude=(), **kw):
            asked.append(exclude)
            return {**real(*a, exclude=("codex",), **kw), **({"agent": "antigravity"} if len(asked) == 1 else {})}
        with mock.patch.object(delegate, "_fallback_plan", pick), mock.patch.object(delegate, "_held_at_start", lambda r, p, c, to: to != "claude"):
            self.assertEqual(self.first(), "claude")
        self.assertEqual(asked, [("codex",), ("codex", "antigravity")])
