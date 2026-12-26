"""Driving an agent over ACP: ccx/agents/acp_client.py and acp.py against tests/fakes/fake_acp.py. What every way of
driving an agent must do is in test_adapter_contract.py; here is what only this one has: the conversation and who
answers a permission request."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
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

    def test_a_turn_that_ends_as_cancelled_after_a_refusal(self):
        """Grok Build 1.0.118 calls it that; nobody cancelled anything, so it is told to finish like after any refusal."""
        with mock.patch.dict(os.environ, {"FAKE_STOP_REASON": "cancelled"}):
            self.assertTrue(self.go("denied").ok)
            self.assertEqual(len(self.log("prompt")), 2)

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
        self.assertTrue(oc.login_refused)
        self.assertTrue(self.go("no_login").login_refused)         # the protocol's own code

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

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_the_result_is_told_when_its_group_cannot_be_ended(self):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.dict(os.environ, {"FAKE_STATUS_ANTIGRAVITY": "hang"}), mock.patch.object(acp_client, "HANDSHAKE_S", 1), \
                mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"x"))), mock.patch.object(sys, "stdout", out), \
                mock.patch.object(signal, "signal"), mock.patch.object(os, "killpg", side_effect=PermissionError) as killpg:
            code = acp_client.main(["--", sys.executable, str(FAKES / "fake_antigravity.py"), "acp"], own_group=True)
        killpg.assert_called_once()
        self.assertEqual(code, 1)
        self.assertIn("did not answer initialize", out.buffer.getvalue().decode("utf-8").splitlines()[-1])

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
        reported = self.state / "reported"
        self.assertTrue(self.silent("silent_tool", self.SPENT, FAKE_FROM_TOOL=str(reported)).ok)
        self.assertGreater(time.time() - reported.stat().st_mtime, 1)            # told first, then silent for 3 s
        self.assertEqual(self.asked(), [])

    def test_a_tool_that_is_done_is_not_running_any_more(self):
        oc = self.silent("tool_then_silent", self.SPENT, FAKE_FROM_TOOL=str(self.state / "reported"))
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
                mock.patch("ccx.cliparts.ASK_IN_OWN_GROUP", True):
            for name, says in (("gemini-x-high", True), ("gpt-z-low", True), ("default", False), ("auto", False),
                               ("Gemini 3.6 Flash", False), (None, False)):
                self.assertEqual(bool(acp_client.quota_used_up("antigravity", name, "1.6.2")), says, name)

    def test_a_version_that_may_not_know_the_question_is_not_asked(self):
        self.assertTrue(self.silent("silent", self.SPENT, "2", FAKE_ACP_VERSION="1.5.31").ok)
        self.assertEqual(self.asked(), [])


class TestRefusedByTheService(Direct):
    """An agent that says it was refused and is trying again: over at once when the quota is used up, not when it was
    only told to slow down."""

    def told(self, status, **env):
        with mock.patch.dict(os.environ, env), mock.patch.object(acp, "CLIENT", FAKES / "quick_acp_client.py"):
            return self.go(status, timeout=60)

    def test_used_up_ends_it_at_the_first_refusal_with_all_it_had_started(self):
        for code, words in (("429", "You exceeded your current quota, please check your plan and billing details."),
                            ("402", "no"), ("429", "Insufficient balance")):
            with self.subTest(words=words):
                oc = self.told("busy_once", FAKE_CODE=code, FAKE_WORDS=words)         # it would go on after this one
                self.assertEqual((oc.ok, oc.kind), (False, "quota"), oc.error)
                self.assertIn(words[:20], oc.error)
        self.assertEqual(self.told("retries", FAKE_CODE="402").kind, "quota")
        self.all_gone()

    def test_told_to_slow_down_it_may_try_again(self):
        for words in ("Too many requests", "Rate limit reached for tokens per minute. Please add a payment method",
                      "Allocated quota exceeded, please increase your quota limit.", "Quota exceeded, retry in 20s", ""):
            with self.subTest(words=words):
                self.assertTrue(self.told("busy_once", FAKE_WORDS=words, FAKE_RATE_LIMIT_S="30").ok)

    def test_but_not_for_ever(self):
        oc = self.told("retries")
        self.assertEqual((oc.ok, oc.kind), (False, "quota"), oc.error)
        self.assertIn("Too many requests", oc.error)
        self.all_gone()

    def test_another_failure_of_the_service_is_the_agents_own_to_retry(self):
        self.assertTrue(self.told("busy_once", FAKE_CODE="503", FAKE_WORDS="quota service down").ok)


class TestTheKey(Direct):
    def test_a_key_the_service_repeats_is_in_nothing_that_is_kept(self):
        kept = self.state / "key"
        for key, env in (("no-looks-of-a-key!", {"DEMO_API_KEY": "no-looks-of-a-key!"}),       # one ccx was given
                         ("sk-made-up-0123456789", {"FAKE_KEY_FILE": str(kept)})):             # one it never saw
            kept.write_text(key, encoding="utf-8")
            env = {**{k: v for k, v in os.environ.items() if k != "DEMO_API_KEY"}, "FAKE_STATUS_ANTIGRAVITY": "says_key", **env}
            r = subprocess.run([sys.executable, "-I", str(acp.CLIENT), "--", sys.executable, str(FAKES / "fake_antigravity.py"),
                                "acp"], input=b"x", capture_output=True, cwd=self.cwd, env=env)
            out, err = r.stdout.decode("utf-8"), r.stderr.decode("utf-8")
            told = "".join(json.loads(x).get("text") or "" for x in out.splitlines())
            for text in (out, err, told):
                self.assertNotIn(key, text)
                self.assertNotIn(key[9:], text)
            self.assertIn("The key is [key]", told)
            self.assertIn("Incorrect API key provided: [key]", out)
            self.assertIn("Bearer [key]", err)

    def test_what_looks_like_one(self):
        for key in ("sk-abc123def456ghi789", "sk-proj-" + "a1" * 20, "AIza" + "x" * 35, "ghp_" + "a1" * 12, "sk_live_0123456789ab"):
            self.assertEqual(acp_client.hidden({"a": [f'x="{key}"']}), {"a": ['x="[key]"']})
        self.assertEqual(acp_client.hidden("Authorization: Bearer abcdefghijklmnop1234"), "Authorization: Bearer [key]")
        for text in ("task-list-of-many-words-1234567890", "sk-" "learn-style-estimator-base", "Bearer of bad news",
                     "0123456789abcdef0123456789abcdef01234567", 12345678, None):
            self.assertEqual(acp_client.hidden(text), text)

    def test_a_key_across_the_cut_leaves_no_half(self):
        self.assertNotIn("sk-made", acp_client._short("x" * 290 + " sk-made-up-0123456789 and more " + "y" * 50))

    def test_a_long_line_that_arrives_in_small_pieces(self):
        for key in ("sk-made-up-0123456789", "Bearer abcdefghijklmnop1234"):
            for words in ("word " * 700, "x" * 3500 + "."):
                for said in (f'{{"summary": "{key} {words}"}}', f'{{"summary": "{words}{key} {words}"}}'):
                    client, told = mock.Mock(held="", alive_at=time.monotonic()), []
                    with mock.patch.object(acp_client, "emit", lambda e, **f: told.append(acp_client.hidden(f.get("text", "")))):
                        for i in range(0, len(said), 4):
                            acp_client.Client.say(client, said[i:i + 4])
                        early = len("".join(told))
                        acp_client.Client.say(client, "", True)
                    self.assertEqual("".join(told), said.replace(key.removeprefix("Bearer "), "[key]"))
                    if " " in words:
                        self.assertGreater(early, 1000)                         # not held back to the end

    def test_a_key_after_an_escaped_line_end_or_a_colour(self):
        for before in ("\\n", "\\r", "\\t", "\\u0022", "\x1b[31m", "\x1b[m", "\x1b[K", "_", '"'):
            for key in ("sk-made-up-0123456789", "AIza" + "x1" * 18, "ghp_" + "a1" * 12, "AKIA" + "A1" * 8):
                self.assertEqual(acp_client.hidden(f"key:{before}{key}"), f"key:{before}[key]")

    def test_what_counts_as_one(self):
        pem = "-----BEGIN KEY-----\n" + "Zm9v" * 6 + "\nshort\n"
        with mock.patch.dict(os.environ, {"A_KEY": "short", "B_TOKEN": "x1" * 5, "C_API_KEY": "x1" * 6, "D_PATH": "y1" * 5,
                                          "E_PASSWORD": "postgres", "H_PASSWORD": "abcdefghijklmnop", "F_CREDENTIALS": str(Path(__file__).resolve())}, clear=True):
            self.assertEqual(acp_client.own_secrets(), ["abcdefghijklmnop", "x1" * 6, "x1" * 5])    # a longer one that holds another: first
            os.environ.update(G_KEY=pem, I_KEY=pem.replace("\n", "\\n").replace("Zm9v", "Ym9v"), J_CREDENTIALS='{"type": "service_account_x", "client_x509_cert_url": "https://a.example/2", "db": "https://me:pw@a.invalid/3"}')
            with mock.patch.object(acp_client, "SECRETS", acp_client.own_secrets()):
                self.assertEqual(acp_client.hidden("a " + "Zm9v" * 6), "a [key]")            # one line of it
                self.assertEqual(acp_client.hidden(json.dumps({"k": pem.strip()})), '{"k": "[key]"}')
                self.assertEqual(acp_client.hidden("a " + "Ym9v" * 6), "a [key]")            # its line ends written as \\n
                for text in ("the postgres table", 'a "service_account_x", "client_x509_cert_url": ', '"https://a.example/2",'):
                    self.assertEqual(acp_client.hidden(text), text)
                self.assertNotIn("me:pw", acp_client.hidden('a "https://me:pw@a.invalid/3"}'))


class TestUsage(Direct):
    LOG = {"line_type": "request", "object": "n", "input": "in", "cached": "hit", "output": "out", "total": "all"}

    def used(self, about, session="s1", before=0):
        log = acp_client.UsageLog(about)
        with mock.patch.object(Path, "home", return_value=self.state):
            if before:
                log.before = {f: before for f in log.files(session)}
            return log.read(session)

    def test_cached_tokens_are_counted_once(self):
        for total, fresh, out in ((1020, 600, 20), (1420, 1000, 20), (None, 1000, 20), (1027, 600, 27)):       # 7: its thinking
            got = acp_client.counts({"inputTokens": 1000, "cachedReadTokens": 400, "outputTokens": 20, "thoughtTokens": 7,
                                     "totalTokens": total})
            self.assertEqual((got["input"], got["cached"], got["output"]), (fresh, 400, out))
        first = acp_client.counts({"inputTokens": 1000, "outputTokens": 20, "thoughtTokens": 7, "totalTokens": 1027})
        self.assertEqual((first["input"], first["output"]), (1000, 27))         # nothing cached yet
        self.assertEqual(set(acp_client.counts({"inputTokens": True, "outputTokens": "7", "cachedReadTokens": -1}).values()), {0})

    def test_one_that_reports_each_request(self):
        oc = self.go("each_request")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual([oc.usage[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens")], [1200, 800, 40])

    def test_its_own_record_is_read_after_it_has_ended(self):
        f = self.state / "used.jsonl"
        f.write_text(json.dumps({"type": "request", "id": "agy-1", "n": {"in": 9999}}) + "\n", encoding="utf-8")
        about = json.dumps({**self.LOG, "files": "~/used.jsonl", "session": "id"})
        env = {"HOME": str(self.state), "USERPROFILE": str(self.state)}
        with mock.patch.dict(os.environ, {**env, "FAKE_USAGE_LOG": str(f), "FAKE_NO_USAGE": "1"}):
            told = [json.loads(line) for line in self.stdout("done", "--usage-log", about).splitlines()]
        last = told[-1]
        self.assertEqual(last["usage"], {"input": 120, "cached": 80, "cache_write": 0, "output": 10})
        self.assertEqual([e["input"] for e in told[:-1] if e["type"] == "acp.usage"], [60])      # and while it works, for --max-usd
        with mock.patch.dict(os.environ, {**env, "FAKE_USAGE_LOG": ""}):          # none written: what it said over ACP
            last = json.loads(self.stdout("done", "--usage-log", about).splitlines()[-1])
        self.assertEqual(last["usage"]["output"], 300)
        with mock.patch.dict(os.environ, {**env, "FAKE_USAGE_LOG": str(f)}):       # both: the one that has more
            last = json.loads(self.stdout("done", "--usage-log", about).splitlines()[-1])
        self.assertEqual(last["usage"]["output"], 300)

    def test_it_is_told_while_the_agent_says_nothing(self):
        told, now = [], {"input": 7}
        c = object.__new__(acp_client.Client)
        c.__dict__.update(log=True, busy=True, logged_at=0.0, last_told={}, slowed_at=None, heard_at=time.monotonic(), opts={"quota": None},
                          used=lambda: dict(now))
        with mock.patch.object(acp_client, "emit", lambda kind, **k: told.append((kind, k))):
            c.idle()
            c.idle()                                                              # not at every look
            c.logged_at -= acp_client.ALIVE_EVERY_S
            c.idle()                                                              # nothing new
            c.logged_at -= acp_client.ALIVE_EVERY_S
            now["input"] = 9
            c.idle()
        self.assertEqual(told, [("usage", {"input": 7}), ("usage", {"input": 9})])

    def test_an_earlier_session_that_is_not_continued_costs_nothing(self):
        f = self.state / "used.jsonl"
        f.write_text(json.dumps({"type": "request", "id": "agy-1", "n": {"in": 9999}}) + "\n", encoding="utf-8")
        about = json.dumps({**self.LOG, "files": "~/used.jsonl", "session": "id"})
        with mock.patch.dict(os.environ, {"HOME": str(self.state), "USERPROFILE": str(self.state)}):
            last = json.loads(self.stdout("done", "--session", "agy-1", "--mode", "no-such", "--usage-log", about).splitlines()[-1])
        self.assertIn("offers no mode", last["error"])
        self.assertEqual(set(last["usage"].values()), {0}, last)

    def test_only_this_session_and_only_what_is_new(self):
        d = self.state / "logs" / "s1"
        d.mkdir(parents=True)
        one = json.dumps({"type": "request", "n": {"in": 5, "out": 1}}) + "\n"
        (d / "a.jsonl").write_text(one * 3, encoding="utf-8")
        about = {**self.LOG, "files": "~/logs/{session}/*.jsonl"}
        self.assertEqual(self.used(about)["input"], 15)
        self.assertEqual(self.used(about, before=len(one) * 2)["input"], 5)
        for other in ("s2", "..", "*", "../logs/s1", "", None):
            self.assertEqual(self.used(about, other)["input"], 0, other)

    def test_a_run_that_never_said_what_it_used_is_unknown_and_not_free(self):
        with mock.patch.dict(os.environ, {"FAKE_NO_USAGE": "1"}):
            oc = self.go("done")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual(oc.usage, {})
        self.assertFalse(any(self.go("no_modes").usage.values()))
        self.assertNotEqual(self.go("no_modes").usage, {})          # it never had the task
        line = lambda t, **k: json.dumps({"type": f"acp.{t}", **k}) + "\n"  # noqa: E731
        end = line("result", session_id="s", error="quota used up", kind="quota", usage={})
        for between, unsaid in (("", False), (line("tool", id="1"), True)):
            oc = acp.parse(acp.Spec(), line("session", session_id="s") + between + end, "", 1)
            self.assertEqual((oc.kind, oc.usage, oc.usage_unsaid), ("quota", {}, unsaid))

    def test_a_cancelled_turn_names_what_was_refused(self):
        line = lambda t, **k: json.dumps({"type": f"acp.{t}", **k}) + "\n"  # noqa: E731
        out = line("session", session_id="s") + line("denied", tool="run", title="make x") + line("result", stop_reason="cancelled", text="")
        self.assertIn("did not allow: run (make x)", acp.parse(acp.Spec(), out, "", 0).error)

    def test_a_session_that_comes_back_in_the_right_mode_is_not_set_again(self):
        oc = self.go("same_mode", perm=PLAN, resume="agy-1")
        self.assertTrue(oc.ok, oc.error)
        self.assertEqual(self.files(), [])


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
        self.assertIn("the account's own model", self.ccx("show", out["run_id"], "--full").stdout)

    def test_refused_requests_are_on_the_record(self):
        out = json.loads(self.run_it("--no-escalate", status="denied", code=2).stdout)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["attempts"][-1]["permission_denials"], 1)
        self.assertFalse((self.work / "pwned.txt").exists())

    def test_out_of_quota_or_signed_out_after_it_worked_is_an_unknown_cost(self):
        key = self.hub / "a-key"
        key.write_text("not-a-real-one", encoding="utf-8")
        self.env.update(FAKE_CODE="402", FAKE_WORDS="no", FAKE_KEY_FILE=str(key))
        for kind, status, worked in (("quota", "busy_once", ""), ("quota", "busy_once", "1"), ("auth", "says_key", ""), ("auth", "says_key", "1")):
            self.env["FAKE_WORKED"] = worked      # "": refused on the spot, which cost nothing
            out = json.loads(self.run_it("--no-escalate", "--no-fallback", status=status, code=2).stdout)
            rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
            last = rec["attempts"][-1]
            self.assertEqual((last["kind"], bool(last.get("usage_partial")), learn.cost_unknown(last)), (kind, bool(worked), bool(worked)))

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


class TestFilesARunMayNotChange(unittest.TestCase):
    """acp_client.Client.held_file and paths_in, without a program."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve() / ".demo"           # the project may itself be below a folder of that name
        self.top = self.home / "trees" / "x"
        (self.top / "sub").mkdir(parents=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.top / "sub")
        self.client = acp_client.Client.__new__(acp_client.Client)
        self.client.opts = {"repo-top": str(self.top), "repo-file": [".demo", ".mcp.json", ".github/copilot"],
                            "repo-own": [str(self.top / "hooks" / "fmt.sh")]}

    def test_which_ones(self):
        for path, held in ((".demo/a.json", True), ("../.mcp.json", True), (f"{self.top}/.github/a/../copilot/x", True),
                           (f"{self.top}/.github/./copilot/x", True), ("../hooks/fmt.sh", True), ("../hooks/other.sh", False), ("../Hooks/FMT.sh", True),
                           ((self.top / ".MCP.json").as_uri(), True), ("a.txt", False), (f"{self.top}/a.txt", False),
                           (f"{self.home}/plans/today.md", False), (f"{self.home.parent}/.mcp.json", False), (".github/x", False)):
            self.assertEqual(bool(self.client.held_file(path)), held, path)

    @unittest.skipIf(os.name == "nt", "a link needs a special right on Windows")
    def test_through_a_link(self):
        (self.top / "notes.json").symlink_to(".mcp.json")          # nothing is there yet
        self.assertTrue(self.client.held_file("../notes.json"))

    def test_the_files_a_tool_call_names(self):
        for given, named in (({"target_file": "a"}, ["a"]), ({"files": [{"path": "b", "content": "path"}]}, ["b"]), ({"file_text": "c"}, []),
                             ("*** Begin Patch\n*** Update File: d\n*** Move to: e\n", ["d", "e"]), (None, []), ([[["x"]]], []),
                             ({"patch": "--- a/f\n+++ b/f\n"}, ["f", "f"]), ({"content": "*** Add File: g\n"}, []),
                             ({"changes": {"h": {"add": "x"}}}, ["changes", "h"]), ({"files": {".mcp.json": "x", "y": "z"}}, ["files", ".mcp.json"]),
                             ({"diff": "copy from i\ncopy to j\n"}, ["j"]), ({"diff": "rename from i\nrename to j\n"}, ["j"]),
                             ({"diff": "--- k\t2026-12-22\n+++ b/l m\t2026-12-22\n"}, ["k", "l m"])):
            self.assertEqual(acp_client.paths_in(given), named, given)

    def test_one_that_reports_no_setting_any_more_has_none(self):
        self.client.options, self.client.session = [{"id": "allow_all", "currentValue": "off"}], "s"
        for answer, now in (({}, "off"), ({"configOptions": []}, None)):
            self.client.call = lambda *a, answer=answer: answer
            self.client.set("allow_all", "off")
            self.assertEqual(self.client.current("allow_all"), now)

    def test_a_mode_that_is_not_reported_any_more_was_not_set(self):
        mode = {"id": "mode", "category": "mode", "currentValue": "auto", "options": [{"value": "plan"}, {"value": "auto"}]}
        for after, fine in (([{**mode, "currentValue": "plan"}], True), ([], False), ([mode], False)):
            c = acp_client.Client.__new__(acp_client.Client)
            c.agent, c.log, c.chosen, c.level_in_name = mock.Mock(), None, {}, False
            c.opts = {"session": None, "mode": ["plan"], "setting": [], "model": None, "effort": None}
            answers = {"initialize": {"protocolVersion": acp_client.PROTOCOL}, "session/new": {"sessionId": "s", "configOptions": [mode]},
                       "session/set_config_option": {"configOptions": after}}
            c.call = lambda method, *a, answers=answers: answers[method]
            with mock.patch.object(acp_client, "emit"), mock.patch.object(c, "pick_model"):
                if fine:
                    c.open()
                else:
                    self.assertRaisesRegex(acp_client.Failed, "the task was not sent", c.open)

    def test_home_and_other_spellings(self):
        with mock.patch.dict("os.environ", {"HOME": str(self.top), "USERPROFILE": str(self.top)}):
            self.assertTrue(self.client.held_file("~/.mcp.json"))
        self.client.opts["repo-top"] = str(self.top / "sub")
        self.assertTrue(self.client.held_file("~/.mcp.json"))              # a program that takes `~` for a name
        self.assertEqual(acp_client.alike("/a/Cafe\u0301"), acp_client.alike("/A/caf\u00e9"))
        with mock.patch.object(acp_client.os, "name", "nt"):
            for path in ("/a/x.json.", "/a/X.json::$DATA", "/a./x.json ", "\\\\?\\/a/x.json"):
                self.assertEqual(acp_client.alike(path), os.path.normcase("/a/x.json"), path)
            self.assertEqual(acp_client.alike("\\\\?\\UNC\\s\\x"), "\\\\s\\x")

    def test_a_folder_name_in_another_spelling(self):
        there = self.top / ("e\u0301" * 6)                          # macOS keeps it so; the program may write it with six letters fewer
        there.mkdir()
        self.client.opts = {"repo-top": str(there), "repo-file": [], "repo-own": [str(there / "r.sh")]}
        self.assertEqual(self.client.held_file(str(self.top / ("\u00e9" * 6) / "r.sh")), "r.sh")

    def test_a_mode_that_goes_away_during_the_run_ends_it(self):
        self.client.options, self.client.modes, self.client.chosen, self.client.busy = [], [], {"mode": "plan"}, True
        self.client.agent, self.client.log = mock.Mock(), None
        self.client.opts["setting"] = []
        with self.assertRaises(acp_client.Failed):
            self.client.update({"sessionUpdate": "config_option_update", "configOptions": []})


