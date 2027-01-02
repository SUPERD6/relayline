"""v0.2 part 5: Gemini adapter, providers (DeepSeek), background runs, live-session send, selftest."""
import json
import os
import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from test_ccx import FAKES, Env

from ccx.agents.gemini import parse_gemini


class AdapterEnv(Env):
    def setUp(self):
        super().setUp()
        self.env["CCX_GEMINI_BIN"] = str(FAKES / "fake_gemini.py")

    def j(self, *args, env=None, code=0):
        r = self.ccx(*args, env=env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def rec(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))


class TestGemini(AdapterEnv):
    def test_run_and_resume(self):
        out = self.j("run", "--from", "claude", "--to", "gemini", "--tier", "T2", "--mode", "read", "review x")
        self.assertEqual((out["agent"], out["status"]), ("gemini", "done"))
        c = self.calls()[-1]
        self.assertEqual(c["argv"][c["argv"].index("-m") + 1], "flash")
        self.assertIn("plan", c["argv"])                       # read-only approval mode
        self.assertIn("JSON schema", c["prompt"])              # schema travels in the prompt
        sid = self.rec(out["run_id"])["session_id"]
        self.assertEqual(sid, c["argv"][c["argv"].index("--session-id") + 1])
        self.assertEqual(out["tokens"]["cached"], 6000)
        self.assertEqual(out["tokens"]["input"], 3000)
        out2 = self.j("resume", out["run_id"], "one more thing")
        c2 = self.calls()[-1]
        self.assertEqual(c2["argv"][c2["argv"].index("--resume") + 1], sid)
        self.assertEqual(out2["agent"], "gemini")

    def test_brief_carries_related_notes(self):
        from ccx import memory
        from ccx.config import Paths
        p = Paths(self.hub)
        rel = memory.add(p, "the parser tests need the fixtures folder", "codex", topic="parser")
        memory.add(p, "billing exports run on Fridays", "claude")
        self.j("run", "--from", "claude", "--to", "gemini", "--tier", "T2", "--mode", "read", "fix the parser tests")
        prompt = self.calls()[-1]["prompt"]
        self.assertIn(f"#{rel['seq']} (parser)", prompt)
        self.assertNotIn("billing", prompt)                          # no shared word, not sent
        self.assertEqual(memory.usage(p)[rel["seq"]]["n"], 1)
        # tools with a start hook too: the hook's delta never reaches a sub-agent, so the brief is the only way in
        for to, frm in (("codex", "claude"), ("claude", "codex")):
            self.j("run", "--from", frm, "--to", to, "--tier", "T2", "--mode", "read", "fix the parser tests")
            prompt = self.calls()[-1]["prompt"]
            self.assertIn(f"#{rel['seq']} (parser): the parser tests need the fixtures folder", prompt, to)
            self.assertNotIn("billing", prompt)
        self.assertEqual(memory.usage(p)[rel["seq"]]["n"], 3)

    def test_escalates_flash_to_pro(self):
        out = self.j("run", "--from", "claude", "--to", "gemini", "--tier", "T2", "x",
                     env={"FAKE_STATUS": "blocked_then_done"})
        self.assertEqual(out["escalated"], "T2 -> T3")
        self.assertEqual(self.calls()[-1]["argv"][self.calls()[-1]["argv"].index("-m") + 1], "pro")

    def test_quota_falls_back(self):
        out = self.j("run", "--from", "user", "--to", "gemini", "--tier", "T2", "x",
                     env={"FAKE_STATUS_GEMINI": "quota"})
        self.assertEqual(out["agent"], "codex")
        self.assertEqual([a["kind"] for a in self.rec(out["run_id"])["attempts"]], ["quota", "ok"])

    def test_routing_sees_installed_gemini(self):
        out = self.j("route", "--to", "gemini", "--b", "3")
        self.assertTrue(out["rung"].startswith("gemini:"))

    def test_parse_gemini(self):
        lines = [{"type": "init", "session_id": "g1"},
                 {"type": "message", "role": "assistant", "content": '{"status": "done", ', "delta": True},
                 {"type": "message", "role": "assistant", "content": '"summary": "ok"}', "delta": True},
                 {"type": "result", "status": "success", "stats": {"input_tokens": 100, "cached": 40,
                                                                    "output_tokens": 5}}]
        oc = parse_gemini("\n".join(json.dumps(x) for x in lines), "", 0)
        self.assertTrue(oc.ok)
        self.assertEqual(oc.session_id, "g1")
        self.assertEqual((oc.usage["input_tokens"], oc.usage["cached_input_tokens"]), (60, 40))


