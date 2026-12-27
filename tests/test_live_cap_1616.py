"""`--max-usd` stops a sub-agent that is working (#1616): after the request that reaches the cap, its changes and its session
kept. Fake CLIs that report one request and then go on working for a long time."""
import json
import re
import time
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, Env

from ccx import livecap, recover
from ccx.agents import NAMES, get
from ccx.config import Paths

STEP = {"claude": '{"type": "assistant"}\n', "codex": '{"type": "item.completed"}\n',
        "dsh": '{"type": "status", "phase": "step_end", "usage": {"inputTokens": 9}}\n',
        "antigravity": '{"event": "step_update", "step_update": {"usage": {"input_tokens": 9}}}\n'}
LONG = "60"                       # what the fakes would go on for; a stopped run ends long before
CLI = {"claude": ("--to", "claude", "--model", "sonnet", "--effort", "low"),
       "codex": ("--to", "codex", "--model", "gpt-6-luna", "--effort", "low"),
       "antigravity": ("--to", "antigravity", "--model", "gemini-4-argon"),
       "dsh": ("--to", "dsh",)}
OTHERS = {f"CCX_{n.upper()}_BIN": str(FAKES / f"fake_{n}.py") for n in ("gemini", "antigravity", "dsh")}


class CapEnv(Env):
    def setUp(self):
        super().setUp()
        self.env.update(OTHERS, DEEPSEEK_API_KEY="test-key")

    def go(self, who, cap, *extra, env=None, mode="read"):
        t0 = time.monotonic()
        r = self.ccx("run", "--from", "user", *CLI[who], "--mode", mode, "--force", *(("--max-usd", cap) if cap else ()), *extra,
                     "look at a.py", env={"FAKE_STATUS": "hang", "FAKE_HANG_S": LONG, **(env or {})})
        self.took = time.monotonic() - t0
        self.err = r.stderr
        return json.loads(r.stdout)

    def record(self, out):
        return json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))


