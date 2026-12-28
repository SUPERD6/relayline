"""#1734: an attempt that ended without its final usage line (its time limit, its sub-agents' cap, `ccx stop`, gone, its
ccx killed) carries what its own sub-agents used, once, as a normal end does. Fake CLIs only."""
import json
import os
import re
from pathlib import Path
from unittest import mock

import pytest
import test_recover as tr

from ccx import delegate, learn, livecap
from ccx.config import Paths
from ccx.runners import Outcome

CODEX = ("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--no-fallback",
         "--no-escalate", "x")
CLAUDE = ("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low", "--review", "off",
          "--no-escalate", "--no-fallback", "x")
HANG = {"FAKE_STATUS": "hang", "FAKE_HANG_S": "60"}
KID = {"FAKE_BIG_CHILD": "1"}                                # 50M in, 1M out, in a session file of its own
KID_OUT, OWN_OUT = 1_000_000, 100_000                       # its own: 120 every 2 s


class TestStoppedWithSubAgents(tr.RecoverEnv):
    start_and_kill_ccx = tr.TestSweep.start_and_kill_ccx
    stop_claude = tr.TestKilledUsage.stop_claude

    def ended(self, *cmd, **env):
        out = json.loads(self.ccx(*cmd, env={**HANG, **env}).stdout)
        return out, self.record(out["run_id"])["attempts"][0]

    def counted(self, a, kid=KID_OUT):
        self.assertGreater(a["usage"]["output_tokens"], kid)
        self.assertLess(a["usage"]["output_tokens"], kid + OWN_OUT)
        self.assertAlmostEqual(a["ae_usd"], learn.price_usd(Paths(self.hub), a["agent"], a["model"], a["usage"]), places=2)
        self.assertNotIn("usage_partial", a)

    @pytest.mark.serial
    def test_the_time_limit_and_a_resume_counts_them_once(self):
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        out, a = self.ended(*CODEX, **KID)
        self.assertEqual(a["kind"], "timeout")
        self.counted(a)
        self.assertGreater(self.rows(out["run_id"])[0]["usage4"]["output_tokens"], KID_OUT)
        r = json.loads(self.ccx("resume", out["run_id"], "go on", env={"FAKE_STATUS": "done", **KID}).stdout)
        self.assertLess(r["tokens"]["output"], OWN_OUT)

    @pytest.mark.serial
    def test_one_that_cannot_be_read_makes_it_a_lower_bound(self):
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        out, a = self.ended(*CODEX, **KID, FAKE_CHILD_RENAMED="1")
        self.assertEqual((a["kind"], a["usage_partial"], a["subagents_unread"]["n"]), ("timeout", True, 1))
        self.assertLess(a["usage"]["output_tokens"], OWN_OUT)
        self.assertEqual(self.rows(out["run_id"])[0]["ae_unknown"], 1)

    @pytest.mark.serial
    def test_a_model_without_a_price_stays_unknown(self):
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        _, a = self.ended(*[x if x != "gpt-6-luna" else "gpt-0-nobody" for x in CODEX], **KID)
        self.assertGreater(a["usage"]["output_tokens"], KID_OUT)
        self.assertIsNone(a["ae_usd"])

    @pytest.mark.serial
    def test_their_own_cap(self):
        self.tiers("[subagents]\nwatch_every_sec = 3\n")
        _, a = self.ended(*CODEX[:-1], "--budget", "0.5", "x", **KID)
        self.assertEqual(a["kind"], "over_budget")
        self.counted(a)

    @pytest.mark.serial
    def test_ccx_stop_and_one_that_disappeared(self):
        env = {"FAKE_TRANSCRIPT_OUT": "900", "FAKE_CHILD_OUT": "9000"}
        a = self.stop_claude(**env)[1]
        self.assertEqual((a["kind"], a["usage"]["output_tokens"]), ("user_stopped", 9900))
        self.counted(a, 9000)
        _, b = self.ended(*CLAUDE, **{**env, "FAKE_STATUS": "vanish"})
        self.assertEqual((b["kind"], b["usage"], b["ae_usd"]), ("error", a["usage"], a["ae_usd"]))

    @pytest.mark.serial
    def test_a_run_whose_ccx_was_killed(self):
        interrupted = []
        for renamed in ({}, {"FAKE_CHILD_RENAMED": "1"}):
            with self.subTest(renamed):
                run_id, _ = self.start_and_kill_ccx(**KID, **renamed)
                interrupted.append(run_id)
                self.ccx("stats")                              # closes it
                rec = self.record(run_id)
                a = rec["attempts"][0]
                self.assertEqual((rec["state"], a["recovered"]), ("interrupted", True))
                if renamed:
                    self.assertEqual((a["usage_partial"], a["subagents_unread"]["n"]), (True, 1))
                    self.assertTrue(learn.cost_unknown(a))
                else:
                    self.counted(a)
                    self.assertEqual([t["output"] for t in rec["codex_children"].values()], [KID_OUT])
        # Both writers can still be updating their own session files. StopEnv
        # reaps these before Env removes the hub, unlike addCleanup callbacks.
        self.assertCountEqual(self._bg, interrupted)

    @pytest.mark.serial
    def test_claude_that_ends_after_a_first_result(self):
        """It printed a `result` and works on: that result's usage and price are the first turn's."""
        env = {"FAKE_TRANSCRIPT_OUT": "900", "FAKE_CHILD_OUT": "9000", "FAKE_FIRST_TURN": "7"}
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        for kind, status in (("timeout", "hang"), ("error", "vanish")):
            with self.subTest(kind):
                _, a = self.ended(*CLAUDE, **{**env, "FAKE_STATUS": status})
                self.assertEqual((a["kind"], a["usage"]["output_tokens"], a["cost_usd"]), (kind, 9900, None))
                self.counted(a, 9000)
        _, a = self.ended(*CLAUDE, FAKE_FIRST_TURN="7", FAKE_STATUS="vanish")            # no transcript: a lower bound
        self.assertEqual((a["usage"]["output_tokens"], a["usage_partial"]), (7, True))

    @pytest.mark.serial
    def test_an_unread_file_does_not_go_below_the_first_result(self):
        """That result counts its sub-agents: what is read back without one of them must not be less."""
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        _, a = self.ended(*CLAUDE, FAKE_STATUS="hang", FAKE_TRANSCRIPT_OUT="900", FAKE_FIRST_TURN="70000",
                          FAKE_CHILD_OUT="unreadable")
        self.assertEqual((a["kind"], a["usage"]["output_tokens"], a["usage_partial"]), ("timeout", 70000, True))
        self.assertEqual(a["subagents_unread"]["n"], 1)

    @pytest.mark.serial
    def test_of_a_resumed_session_only_its_own_part(self):
        """A resumed session's result has the running totals of all its attempts (#817)."""
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        env = {"FAKE_STATUS": "hang", "FAKE_TRANSCRIPT_OUT": "400", "FAKE_CHILD_OUT": "unreadable"}
        out, a = self.ended(*CLAUDE, **{**env, "FAKE_CHILD_OUT": "10"})

        def models(n):
            return {"claude-sonnet": {"inputTokens": 10, "outputTokens": n, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}}

        [file] = Path(self.env["CLAUDE_CONFIG_DIR"]).rglob(a["session_id"] + ".jsonl")
        with file.open("a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"type": "cost-state", "totalCostUSD": 2.0, "modelUsage": models(5000)}) + "\n")
        first = {"type": "result", "subtype": "success", "session_id": a["session_id"], "result": "", "total_cost_usd": 2.9,
                 "usage": {"input_tokens": 0, "output_tokens": 100}, "modelUsage": models(6100)}
        for kid in file.with_suffix("").rglob("agent-1.jsonl"):
            kid.unlink()
        _, a = self.ended("resume", out["run_id"], "go on", **env, FAKE_RAW_LINES_CLAUDE=json.dumps(first))
        self.assertEqual((a["usage"]["output_tokens"], a["ae_usd"], a["subagents_unread"]["n"]), (1100, 0.9, 1))

    @pytest.mark.serial
    def test_the_first_results_cost_is_only_its_own_vendors(self):
        """Claude Code prices a DeepSeek run with Claude's table: that number is never the attempt's cost."""
        self.tiers("[defaults]\ntimeout_sec = 5\n")
        env = {"FAKE_STATUS": "hang", "FAKE_TRANSCRIPT_OUT": "900", "FAKE_FIRST_TURN": "70000", "FAKE_FIRST_COST": "9.0",
               "FAKE_CHILD_OUT": "unreadable", "DEEPSEEK_API_KEY": "sk-test"}
        self.assertEqual(self.ended(*CLAUDE, **env)[1]["ae_usd"], 9.0)
        _, a = self.ended("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "low",
                          "--review", "off", "--no-escalate", "--no-fallback", "x", **env)
        own = learn.price_usd(Paths(self.hub), "deepseek", "deepseek-flash", {"input_tokens": 1, "output_tokens": 70000})
        self.assertEqual((a["kind"], a["usage"]["output_tokens"]), ("timeout", 70000))
        self.assertAlmostEqual(a["ae_usd"], own, places=2)

    def test_a_quota_that_ends_after_a_first_result(self):
        """All its turns and its sub-agent's count; nothing to read back: the first turn is a lower bound, not the whole."""
        lines = [{"type": "result", "session_id": "s1", "usage": {"output_tokens": 7}},
                 {"type": "assistant", "session_id": "s1", "message": {"id": "m", "usage": {"input_tokens": 50, "output_tokens": 1}}}]

        def row(n):
            return json.dumps({"type": "assistant", "sessionId": "s1", "message": {
                "id": f"m{n}", "model": "claude-sonnet", "usage": {"output_tokens": n}}}) + "\n"

        def execute(agent, inv, timeout, env, **_):
            if transcript:
                folder = Path(env["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(inv.cwd or self.work).resolve()))
                (folder / "s1" / "subagents").mkdir(parents=True)
                (folder / "s1.jsonl").write_text(row(900), encoding="utf-8", newline="")
                (folder / "s1" / "subagents" / "agent-1.jsonl").write_text(row(9000), encoding="utf-8", newline="")
            return (Outcome(ok=False, kind="quota", error="usage limit reached", session_id="s1", usage={"output_tokens": 7},
                            cost_usd=0.5), "\n".join(map(json.dumps, lines)), "")
        def quota():
            with mock.patch.dict(os.environ, self.env), mock.patch.object(delegate, "execute", execute):
                return delegate.run(delegate.Request(to="claude", brief="x", mode="read", cwd=self.work, caller="user", tier="T2",
                                                     review="off", share_context="off", fallback=False), Paths(self.hub))["attempts"][0]
        transcript = False
        a = quota()
        self.assertEqual((a["kind"], a["usage"]["output_tokens"], a["usage"]["input_tokens"]), ("quota", 7, 50))
        self.assertEqual((a["cost_usd"], a["usage_partial"]), (None, True))
        transcript = True
        a = quota()
        self.assertEqual((a["kind"], a["usage"]["output_tokens"], a["cost_usd"]), ("quota", 9900, None))
        self.counted(a, 9000)

    def test_an_odd_count_of_sub_agents_ends_nothing(self):
        for spawned in ("1", {"a": 1}, None, 0):
            line = json.dumps({"type": "result", "subagent_stats": {"spawned": spawned}})
            self.assertTrue(livecap.over("claude", line), spawned)
        self.assertFalse(livecap.over("claude", json.dumps({"type": "result", "subagent_stats": {"spawned": 1}})))

    def test_claudes_files_a_workflows_too_and_one_that_cannot_be_opened(self):
        folder = self.work / "s1" / "subagents"
        for n, where in enumerate((folder, folder / "workflows" / "wf_1")):
            where.mkdir(parents=True)
            row = {"type": "assistant", "message": {"id": f"m{n}", "model": "claude-sonnet", "usage": {"output_tokens": 10}}}
            (where / f"agent-{n}.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        (folder / "agent-shut.jsonl").mkdir()                       # reading a folder is an OSError everywhere
        unread = []
        usage, usd = livecap.with_children("claude", {"output_tokens": 1}, "s1", self.work, 0.0, None, {}, lambda part: 1.0, unread)
        self.assertEqual((usage["output_tokens"], usd, unread), (21, 2.0, ["agent-shut"]))

    def test_a_look_that_breaks_costs_the_figure_not_the_run(self):
        own = {"input_tokens": 5, "output_tokens": 1}
        for cli in ("claude", "codex"):
            unread = []
            with mock.patch("ccx.subagents.claude_children", side_effect=AttributeError), \
                    mock.patch("ccx.usage.codex_children", side_effect=AttributeError):
                got = livecap.with_children(cli, own, "s1", self.work, 0.0, None, {}, lambda part: 1.0, unread)
            self.assertEqual((got, unread), ((own, 0), ["s1"]), cli)
        with mock.patch("ccx.subagents.claude_children", return_value=[{"model": ["odd"], "usage": own}]):
            unread = []
            price = livecap.pricer(Paths(self.hub), "claude", "sonnet", 0.0)
            self.assertEqual(livecap.with_children("claude", own, "s1", self.work, 0.0, None, {}, price, unread), (own, 0))
            self.assertEqual(unread, ["s1"])