class TestProvider(AdapterEnv):
    def test_deepseek_through_claude(self):
        out = self.j("run", "--from", "codex", "--provider", "deepseek", "--model", "deepseek-v4-pro", "x",
                     env={"DEEPSEEK_API_KEY": "sk-test", "ANTHROPIC_AUTH_TOKEN": "caller-login",
                          "CLAUDE_CODE_OAUTH_TOKEN": "caller-oauth", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH": "1"})
        self.assertEqual(out["agent"], "deepseek")                  # its own agent: own rungs, prices, learning
        c = self.calls()[-1]
        self.assertEqual(c["base_url"], "https://api.deepseek.com/anthropic")
        self.assertEqual(c["api_key"], "sk-test")                   # only the provider's key goes to its server
        self.assertFalse(c["auth_token"])                            # the caller's login is not handed down
        self.assertEqual(c["host_auth"], [])
        self.assertIn("--bare", c["argv"])                           # no OAuth / keychain reads either
        self.assertEqual(c["argv"][c["argv"].index("--model") + 1], "deepseek-v4-pro")
        rec = self.rec(out["run_id"])
        self.assertEqual(rec["provider"], "deepseek")
        self.assertGreater(rec["attempts"][0]["ae_usd"], 0)        # priced from [model_prices]
        self.assertIsNone(rec["attempts"][0]["cost_usd"])           # the CLI's own figure uses Claude prices
        self.assertNotIn("sk-test", json.dumps(rec))                # the key is never stored

    def test_failed_deepseek_escalates_to_claude_without_the_key(self):
        out = self.j("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "max", "x",
                     env={"DEEPSEEK_API_KEY": "sk-test", "FAKE_BLOCK_MODELS": "deepseek-flash"})   # top of its ladder
        self.assertEqual((out["agent"], out["status"]), ("claude", "done"))
        ds, cl = self.calls()[-2:]
        self.assertEqual((ds["api_key"], "--bare" in ds["argv"]), ("sk-test", True))
        self.assertIsNone(cl["api_key"])                             # Claude runs on the user's own login again
        self.assertNotIn("--bare", cl["argv"])
        self.assertNotIn("--resume", cl["argv"])                     # a fresh session, not DeepSeek's
        self.assertNotEqual(cl["base_url"], "https://api.deepseek.com/anthropic")
        line = json.loads((self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(set(line["ae_by_agent"]), {"deepseek", "claude"})

    def test_daily_cap_stops_deepseek(self):
        led = self.hub / "ccx" / "ledger.jsonl"
        led.parent.mkdir(parents=True, exist_ok=True)
        led.write_text(json.dumps({"run_id": "old", "ts": __import__("time").time(), "to": "deepseek",
                                   "ae_by_agent": {"deepseek": 5.0}}) + "\n", encoding="utf-8")
        r = self.ccx("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "x",
                     env={"DEEPSEEK_API_KEY": "sk-test"})
        self.assertEqual(r.returncode, 3)
        self.assertIn("budget", r.stdout)

    def test_missing_key_is_a_clear_error(self):
        r = self.ccx("run", "--from", "codex", "--provider", "deepseek", "x")
        self.assertEqual(r.returncode, 3)
        self.assertIn("DEEPSEEK_API_KEY", r.stdout)


class TestBackgroundAndSend(AdapterEnv):
    def test_bg_run(self):
        out = self.j("run", "--bg", "--from", "claude", "--to", "codex", "--tier", "T2", "long task")
        self.assertEqual(out["state"], "started")
        f = self.hub / "ccx" / "runs" / out["run_id"] / "run.json"
        for _ in range(400):                 # up to 40 s: the detached process starts slowly under full-suite load
            try:
                if f.exists() and json.loads(f.read_text())["state"] == "finished":
                    break
            except (ValueError, OSError):    # caught mid-replace by the run writing it (Windows): look again
                pass
            time.sleep(0.1)
        log = f.parent / "bg.log"
        why = (f.read_text() if f.exists() else "no run.json") + "\n" + (log.read_text() if log.exists() else "no bg.log")
        self.assertTrue(f.exists(), why[-2000:])
        self.assertEqual(json.loads(f.read_text())["state"], "finished", why[-2000:])
        self.assertEqual(self.j("show", out["run_id"])["status"], "done")

    def test_show_while_running_says_running(self):
        from ccx.delegate import compact
        rec = {"run_id": "r", "to": "codex", "tier": "T2", "ok": False, "state": "running", "attempts": [], "cwd": ""}
        self.assertEqual(compact(rec)["status"], "running")                 # not "error" before any result
        self.assertEqual(compact({**rec, "state": "finished"})["status"], "error")

    def test_send_to_codex_session(self):
        d = self.home_codex / "sessions" / "2026" / "10" / "23"
        d.mkdir(parents=True)
        for tid, orig in (("thread-123", "Codex Desktop"), ("sub-456", "codex_exec")):
            (d / f"rollout-x-{tid}.jsonl").write_text(json.dumps(
                {"type": "session_meta", "payload": {"id": tid, "cwd": str(self.work), "originator": orig}}) + "\n",
                encoding="utf-8")
        listed = self.j("send", "--list")["threads"]
        self.assertEqual([t["thread"] for t in listed], ["thread-123"])       # ccx's own sub-agents left out
        self.assertEqual(listed[0]["cwd"], str(self.work))
        self.assertFalse(any(c["argv"][:1] == ["agents"] for c in self.calls()))   # needs a TTY: not used
        out = self.j("send", "--thread", "thread-123", "please also update the docs")
        self.assertTrue(out["ok"])
        c = self.calls()[-1]
        self.assertEqual(c["argv"][:3], ["queue", "--thread", "thread-123"])
        # a person typing in that conversation: the message is held, not pushed in
        import time as _t
        now = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime())
        with open(d / "rollout-x-thread-123.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "event_msg", "timestamp": now, "payload": {"type": "user_message"}}) + "\n")
        held = self.j("send", "--thread", "thread-123", "--wait", "0", "later please", code=2)
        self.assertTrue(held["held"])
        self.assertIn("ago", held["why"])
        self.assertTrue(self.j("send", "--thread", "thread-123", "--force", "now")["ok"])

    def test_send_offers_codex_only(self):
        # the choices say what works: a Claude session has no way in for an outside message
        r = self.ccx("send", "--to", "claude", "--thread", "t", "hi")
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid choice: 'claude'", r.stderr)
        self.assertIn("ccx resume", self.ccx("send", "-h").stdout)
        self.assertFalse(any(c["argv"][:1] == ["queue"] for c in self.calls()))


class TestSelftest(AdapterEnv):
    def test_selftest_all_installed(self):
        out = self.j("selftest")
        agents = {r["agent"] for r in out["selftest"]}
        self.assertEqual(agents, {"codex", "claude", "gemini"})
        self.assertTrue(out["all_ok"])
        self.assertTrue(all(r["session"] for r in out["selftest"]))

    def test_one_billed_per_token_is_tried_only_when_named(self):
        from ccx.commands import install
        said = []
        with mock.patch.object(install, "installed_agents", return_value=["dsh"]), mock.patch.object(install, "_out", said.append), \
                mock.patch.object(install, "auto_agents", return_value=[]):
            self.assertEqual(install.cmd_selftest(SimpleNamespace(agents=None, provider=None)), 2)
        self.assertEqual((said[0]["selftest"], said[0]["all_ok"], said[0]["left_out"]), ([], False, ["dsh"]))
        self.assertIn("--agents dsh", said[0]["hint"])


class TestHubTools(AdapterEnv):
    def test_skills_find(self):
        out = self.j("skills", "find", "checkpoint", "resume")
        self.assertEqual(out[0]["skill"], "task-checkpoint")

    def test_improve_log(self):
        self.j("improve", "add", "task-split", "h50 too optimistic for refactors", "--fix", "lower prior", "--by", "claude")
        rows = self.j("improve", "list")
        self.assertEqual(rows[0]["target"], "task-split")

    def test_init_stamps_hub_format(self):
        out = self.j("init")
        self.assertTrue(out["migrated"])
        v = json.loads((self.hub / "ccx" / "version.json").read_text())
        self.assertEqual(v["hub_format"], 2)
        self.assertEqual(self.j("init")["migrated"], [])        # idempotent

    def test_init_hub_does_not_replace_the_hub_in_use_without_force(self):
        # a walkthrough's `ccx init --hub <temp>` once moved this machine's hub there without a word
        cfg = Path(self.env["CCX_CONFIG"])
        first, other = self.hub.parent / "hub-a", self.hub.parent / "hub-b"
        own = {"CCX_HUB": ""}                                   # the saved hub decides, as on a real machine
        self.j("init", "--hub", str(first), env=own)
        self.j("init", "--hub", str(first), env=own)            # the same hub again: fine
        before = cfg.read_text(encoding="utf-8")
        r = self.ccx("init", "--hub", str(other), env=own)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["hub_now"], out["asked"]), (str(first.resolve()), str(other.resolve())))
        self.assertIn("--force", out["ask"])
        self.assertEqual(cfg.read_text(encoding="utf-8"), before)   # nothing written
        self.assertFalse(other.exists())
        self.j("init", "--hub", str(other), "--force", env=own)
        self.assertIn(str(other.resolve()), cfg.read_text(encoding="utf-8"))
        self.assertTrue((first / "ccx").is_dir() and (other / "ccx").is_dir())   # the old hub stays where it was

    def test_init_hub_does_not_overwrite_a_config_that_does_not_parse(self):
        cfg = Path(self.env["CCX_CONFIG"])
        cfg.write_text('hub = "D:/hub\n', encoding="utf-8")       # the closing quote is missing: not valid TOML
        new = self.hub.parent / "hub-c"
        r = self.ccx("init", "--hub", str(new), env={"CCX_HUB": ""})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("does not parse", json.loads(r.stdout)["error"])
        self.assertEqual(cfg.read_text(encoding="utf-8"), 'hub = "D:/hub\n')
        self.j("init", "--hub", str(new), "--force", env={"CCX_HUB": ""})
        self.assertIn(str(new.resolve()), cfg.read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt", "case-insensitive paths")
    def test_init_hub_same_folder_in_other_case_is_the_same_hub(self):
        hub = self.hub.parent / "Hub-D"
        self.j("init", "--hub", str(hub), env={"CCX_HUB": ""})
        self.j("init", "--hub", str(hub).lower(), env={"CCX_HUB": ""})   # no --force needed

    def test_init_does_not_replace_a_different_layout_without_force(self):
        self.j("init", "--snapshot", "AGENTS.md")
        lay = self.hub / "ccx" / "layout.toml"
        before = lay.read_text(encoding="utf-8")
        self.j("init", "--snapshot", "AGENTS.md")               # the same values again: fine
        r = self.ccx("init", "--external-sync", "my-sync")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["layout"], str(lay))
        self.assertEqual(lay.read_text(encoding="utf-8"), before)
        self.j("init", "--external-sync", "my-sync", "--force")
        self.assertIn("my-sync", lay.read_text(encoding="utf-8"))


class TestUndoAskTask(AdapterEnv):
    def git(self, *a):
        import subprocess
        return subprocess.run(["git", *a], cwd=self.work, check=True, capture_output=True, text=True).stdout

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        (self.work / "a.py").write_text("original\n")
        (self.work / "b.txt").write_text("committed\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        (self.work / "b.txt").write_text("my uncommitted edit\n")       # must survive the undo

    def test_undo_restores_and_moves_new_files_aside(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "edit",
                     env={"FAKE_WRITE": "a.py=changed by agent;new.py=created"})
        self.assertEqual((self.work / "a.py").read_text(), "changed by agent")
        dry = self.j("undo", out["run_id"])
        self.assertEqual((dry["restore"], dry["move_aside"], dry["applied"]), (["a.py"], ["new.py"], False))
        self.j("undo", out["run_id"], "--apply")
        self.assertEqual((self.work / "a.py").read_text(), "original\n")
        self.assertEqual((self.work / "b.txt").read_text(), "my uncommitted edit\n")
        self.assertFalse((self.work / "new.py").exists())
        self.assertTrue((self.work / ".ccx" / "undo" / out["run_id"] / "new.py").exists())

    def test_read_run_has_no_undo(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "look")
        self.assertEqual(self.ccx("undo", out["run_id"]).returncode, 3)

    def test_ask(self):
        out = self.j("ask", "--from", "claude", "is this regex right?")
        self.assertEqual(out["agent"], "codex")
        argv = self.calls()[-1]["argv"]
        self.assertIn('model_reasoning_effort="low"', argv)
        self.assertIn('sandbox_mode="read-only"', argv)

    def checkpoint(self, *args):
        import subprocess, sys
        from test_delegate_v02 import CHECKPOINT
        return subprocess.run([sys.executable, str(CHECKPOINT), *args], cwd=self.work, capture_output=True,
                              text=True, env=self.env).stdout.strip()

    def test_task_resume_after_quota_hands_off(self):
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a", "--step", "part b")
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-fallback", "--task", tid,
               "--step", "1", "part a", env={"FAKE_STATUS": "quota"}, code=2)
        out = self.j("task", "resume", tid)
        self.assertEqual(out["handoff"], "codex -> claude (quota)")
        self.assertIn("Resume brief", self.calls()[-1]["prompt"])
        self.j("verify", out["run_id"], "--ok", "1")
        st = self.ccx("task", "status", tid).stdout
        self.assertIn("1/2 steps done", st)

    def test_task_resume_after_the_process_was_killed(self):
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        # what a run killed mid-way leaves behind: a record with its session id, no attempts, no ledger row
        d = self.hub / "ccx" / "runs" / "20261023-000000-dead"
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261023-000000-dead", "to": "codex", "caller": "claude", "tier": "rung", "mode": "read",
            "cwd": str(self.work), "session_id": "th-killed", "attempts": [], "state": "running", "ok": False,
            "task": tid, "step": 1, "first_rung": "codex:gpt-6-luna:low", "ts": time.time()}), encoding="utf-8")
        out = self.j("task", "resume", tid)
        self.assertEqual(out["resumed"], "20261023-000000-dead")
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[:3], ["exec", "resume", "th-killed"])       # same session, not a fresh one
        self.assertIn("gpt-6-luna", argv)                                    # and the model it started on

    def killed_early(self, **check) -> str:
        """A task whose step-1 run was killed after 12 s in a real run: the record is there, but no session id yet
        and no ledger row. `check`: the record's check fields."""
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        d = self.hub / "ccx" / "runs" / "20261024-000000-early"
        d.mkdir(parents=True)
        (d / "brief.md").write_text("change x to 2 in a.py", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261024-000000-early", "to": "codex", "caller": "claude", "tier": "rung", "mode": "write",
            "cwd": str(self.work), "session_id": None, "attempts": [], "state": "running", "ok": False,
            "task": tid, "step": 1, "first_rung": "codex:gpt-6-luna:low", **check,
            "ts": time.time()}), encoding="utf-8")
        return tid

    def test_task_resume_restarts_a_run_killed_before_its_session(self):
        # the record as ccx writes it now: a check typed with --check says so (check_origin "flag", ccx/plan_check.py)
        tid = self.killed_early(check_cmd="python -c pass", check_origin="flag", held_to={"escalate": False})
        out = self.j("task", "resume", tid)
        self.assertEqual(out["restarted"], "20261024-000000-early")
        call = self.calls()[-1]
        self.assertNotEqual(call["argv"][:2], ["exec", "resume"])                # a fresh session
        self.assertIn("gpt-6-luna", call["argv"])
        self.assertIn("change x to 2 in a.py", call["prompt"])                   # the person's own brief
        self.assertIn("python -c pass", call["prompt"])                          # and its acceptance command
        self.assertNotIn("check_not_run", out)
        self.assertEqual(self.record(out["run_id"])["held_to"], {"escalate": False})

    def test_task_resume_does_not_take_a_command_from_a_record_without_its_origin(self):
        # a record from before #1341 does not say whether its command was typed or came from a plan: the restarted
        # run takes it only when check.plan_commands lists it, and says why otherwise (not verified)
        tid = self.killed_early(check_cmd="python -c pass")
        out = self.j("task", "resume", tid)
        self.assertEqual(out["restarted"], "20261024-000000-early")
        call = self.calls()[-1]
        self.assertIn("change x to 2 in a.py", call["prompt"])
        self.assertNotIn("python -c pass", call["prompt"])
        self.assertIn("before this version", out["check_not_run"])
        self.assertIn("check.plan_commands", out["check_not_run"])

    def test_explicit_pick_says_whether_it_teaches_routing(self):
        ask = ("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "read")
        self.assertNotIn("learns", self.j(*ask, "look at b.py")["route"])       # nothing of this run: only where every field is wanted
        bare = self.j(*ask, "--new", "look at a.py", env={"CCX_LEAD_VIEW": "full"})
        self.assertIn("--minutes", bare["route"]["learns"])
        sized = self.j("run", "--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low",
                       "--mode", "read", "--minutes", "5", "--new", "look at a.py", env={"CCX_LEAD_VIEW": "full"})
        self.assertNotIn("learns", sized["route"])
        self.assertIsNotNone(sized["route"]["b"])

    def test_failed_check_escalates_while_a_rung_is_left(self):
        # the check fails the first time it runs and passes after: a sub-agent that wrongly said "done"
        counter = self.work / "check-runs.txt"
        check = ('python -c "import pathlib,sys;f=pathlib.Path(r\'%s\');n=int(f.read_text()) if f.exists() else 0;'
                 'f.write_text(str(n+1));sys.exit(0 if n else 1)"' % counter)
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off", "--check", check,
                     "fix it")
        self.assertTrue(out["ok"])
        self.assertIn("->", out.get("escalated", ""))                     # climbed one rung
        self.assertEqual(counter.read_text(), "2")                         # once per attempt, not again at the end
        prompts = [c["prompt"] for c in self.calls() if c["agent"] == "codex"]
        self.assertIn("you said done, but", prompts[-1])
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["attempts"][0]["kind"], "check_failed")
        self.assertIsInstance(rec["attempts"][0]["check_seconds"], (int, float))   # that check's time is kept
        # #392: the passing check keeps its time too, on its own attempt (before, only a failed check did)
        self.assertIsInstance(rec["attempts"][-1]["check_seconds"], (int, float))
        self.assertIn("check_started_at", rec["attempts"][-1])
        self.assertTrue(rec["check"]["passed"])

    def test_failed_check_on_the_last_rung_stays_a_failure(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--no-escalate", "--review", "off",
                     "--check", 'python -c "import sys;sys.exit(1)"', "fix it")
        self.assertEqual(out["kind"], "check_failed")
        self.assertEqual(len([c for c in self.calls() if c["agent"] == "codex"]), 1)

    def test_run_saves_its_brief(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "look at a.py")
        self.assertEqual((self.hub / "ccx" / "runs" / out["run_id"] / "brief.md").read_text(encoding="utf-8"),
                         "look at a.py")

    def test_task_resume_same_session(self):
        tid = self.checkpoint("init", "--title", "job", "--step", "x")
        first = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-escalate", "--task", tid,
                       "--step", "1", "x", env={"FAKE_STATUS": "blocked"})
        out = self.j("task", "resume", tid)
        self.assertEqual(out["resumed"], first["run_id"])
        self.assertEqual(self.calls()[-1]["argv"][:2], ["exec", "resume"])

    def test_task_resume_goes_on_only_from_a_run_of_this_project(self):
        tid = self.checkpoint("init", "--title", "job", "--step", "x")
        ran = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-escalate", "--task", tid,
                     "--step", "1", "x", env={"FAKE_STATUS": "blocked"})["run_id"]
        away = self.work.parent / "away"
        (away / ".ccx" / "tasks" / tid).mkdir(parents=True)          # it has a task of this name too
        for f in (self.hub / "ccx" / "ledger.jsonl", self.hub / "ccx" / "runs" / ran / "run.json"):
            rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.suffix == ".jsonl" else [self.record(ran)]
            f.write_text("\n".join(json.dumps({**r, "cwd": str(away)} if r.get("cwd") else r) for r in rows) + "\n", encoding="utf-8")
        before = len(self.calls())
        out = self.j("task", "resume", tid)
        self.assertEqual((out["delegated_before"], out["not_of_this_project"]), (False, {ran: str(away)}))
        self.assertEqual(len(self.calls()), before)

    def record(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))

    def reviews(self):
        return [c for c in self.calls() if "[ccx review" in c.get("prompt", "")]

    def test_resume_keeps_the_review_setting(self):
        # 2026-10-29: a run started with --review off was resumed with the default (auto) review
        w = {"FAKE_WRITE": "a.py=changed by agent"}
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--review", "off", "edit", env=w)
        res = self.j("resume", out["run_id"], "also this", env=w)
        self.assertEqual((self.record(out["run_id"])["review_mode"], self.record(res["run_id"])["review_mode"]),
                         ("off", "off"))
        self.assertEqual(self.reviews(), [])
        again = self.j("resume", "--review", "auto", res["run_id"], "and that", env=w)   # explicit wins
        self.assertEqual(self.record(again["run_id"])["review_mode"], "auto")

    def test_task_resume_keeps_the_review_setting(self):
        tid = self.checkpoint("init", "--title", "job", "--step", "x")
        first = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-escalate", "--review", "off",
                       "--task", tid, "--step", "1", "x", env={"FAKE_STATUS": "blocked"})
        out = self.j("task", "resume", tid, env={"FAKE_WRITE": "a.py=changed by agent"})
        self.assertEqual(out["resumed"], first["run_id"])
        self.assertEqual(self.record(out["run_id"])["review_mode"], "off")
        self.assertEqual(self.reviews(), [])

    def test_task_resume_restart_keeps_the_review_setting(self):
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        d = self.hub / "ccx" / "runs" / "20261024-000000-early"
        d.mkdir(parents=True)
        (d / "brief.md").write_text("change x to 2 in a.py", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261024-000000-early", "to": "codex", "caller": "claude", "tier": "rung", "mode": "write",
            "cwd": str(self.work), "session_id": None, "attempts": [], "state": "running", "ok": False,
            "task": tid, "step": 1, "first_rung": "codex:gpt-6-luna:low", "review_mode": "off",
            "label": "eval:resume", "ts": time.time()}), encoding="utf-8")
        out = self.j("task", "resume", tid, env={"FAKE_WRITE": "a.py=changed by agent"})
        self.assertEqual(out["restarted"], "20261024-000000-early")
        self.assertEqual(self.record(out["run_id"])["review_mode"], "off")
        self.assertEqual(self.record(out["run_id"])["label"], "eval:resume")      # the same step keeps its label
        self.assertEqual(self.reviews(), [])

    def test_quota_hand_off_keeps_the_label(self):
        tid = self.checkpoint("init", "--title", "long job", "--step", "part a")
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-fallback", "--task", tid,
               "--step", "1", "--label", "eval:quota", "part a", env={"FAKE_STATUS": "quota"}, code=2)
        out = self.j("task", "resume", tid)
        self.assertEqual(out["handoff"], "codex -> claude (quota)")
        self.assertEqual(self.record(out["run_id"])["label"], "eval:quota")

    def test_fix_round_of_an_old_record_stores_auto(self):
        # a record from before review_mode was stored: its fix round (forced "on") must not pass "on" to a resume
        import os
        from unittest import mock
        from ccx.config import paths
        from ccx.delegate import Request, run
        d = self.hub / "ccx" / "runs" / "20261020-000000-old"
        d.mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({
            "run_id": "20261020-000000-old", "to": "codex", "caller": "claude", "tier": "T2", "mode": "read",
            "cwd": str(self.work), "session_id": "th-old", "attempts": [], "state": "done", "ok": True,
            "ts": time.time()}), encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            rec = run(Request(to="codex", brief="fix this", resume_run="20261020-000000-old", caller="claude",
                              review="on", review_round=1), paths())
        self.assertEqual(rec["review_mode"], "auto")

    def test_skills_install_links_repo_skills(self):
        (self.hub / "skills" / "task-split").mkdir(parents=True)          # an older real copy
        dry = self.j("skills", "install", "--replace")
        self.assertFalse(dry["applied"])
        self.assertTrue(all(r["action"].startswith("[dry-run]") for r in dry["skills"]))
        self.assertFalse((self.hub / "skills" / "task-routing").exists())   # nothing changed
        out = self.j("skills", "install", "--apply")
        acts = {r["skill"]: r["action"] for r in out["skills"]}
        self.assertEqual(acts["task-routing"], "linked")
        self.assertIn("kept", acts["task-split"])
        out = self.j("skills", "install", "--replace", "--apply")
        acts = {r["skill"]: r["action"] for r in out["skills"]}
        self.assertEqual(acts["task-routing"], "already linked")
        self.assertIn("backed up", acts["task-split"])
        self.assertTrue((self.hub / "skills" / "task-split" / "SKILL.md").exists())
        self.assertEqual(sorted(d.name for d in (self.hub / "skills").iterdir() if "backup" in d.name), [])
        self.assertEqual(len(list((self.hub / "ccx" / "skill-backups").iterdir())), 1)

    def test_uninstall_removes_hub_links_and_restores_backups(self):
        from ccx.sync import _link
        own = self.hub / "skills" / "task-split"
        own.mkdir(parents=True)
        (own / "SKILL.md").write_text("mine", encoding="utf-8")                 # the user's own copy
        self.j("skills", "install", "--replace", "--apply")
        tool = self.home_claude / "skills"
        _link(self.hub / "skills" / "task-split", tool / "task-split")           # as a hub sync would link it
        _link(self.hub / "skills" / "agent-delegate", tool / "agent-delegate")
        r = self.ccx("uninstall", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((own / "SKILL.md").read_text(encoding="utf-8"), "mine")  # backup put back
        self.assertFalse((self.hub / "skills" / "agent-delegate").exists())
        self.assertTrue(os.path.lexists(tool / "agent-delegate"))                 # not ccx's: it leads nowhere now, and is named
        self.assertRegex(r.stdout + r.stderr, "lead nowhere from then on.*" + re.escape(str(tool / "agent-delegate")))
        self.assertEqual((tool / "task-split" / "SKILL.md").read_text(encoding="utf-8"), "mine")  # kept


class TestStartupAndHeartbeat(AdapterEnv):
    def argv(self):
        return self.calls()[-1]["argv"]

    def test_claude_slim_start(self):
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "x")
        a = self.argv()
        self.assertEqual(a[a.index("--tools") + 1], "Read,Grep,Glob,Edit,Write,Bash,Agent,Skill")   # F12: its own sub-agents
        self.assertIn("--exclude-dynamic-system-prompt-sections", a)
        self.assertIn("--strict-mcp-config", a)                  # no MCP tool schemas by default
        self.assertNotIn("--disable-slash-commands", a)          # shared skills stay available
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--mode", "read", "--mcp", "x")
        a = self.argv()
        self.assertEqual(a[a.index("--tools") + 1], "Read,Grep,Glob,Bash")
        self.assertNotIn("--strict-mcp-config", a)
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T1", "x")    # lean tier
        self.assertIn("--disable-slash-commands", self.argv())

    def test_close_stops_the_heartbeat_and_waits_once_even_on_repeat_close(self):
        from unittest import mock
        from ccx.config import Paths
        from ccx.delegate import _Heartbeat
        with mock.patch("ccx.delegate.learn.module"), mock.patch("ccx.delegate.learn.cp_root"), \
                mock.patch("threading.Thread") as thread:
            hb = _Heartbeat(Paths(self.hub), self.work, "t", "codex")
            worker = thread.return_value
            worker.start.assert_called_once_with()

            def bounded_wait(timeout=None):
                self.assertTrue(hb.stop.is_set())
                self.assertIsNotNone(timeout)
                self.assertGreater(timeout, 0)
                self.assertLessEqual(timeout, 2)

            worker.join.side_effect = bounded_wait
            hb.close()
            hb.close()                         # the interrupt path also closes in finally
            worker.join.assert_called_once()

    def test_heartbeat_close_without_a_worker(self):
        from unittest import mock
        from ccx.config import Paths
        from ccx.delegate import _Heartbeat
        with mock.patch("ccx.delegate.learn.module", side_effect=OSError("offline")), \
                mock.patch("threading.Thread") as thread:
            for task in (None, "t"):
                _Heartbeat(Paths(self.hub), self.work, task, "codex").close()
            thread.assert_not_called()

    @pytest.mark.serial
    def test_heartbeat_close_waits_for_real_in_flight_beat_and_bounds_stalled_beat(self):
        import os, threading
        from unittest import mock
        from ccx.config import Paths
        from ccx.delegate import _Heartbeat

        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        class FakeTask:
            def __init__(self, task, root):
                pass

            def beat(self, agent):
                entered.set()
                release.wait(10.0)
                finished.set()

        fake_cp = mock.Mock(Task=FakeTask)
        os.environ["CCX_BEAT_SEC"] = "0.01"
        hb = hb2 = None
        try:
            with mock.patch("ccx.delegate.learn.module", return_value=fake_cp), \
                    mock.patch("ccx.delegate.learn.cp_root", return_value=self.work):
                hb = _Heartbeat(Paths(self.hub), self.work, "t", "codex")
                self.assertTrue(entered.wait(2.0), "heartbeat worker never started beating")
                timer = threading.Timer(0.12, release.set)
                timer.start()
                try:
                    hb.close()
                finally:
                    timer.cancel()
                self.assertTrue(finished.is_set(), "close() returned before in-flight beat completed")

                # Stalled beat: close() must still return within the ~1 s bound without hanging.
                entered.clear()
                release.clear()
                finished.clear()
                hb2 = _Heartbeat(Paths(self.hub), self.work, "t", "codex")
                self.assertTrue(entered.wait(2.0), "second heartbeat worker never started beating")
                t0 = time.monotonic()
                hb2.close()
                elapsed = time.monotonic() - t0
                self.assertFalse(finished.is_set())
                self.assertLess(elapsed, 3.0)
        finally:
            release.set()
            for item in (hb, hb2):
                if item is not None:
                    item.close()
                    if item._worker is not None:
                        item._worker.join(timeout=2.0)
            os.environ.pop("CCX_BEAT_SEC", None)

    def test_heartbeat_keeps_long_run_alive(self):
        import os, subprocess, sys
        from test_delegate_v02 import CHECKPOINT
        from ccx.config import Paths
        from ccx.delegate import _Heartbeat
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        tid = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "t", "--step", "a"], cwd=self.work,
                             capture_output=True, text=True, env=self.env).stdout.strip()
        lock = self.work / ".ccx" / "tasks" / tid / "lock.json"
        before = json.loads(lock.read_text())["heartbeat"] if lock.exists() else 0
        os.environ["CCX_BEAT_SEC"] = "0.2"
        try:
            hb = _Heartbeat(Paths(self.hub), self.work, tid, "codex")
            deadline = time.time() + 5          # slow CI machines: wait for the beat, don't assume 0.7 s
            while time.time() < deadline:
                time.sleep(0.1)
                try:
                    if lock.exists() and json.loads(lock.read_text(encoding="utf-8")).get("heartbeat", 0) > before:
                        break
                except PermissionError:         # Windows: a beat is just replacing the file (#1781)
                    pass
            hb.close()
        finally:
            os.environ.pop("CCX_BEAT_SEC", None)
        after = json.loads(lock.read_text(encoding="utf-8"))
        self.assertGreater(after["heartbeat"], before)
        self.assertEqual(after["agent"], "codex")