class TestStopped(CapEnv):
    def test_it_is_stopped_after_the_request_that_reaches_the_cap(self):
        for who, env in (("claude", {"FAKE_TRANSCRIPT_OUT": "900"}), ("codex", {}), ("dsh", {}),
                         ("antigravity", {"FAKE_STATUS_ANTIGRAVITY": "timeout"})):       # works on for two minutes
            with self.subTest(who):
                out = self.go(who, "0.0001", "--review", "on", mode="write", env=env)
                self.assertLess(self.took, 40)
                self.assertEqual((out["ok"], out["kind"]), (False, "max_usd"))
                self.assertEqual(out["max_usd"]["stopped_before"], "rest of the attempt")
                self.assertGreaterEqual(out["max_usd"]["spent"], 0.0001)
                self.assertIn("ccx resume", out["hint"])
                rec = self.record(out)
                self.assertTrue(rec["session_id"])                      # `ccx resume` goes on in it
                self.assertEqual(len(rec["attempts"]), 1)               # no other rung, no other vendor
                self.assertGreater(rec["attempts"][0]["ae_usd"], 0)
                self.assertNotIn("verdict", rec.get("review") or {})
                self.assertFalse([c for c in self.calls() if "[ccx review" in str(c)])

    def test_claudes_own_sub_agents_count_and_are_on_the_receipt(self):
        # its own request is far below the cap, its sub-agent's is over it
        out = self.go("claude", "0.05", mode="write", env={"FAKE_TRANSCRIPT_OUT": "900", "FAKE_CHILD_OUT": "9000"})
        self.assertEqual(out["kind"], "max_usd")
        self.assertLess(self.took, 40)
        a = self.record(out)["attempts"][0]
        self.assertEqual(a["usage"]["output_tokens"], 9900)
        self.assertGreater(a["ae_usd"], 0.05)
        self.assertAlmostEqual(a["ae_usd"], self.seen_while_working(a), places=3)

    def test_claude_stopped_in_a_later_turn_is_booked_with_all_of_them(self):
        """It printed a `result`, a background command ended and it went on (seen in real streams, #757)."""
        out = self.go("claude", "0.005", mode="write", env={"FAKE_TRANSCRIPT_OUT": "900", "FAKE_FIRST_TURN": "7"})
        self.assertEqual(out["kind"], "max_usd")
        a = self.record(out)["attempts"][0]
        self.assertEqual(a["usage"]["output_tokens"], 900)
        self.assertAlmostEqual(a["ae_usd"], self.seen_while_working(a), places=3)
        self.assertIsNone(a["cost_usd"])
        out = self.go("claude", "0.005", env={"FAKE_FIRST_TURN": "7"})             # no transcript: a lower bound, and said
        a = self.record(out)["attempts"][0]
        self.assertEqual((out["kind"], a["usage_partial"]), ("max_usd", True))
        self.assertEqual([a["usage"][k] for k in ("cached_input_tokens", "output_tokens")], [5000, 7])     # both turns'
        self.assertIsNone(a["cost_usd"])
        out = self.go("claude", "0.1", env={"FAKE_FIRST_TURN": "100000"})          # the first turn alone is over it
        self.assertEqual(out["kind"], "max_usd")

    def seen_while_working(self, attempt):
        """What the cap had added up when it stopped it: the receipt's own sum must not be taken for it."""
        return float(re.search(r"about \$([\d.]+) of", json.dumps(attempt)).group(1))

    def test_codexs_own_sub_agents_are_on_the_receipt_once(self):
        from ccx.learn import price_usd
        out = self.go("codex", "5", mode="write", env={"FAKE_BIG_CHILD": "1"})
        self.assertEqual(out["kind"], "max_usd")
        a = self.record(out)["attempts"][0]
        self.assertGreaterEqual(a["usage"]["output_tokens"], 1_000_000)
        self.assertLess(a["usage"]["output_tokens"], 1_100_000)
        self.assertAlmostEqual(a["ae_usd"], self.seen_while_working(a), places=2)
        self.assertAlmostEqual(a["ae_usd"], price_usd(Paths(self.hub), "codex", "gpt-6-luna", a["usage"]), places=2)

    def test_a_sub_agent_whose_usage_cannot_be_read_makes_the_receipt_a_lower_bound(self):
        """#1564: the cap stops it before the first look at its sub-agents' own spending (20 s)."""
        out = self.go("codex", "0.0001", mode="write", env={"FAKE_BIG_CHILD": "1", "FAKE_CHILD_RENAMED": "1"})
        self.assertEqual(out["kind"], "max_usd")
        a = self.record(out)["attempts"][0]
        self.assertGreater(a["ae_usd"], 0)
        self.assertEqual((a["usage_partial"], a["subagents_unread"]["n"]), (True, 1))

    def test_usage_it_cannot_read_is_said_once_while_it_works(self):
        out = self.go("codex", "0.0001", env={"FAKE_HANG_S": "13", "FAKE_USAGE_RENAMED": "1"})      # two looks
        self.assertEqual(out.get("max_usd"), None)
        self.assertEqual(self.err.count("--max-usd cannot stop it"), 1)
        self.assertEqual(self.record(out)["attempts"][0]["usage"], {})

    def test_only_what_its_own_file_records_is_its_own_unread_usage(self):
        from datetime import datetime, timezone
        home = self.hub / "codex"
        def write(sid, *rows, parent=None):
            f = home / "sessions" / "2026" / "10" / "24" / f"rollout-x-{sid}.jsonl"
            f.parent.mkdir(parents=True, exist_ok=True)
            src = {"source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}} if parent else {}
            now = datetime.now(timezone.utc).isoformat()
            f.write_text("".join(json.dumps(r) + "\n" for r in (
                {"type": "session_meta", "payload": {"id": sid, **src}}, *({"timestamp": now, **r} for r in rows))),
                encoding="utf-8")
        bad = {"input_tokens": 5, "completion_tokens": 1}
        record = {"type": "token_usage_record", "payload": {"usage": bad}}
        total = {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": bad}}}
        with mock.patch.dict("os.environ", {"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)}):
            write("s1")
            write("s1-kid", total, parent="s1")
            self.assertFalse(recover.unread("codex", "s1", 0.0))              # its sub-agent's, not its own
            for row in (record, total):
                write("s1", row)
                self.assertTrue(recover.unread("codex", "s1", 0.0))
                self.assertFalse(recover.unread("codex", "s1", time.time() + 60))      # before this attempt
            self.assertFalse(recover.unread("codex", None, 0.0))
            self.assertFalse(recover.unread("claude", "s1", 0.0))

    def test_a_sub_agent_of_another_model_costs_the_same_while_it_works_and_on_the_receipt(self):
        from ccx.learn import price_usd
        out = self.go("claude", "0.05", mode="write", env={"FAKE_TRANSCRIPT_OUT": "900", "FAKE_CHILD_OUT": "9000",
                                                           "FAKE_CHILD_MODEL": "claude-opus-5-5"})
        a = self.record(out)["attempts"][0]
        self.assertAlmostEqual(a["ae_usd"], self.seen_while_working(a), places=3)
        self.assertGreater(a["ae_usd"], 1.2 * price_usd(Paths(self.hub), "claude", "sonnet", a["usage"]))

    def test_it_is_not_learned_as_the_models_failure(self):
        from ccx.learn import NOT_ABILITY
        self.assertIn("max_usd", NOT_ABILITY)

    def test_what_it_changed_stays_and_a_resume_goes_on_in_its_session(self):
        out = self.go("claude", "0.0001", mode="write", env={"FAKE_TRANSCRIPT_OUT": "900", "FAKE_HANG_WRITE": "half.py=x = 1\n"})
        self.assertEqual(out["kind"], "max_usd")
        self.assertEqual((self.work / "half.py").read_text(encoding="utf-8"), "x = 1\n")
        more = json.loads(self.ccx("resume", out["run_id"], "--from", "user", "--max-usd", "5", "go on").stdout)
        self.assertTrue(more["ok"], more)
        self.assertEqual(self.record(more)["session_id"], self.record(out)["session_id"])

    def test_a_question_to_codex_leaves_its_session_file_only_where_a_cap_needs_it(self):
        def ask(**env):
            t0 = time.monotonic()
            out = json.loads(self.ccx("ask", "--from", "user", "--to", "codex", "look", env=env).stdout)
            self.assertLess(time.monotonic() - t0, 40)
            return out, "--ephemeral" in self.calls()[-1]["argv"]
        self.ccx("config", "set", "run.max_usd", "0.0001")
        out, gone = ask(FAKE_STATUS="hang", FAKE_HANG_S=LONG)
        self.assertEqual((out["ok"], out["kind"], gone), (False, "max_usd", False), out)
        self.assertIs(self.record(out)["session_kept"], True)                       # `ccx archive` looks after it
        self.ccx("config", "set", "run.max_usd", "0")
        out, gone = ask()
        self.assertEqual((out["ok"], gone), (True, True), out)

    def test_an_ephemeral_claude_run_counts_what_its_stream_shows(self):
        out = self.go("claude", "0.0001")                               # no transcript: input and cache of the stream
        self.assertEqual(out["kind"], "max_usd")
        self.assertLess(self.took, 40)

    def test_under_the_cap_it_works_on(self):
        out = self.go("codex", "5", env={"FAKE_HANG_S": "7"})
        self.assertEqual((out["ok"], out.get("max_usd")), (True, None))
        self.assertEqual(self.err.count("--max-usd"), 0)


class TestCount(unittest.TestCase):
    """What each CLI's output or session file says so far."""

    def usage(self, cli, text):
        parts = recover.so_far(cli, None, text, Path.cwd(), 0.0)
        return parts[0][1] if parts else {}

    def test_codex_sub_agents_count(self):
        own = {"input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 1}
        kid = {"kid": {"input": 1000, "cached": 400, "output": 50}}
        with mock.patch("ccx.recover.partial_usage", lambda *a, **k: (own, None)), \
                mock.patch("ccx.usage.codex_children", lambda *a, **k: kid):
            kids = {}
            parts = recover.so_far("codex", "s", "", Path.cwd(), 0.0, kids=kids)
            self.assertEqual([p[1]["output_tokens"] for p in parts], [1, 50])
            self.assertEqual(kids, {})                                   # a look counts nothing as counted
            self.assertEqual(len(recover.so_far("codex", "s", "", Path.cwd(), 0.0)), 1)      # it may have none
            u, usd = livecap.with_children("codex", own, "s", Path.cwd(), 0.0, None, kids, lambda part: 0.25)
            self.assertEqual((u["output_tokens"], usd, list(kids)), (51, 0.25, ["kid"]))

    def test_blindness_is_said_once_and_only_while_it_works(self):
        import contextlib
        import io
        asked = []
        cap = livecap.Cap(1.0, 0.0, lambda part: None, lambda text: [], lambda text: asked.append(text) or "end" not in text)
        for lines, said in ((["end\n"], 0), (["work\n"], 1), (["work\n"], 0)):
            cap.lines, err = lines, io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(cap.watch())
            self.assertEqual(err.getvalue().count("cannot stop it"), said)
        self.assertEqual(len(asked), 2)                                  # not looked for again
        self.assertTrue(livecap.over("codex", '{"type": "turn.completed"}\n'))
        self.assertFalse(livecap.over("codex", '{"type": "item.completed"}\n'))

    def test_a_fork_never_reads_the_leads_own_session(self):
        self.assertIsNone(livecap.session_now({}, "lead", True))
        self.assertEqual(livecap.session_now({"session_id": "new"}, "lead", True), "new")
        self.assertEqual(livecap.session_now({}, "resumed", False), "resumed")

    def test_each_part_has_its_own_model_and_long_prompts_their_price(self):
        seen = []
        with mock.patch("ccx.learn.price_usd", lambda p, agent, model, u, ts=None, requests=None: seen.append(
                (model, ts, requests)) or 0.1):
            cap = livecap.for_attempt(None, 1.0, 0.0, "claude", "claude", "haiku",
                                      lambda text: [(None, {"a": 1}, ["r"]), ("sonnet", {"a": 2}, ["k"])], since=7.0)
            self.assertIsNone(cap.watch())
        self.assertEqual(seen[1:], [("haiku", 7.0, ["r"]), ("sonnet", 7.0, ["k"])])

    def test_a_sub_agents_model_without_a_price_counts_at_the_attempts_own(self):
        with mock.patch("ccx.learn.price_usd", lambda p, agent, model, u, ts=None, requests=None: None if model == "new" else 2.0):
            cap = livecap.for_attempt(None, 1.0, 0.0, "claude", "claude", "opus", lambda text: [("new", {"a": 1}, None)])
            self.assertEqual(cap.watch()[0], "max_usd")

    def test_one_that_finishes_as_the_cap_is_reached_keeps_its_result(self):
        import os
        import sys
        import tempfile

        from ccx.cliparts import Invocation
        from ccx.runners import execute
        with (tempfile.TemporaryDirectory() as d, mock.patch("ccx.runners.kill_tree", lambda pid: True),   # it was just gone
              mock.patch("ccx.runners._AgentJob.end", lambda self, tree=None: None)):
            env = {**os.environ, "FAKE_STATUS": "hang", "FAKE_HANG_S": "1", "CODEX_HOME": d, "CODEX_SQLITE_HOME": d}
            inv = Invocation(argv=[sys.executable, str(FAKES / "fake_codex.py"), "exec"], stdin="x", cwd=Path(d))
            said = []
            oc, _, _ = execute("codex", inv, 60, env, watch=lambda: said.append(1) or ("max_usd", "reached"), watch_every=0.1)
        self.assertEqual((said, oc.ok), ([1], True), oc)
        self.assertNotEqual(oc.kind, "max_usd")

    def test_a_resumed_antigravity_conversation_counts_only_this_process(self):
        """Its result has the whole conversation's total (#1691), and it can be slow to go after it."""
        step = {"event": "step_update", "step_update": {"usage": {"input_tokens": 100, "cache_read_tokens": 50, "output_tokens": 7}}}
        end = {"event": "result", "result": {"usage": {"input_tokens": 9000, "cache_read_tokens": 80000, "output_tokens": 700}}}
        out = "".join(json.dumps(x) + "\n" for x in (step, end, {"event": "bye"}))
        u = self.usage("antigravity", out)
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (100, 50, 7))
        self.assertEqual(sum(self.usage("antigravity", json.dumps(end) + "\n{}\n").values()), 0)       # no step says it

    def test_antigravity_counts_each_finished_request(self):
        # the numbers of a real run (agy 1.6.2, 2026-12-22): cache reads are not in its own total_tokens
        step = {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage": {
            "input_tokens": 35835, "output_tokens": 16303, "thinking_tokens": 15403, "cache_read_tokens": 0,
            "total_tokens": 52138}}}
        more = {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "DONE", "usage": {
            "input_tokens": 36928, "output_tokens": 4479, "thinking_tokens": 3579, "cache_read_tokens": 35836,
            "total_tokens": 41407}}}
        first, second = (json.dumps(x) + "\n" for x in (step, more))
        self.assertEqual(sum(self.usage("antigravity", "").values()), 0)
        u = self.usage("antigravity", first + second)
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (72763, 35836, 20782))

    def test_one_whose_output_has_ended_is_not_stopped_while_it_is_slow_to_go(self):
        usage = ({"input_tokens": 9}, None)
        ends = {"claude": [{"type": "result", "is_error": False}], "dsh": [{"type": "final", "text": "{}"}],
                "codex": [{"type": "turn.completed"}, {"type": "turn.failed"}],
                "antigravity": [{"event": "result", "result": {}}, {"type": "acp.result"}]}
        self.assertEqual({n for n in NAMES if get(n).usage_live}, set(ends))
        for cli, last in ends.items():
            for ev in last:
                with self.subTest(cli, ev=ev), mock.patch("ccx.recover.partial_usage", lambda *a, **k: usage), \
                        mock.patch("ccx.recover.stream_floor", lambda *a: usage[0]):
                    text = STEP[cli] + json.dumps(ev) + "\n"
                    self.assertTrue(recover.so_far(cli, None, STEP[cli], Path.cwd(), 0.0))
                    self.assertEqual(recover.so_far(cli, None, text, Path.cwd(), 0.0), [])
                    self.assertTrue(recover.so_far(cli, None, text + STEP[cli], Path.cwd(), 0.0))      # it went on

    def test_what_may_follow_claudes_result(self):
        def over(*events):
            return get("claude").ended("".join(json.dumps(e) + "\n" for e in events))
        end = {"type": "result", "is_error": False}
        notice, init = {"type": "system", "subtype": "task_notification"}, {"type": "system", "subtype": "init"}
        self.assertTrue(over(end, notice, {"type": "rate_limit_event"}))
        self.assertFalse(over(end, init))
        self.assertFalse(over(end, init, {"type": "assistant"}, notice))
        self.assertFalse(over({"type": "assistant"}, notice))
        for done, expected in ((0, False), (1, True)):                       # one sub-agent in the background
            self.assertIs(over({**end, "subagent_stats": {"spawned": 2, "completed": done, "failed": 0,
                                                          "killed": {"parent": 1, "user": 0}}}), expected)

    def test_json_in_what_it_says_is_not_the_end(self):
        said = json.dumps({"type": "text", "text": "The default is {}, I will change it."}) + "\n"
        self.assertTrue(get("dsh").parse(said, "", 0, None).ok)
        self.assertEqual(self.usage("dsh", said + STEP["dsh"])["input_tokens"], 9)
        self.assertEqual(self.usage("dsh", STEP["dsh"] + said)["input_tokens"], 9)

    def test_dsh_counts_each_finished_step(self):
        step = json.dumps({"type": "status", "phase": "step_end", "usage": {
            "inputTokens": 1200, "outputTokens": 100, "cacheReadTokens": 3000}}) + "\n"
        u = self.usage("dsh", step * 2)
        self.assertEqual((u["input_tokens"], u["cached_input_tokens"], u["output_tokens"]), (2400, 6000, 200))

    def test_every_adapter_says_where_or_that_it_cannot(self):
        self.assertEqual({n: get(n).usage_live for n in NAMES},
                         {"claude": "session", "codex": "session", "gemini": "", "dsh": "stream", "antigravity": "stream"})

    def test_the_cap_counts_what_was_spent_before(self):
        cap = livecap.Cap(1.0, 0.7, lambda u: u, lambda text: [0.1 * text.count("x")])
        cap.add("xx")
        self.assertIsNone(cap.watch())
        cap.add("x")
        self.assertEqual(cap.watch()[0], "max_usd")
        self.assertEqual(cap.hit, {"cap": 1.0, "spent": 1.0})

    def test_the_sub_agents_own_cap_is_looked_at_as_often_as_before(self):
        cap, now, seen = livecap.Cap(1.0, 0.0, lambda u: 1 / 0, lambda text: [1]), [0.0], []       # a look that fails, too
        with mock.patch("time.monotonic", lambda: now[0]):
            watch, every = livecap.together(cap, lambda: seen.append(now[0]), 20.0)
            for _ in range(9):
                now[0] += every
                watch()
        self.assertEqual((every, seen), (livecap.EVERY, [20.0, 40.0]))
        self.assertEqual(livecap.together(None, "w", 20.0), ("w", 20.0))    # no cap: exactly as before


