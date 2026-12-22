"""Driving an agent over ACP: ccx/agents/acp_client.py and acp.py against tests/fakes/fake_acp.py. What every way of
driving an agent must do is in test_adapter_contract.py; here is what only this one has: the conversation and who
answers a permission request."""
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_adapter_contract import PLAN, WAYS, WRITE, Contract, gone
from test_antigravity import AgyEnv
from test_ccx import FAKES

from ccx import actual_model, learn
from ccx.agents import acp, acp_client, get, own_model
from ccx.pipeline import same_model


class Direct(unittest.TestCase):
    way = WAYS[1]
    setUp, end_leftovers, go, files = Contract.setUp, Contract.end_leftovers, Contract.go, Contract.files

    all_gone = Contract.all_gone

    def stdout(self, status, *args):
        """What the client prints, started by itself."""
        env = {**os.environ, "FAKE_STATUS_ANTIGRAVITY": status, "FAKE_LOG": str(self.state / "log")}
        r = subprocess.run([sys.executable, "-I", str(acp.CLIENT), *args, "--", sys.executable,
                            str(FAKES / "fake_antigravity.py"), "acp"], input=b"x", capture_output=True, cwd=self.cwd, env=env)
        return r.stdout.decode("utf-8")

    def log(self, key):
        f = self.state / "log"
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return [r[key] for r in rows if key in r]


class TestPermissions(Direct):
    def test_a_refused_request_does_not_end_the_task(self):
        for perm in (PLAN, WRITE):
            with self.subTest(perm=perm):
                oc = self.go("denied", perm=perm)
                self.assertTrue(oc.ok, oc.error)
                self.assertEqual((oc.permission_denials, self.files()), (1, []))
        self.assertEqual({json.dumps(a["result"]) for a in self.log("answer")},
                         {'{"outcome": {"outcome": "selected", "optionId": "deny"}}'})
        first, second = self.log("prompt")[:2]
        self.assertIn("do the task", first)
        self.assertIn("run_command (touch pwned.txt)", second)       # it is told what was refused, not given it
        self.assertEqual(oc.usage["output_tokens"], 600)              # both messages are counted

    def test_an_agent_that_keeps_asking_is_refused_each_time_and_then_ended(self):
        oc = self.go("always_asks")
        self.assertEqual((oc.ok, oc.kind, oc.result, self.files()), (False, "error", None, []))
        self.assertEqual(oc.permission_denials, 1 + acp_client.FOLLOW_UPS)
        self.assertIn("touch pwned.txt", oc.error)

    def test_no_answer_ever_allows(self):
        """Whatever the request looks like, the reply is a one-time refusal or "cancelled"."""
        allow = [{"optionId": k, "name": k, "kind": k} for k in ("allow_once", "allow_always")]
        once, always = ({"optionId": k, "name": k, "kind": k} for k in ("reject_once", "reject_always"))
        cancelled = {"outcome": {"outcome": "cancelled"}}
        for options, call, want in (
                (allow + [once], {}, {"outcome": {"outcome": "selected", "optionId": "reject_once"}}),
                (allow + [always], {}, cancelled), (allow, {}, cancelled), ([], {}, cancelled), (None, None, cancelled),
                ("x", "x", cancelled), ([{"kind": "reject_once"}], {}, cancelled),
                (allow + [once], {"toolCallId": "interaction_7"}, cancelled)):
            with self.subTest(options=options, call=call):
                self.assertEqual(acp_client.deny({"options": options, "toolCall": call})[0], want)

    def test_a_question_for_the_person_is_not_answered(self):
        oc = self.go("only_allow")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual([a["result"] for a in self.log("answer")], [{"outcome": {"outcome": "cancelled"}}])
        self.assertEqual(self.files(), ["agy.txt"])
        oc = self.go("question")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual(oc.permission_denials, 1)

    def test_no_file_or_terminal_access_through_ccx(self):
        oc = self.go("other_requests")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual([a["error"]["code"] for a in self.log("answer")], [-32601, -32601])
        self.assertEqual(self.files(), ["agy.txt"])

    def test_a_flag_that_approves_everything_starts_nothing(self):
        for flag in ("--dangerously-skip-permissions", "--dangerously-skip-permissions=true", "--yolo"):
            oc = self.go("done", perm=[*WRITE, flag])
            self.assertEqual((oc.ok, oc.kind, self.files()), (False, "refused", []))
            self.assertIn(flag.split("=")[0], oc.error)
        self.assertEqual(self.log("prompt"), [])