class TestPlanGaps(AdapterEnv):
    def test_self_vs_delegate(self):
        big = self.work / "big.log"
        big.write_text("x" * 400000)                     # ~100k tokens you'd carry for 10 more turns
        out = self.j("route", "--b", "4", "--to", "codex", "--lead", "claude:opus:high", "--ctx-files", str(big))
        sv = out["self_vs_delegate"]
        self.assertEqual(sv["ctx_tokens"], 100000)
        self.assertEqual(sv["recommend"], "delegate")
        small = self.j("route", "--b", "4", "--to", "codex", "--lead", "claude:haiku:low")
        self.assertEqual(small["self_vs_delegate"]["recommend"], "self")
        three = self.j("route", "--b", "3", "--lead", "claude:opus:high", "--ctx-tokens", "150000",
                       "--needs", "undo", "--quota", "claude=40")
        c = three["choice"]
        self.assertEqual(c["quota"]["claude"], 0.4)                          # 40 and 0.4 mean the same
        self.assertNotIn("builtin", {o["way"] for o in c["options"]})
        self.assertIn(c["recommend"], ("self", "delegate"))

    def test_skills_exclude(self):
        from ccx.config import Paths
        from ccx.sync import Plan, sync_skills
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "layout.toml").write_text('[layout]\nskills_exclude = ["task-split"]\n')
        plan = Plan(apply=False)
        sync_skills(Paths(self.hub), plan)
        text = "\n".join(plan.actions)
        self.assertIn("task-routing", text)
        self.assertNotIn("task-split", text)