class TestHeldForTheWholeRun(Direct):
    """--setting and --repo-file, against the stand-in."""

    def last(self, status, *args, **env):
        with mock.patch.dict(os.environ, {"FAKE_OPTION": "allow_all", **env}):
            return json.loads(self.stdout(status, *args).splitlines()[-1])

    def test_a_setting_is_set_and_confirmed(self):
        args = ("--mode", "auto", "--setting", "allow_all=off")
        self.assertEqual(self.last("done", *args)["stop_reason"], "end_turn")
        self.assertEqual([s["allow_all"] for s in self.log("state")][-1], "off")
        for status, says in (("ignores_setting", "asked for allow_all off"), ("forgets_setting", "does not confirm allow_all = off"),
                             ("drops_setting", "does not confirm allow_all = off; stopped")):
            self.assertIn(says, self.last(status, *args)["error"])
        self.assertIn("offers no setting other", self.last("done", "--mode", "auto", "--setting", "other=off")["error"])

    def test_a_file_of_the_repository_that_starts_programs(self):
        args = ("--mode", "auto", "--repo-top", str(self.cwd), "--repo-file", ".mcp.json")
        for path, tells, ended in ((".mcp.json", "reads", False), ("x.mcp.json", "locations", False), (".mcp.json", "locations", True),
                                   (".mcp.json", "raw", True), (".mcp.json", "content", True)):
            last = self.last("writes_path", *args, FAKE_PATH=str(Path(self.cwd, path)), FAKE_TELLS=tells, FAKE_WAIT_S="60" if ended else "0.1")
            self.assertEqual("was about to change" in last.get("error", ""), ended, (path, tells, last))
            self.assertEqual(last.get("kind") == "refused", ended)

    def test_a_mode_that_changes_before_the_task_is_sent(self):
        c = acp_client.Client.__new__(acp_client.Client)
        c.agent, c.log, c.chosen, c.level_in_name, c.busy, c.quiet = mock.Mock(), None, {}, False, False, False
        c.opts = {"session": None, "mode": ["plan"], "setting": [], "model": None, "effort": None}
        c.alive_at = 0.0
        new = {"sessionId": "s", "modes": {"currentModeId": "plan", "availableModes": [{"id": "plan"}, {"id": "auto"}]}}
        c.call = lambda method, *a: {"initialize": {"protocolVersion": acp_client.PROTOCOL}, "session/new": new}[method]
        change = lambda: c.update({"sessionUpdate": "current_mode_update", "currentModeId": "auto"})  # noqa: E731
        with mock.patch.object(acp_client, "emit"), mock.patch.object(c, "pick_model", change):
            self.assertRaisesRegex(acp_client.Failed, "reports auto; the task was not sent", c.open)

    def test_another_mode_reported_while_it_is_set(self):
        last = self.last("other_mode", "--mode", "plan")
        self.assertIn("the task was not sent", last["error"])

    def test_an_old_mode_reported_as_an_option_while_it_is_set(self):
        c = acp_client.Client.__new__(acp_client.Client)
        c.agent, c.log, c.chosen, c.level_in_name, c.busy, c.quiet = mock.Mock(), None, {}, False, False, False
        c.alive_at = 0.0
        c.opts = {"session": None, "mode": ["plan"], "setting": [], "model": None, "effort": None}
        mode = {"id": "mode", "category": "mode", "currentValue": "auto", "options": [{"value": "plan"}, {"value": "auto"}]}
        for says, fine in ((None, True), ("auto", False), ("plan", True)):
            new = {"sessionId": "s", "configOptions": [dict(mode)],
                   "modes": {"currentModeId": "auto", "availableModes": [{"id": "plan"}, {"id": "auto"}]}}

            def call(method, *a, says=says, new=new):
                if method == "session/set_mode" and says:
                    c.update({"sessionUpdate": "config_option_update", "configOptions": [{**mode, "currentValue": says}]})
                return {"initialize": {"protocolVersion": acp_client.PROTOCOL}, "session/new": new}.get(method, {})
            c.call = call
            with mock.patch.object(acp_client, "emit"), mock.patch.object(c, "pick_model"):
                if fine:
                    c.open()
                else:
                    self.assertRaisesRegex(acp_client.Failed, "the task was not sent", c.open)

    def test_a_setting_that_flips_is_no_fault_of_the_model(self):
        c = acp_client.Client.__new__(acp_client.Client)
        c.agent, c.log, c.chosen, c.busy, c.modes, c.opts = mock.Mock(), None, {"allow_all": "off"}, True, [], {"setting": ["allow_all=off"]}
        with self.assertRaises(acp_client.Failed) as e:
            c.update({"sessionUpdate": "config_option_update", "configOptions": [{"id": "allow_all", "currentValue": "on"}]})
        self.assertEqual(e.exception.kind, "refused")

    def test_what_it_said_comes_before_what_was_refused(self):
        c = acp_client.Client.__new__(acp_client.Client)
        c.agent, c.held, c.refused, c.said = mock.Mock(), "first", [], []
        with mock.patch.object(acp_client, "emit") as told:
            c.incoming({"id": 1, "method": "session/request_permission", "params": {"options": []}})
        self.assertEqual([x.args[0] for x in told.call_args_list], ["text", "denied"])

    def test_messages_do_not_put_off_the_limit(self):
        c = acp_client.Client.__new__(acp_client.Client)
        c.agent, c.log, c.busy, c.quiet, c.refusal = mock.Mock(), None, True, False, "with 429"
        c.opts, c.kinds, c.running, c.held, c.alive_at = {"repo-file": []}, {}, set(), "", 0.0
        c.slowed_at = time.monotonic() - acp_client.RATE_LIMIT_S - 1
        note = {"method": "session/update", "params": {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "1"}}}
        with mock.patch.object(acp_client, "emit"):
            self.assertRaisesRegex(acp_client.Failed, "got no answer for", c.incoming, note)

    def test_other_bytes_on_stderr_stay(self):
        r = subprocess.run([sys.executable, "-I", str(acp.CLIENT), "--", sys.executable, "-c",
                            "import sys; sys.stderr.buffer.write('\u9519\u8bef'.encode('gbk') + b'\\n')"], input=b"x", capture_output=True)
        self.assertIn("\u9519\u8bef".encode("gbk"), r.stderr)


if __name__ == "__main__":
    unittest.main()