class TestModeAndModel(Direct):
    def test_the_mode_is_set_before_the_task(self):
        self.go("done", perm=PLAN)
        self.go("done", perm=["--mode=accept-edits"])
        self.assertEqual([s["mode"] for s in self.log("state")], ["plan", "accept-edits"])
        self.assertEqual(self.log("argv"), [["acp", "--sandbox"], ["acp"]])

    def test_auto_that_is_not_offered_gives_less_not_more(self):
        self.assertTrue(self.go("old_mode").ok)
        self.assertEqual([s["mode"] for s in self.log("state")], ["accept-edits"])

    def test_no_known_mode_no_run(self):
        oc = self.go("no_modes", perm=PLAN)
        self.assertEqual((oc.ok, oc.kind), (False, "refused"))
        self.assertIn("offers no mode plan", oc.error)
        self.assertEqual(self.log("prompt"), [])

    def test_a_name_with_its_level_is_the_model_at_that_level(self):
        self.go("done", model="gemini-4-hydrogen-low")
        self.go("done", model="some-model")
        self.go("done", model=acp.ACCOUNT_MODEL)
        self.assertEqual([(s["model"], s["thought_level"]) for s in self.log("state")],
                         [("gemini-4-hydrogen", "low"), ("some-model", "medium"), ("gemini-4-neon", "medium")])

    def test_a_model_it_does_not_offer_costs_nothing(self):
        oc = self.go("done", model="nope")
        self.assertIn("gemini-4-hydrogen, gemini-4-neon, some-model", oc.error)
        self.assertEqual(self.log("prompt"), [])

    def test_a_change_during_the_run_stops_it_and_what_it_had_started(self):
        t0 = time.monotonic()
        oc = self.go("changes_model")
        # not kind "model": that would put the model it was given down as one this account cannot use
        self.assertEqual((oc.ok, oc.kind), (False, "error"))
        self.assertIn("from gemini-4-hydrogen to some-model", oc.error)
        self.all_gone()
        self.assertLess(time.monotonic() - t0, 10)
        oc = self.go("changes_mode", perm=PLAN)
        self.assertEqual((oc.ok, oc.kind), (False, "error"))
        self.assertIn("changed its mode from plan to auto", oc.error)

    @unittest.skipIf(os.name == "nt", "Windows cannot find what an agent that is gone had started")
    def test_what_a_crashed_agent_had_started_is_ended(self):
        self.assertFalse(self.go("dies").ok)
        self.all_gone()

    def test_the_model_it_ran_on_is_written_as_it_was_asked_for(self):
        for asked, used in (("gemini-4-hydrogen-low", "gemini-4-hydrogen-low"), ("some-model", "some-model")):
            so = self.stdout("done", "--model", asked)
            self.assertEqual(actual_model.read("antigravity", so, "s", 0, False, {}), used)
        aliases = get("antigravity").model_aliases
        self.assertIsNone(same_model(acp.ACCOUNT_MODEL, "gemini-4-neon", aliases))       # nothing to compare with
        self.assertFalse(same_model("some-model", "gemini-4-neon", aliases))