if __name__ == "__main__":
    unittest.main()


class TestSetupWizard(AdapterEnv):
    def test_not_on_a_terminal_changes_nothing(self):
        hub = self.hub.parent / "newhub"
        r = self.ccx("setup", "--hub", str(hub), stdin="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Nothing was changed", r.stdout)
        self.assertFalse(hub.exists())
        self.assertFalse((self.home_claude / "settings.json").exists())

    def test_yes_runs_every_step(self):
        hub = self.hub.parent / "newhub"
        r = self.ccx("setup", "--yes", "--hub", str(hub), env={"CCX_HUB": ""})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for n in range(1, 8):                     # STEPS = 7: the counter said [n/6] for seven steps
            self.assertIn(f"[{n}/7]", r.stdout)
        self.assertNotIn("/6]", r.stdout)
        self.assertNotIn("not valid TOML", r.stderr)          # the hub it saved reads back
        self.assertTrue((hub / "ccx").is_dir())
        self.assertIn("mem delta", (self.home_claude / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("ccx:begin hooks", (self.home_codex / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("/hooks", r.stdout)                                     # Codex trust reminder
        self.assertRegex(r.stdout, r"codex\s+ok")                              # selftest ran (fake CLIs)
        self.assertIn("ccx verify", r.stdout)


class TestBuiltinVerdict(AdapterEnv):
    def test_verify_builtin_learns_ability_and_real_cost(self):
        d = self.home_claude / "projects" / "-work" / "sess-1" / "subagents"
        d.mkdir(parents=True)
        (d / "agent-abc.jsonl").write_text(json.dumps({
            "type": "assistant", "isSidechain": True, "sessionId": "sess-1",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)),   # inside the 7-day window
            "message": {"id": "m1", "model": "claude-haiku-5-5", "usage": {
                "input_tokens": 4, "cache_creation_input_tokens": 58000, "cache_read_input_tokens": 0,
                "output_tokens": 160}}}) + "\n", encoding="utf-8")
        import os
        os.utime(d / "agent-abc.jsonl")                                # recent, so the reader looks at it
        out = self.j("verify", "--builtin", "claude-builtin:haiku:low", "--b", "2", "--ok", "1",
                     "--agent-id", "abc")
        self.assertGreater(out["cost_usd"], 0)
        self.assertAlmostEqual(out["learned"]["theta_now"], 2.5, delta=0.2)   # starts from Haiku, not 5.0
        st = json.loads((self.hub / "ccx" / "routing-state.json").read_text(encoding="utf-8"))
        self.assertIn("claude-builtin:haiku:low", st["cost_factor"])
        r = self.ccx("verify", "--builtin", "claude-builtin:haiku:low", "--ok", "1")
        self.assertEqual(r.returncode, 3)                               # --b is required

    def test_a_long_request_of_a_helper_costs_what_it_costs(self):
        """Haiku 5.5 takes five times the price for a request over 100,000 tokens."""
        d = self.home_claude / "projects" / "-work" / "sess-1" / "subagents"
        d.mkdir(parents=True)
        cost = {}
        for k in (90, 180):
            (d / f"agent-k{k}.jsonl").write_text(json.dumps({
                "type": "assistant", "isSidechain": True, "sessionId": "sess-1",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)),
                "message": {"id": f"m{k}", "model": "claude-haiku-5-5", "usage": {
                    "input_tokens": 0, "cache_read_input_tokens": k * 1000, "output_tokens": 0}}}) + "\n", encoding="utf-8")
            cost[k] = self.j("verify", "--builtin", "claude-builtin:haiku:low", "--b", "2", "--ok", "1",
                             "--agent-id", f"k{k}")["cost_usd"]
        self.assertAlmostEqual(cost[180], cost[90] * 2 * 5, places=5)