class TestSaidBefore(Env):
    def setUp(self):
        super().setUp()
        self.env.update(OTHERS)

    def test_a_cli_that_reports_only_at_its_end(self):
        args = ("--from", "user", "--to", "gemini", "--model", "flash", "--mode", "read", "--force", "--max-usd", "1", "look at a.py")
        out = json.loads(self.ccx("run", "--dry-run", *args).stdout)
        self.assertEqual(out["max_usd_late"]["agents"], ["gemini"])
        self.assertIn("30 min", out["max_usd_late"]["note"])
        r = self.ccx("run", *args)
        self.assertIn("cannot stop gemini while it works", r.stderr)
        self.assertIn("max_usd_late", json.loads(r.stdout))

    def test_a_model_without_a_price(self):
        r = self.ccx("run", "--from", "user", "--to", "antigravity", "--model", "gemini-4-hydrogen-medium", "--mode", "read", "--force",
                     "--max-usd", "1", "look at a.py")
        self.assertIn("no price for antigravity:gemini-4-hydrogen-medium", r.stderr)

    def test_nothing_is_said_without_a_cap(self):
        r = self.ccx("run", "--from", "user", "--to", "gemini", "--model", "flash", "--mode", "read", "--force", "look at a.py")
        self.assertNotIn("max-usd", r.stderr)
        self.assertNotIn("max_usd_late", r.stdout)
        self.assertNotIn("max_usd_late", (Paths(self.hub).runs / json.loads(r.stdout)["run_id"] / "run.json")
                         .read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