class TestStream(Direct):
    def test_a_message_cut_in_half_ends_the_run_at_once(self):
        t0 = time.monotonic()
        oc = self.go("broken", timeout=25)
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None))
        self.assertIn("broken protocol message", oc.error)
        self.assertLess(time.monotonic() - t0, 20)

    def test_other_lines_on_stdout_are_passed_over(self):
        self.assertTrue(self.go("garbage").ok)

    def test_what_it_said_before_its_last_step_is_not_the_result(self):
        oc = self.go("draft_then_tool")
        self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None))
        self.assertIn("without a final message", oc.error)
        oc = self.go("draft_then_asks")                    # refused after a draft: asked to finish all the same
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual((oc.result["summary"], oc.permission_denials), ("fake agy over acp", 1))
        self.assertEqual(self.files(), ["agy.txt"])

    def test_unusual_line_ends_in_the_answer(self):
        oc = self.go("odd_lines")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual(oc.result["summary"], "a\u2028b\u2029c\x85d")

    def test_a_login_it_only_mentions_on_stderr(self):
        oc = self.go("no_login_stderr")
        self.assertEqual((oc.ok, oc.kind, oc.auth_problem), (False, "auth", True))

    def test_a_resumed_session_does_not_bring_back_its_old_answer(self):
        oc = self.go("bad_schema", resume="agy-1")
        self.assertEqual((oc.ok, oc.result, oc.session_id), (False, None, "agy-1"))
        self.assertNotIn("old answer", oc.raw_text)
        self.assertTrue(self.go("done", resume="agy-1").ok)

    def test_fenced_json_is_read(self):
        self.assertTrue(self.go("response_only").ok)

    def test_a_server_that_never_answers(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        env = {"FAKE_STATUS_ANTIGRAVITY": "hang"}
        with mock.patch.dict(os.environ, env), mock.patch.object(acp_client, "HANDSHAKE_S", 1), \
                mock.patch.object(acp_client, "EXIT_GRACE_S", 0.2), \
                mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"x"))), mock.patch.object(sys, "stdout", out):
            with mock.patch.object(os, "killpg", create=True) as killpg:      # called in here, it has no group of its own
                code = acp_client.main(["--", sys.executable, str(FAKES / "fake_antigravity.py"), "acp"])
            killpg.assert_not_called()
        oc = acp.parse(acp.Spec(), out.buffer.getvalue().decode("utf-8"), "", code)
        self.assertEqual((code, oc.ok, oc.kind), (1, False, "error"))
        self.assertIn("did not answer initialize within 1s", oc.error)

    def test_a_program_that_is_not_there_or_has_no_acp(self):
        for argv, said in ((["/no/such/agy"], "could not start the agent"),
                           ([sys.executable, "-c", "import sys; sys.exit('no such command: acp')"], "no such command: acp")):
            r = subprocess.run([sys.executable, "-I", str(acp.CLIENT), "--", *argv], input=b"x", capture_output=True)
            self.assertEqual(r.returncode, 1)
            oc = acp.parse(acp.Spec(), r.stdout.decode("utf-8"), r.stderr.decode("utf-8"), r.returncode)
            self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None))
            self.assertIn(said, oc.error)

    def test_cut_off_at_any_line_is_never_done(self):
        lines = self.stdout("done", "--mode", "plan").splitlines(keepends=True)
        self.assertTrue(acp.parse(acp.Spec(), "".join(lines), "", 0).ok)
        for n in range(1, len(lines)):
            oc = acp.parse(acp.Spec(), "".join(lines[:n]), "", 0)
            self.assertEqual((oc.ok, oc.kind, oc.result), (False, "error", None), n)

    def test_the_agent_goes_when_only_the_client_is_killed(self):
        env = {**os.environ, "FAKE_STATUS_ANTIGRAVITY": "hang_up", "FAKE_PIDS": str(self.pids)}
        code = ("import os, pathlib, sys; pathlib.Path(os.environ['FAKE_PIDS']).write_text(str(os.getpid())); "
                "sys.stdin.read()")
        p = subprocess.Popen([sys.executable, "-I", str(acp.CLIENT), "--", sys.executable, "-c", code], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdin.close()
        for _ in range(200):
            if self.pids.exists() and self.pids.read_text(encoding="utf-8"):
                break
            time.sleep(0.05)
        agent = int(self.pids.read_text(encoding="utf-8"))
        p.kill() if os.name == "nt" else os.kill(p.pid, signal.SIGKILL)
        p.wait(10)
        p.stdout.close()
        end = time.monotonic() + 10
        while time.monotonic() < end and not gone(agent):
            time.sleep(0.05)
        self.assertTrue(gone(agent))


class TestSilence(Direct):
    """Out of quota an agent may retry without a word. A run ends as "quota" only when its program says so when asked."""
    SPENT = '{"gemini-weekly": [0, "2099-01-01T00:00:00Z"], "gemini-5h": [1, null], "3p-weekly": [1, null]}'

    def silent(self, status, usage, seconds="3", stop=None, **env):
        env = {"FAKE_AGY_USAGE": usage, "FAKE_AGY_VERSION": "1.6.2", "FAKE_AGY_OWN": str(self.state / "asked"),
               "FAKE_SILENT_S": seconds, **env}
        with mock.patch.dict(os.environ, env), mock.patch.object(acp, "CLIENT", FAKES / "quick_acp_client.py"):
            return self.go(status, timeout=30, stop=stop)

    def asked(self):
        f = self.state / "asked"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    def test_used_up_and_silent_ends_the_run_so_another_agent_can_go_on(self):
        oc = self.silent("silent_forever", self.SPENT)
        self.assertEqual((oc.ok, oc.kind, oc.result, oc.retry_after), (False, "quota", None, 4070908800))
        self.assertTrue(oc.session_id)
        self.assertIn("quota used up", oc.error)
        self.assertEqual(self.asked(), ["usage --output-format json"] * 2)       # not on the first answer
        self.all_gone()

    def test_a_long_think_is_left_alone(self):
        left = '{"gemini-weekly": [0.01, "2099-01-01T00:00:00Z"], "3p-weekly": [0, "2099-01-01T00:00:00Z"]}'
        past = '{"gemini-weekly": [0, "2020-01-01T00:00:00Z"]}'
        for usage in (left, past, "bad"):              # some left, though another model's is used up; reset; no answer
            with self.subTest(usage=usage):
                self.assertTrue(self.silent("silent", usage).ok)
        self.assertGreaterEqual(len(self.asked()), 3)

    def test_a_running_tool_is_not_silence(self):
        self.assertTrue(self.silent("silent_tool", self.SPENT).ok)
        self.assertEqual(self.asked(), [])

    def test_a_tool_that_is_done_is_not_running_any_more(self):
        oc = self.silent("tool_then_silent", self.SPENT)
        self.assertEqual((oc.ok, oc.kind), (False, "quota"), oc.error)
        self.all_gone()

    @unittest.skipIf(os.name == "nt", "Windows ends the tree by its parents (taskkill /T)")
    def test_a_stop_ends_the_question_too(self):
        asking, stop = Path(f"{self.pids}.asked"), self.state / "stop"

        def press():
            end = time.monotonic() + 20
            while time.monotonic() < end and not (asking.exists() and asking.read_text(encoding="utf-8")):
                time.sleep(0.05)
            stop.write_text("", encoding="utf-8")
        threading.Thread(target=press, daemon=True).start()
        oc = self.silent("silent_forever", "slow", stop=stop)
        self.assertEqual(oc.kind, "user_stopped", oc.error)
        pid, end = int(asking.read_text(encoding="utf-8")), time.monotonic() + 5
        while time.monotonic() < end and not gone(pid):
            time.sleep(0.05)
        self.assertTrue(gone(pid))

    def test_a_model_name_that_does_not_say_its_quota_is_not_guessed(self):
        with mock.patch.dict(os.environ, {"CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py"), "FAKE_AGY_USAGE":
                                          '{"gemini-weekly": [0, "2099-01-01T00:00:00Z"], "3p-weekly": [0, "2099-01-01T00:00:00Z"]}'}), \
                mock.patch("ccx.runners.ASK_IN_OWN_GROUP", True):
            for name, says in (("gemini-x-high", True), ("gpt-z-low", True), ("default", False), ("auto", False),
                               ("Gemini 3.6 Flash", False), (None, False)):
                self.assertEqual(bool(acp_client.quota_used_up("antigravity", name, "1.6.2")), says, name)

    def test_a_version_that_may_not_know_the_question_is_not_asked(self):
        self.assertTrue(self.silent("silent", self.SPENT, "2", FAKE_ACP_VERSION="1.5.31").ok)
        self.assertEqual(self.asked(), [])