class TestModeInference(AdapterEnv):
    def test_infer_mode_examples(self):
        from ccx.modes import infer_mode
        cases = {"fix the parser bug": "write", "Add a test for parse()": "write", "update the docs": "write",
                 "把 foo 改成 bar": "write", "重构数据加载模块": "write", "check the tests and fix what fails": "write",
                 "Review the change in a.py and explain it": "read", "explain the latest update": "read",
                 "分析为什么测试失败": "read", "解释一下这个写法": "read", "给出改进建议": "read",
                 "审查这次提交的改动": "read", "只读：检查配置": "read", "do not modify anything, add notes": "read"}
        for text, want in cases.items():
            self.assertEqual(infer_mode(text)[0], want, text)
        self.assertEqual(infer_mode("hello")[0], "write")                  # unclear: the old default

    def test_what_is_to_be_left_alone_does_not_make_a_change_read_only(self):
        """#1888: "change the title, don't touch anything else" is a change with a limit."""
        from ccx.modes import infer_mode
        writes = (
            "Fix the footer, don't touch the tests",
            "Change the title, don't touch anything else",
            '改首页标题，别改别的',
            '改成蓝色，不要改别的',
            "Don't touch the tests, but fix the footer",
            'Refactor the module without changing the public API',
            'Without modifying the tests, fix the footer',
            "fix the title and don't change the rest",
            'Find the bug and fix it, do not edit the tests',
            '别改样式，只把文字换成英文',
            '不修改接口的前提下重构这个函数',
            '不要改成红色，改成蓝色',
            '加个按钮，不要改测试',
            '首页标题改大一点，不要修改其他文件',
            "Fix the login bug; don't modify any other files",
            'Update the readme. No changes to the code in src/',
            'Rename foo to bar without touching anything outside a.py',
            '查一下为什么这么慢，改快一点，别改接口',
            '做个待办清单网页，能加能删，审查用 Codex',
            '帮我做一个贪吃蛇游戏，做完让 Codex 审查',
            'Make a to-do page and have Codex review it',
            '看看登录为什么失败，然后修好',
            '只改 README，别改别的',
            '修一下页脚，不改动测试',
            "fix the title, don't change it to red",
            "Don't change anything except the title: make it blue, update it",
            "Don't touch the tests but fix the footer",
            "fix the login, don't touch .env",
            '把页脚改成黑底，不动代码以外的',
            '把标题改成蓝色，其他的不要改',
            '改一下标题，别的别改',
            '修一下页脚，不要改动测试',
            "Fix the footer, don't touch these tests",
            '修一下页脚，不要改文件名',
            "Fix the footer, don't change the code style",
            '修一下页脚，别动测试',
            'Fix the footer, never touch the tests',
            'Make total() handle empty input. Never change tests/test_total.py.',
            '让列表快一点，别动测试',
            "Find out why it fails and fix it, don't touch the tests",
            'Fix the pager but  the tests are fine, do not change the tests',
            "Could you delete the cache layer? Don't touch the tests.",
            "Fix the login, don't touch the tests and don't commit anything",
            "I want you to rename foo to bar. Don't touch the tests",
            '在不修改接口的前提下，重构这个函数',
            '做个能搜订单的网页',
            '修复登录报错，别改测试',
            "Fix the search box, don't touch the report page",
            '查一下登录为什么失败，然后修好，别改测试',
            '任务：修复登录报错，别改测试',
            '登录还是报错，把重定向修好，别改测试',
            '按钮还是改成蓝色吧，别改别的',
            '把邮件通知改成每天一次，别改别的',
            '修复邮件发送失败的问题，别改测试',
            "Small change: make the title blue. Don't touch anything else.",
            '一个小改动：把标题改成蓝色，别改别的',
            "Bug: the login loops, fix it. Don't touch the tests.",
            '把首页的按钮换成新的，别改别的',
            '把设置页的修改密码入口删掉，别改别的',
            '在 dev 分支上：修复登录，别改测试',
            "Fix issue 12: the login loops. Don't touch the tests.",
            '把首页的标题改掉，别改别的，最后检查一下',
            "Task for today: fix the login redirect. Don't touch the tests.",
            '把标题换成绿色，做完让 Codex 审查一下，别改别的',
            "Fix the footer and run the tests, don't touch anything else",
            '把按钮换成绿色，其他别动',
            '写一个登录页，不要改首页',
            "Fix the page that crashes, don't touch the tests",
            "Fix the footer, don't modify any files in tests/",
            "Fix the footer, don't change the tests or the docs",
        )
        for text in writes:
            self.assertEqual(infer_mode(text)[0], "write", (text, infer_mode(text)))

    def test_nothing_is_to_change_or_only_a_part_is_named_with_no_change_asked_for(self):
        from ccx.modes import infer_mode
        reads = (
            "Review the change, don't touch anything else",
            "Look at the footer. Don't change anything.",
            'do not modify anything, add notes',
            '先别改，告诉我怎么修复',
            '别改代码，分析一下怎么重构',
            'Explain how to add a button; do not edit the tests',
            'Review this fix without changing the code',
            '不要修改任何文件，看看哪里可以新增测试',
            "Tell me how to implement login. Don't modify files.",
            '只读：把标题改成什么好',
            'read-only: fix nothing',
            "Don't change the tests",
            '别改别的',
            '不修改代码的情况下，找出要修复的地方',
            'Suggest a refactor, no changes',
            '做个对比，哪个好',
            '做一个代码审查',
            'Make a list of the bugs',
            'Build the project and tell me what fails',
            '给出改进建议',
            '看看这个改法好不好',
            "Don't touch it. Create a plan",
            '审查这次修改，不要改测试',
            '分析一下怎么修复登录，别改测试',
            'Do not edit this repository; implement nothing',
            "don't change anything yet, tell me what you would rename",
            '不要改动，写一个总结',
            "Explain why the build broke, don't touch the other files",
            "Look at how to add a button, don't touch anything else",
            'No changes please. Say how to rename it',
            '看看哪里能改进，别改别的',
            # a verb that is forbidden, or only talked about
            "Review auth.py, don't touch the tests and don't commit anything.",
            "Explain the login flow. Don't edit the tests. Do not commit.",
            '审查登录模块，不要改测试，也不要删除任何文件',
            "Give me a plan to refactor the login module. Don't touch the tests.",
            "Give me a plan to refactor the login and update the docs. Don't touch the tests.",
            "Propose a way to fix the login. Don't touch the tests.",
            "Tell me if it is safe to delete utils.py, don't touch the tests",
            "Tell me if it is safe to delete a.py and rename b.py, don't touch the tests",
            "I think we should remove the cache layer. What do you think? Don't touch the tests.",
            "The app crashes when I delete a user. Find out why, don't touch the database.",
            '删除用户时页面报错，查一下为什么，别改数据库',
            '修改密码以后登不上，查一下原因，别改测试',
            '删除功能坏了，查一下，别改测试',
            '修改密码报错，分析一下，别改测试',
            "Delete button is broken. Find out more, don't touch the tests.",
            "Look into the failing build. Don't edit the tests. Add your findings here.",
            "Summarize the PR. Don't change the tests. Write it in Chinese.",
            "Update me on the login work. Don't touch the tests.",
            '查一下登录，别改测试，改天再修',
            '修改历史看一下，别改别的',
            "Status update on login, don't change the tests",
            # what is looked at, what was done already, what goes wrong
            '分析一下怎么修复登录，不要改动测试',
            '跑一下测试，不要改动别的',
            '跑一下测试，不改动配置',
            "Build the project and tell me what fails, don't touch the tests",
            "Build takes ten minutes. Find out why, don't touch the CI config.",
            '新增了一个接口，帮我审查一下，别改测试',
            '重构了登录模块，帮我看看有没有问题，别改测试',
            '修好了登录，帮我审查一下，别改测试',
            '我把标题改成了蓝色，帮我看看，别改测试',
            '删除用户后列表没刷新，查一下为什么，别改测试',
            '删除按钮点了没用，查一下，别改测试',
            "Add to cart does nothing. Find out why, don't touch the tests.",
            "Review PR #12: Fix the login redirect. Don't touch the tests.",
            '审查这个提交：修复登录报错，别改测试',
            "Find out why it crashes, don't touch the tests. Steps to reproduce:\n1. Create a user\n2. Delete it",
            '我想重构登录模块，先给我一个方案，别改测试',
            '看看怎么查到并且修复，别改测试',
            '把这次的改动列出来，别改别的',
            '把登录改成 OAuth 还是 JWT 更合适，别改测试',
            '把登录改成 OAuth 还是 JWT 好。别改测试',
            "Security check of the recent changes: Fix the login redirect. Don't touch the tests.",
            '帮我过目一下本次改动：修复登录报错，别改测试',
            '帮我过目一下 dev 分支：修复登录报错，别改测试',
            '把最近的改动加上日期列出来，别改别的',
            '把这次的改动换成通俗的话讲给我，别改测试',
            '把需要加单元测试的函数列出来，别改别的',
            '把所有删除用户的接口整理一下，别改别的',
            '把用来删除用户的代码查清楚，别改别的',
            '我想知道把登录改成 OAuth 的成本，别改别的',
            '写一段话夸夸这次改动，别改别的',
            '把缓存删掉，先别动手，聊聊，别改别的',
            "Delete the flag or keep it, which is better. Don't touch the tests.",
            "Rename the module, how long would it take. Don't change anything else.",
            "Write a poem. Don't touch the code of the tests.",
            "Security check of PR 12: New login page, remove the old one. Don't touch the tests.",
            '帮我过目一下这个 PR：登录页重做，删除旧页面，别改测试',
            "Issue 12: plan to refactor the login, update the docs. Don't touch the tests.",
            '我觉得改成蓝色太花了，你觉得呢，别改别的',
            '如果换成 SQLite，并发会变差吧，别改测试',
            '听说登录要改成 OAuth，先聊聊，别改测试',
            '登录为啥改成 OAuth，别改测试',
            '把缓存删掉有啥影响，别改测试',
            '加个缓存有必要么，别改别的',
            '把 Redis 换成 SQLite 咋样，别改测试',
            '重构登录模块靠谱不，别改测试',
            "Rewrite this sentence in better English: We was happy to see you. Don't change the meaning.",
            "Make this paragraph sound friendlier. Don't change the facts.",
            '帮我改一下这句英文的语法，别改意思',
            '把这段改得口语一点，别改原意',
            "Write an email to all users about the outage. Don't change anything else.",
            '帮我过目一下这个小改动：修复登录报错，别改测试',
            "Fix is on staging. Watch the error rate. Don't touch the tests.",
            "Rename the module, what would break. Don't touch the tests.",
            "Fix ideas, no code. Don't touch the tests.",
            "Make sense of the parser. Don't change anything else.",
            '迁移成本多大，别改别的',
            '改几个文件，不要改测试',
            "Add up the lines of code. Don't touch the tests.",
            "Issue 12: plan to refactor the login and update the docs. Don't touch the tests.",
            '写一封给全体用户的道歉邮件，别改别的',
            "Security check of PR 12: Add login, logout and fix the redirect. Don't touch the tests.",
            '把未提交改动列出来，别改别的',
            '把代码改动列一下，别改别的',
            '改动按文件分组，别改别的',
            '把未提交的修改整理一下，别改别的',
            '修改内容列出来，别改别的',
            "Security check of PR 12: Add login and fix logout. Don't touch the tests.",
            '帮我过目一下这个 PR：修复登录报错，新增限流，别改测试',
            '把我的改动测试一下，别改别的',
            '改动列一下，别改别的',
            "Go ahead and check PR 12: Fix the login redirect. Don't touch the tests.",
            '最后一个 PR 帮我看一下：修复登录报错，别改测试',
            '把最后一次修改审查一下，别改测试',
            "Carefully check PR 12: Fix the login redirect. Don't touch the tests.",
            "Please double-check this change: rename foo to bar. Don't touch the tests.",
            '帮我过一遍这个 PR：修复登录报错，别改测试',
            '读一下这个 PR：修复登录报错，别改测试',
            "Security check of PR 12: Add login. Don't touch the tests.",
            '把登录改成 OAuth 好还是 JWT 好，别改测试',
            '把登录改成 OAuth 难不难，别改测试',
            '写个提交信息，别改别的',
            "Translate this commit message: Fix the login redirect. Don't change the meaning.",
            'Do a code review of PR 12: Fix the login redirect. Don\'t touch the tests.',
            "Take a look at PR 12: Add rate limiting. Don't touch the tests.",
            "Carefully review PR 12: Fix the login redirect. Don't touch the tests.",
            '帮我仔细看看这个 PR：修复登录报错，别改测试',
            '把这次的改动检查一下，别改别的',
            '把我刚才的修改审查一下，不要改测试',
            "How does the login work? Make sure you don't touch the tests.",
            '把登录改成 OAuth，有什么风险，别改测试',
            "Walk me through the login flow, make it short. Don't touch the tests.",
            '介绍一下登录流程，写成三句话，别改测试',
            '修复登录的那个 PR 帮我看一下，别改测试',
            '估一下把登录改成 OAuth 的工作量，别改测试',
            '写一下你对登录模块的理解，别改测试',
            # nothing is ordered
            "Run the tests, don't touch anything else",
            "Show me the login code, don't touch anything else",
            '跑一下测试，别改别的',
            '帮我做个网站安全检查',
            '帮我做一个网站安全审查',
            '做个页面性能检查',
            'Make a page speed audit',
            # everything, said in another way
            "Fix this function, don't change the original file.",
            '写个更快的版本给我参考，不要改原来的代码',
            'Write a parser for the diff. Do not modify **any** files.',
            "Rewrite this paragraph for me, don't edit it directly.",
            "Fix the pager. Don't change a single line of code.",
            'Do not change any part of the code. Rewrite it here for me.',
            'Write a migration plan. Do not modify any files in the repo.',
            "Is it safe to delete utils.py? Don't touch anything in the repo.",
            '写个方案，不要改任何地方',
            '写个脚本，不要改任何一个文件',
            '重构一下，不要改一行代码',
            '修一下登录，先别改啦',
            "Fix the pager. Don't change a single line",
            "Fix the pager, don't touch the working tree",
            'Do not modify or create any files. Write a summary of the design.',
            'Do not modify, create or delete any files. Fix nothing.',
            '写一个总结，不要修改或删除任何文件',
            '重构登录，不要修改或删除任何文件',
            'Write a summary. Do not modify the code or anything else.',
            'Fix the login. Do not modify the code or anything else.',
            '写一个总结，不要改代码和其他文件',
            '修复登录，不要改测试和代码',
            '只看不改，写个报告',
            '修复登录，不得修改任何文件',
            '修复登录，禁止修改',
            '修复登录，不要做任何修改',
            'Never modify files. Fix the login',
            'Fix the login without touching anything',
            '修复登录，别动代码',
            "Fix the login, but don't make any changes",
            # a question, "how to", or a text for the person
            "Should we delete the cache layer? Don't touch the tests.",
            '要不要重构这个模块？先别改接口',
            '新增的接口有哪些问题？别改测试',
            '新增的接口怎么样，别改测试',
            "Tell me how to find and fix the leak, don't touch the tests",
            "Write a summary, don't touch the tests",
            '写个方案，别改测试',
            "Create a plan, don't touch anything else",
            'Explain the options and make a recommendation',
            'Review the code and make a summary',
            "Look at the code but don't make any changes. Make a plan.",
            '看看这个 PR，改了什么',
            '看看这次提交，改动大不大',
            '对比一下，换成 Rust 会更快吗',
            '分析一下性能，把页面加载流程讲清楚',
            '分析日志，先别动代码，做个方案给我',
            '看看做个网页要多久',
            '分析一下，做个网页的方案',
        )
        for text in reads:
            self.assertEqual(infer_mode(text)[0], "read", (text, infer_mode(text)))

    def test_run_uses_inferred_mode_and_explicit_wins(self):
        out = self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "explain the parser")
        self.assertIn("dontAsk", self.calls()[-1]["argv"])
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["mode"], rec["mode_source"]), ("read", "inferred"))
        self.assertEqual(out["route"]["mode"]["mode"], "read")
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--mode", "write", "--new",
               "explain the parser")
        self.assertIn("acceptEdits", self.calls()[-1]["argv"])            # explicit --mode wins
        line = json.loads((self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(line["mode_source"], "explicit")

    def test_route_recommends_mode(self):
        out = self.j("route", "--files", "1", "--coupling", "one", "--clarity", "goal", "--risk", "low",
                     "--novelty", "pattern", "分析", "为什么", "测试失败")
        self.assertEqual((out["mode"]["mode"], out["mode"]["source"]), ("read", "inferred"))

    def test_read_only_run_that_needs_edits_goes_back_to_the_lead(self):
        out = self.j("run", "--from", "codex", "--to", "claude", "--tier", "T1", "--mode", "read", "look at x",
                     env={"FAKE_STATUS": "blocked", "FAKE_SUMMARY": "NEEDS_WRITE: x.py has the bug on line 3"})
        self.assertEqual(out["kind"], "needs_write")
        self.assertIn("--mode write", out["hint"])
        self.assertNotIn("escalated", out)                                # a stronger read-only model won't help
        self.assertIn("NEEDS_WRITE", self.calls()[-1]["prompt"])          # the sub-agent was told how to say so


class TestDifficultyFromMinutes(AdapterEnv):
    def test_minutes_alone_switch_on_routing_and_signals_fill_the_rubric(self):
        (self.work / "pkg").mkdir()
        (self.work / "pkg" / "a.py").write_text("x = 1\n" * 40, encoding="utf-8")
        (self.work / "lib").mkdir()
        (self.work / "lib" / "b.py").write_text("y = 2\n", encoding="utf-8")
        out = self.j("route", "--minutes", "30", "--clarity", "goal", "--risk", "low", "--novelty", "pattern",
                     "fix", "pkg/a.py", "and", "lib/b.py")
        self.assertEqual(out["objective"]["files_named"], 2)
        self.assertEqual(out["rubric"]["coupling"], "cross")              # two top-level folders
        self.assertIn("minutes", out["difficulty"])
        run = self.j("run", "--from", "codex", "--to", "claude", "--minutes", "8", "rename x in pkg/a.py")
        self.assertEqual(self.rec(run["run_id"])["route"]["difficulty"]["minutes"], 3.0)


class TestQuotaPace(AdapterEnv):
    """Quota by pace: readings since the last reset, the last 48 h's rate projected to the reset."""
    def test_projection_reset_and_too_early(self):
        from ccx.quota import pace
        now, h = 1_800_000_000, 3600
        reset = now + 48 * h
        rs = [{"ts": now - 24 * h, "window": "seven_day", "used": 0.20, "resets_at": reset},
              {"ts": now, "window": "seven_day", "used": 0.40, "resets_at": reset}]
        w = pace(rs, now)["seven_day"]
        self.assertAlmostEqual(w["per_day"], 0.2)
        self.assertAlmostEqual(w["projected"], 0.8)                       # 40% + 2 days x 20%/day
        old = [{"ts": now - 30 * h, "window": "seven_day", "used": 0.9, "resets_at": now - 2 * h}]
        fresh = [{"ts": now - h, "window": "seven_day", "used": 0.05, "resets_at": reset}]
        w = pace(old + fresh, now)["seven_day"]                            # the old window doesn't count
        self.assertEqual((w["used"], w["projected"]), (0.05, 0.05))
        self.assertIn("too early", w["note"])
        dropped = [{"ts": now - 20 * h, "window": "five_hour", "used": 0.9, "resets_at": None},
                   {"ts": now - 10 * h, "window": "five_hour", "used": 0.1, "resets_at": None},
                   {"ts": now, "window": "five_hour", "used": 0.3, "resets_at": None}]
        self.assertEqual(pace(dropped, now)["five_hour"]["used"], 0.3)    # a drop means a new window
        gone = [{"ts": now - 8 * h, "window": "five_hour", "used": 0.7, "resets_at": now - h}]
        self.assertIsNone(pace(gone, now)["five_hour"]["used"])           # reset since the reading

    def test_claude_windows_are_kept_from_a_run(self):
        from ccx import quota
        from ccx.config import paths
        import os
        os.environ["CCX_HUB"] = str(self.hub)
        p = paths()
        import time as _t
        n = quota.save_claude(p, [{"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
            "five_hour": {"utilization": 0.72, "resetsAt": _t.time() + 3600},
            "seven_day": {"utilization": 0.36, "resetsAt": _t.time() + 86400}}}}])
        self.assertEqual(n, 2)
        self.assertEqual({r["window"] for r in quota.claude_readings(p)}, {"five_hour", "seven_day"})
        pr = quota.pressure(p, {"codex": 0.5})
        self.assertEqual(pr["quota"]["codex"], 0.5)                       # given values win
        self.assertEqual(pr["quota"]["claude"], 0.72)                     # tightest window, too early to project

    def test_quota_command(self):
        out = self.j("quota")
        self.assertIn("projected_at_reset", out)


class TestSelfCheck(AdapterEnv):
    def test_the_sub_agent_is_asked_to_check_itself(self):
        self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "fix x")
        self.assertIn("check your own work", self.calls()[-1]["prompt"])

    def test_ccx_runs_the_check_again_and_a_failure_counts(self):
        ok = self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--check", "python -c \"print(1)\"",
                    "fix x")
        self.assertIn("python -c", self.calls()[-1]["prompt"])           # the sub-agent was given the command
        self.assertTrue(ok["check"]["passed"])
        bad = self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--new",
                     "--check", "python -c \"import sys; sys.exit(3)\"", "fix x")
        self.assertEqual((bad["check"]["exit"], bad["kind"]), (3, "check_failed"))
        self.assertIn("check failed", bad["hint"])


def test_codex_gets_the_windows_shell_note(tmp_path, monkeypatch):
    """Round 5: Codex read a UTF-8 file with plain Get-Content (PowerShell 5.1), saw mojibake and gave up."""
    import os
    from pathlib import Path
    from ccx.agents.codex import WINDOWS_SHELL, codex_invocation
    monkeypatch.setenv("CCX_CODEX_BIN", str(Path(__file__).parent / "fakes" / "fake_codex.py"))   # CI has no codex
    new = codex_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="do x", run_dir=tmp_path)
    again = codex_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="more", run_dir=tmp_path,
                             resume_id="s1")
    assert new.stdin.startswith(WINDOWS_SHELL) == (os.name == "nt")
    assert new.stdin.endswith("do x")
    assert WINDOWS_SHELL not in again.stdin         # the session already has it
    assert again.stdin.endswith("more")
    assert "-Encoding UTF8" in WINDOWS_SHELL