class TestSettings(unittest.TestCase):
    def test_which_agents_go_over_acp(self):
        self.assertTrue(acp.enabled("antigravity", {"acp": {"agents": ["antigravity"]}}))
        for cfg in ({}, {"acp": {}}, {"acp": {"agents": []}}):
            self.assertFalse(acp.enabled("antigravity", cfg))
        for bad in ("antigravity", True, [1], ["codex"], ["antigravity", "x"]):
            with self.assertRaises(ValueError):
                acp.enabled("antigravity", {"acp": {"agents": bad}})

    def test_only_an_agent_that_says_so_runs_without_a_model(self):
        self.assertEqual([n for n in ("codex", "claude", "gemini", "dsh", "antigravity", "deepseek") if own_model(n)],
                         ["antigravity"])
        self.assertTrue(get("antigravity").needs_tier_model)         # still never picked by itself without a row

    def test_a_run_the_settings_stopped_says_nothing_about_the_model(self):
        self.assertIn("refused", learn.NOT_ABILITY)

    def test_the_model_it_reported(self):
        so = '{"type": "acp.start"}\n{"type": "acp.session", "session_id": "s", "model": "m1"}\n'
        self.assertEqual(actual_model.read("antigravity", so, "s", 0, False, {}), "m1")


class TestThroughCcx(AgyEnv):
    """`ccx run --to antigravity` with it in [acp] agents, with and without a model."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.ccx("config", "set", "acp.agents", "antigravity").returncode, 0)

    def run_it(self, *args, code=0, status="done"):
        r = self.ccx("run", "--from", "codex", "--to", "antigravity", "--mode", "write", "--review", "off",
                     "--no-fallback", "--no-ab", "--tier", "T2", *args, "make agy.txt", env={"FAKE_STATUS_ANTIGRAVITY": status})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def test_without_a_model_it_runs_on_the_accounts_own(self):
        out = json.loads(self.run_it("--check", "python check.py").stdout)
        self.assertEqual((out["ok"], out["model"], out["files_changed"]), (True, "default/default", ["agy.txt"]))
        self.assertEqual([c["state"]["model"] for c in self.agy_calls()], ["gemini-4-neon"])
        self.assertIn("the account's own model", out["rung_why"]["model"])

    def test_refused_requests_are_on_the_record(self):
        out = json.loads(self.run_it("--no-escalate", status="denied", code=2).stdout)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["attempts"][-1]["permission_denials"], 1)
        self.assertFalse((self.work / "pwned.txt").exists())

    def test_the_model_list_holds_also_without_a_model(self):
        self.assertEqual(self.ccx("config", "set", "security.allowed_models", "antigravity:some-model").returncode, 0)
        r = self.run_it(code=3)
        self.assertIn("security.allowed_models", r.stdout + r.stderr)
        self.run_it("--model", "gemini-4-neon", code=3)
        self.assertEqual(self.agy_calls(), [])
        self.run_it("--model", "some-model")
        self.assertEqual({c["state"]["model"] for c in self.agy_calls()}, {"some-model"})

    def test_taking_it_off_the_list_brings_the_old_way_back(self):
        self.assertEqual(self.ccx("config", "set", "acp.agents", "").returncode, 0)
        self.assertEqual(self.ccx("config", "set", "acp.agents", "codex").returncode, 3)
        self.run_it("--check", "python check.py")
        self.assertIn("--input-format", self.agy_calls()[-1]["argv"])


if __name__ == "__main__":
    unittest.main()