def test_windows_shell_note_matches_powershell_5_1(monkeypatch):
    """Round 5: `python -c` lost its inner quotes, `pytest tests/*.py` found nothing, `&&` and double-quoted rg
    patterns failed. The note must not recommend python -c any more."""
    import ccx.agents.codex as cx
    note = cx.WINDOWS_SHELL
    assert "use `python -c`" not in note and "not `python -c`" in note
    assert "`;`" in note and "`&&` does not work" in note
    assert "does not expand `*`" in note
    assert "temporary .py file" in note and "here-strings" in note
    assert "rg patterns in single quotes" in note
    assert "Get-Content -Encoding UTF8" in note                 # the UTF-8 line stays


def test_codex_exec_note_on_every_system_and_on_resume(tmp_path, monkeypatch):
    """Round 5: 85% of exec_command calls printed only r.output; pytest outlived the 30 s yield, its session_id was
    lost and the same tests were started again. The note goes to fresh exec and exec resume, on any system."""
    from pathlib import Path
    import ccx.agents.codex as cx
    monkeypatch.setenv("CCX_CODEX_BIN", str(Path(__file__).parent / "fakes" / "fake_codex.py"))
    new = cx.codex_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="do x", run_dir=tmp_path)
    again = cx.codex_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="more", run_dir=tmp_path,
                                resume_id="s1")
    for inv, tail in ((new, "do x"), (again, "more")):
        assert cx.EXEC_NOTE in inv.stdin and inv.stdin.endswith(tail)
    assert again.stdin == cx.EXEC_NOTE + "more"          # not tied to the Windows note
    for words in ("text(JSON.stringify(r))", "exit_code", "session_id", "write_stdin({session_id, chars: ''})",
                  "do not start the same command again"):
        assert words in cx.EXEC_NOTE


def test_rules_do_not_forbid_the_sub_agents_a_task_asks_for():
    """Round 5: 'do not delegate to other agents' next to 'you are explicitly asked to use sub-agents' made a Codex
    sub-agent stop with status blocked; the rule is about handing the task on to another CLI."""
    from ccx.prompts import PROMPT
    assert "do not delegate to other agents" not in PROMPT
    assert "your own sub-agents are fine when this task asks for them" in PROMPT


class TestClaudeSessionGone(AdapterEnv):
    def test_errors_reach_run_json_and_resume_says_use_new(self):
        """hub run 20261024-213453-6292: a resume whose session was gone showed only error_during_execution."""
        out = self.j("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--mode", "read", "--no-fallback",
                     "look at x")
        r = self.ccx("resume", out["run_id"], "--no-escalate", "one more thing", env={"FAKE_STATUS_CLAUDE": "gone"})
        res = json.loads(r.stdout)
        self.assertFalse(res["ok"], r.stdout)
        self.assertIn("ccx run --new", res.get("hint", ""), r.stdout)
        errs = [x.get("error") or "" for x in self.rec(res["run_id"])["attempts"]]
        self.assertTrue(any("No conversation found with session ID" in e for e in errs), errs)


def test_parse_claude_keeps_errors_list():
    from ccx.agents.claude import parse_claude
    line = json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": "s",
                       "errors": ["No conversation found with session ID: s"]})
    oc = parse_claude(line, "", 1)
    assert not oc.ok
    assert "error_during_execution" in oc.error and "No conversation found with session ID: s" in oc.error
    plain = parse_claude(json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": "boom"}), "", 1)
    assert plain.error == "boom"                       # no errors[]: as before


def test_session_gone_reads_only_the_final_cause():
    from ccx.commands.delegation import _session_gone
    gone = "error_during_execution: No conversation found with session ID: s"
    assert _session_gone({"error": gone, "attempts": [{"error": gone}]})
    assert _session_gone({"error": None, "attempts": [{"error": gone}]})
    # resumed, fell back to a fresh rung, then failed its check: that hint stays, no --new advice
    assert not _session_gone({"error": "check failed", "attempts": [{"error": gone}, {"error": "check failed"}]})
    assert not _session_gone({"error": None, "attempts": [{"error": gone}, {"error": None}]})
