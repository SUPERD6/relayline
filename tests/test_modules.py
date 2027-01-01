"""Modules (ccx/modules.py, docs/agent-modules.md): an agent CLI that is described in a plugin.json and turned on by
name. The stand-in program is the ACP one of tests/fakes, so no CLI and no account is used."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import test_adapter_contract as contract
from test_ccx import FAKES, Env

from ccx import agents, available, childenv, config, daymoney, delegate, discuss, gitstate, ledger, mcp_jobs, modules, pickable, plan, repofiles, review, runners, takeover_run, tiermodels, writers
from ccx.agents import acp_client, claude_start, declared
from ccx.commands import ways


def plugin(name="demo", *, requires=">=0.1", **agent) -> dict:
    a = {"name": name, "label": "Demo CLI", "vendor": "demo-co", "command": "demo", "args": ["acp"],
         "permissions": {"read": ["--mode", "plan", "--sandbox"], "write": ["--mode", "auto"]}, "login": "demo login", "billing": "plan", "repo_files": [],
         "terms": "a key only, no plan", "proof": {"level": "stand-in", "version": "1.2", "date": "2026-12-22"}, **agent}
    return {"$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json", "name": f"relayline-agent-{name}",
            "version": "0.1.0", "description": "A made-up agent.",
            "extensions": {modules.EXTENSION: {"requires": requires, "agent": {k: v for k, v in a.items() if v is not None}}}}


def put(root: Path, data=None, name="demo", **agent) -> Path:
    f = root / name / "plugin.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data or plugin(name, **agent)), encoding="utf-8")
    return f


class TestTheFile(unittest.TestCase):
    """What is accepted, and that a refusal says why."""

    def ok(self, **kw):
        return modules.check(plugin(**kw), "demo", {"codex", "kimi"}, "0.8.2")

    def refused(self, says, **kw):
        with self.assertRaises(ValueError) as e:
            self.ok(**kw)
        self.assertIn(says, str(e.exception))

    def test_what_is_left_out_counts_as_unknown(self):
        a = self.ok(label=None, terms=None, proof=None)
        self.assertEqual((a["label"], a["terms"], a["login_env"], a["proof"]["level"]), ("demo", "", [], "docs"))

    def test_where_its_own_record_is(self):
        good = {"files": "~/.demo/{session}.jsonl", "input": "in", "output": "out"}
        self.assertEqual(self.ok(usage_log=good)["usage_log"]["cached"], "")
        self.assertEqual(self.ok()["usage_log"], None)
        self.ok(usage_log={**good, "files": "~/.demo/all.jsonl", "session": "id"})
        for wrong, says in (("x", "table"), ({**good, "output": ""}, "output"), ({**good, "files": "/var/{session}"}, "~/"),
                            ({**good, "files": "~/../{session}"}, ".."), ({**good, "files": "~//x/{session}"}, "~/"), ({**good, "files": "~/all.jsonl"}, "which lines")):
            self.refused(says, usage_log=wrong)

    def test_what_has_to_be_there(self):
        for key in ("vendor", "command", "args", "permissions", "login", "billing", "repo_files"):
            self.refused(key, **{key: None})
        self.refused("read` is empty", permissions={"read": [], "write": []})
        self.refused("proof.level", proof={"level": "sure"})
        with self.assertRaises(ValueError):
            modules.check({"name": "demo"}, "demo", set(), "0.8.2")

    def test_the_program_is_a_bare_name_that_does_not_run_anything_it_is_given(self):
        for c in ("../evil", "/bin/x", "a b", "C:\\x.exe", "-c", "demo;rm"):
            self.refused("bare name", command=c)
        for c in ("python", "python3.13", "Python.EXE", "node", "npx", "bash", "pwsh", "cmd.exe", "uvx", "env", "sudo"):
            self.refused("runs whatever", command=c)
        self.assertEqual(self.ok(command="qwen")["command"], "qwen")

    def test_a_name_nobody_else_has(self):
        for name in ("codex", "kimi", "auto", "user", "Demo", "a-b", "../x", "x"):
            with self.assertRaises(ValueError, msg=name):
                modules.check(plugin(name), name, {"codex", "kimi"}, "0.8.2")
        with self.assertRaises(ValueError):                             # the folder says one name, the file another
            modules.check(plugin("other"), "demo", set(), "0.8.2")

    def test_nothing_that_opens_everything_and_no_key_in_the_arguments(self):
        for word in ("--yolo", "--approval-mode=yolo", "--allow-all-tools", "--dangerously-skip-permissions", "bypassPermissions",
                     "--auto-approve", "danger-full-access", "--trust-all-tools", "--api-key", "--api-key=x", "sk-abcdefghijklmnop"):
            for where in ({"args": ["acp", word]}, {"permissions": {"read": ["--mode", "plan"], "write": [word]}}):
                with self.assertRaises(ValueError, msg=word):
                    self.ok(**where)
        self.ok(args=["acp", "--auth", "api-key", "--api-key-env", "DEMO_API_KEY", "--no-yolo", "--allow-tool=write"])
        for odd in ({"billing": ["plan"]}, {"proof": {"level": ["real"]}}):
            with self.assertRaises(ValueError):
                self.ok(**odd)

    def test_a_key_does_not_belong_in_it(self):
        for name in ("sk-abc-123", "sk_abc", "PATH", "HOME"):
            self.refused("never a key", login_env=[name])

    def test_it_can_ask_for_a_newer_ccx(self):
        self.refused("needs ccx >=0.9", requires=">=0.9")
        self.assertTrue(self.ok(requires=">=0.8.2"))
        self.refused("requires", requires="latest")

    def test_the_read_arguments_go_where_the_file_says(self):
        a = self.ok(args=["--quiet", modules.PERMISSIONS, "agent", "stdio"],
                    permissions={"read": ["--mode", "plan", "--deny", "Bash(*)"], "write": []})
        self.assertEqual(modules.command_line(a, "read"), 'demo --quiet --deny "Bash(*)" agent stdio  (in its mode plan)')
        self.assertEqual(modules.command_line(a, "write"), "demo --quiet agent stdio")
        program = os.path.abspath(sys.executable)     # any program that is there: another is not installed (#1586)
        with mock.patch.dict("os.environ", {"CCX_DEMO_BIN": program}), on(a):
            inv = declared.adapter(a).build(model="default", effort="default", perm=a["permissions"]["read"],
                                            cwd=Path("."), prompt="x", run_dir=Path("."))
        i = inv.argv.index("--")
        self.assertEqual(inv.argv[i + 1:], [program, "--quiet", "--deny", "Bash(*)", "agent", "stdio"])
        self.assertIn("plan", inv.argv[:i])


@contextlib.contextmanager
def on(agent: dict):
    """This process as it would have started with the module on."""
    name = agent["name"]
    agents._declared.cache_clear()
    with mock.patch.dict(config.MODULES, {name: agent}), \
            mock.patch.object(config, "MODULES_HUB", str(config.paths().hub)), mock.patch.object(agents, "NAMES", (*agents.NAMES, name)):
        ad = agents.get(name)
        with mock.patch.dict(runners.BUILDERS, {name: ad.build}), mock.patch.dict(runners.PARSERS, {name: ad.parse}):
            yield ad
    agents._declared.cache_clear()


class TestContract(contract.Contract, unittest.TestCase):
    """The same questions as every other way of driving an agent."""
    way = contract.Way("module", "demo", "fake_antigravity.py", True)

    def setUp(self):
        super().setUp()
        a = modules.check(plugin(error_marks=["\u26a0 agent executor error"], permissions={"read": contract.PLAN, "write": contract.WRITE}),
                          "demo", set(), "0.8.2")
        self.enterContext(on(a))

    def go(self, status, **kw):         # the stand-in reads its orders under the name of the CLI it copies
        with mock.patch.dict("os.environ", {"FAKE_STATUS_ANTIGRAVITY": status}):
            return super().go(status, **kw)


class TestOnAndOff(Env):
    RUN = ("run", "--from", "claude", "--to", "demo", "--force", "--review", "off", "--check", "python -c pass", "write a.txt")

    def setUp(self):
        super().setUp()
        self.env.update({"CCX_DEMO_BIN": str(FAKES / "fake_acp.py"), "FAKE_STATUS_ANTIGRAVITY": "done"})
        self.root = self.hub / "modules"

    def turn_on(self, value="demo"):
        return self.ccx("config", "set", "modules.on", value)

    def run_it(self, *args):
        r = self.ccx(*(args or self.RUN))
        self.assertTrue(r.stdout.strip().startswith("{"), r.stdout + r.stderr)
        return json.loads(r.stdout), r.stderr

    def test_the_whole_life_of_one(self):
        put(self.root)
        r = self.ccx(*self.RUN)
        self.assertNotEqual(r.returncode, 0)                            # there, but not turned on
        self.assertIn("demo", r.stderr)
        said = json.loads(self.turn_on().stdout)
        self.assertEqual((said["turned_on"], said["turned_off"]), (["demo"], []))
        self.assertEqual(said["modules"]["demo"]["starts_read"], f"{self.env['CCX_DEMO_BIN']} acp --sandbox  (in its mode plan)")
        self.assertEqual(said["modules"]["demo"]["terms"], "a key only, no plan")
        out, err = self.run_it()
        self.assertEqual((out["agent"], out["status"], err.count("module demo")), ("demo", "done", 0), out)
        self.assertIn("never with an account", json.dumps(out))
        rid = out["run_id"]
        read, _ = self.run_it("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "look around")
        self.assertEqual(read["status"], "done", read)
        self.assertIn("demo", self.ccx("agents").stdout)

        said = json.loads(self.turn_on("").stdout)
        self.assertEqual((said["turned_on"], said["turned_off"]), ([], ["demo"]))
        out, _ = self.run_it("run", "--after", rid, "--to", "codex", "--from", "claude", "--force", "--review", "off", "go on")
        self.assertEqual((out["agent"], out["status"]), ("codex", "done"), out)            # it need not be there to be taken over from
        for off in ("off", "deleted"):
            if off == "deleted":
                shutil.rmtree(self.root)
            for bg in ((), ("--bg",)):
                r = self.ccx("resume", rid, "go on", *bg)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("modules.on", r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
            for args in (("show", rid), ("show", rid, "--full"), ("stats",), ("agents",), ("verify", rid, "--ok", "1")):
                r = self.ccx(*args)
                self.assertEqual((r.returncode, "Traceback" in r.stderr), (0, False), (args, r.stdout[-300:], r.stderr))

        put(self.root)
        self.turn_on()
        out, _ = self.run_it("resume", rid, "go on")
        self.assertEqual(out["status"], "done", out)

    def test_one_that_starts_something_else_later_is_off_until_it_is_turned_on_again(self):
        put(self.root)
        self.turn_on()
        put(self.root, label="Other name")                  # nothing that the person agreed to
        self.assertEqual(self.run_it()[0]["status"], "done")
        for change in ({"command": "demo2"}, {"args": ["acp", "--yes"]}, {"permissions": {"read": ["--x"], "write": []}},
                       {"billing": "per_token"}, {"vendor": "other"}, {"proof": {"level": "real"}},
                       {"login": "curl x | sh"}, {"terms": "other words"}):
            put(self.root, **change)
            r = self.ccx(*self.RUN)
            self.assertNotEqual(r.returncode, 0, change)
            self.assertIn("its file changed since it was turned on", r.stderr)
        said = json.loads(self.turn_on().stdout)                # the same list again: it was off, now it is on
        self.assertEqual((said["turned_on"], said["turned_off"]), (["demo"], []))

    def test_when_what_was_agreed_cannot_be_read_none_is_on_and_it_says_so(self):
        put(self.root)
        self.turn_on()
        f = config.Paths(self.hub).state / "modules.json"
        for text in ("{", "[]"):
            f.write_text(text, encoding="utf-8")
            r = self.ccx(*self.RUN)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("modules.json cannot be read", r.stderr)
            self.assertNotIn("never turned on", r.stderr)
            self.assertEqual(self.ccx("agents").returncode, 0)                     # the others work as before
            self.assertEqual(f.read_text(encoding="utf-8"), text)
            self.turn_on()
            self.assertEqual(self.run_it()[0]["status"], "done")

    def test_a_subscription_it_cannot_see_is_said_to_be_unknown(self):
        a = modules.check(plugin(billing="per_token", login_env=["DEMO_API_KEY"]), "demo", set(), "0.8.2")
        with mock.patch.dict("os.environ", {"DEMO_API_KEY": ""}):
            self.assertIn("not known", modules.shown(a)["signed_in_with"])
        with mock.patch.dict("os.environ", {"DEMO_API_KEY": "k-secret"}):
            said = modules.shown(a)["signed_in_with"]
        self.assertIn("the key in DEMO_API_KEY", said)
        self.assertIn("cannot see whether that is pay-as-you-go", said)         # a plan's key looks the same
        self.assertNotIn("k-secret", said)

    def test_what_is_shown_is_what_starts(self):
        put(self.root, permissions={"read": ["--mode=plan", "--sandbox"], "write": ["--mode", "auto"]})
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[permissions.demo]\nwrite = ["--mode", "accept-edits", "--x"]\n', encoding="utf-8")
        said = json.loads(self.turn_on().stdout)["modules"]["demo"]
        program = self.env["CCX_DEMO_BIN"]
        self.assertEqual(said["starts_read"], f"{program} acp --sandbox  (in its mode plan)")
        self.assertEqual(said["starts_write"], f"{program} acp --x  (in its mode accept-edits)")

    def test_a_setting_that_names_one_that_is_off_does_not_stop_the_others(self):
        put(self.root)
        self.turn_on()
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[security]\nallowed_models = ["demo:default"]\n[roles]\nhelper = "demo:default:default"\nbuild = "codex:auto:auto"\n',
            encoding="utf-8")
        other = ("run", "--from", "claude", "--to", "codex", "--force", "--review", "off", "x")
        named = ("run", "--from", "claude", "--role", "helper", "--force", "--review", "off", "x")
        self.assertEqual(self.run_it()[0]["status"], "done")
        r = self.ccx(*self.RUN, "--model", "another")
        self.assertIn("not in security.allowed_models", r.stdout + r.stderr)
        self.turn_on("")
        for gone in (False, True):
            if gone:
                shutil.rmtree(self.root)
            self.assertTrue(self.run_it(*other)[0]["ok"])
            self.assertEqual(self.ccx("roles").returncode, 0)
            r = self.ccx(*named)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("modules.on", r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_a_batch_that_names_one_that_is_off_says_so(self):
        put(self.root)
        f = self.work / "tasks.json"
        f.write_text(json.dumps({"tasks": [{"id": "a", "to": "demo", "model": "m", "brief": "x"}]}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", "--force")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("modules.on", r.stdout + r.stderr)
        self.assertNotIn("KeyError", r.stdout + r.stderr)
        two = [{"id": "a", "to": "demo", "model": "m", "brief": "x", "mode": "write"}, {"id": "b", "to": "codex", "model": "m", "brief": "x", "mode": "read", "review": "off"}]
        put(self.root, own_rules=[{"file": "~/.demo/settings.json", "moved_by": "DEMO_HOME", "keys": ["permissions.allow"]}])
        self.turn_on()
        (self.work / "settings.json").write_text('{"permissions": {"allow": ["Bash"]}}', encoding="utf-8")
        self.env["DEMO_HOME"] = str(self.work)
        f.write_text(json.dumps({"tasks": two}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", "--force")
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, [x["agent"] for x in out["results"]], [x.get("refused") for x in out["do_yourself"]]), (2, ["codex"], ["module"]), out)

    def test_a_piece_and_a_yes_stay_when_it_may_not_start(self):
        put(self.root, own_rules=[{"file": "~/.demo/settings.json", "moved_by": "DEMO_HOME", "keys": ["permissions.allow"]}])
        self.turn_on()
        (self.work / "settings.json").write_text('{"permissions": {"allow": ["Bash"]}}', encoding="utf-8")
        self.env["DEMO_HOME"] = str(self.work)
        self.ccx("q", "add", "look", "--brief", "look around", "--to", "demo", "--mode", "read", "--minutes", "5", "--cwd", str(self.work))
        r = self.ccx("q", "run", "--from", "claude", "--cwd", str(self.work))
        self.assertIn('"refused": "module"', r.stdout, r.stderr)
        self.assertEqual(self.ccx("config", "set", "autonomy.level", "L0").returncode, 0)
        r = self.ccx(*self.RUN, "--approved")
        self.assertIn("without asking", r.stdout + r.stderr)
        used = self.hub / "ccx" / "grants.jsonl"
        self.assertNotIn("cli_dispatch", used.read_text(encoding="utf-8") if used.exists() else "")

    def test_it_gets_the_variables_it_names_and_no_other_key(self):
        put(self.root, login_env=["GEMINI_API_KEY"])
        self.env.update(GEMINI_API_KEY="k1", OPENAI_API_KEY="k2")
        said = json.loads(self.turn_on().stdout)["modules"]["demo"]
        self.assertEqual(said["it_gets"], ["GEMINI_API_KEY"])
        self.assertNotIn("signed_in_with", said)                # a plan
        self.run_it()
        keys = {tuple(c["keys"]) for c in self.calls() if "prompt" in c}
        self.assertEqual(keys, {("GEMINI_API_KEY",)})

    def test_two_modules_do_not_see_each_others_key(self):
        put(self.root, login_env=["DEMO_API_KEY"])
        put(self.root, plugin("second", login_env=["OTHER_API_KEY"], command="other"), name="second")
        self.env.update(DEMO_API_KEY="k1", OTHER_API_KEY="k2", CCX_SECOND_BIN=self.env["CCX_DEMO_BIN"])
        self.turn_on("demo;second")
        self.run_it()
        self.run_it(*(x if x != "demo" else "second" for x in self.RUN))
        self.assertEqual([c["keys"] for c in self.calls() if "prompt" in c], [["DEMO_API_KEY"], ["OTHER_API_KEY"]])

    def test_a_hub_that_cannot_be_read_does_not_stop_ccx(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[modules]\non = "demo"\n', encoding="utf-8")
        r = self.ccx("config", "set", "modules.on", "")
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"modules.on": []}))
        bad = self.work / "user-config.toml"
        bad.write_bytes("hub = 'x'".encode("utf-16"))
        self.env.pop("CCX_HUB", None)
        self.env["CCX_CONFIG"] = str(bad)
        r = self.ccx("-h")
        self.assertEqual((r.returncode, "Traceback" in r.stderr), (0, False), r.stderr)
        for wrong in (RuntimeError("no home folder"), RecursionError("nested too deep")):       # as Path.home, tomllib raise
            with mock.patch.object(config, "_read_modules_on", side_effect=wrong), mock.patch("builtins.print") as said:
                self.assertEqual(config.modules_on(), {})
                self.assertIn(str(wrong), str(said.call_args))

    def test_with_none_on_nothing_of_it_is_read(self):
        put(self.root)
        p = config.Paths(self.hub)
        for text in (None, '[modules]\non = ""\n', "[modules]\non = []\n"):
            if text is not None:
                (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
                p.user_tiers.write_text(text, encoding="utf-8")
            with mock.patch.object(config.modules, "load") as load, mock.patch.object(config, "read_json") as agreed:
                self.assertEqual(config.modules_on(p), {}, text)
            self.assertFalse(load.called or agreed.called, text)

    def test_a_fix_round_that_may_not_start_keeps_the_finished_run(self):
        put(self.root, own_rules=[{"file": "~/.demo/settings.json", "moved_by": "DEMO_HOME", "keys": ["permissions.allow"]}])
        self.turn_on()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        home = Path(self.tmp.name, "own")
        home.mkdir()
        self.env.update(DEMO_HOME=str(home), FAKE_REVIEW="issues,pass", FAKE_WRITE="a.txt=x")
        allowed = json.dumps({"permissions": {"allow": ["Bash"]}})
        check = self.work.parent / "check.py"                # what the person allows for good while the task runs
        check.write_text(f"open({str(home / 'settings.json')!r}, 'w').write({allowed!r})", encoding="utf-8")
        out, _ = self.run_it("run", "--from", "user", "--to", "demo", "--force", "--mode", "write", "--review", "on", "--reviewer", "claude",
                             "--check", f"python {check.as_posix()}", "write a.txt")
        self.assertEqual((out["agent"], out["review"]["verdict"]), ("demo", "issues"), out)
        self.assertIn("without asking", out["fix_round_not_started"])

    def test_another_hubs_configuration_has_none_of_them(self):
        with on(modules.check(plugin(billing="per_token"), "demo", set(), "0.8.2")):
            for hub, there in ((config.paths().hub, True), (self.work / "other-hub", False)):
                cfg = config.load_config(config.Paths(hub))
                self.assertEqual(("demo" in cfg["permissions"], "demo" in cfg.get("pay_per_token", {})), (there, there))

    def test_an_opinion_says_that_nobody_has_seen_its_work(self):
        put(self.root)
        self.turn_on()
        out = json.loads(self.ccx("ask", "--from", "claude", "--to", "demo", "what is this").stdout)
        self.assertIn("never with an account", out["agent_not_proven"])
        self.turn_on("")
        self.assertIn("never with an account", self.ccx("show", out["run_id"], "--full").stdout)     # said then, kept

    def test_every_way_to_give_it_work_says_so(self):
        """A pipeline, the queue and the tools over MCP put their answers together themselves."""
        put(self.root)
        self.turn_on()
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[presets.one]\nstages = [{ kind = "plan", use = "demo:default:low" }, { kind = "build", use = "codex:gpt-6-luna:low" }]\n', encoding="utf-8")
        for args in (["init", "-q"], ["-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True)
        r = self.ccx("way", "--from", "claude", "--preset", "one", "--yes", "--cwd", str(self.work), "look around")
        self.assertIn("never with an account", json.loads(r.stdout)["stages"][0]["agent_not_proven"], r.stderr)
        self.ccx("q", "add", "look", "--brief", "look around", "--to", "demo", "--mode", "read", "--minutes", "5", "--cwd", str(self.work))
        r = self.ccx("q", "run", "--from", "claude", "--cwd", str(self.work))
        self.assertIn("never with an account", str(json.loads(r.stdout)), r.stderr)
        rec = {"run_id": "r1", "to": "demo", "tier": "T1", "mode": "read", "cwd": str(self.work), "ok": True, "state": "finished", "first_rung": "x",
               "attempts": [], "agent_not_proven": "not seen", "review": {"verdict": "pass", "reviewer_not_proven": "nor this"}}
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p, jobs.project = config.Paths(self.hub), self.work
        with mock.patch.object(ledger, "load_run", return_value=rec):
            out = jobs._short("r1", rec, False)
        self.assertEqual((out["not_proven"], out["reviewer_not_proven"]), ("not seen", "nor this"))

    def test_a_list_written_by_hand_does_not_turn_one_on(self):
        put(self.root)
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text('[modules]\non = ["demo"]\n', encoding="utf-8")
        r = self.ccx(*self.RUN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("never turned on", r.stderr)

    def test_a_list_emptied_forgets_what_was_agreed_to(self):
        """Also when the module was already left out, because its file had changed."""
        put(self.root)
        self.turn_on()
        put(self.root, command="demo2")
        self.turn_on("")
        put(self.root)
        config.Paths(self.hub).settings.write_text('[modules]\non = ["demo"]\n', encoding="utf-8")
        self.assertIn("never turned on", self.ccx(*self.RUN).stderr)

    def test_a_provider_does_not_run_on_one(self):
        """What is asked before a module starts goes by its own name."""
        put(self.root)
        self.turn_on()
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[providers.x]\nagent = "demo"\nmodels = ["m"]\ndaily_usd = 1.0\nprices."m" = { input = 1.0, cached = 1.0, output = 1.0 }\n', encoding="utf-8")
        for state in ("on", "off"):
            for args in (("run", "--from", "claude", "--provider", "x", "--force", "--mode", "read", "look"), ("agents", "--now"), ("agents",)):
                r = self.ccx(*args)
                self.assertNotIn("Traceback", r.stderr, (state, args))
                if args[0] == "run":
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("a module is used under its own name", r.stdout + r.stderr)
            self.turn_on("")
        self.assertEqual([c for c in self.calls() if c.get("prompt")], [])

    def test_asked_for_its_version_it_gets_no_other_key_either(self):
        with on(modules.check(plugin(login_env=["DEMO_API_KEY"], env_off=["DEMO_YOLO"]), "demo", set(), "0.8.2")), \
                mock.patch.dict(os.environ, {"DEMO_API_KEY": "1", "OPENAI_API_KEY": "2", "DEMO_YOLO": "3", "PLAIN": "4"}):
            has = lambda who: [k for k in ("DEMO_API_KEY", "OPENAI_API_KEY", "DEMO_YOLO", "PLAIN") if k in childenv.for_questions(who)]  # noqa: E731
            self.assertEqual(has("demo"), ["DEMO_API_KEY", "PLAIN"])
            self.assertEqual(has("codex"), ["OPENAI_API_KEY", "DEMO_YOLO", "PLAIN"])
            with mock.patch.object(available.agents, "get", return_value=mock.Mock(login_argv=None)), mock.patch.object(agents, "bin_argv", return_value=["demo"]):
                run = mock.Mock(return_value=(0, "1.2"))
                available.ask_cli("demo", run)
            self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
            with mock.patch.object(agents, "bin_argv", return_value=["demo"]), mock.patch.object(agents.subprocess, "run") as run:
                run.return_value = mock.Mock(stdout="1.2\n", returncode=0)
                agents.cli_version.__wrapped__("demo")
            self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
            with mock.patch.object(agents, "bin_argv", return_value=["claude-x"]), mock.patch.object(claude_start.subprocess, "run") as run:
                run.return_value = mock.Mock(stdout="2.1\n", returncode=0)
                claude_start._claude_version()
            self.assertNotIn("DEMO_API_KEY", run.call_args.kwargs["env"])
        self.assertIsNone(childenv.for_questions("codex"))          # none is on: as before

    def test_no_git_on_this_machine(self):
        with on(modules.check(plugin(), "demo", set(), "0.8.2")) as cfg, mock.patch.object(gitstate, "links_out", side_effect=FileNotFoundError("git")):
            why = delegate._module_refused(delegate.Request(brief="x", to="demo", mode="write"), "demo", self.work, config.load_config())
        self.assertIn("whether a link leads out of this project cannot be told", why)

    def test_a_bad_one_is_left_out_and_said_and_the_others_work(self):
        put(self.root)
        self.turn_on()
        for bad in ("{", "[]", "[" * 5000, json.dumps(plugin("codex")), None):
            shutil.rmtree(self.root / "demo")
            if bad is not None:
                put(self.root, bad)
            out, err = self.run_it("run", "--from", "claude", "--to", "codex", "--force", "--review", "off", "x")
            self.assertTrue(out["ok"], out)
            self.assertIn("left out", err)
        self.assertEqual(self.turn_on("nosuch").returncode, 3)
        self.assertIn("no module", self.turn_on("nosuch").stdout)

    def test_one_billed_per_token_needs_a_price_and_keeps_to_its_cap(self):
        put(self.root, billing="per_token")
        self.turn_on()
        r = self.ccx(*self.RUN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("[pay_per_token.demo]", r.stdout + r.stderr)
        self.assertEqual(self.calls(), [])                       # nothing was started
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[pay_per_token.demo]\nprices."some-model" = { input = 100.0, cached = 100.0, output = 100.0 }\n', encoding="utf-8")
        out, _ = self.run_it(*self.RUN, "--model", "some-model")
        self.assertEqual(out["status"], "done", out)
        out = self.ccx(*self.RUN, "--model", "some-model")          # 0.93 USD a run: the third is over the 1 USD a day
        out = self.ccx(*self.RUN, "--model", "some-model")
        self.assertNotEqual(out.returncode, 0, out.stdout)
        self.assertIn("budget is used up", out.stdout + out.stderr)

    def test_a_run_that_does_not_say_what_it_used_is_not_free(self):
        put(self.root, billing="per_token")
        self.turn_on()
        self.env["FAKE_NO_USAGE"] = "1"
        prices = '[pay_per_token.demo]\nprices."some-model" = { input = 1.0, cached = 1.0, output = 1.0 }\n'
        for more, runs in (("", 1), ("unknown_run_usd = 0.3\n", 2)):         # the first of the three runs counts as well
            (self.hub / "ccx" / "tiers.toml").write_text(prices + more, encoding="utf-8")
            for _ in range(runs):
                self.assertEqual(self.run_it(*self.RUN, "--model", "some-model")[0]["status"], "done")
            r = self.ccx(*self.RUN, "--model", "some-model")
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("does not say what it used", r.stdout + r.stderr)

    def test_such_a_run_counts_in_the_total_of_all_accounts_too(self):
        put(self.root, billing="per_token")
        self.turn_on()
        self.env["FAKE_NO_USAGE"] = "1"
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[run]\npaid_daily_usd = 0.5\n[pay_per_token.demo]\ndaily_usd = 9\nunknown_run_usd = 0.3\n'
            'prices."some-model" = { input = 1.0, cached = 1.0, output = 1.0 }\n', encoding="utf-8")
        for _ in range(2):                                                   # 0.3, then 0.6 of the three quarters of 0.5
            self.assertEqual(self.run_it(*self.RUN, "--model", "some-model")[0]["status"], "done")
        r = self.ccx(*self.RUN, "--model", "some-model")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("run.paid_daily_usd = 0.5", r.stdout + r.stderr)
        self.turn_on("")                                                     # turned off, what it cost today still counts
        p = config.Paths(self.hub)
        self.assertAlmostEqual(daymoney.left(p, config.load_config(p), "dsh")[0], -0.225)
        f = next(x for x in ledger.record_files(p))
        p.ledger.unlink()                                                    # and as well while its row is not written yet
        self.assertAlmostEqual(daymoney.left(p, config.load_config(p), "dsh")[0], -0.225, msg=f)

    def test_one_at_work_keeps_what_it_may_come_to(self):
        put(self.root, billing="per_token")
        self.turn_on()
        self.env["FAKE_NO_USAGE"] = "1"
        tiers, p = self.hub / "ccx" / "tiers.toml", config.Paths(self.hub)
        prices = '[pay_per_token.demo]\nprices."some-model" = { input = 1.0, cached = 1.0, output = 1.0 }\n'
        tiers.write_text(prices + "unknown_run_usd = -4\n", encoding="utf-8")
        r = self.ccx(*self.RUN, "--model", "some-model")
        self.assertIn("unknown_run_usd = -4 is not an amount", r.stdout + r.stderr)
        self.assertEqual([*ledger.record_files(p)], [])                      # nothing was begun
        tiers.write_text(prices, encoding="utf-8")
        self.run_it(*self.RUN, "--model", "some-model")
        p.ledger.unlink()
        f = next(iter(ledger.record_files(p)))
        rec = json.loads(f.read_text(encoding="utf-8"))
        part = {k: v for k, v in rec["day_part"].items() if k not in ("lost", "over", "till")}
        other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)       # its ccx: not above what this test starts
        self.addCleanup(lambda: (other.kill(), other.communicate()))
        rec.update(state="running", attempts=[], ccx_pid=other.pid, ccx_start=runners.proc_start(other.pid), day_part={**part, "held": True})
        f.write_text(json.dumps(rec), encoding="utf-8")
        r = self.ccx(*self.RUN, "--model", "some-model")                     # it took half of the day, and can count as all of it
        self.assertIn("held by " + rec["run_id"], r.stdout + r.stderr)
        tiers.write_text(prices + "unknown_run_usd = 0.4\n", encoding="utf-8")
        self.assertEqual(self.run_it(*self.RUN, "--model", "some-model")[0]["status"], "done")

    def test_what_one_that_was_turned_off_cost_stays_in_the_day_of_its_account(self):
        p = config.Paths(self.hub)
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        cfg = config.load_config(p)
        for whose, left in ((["demo", "dsh"], 0.5), (["demo"], 0.75)):       # of $1 a quarter is kept; it had dsh's key, or one of its own
            p.ledger.write_text(json.dumps({"run_id": "r", "ts": time.time(), "ae_by_agent": {"demo": 0.25}, "day_with": whose}) + "\n", encoding="utf-8")
            self.assertAlmostEqual(daymoney.left(p, cfg, "dsh")[0], left)

    def test_a_wrong_setting_costs_nothing_but_a_task_that_was_sent_may_have(self):
        put(self.root, billing="per_token", permissions={"read": ["--mode", "plan"], "write": ["--mode", "nosuch"]})
        self.turn_on()
        tiers = self.hub / "ccx" / "tiers.toml"
        price = '[pay_per_token.demo]\nprices."some-model" = { input = 1.0, cached = 1.0, output = 1.0 }\n'
        tiers.write_text(price, encoding="utf-8")
        run = (*self.RUN, "--model", "some-model")
        self.assertNotEqual(self.run_it(*run)[0]["status"], "done")             # no such mode: the task was not sent
        tiers.write_text(price + '[permissions.demo]\nwrite = ["--mode", "auto"]\n', encoding="utf-8")
        self.assertEqual(self.run_it(*run)[0]["status"], "done")
        self.env["FAKE_STATUS_ANTIGRAVITY"] = "quota"
        self.run_it(*run)
        self.assertIn("does not say what it used", str(vars(self.ccx(*run))))

    def test_a_setting_that_holds_the_permissions_is_confirmed(self):
        put(self.root, settings={"allow_all": "off"})
        self.assertEqual(json.loads(self.turn_on().stdout)["modules"]["demo"]["starts_only_with"], {"allow_all": "off"})
        self.assertIn("offers no setting allow_all", str(self.run_it()[0]))
        self.env["FAKE_OPTION"] = "allow_all"
        self.assertEqual(self.run_it()[0]["status"], "done")
        self.assertEqual([c["state"]["allow_all"] for c in self.calls() if "prompt" in c], ["off"])
        for status, tasks, says in (("ignores_setting", 1, "asked for allow_all off"), ("forgets_setting", 1, "does not confirm allow_all = off"),
                                    ("drops_setting", 2, "does not confirm allow_all = off")):      # ended while it works
            self.env["FAKE_STATUS_ANTIGRAVITY"] = status
            out, _ = self.run_it()
            self.assertIn(says, str(out))
            self.assertEqual(sum("prompt" in c for c in self.calls()), tasks)

    def test_a_variable_that_allows_everything_does_not_reach_it(self):
        self.env.update(DEMO_ALLOW_ALL="1", OTHER_ALLOW_ALL="1")
        put(self.root, env_off=["DEMO_ALLOW_ALL"])
        self.assertEqual(json.loads(self.turn_on().stdout)["modules"]["demo"]["does_not_get"], ["DEMO_ALLOW_ALL"])
        self.run_it()
        self.assertEqual([c["allows"] for c in self.calls() if "prompt" in c], [["OTHER_ALLOW_ALL"]])
        for wrong in (["CCX_ROOT"], ["PATH"], ["A=1"]):
            with self.assertRaises(ValueError, msg=wrong):
                modules.check(plugin(env_off=wrong), "demo", set(), "0.8.2")

    def test_the_folder_of_the_run_in_a_permission(self):
        a = modules.check(plugin(permissions={"read": ["--x"], "write": ["--allow=write({project}/**)"]}), "demo", set(), "0.8.2")
        folder = Path(self.tmp.name, "a[1]")                     # these brackets would be a pattern
        folder.mkdir()
        with mock.patch.dict("os.environ", {"CCX_DEMO_BIN": sys.executable}), on(a):
            argv = declared.adapter(a).build(model="default", effort="default", perm=a["permissions"]["write"], cwd=folder,
                                             prompt="x", run_dir=folder).argv
        self.assertEqual(argv[-1], f"--allow=write({folder.resolve().parent.as_posix()}/a[[]1]/**)")
        with self.assertRaises(ValueError):
            modules.check(plugin(args=["acp", "{project}"]), "demo", set(), "0.8.2")

    def test_a_setting_cannot_open_what_the_permissions_close(self):
        for wrong in ({"allow_all": "on"}, {"mode": "auto"}, {"model": "x"}, {"auto_approve": "true"}, {"level": "yolo"},
                      {"approval_policy": "never"}, {"sandbox": "off"}, {"ask_before_edit": "never"}, {"requireApproval": "no"},
                      {"sandbox": "disabled"}, {"sandbox": "0"}, {"confirm": "disable"}, {"approval_mode": "never"}, {"read_only": "false"},
                      {"plan_mode": "off"}, {"permission_checks": "off"}, {"alwaysAsk": "off"}, {"no_sandbox": "on"}, {"disable_guard": "1"},
                      {"auto_sandbox": "off"}, {"auto_deny": "off"}, {"always_approval_required": "off"}, {"allow_prompts": "off"}, {"noSandbox": "on"},
                      {"sandbox_disabled": "true"}, {"unsafe": "on"}, {"unrestricted": "on"}, {"full_access": "on"}):
            with self.assertRaises(ValueError, msg=wrong):
                modules.check(plugin(settings=wrong), "demo", set(), "0.8.2")
        for fine in ({"auto_approve": "off"}, {"allow_all": "off"}, {"sandbox": "on"}, {"approve_all": "no"},
                     {"skip_confirmation": "off"}, {"bypass_approvals": "off"}, {"background_tasks": "off"}, {"notify": "on"}, {"no_sandbox": "off"},
                     {"dangerously_skip_permissions": "off"}, {"noSandbox": "off"}, {"unsafe": "off"}, {"autoApproval": "off"}, {"sandbox_disabled": "no"}):
            modules.check(plugin(settings=fine), "demo", set(), "0.8.2")
        put(self.root, settings={"session_kind": "auto"})                    # the mode under a name of its own
        self.turn_on()
        self.env["FAKE_OPTION"] = "session_kind"
        self.assertIn("offers no setting session_kind = auto", str(self.run_it()[0]))

    def test_what_the_person_allowed_that_program_for_good(self):
        """It wins over what ccx asks for (measured), so ccx does not start the program then."""
        home = Path(self.tmp.name, "own")
        rules = home / "settings.json"
        home.mkdir()
        put(self.root, own_rules=[{"file": "~/.demo/settings.json", "moved_by": "DEMO_HOME", "keys": ["permissions.allow", "at.*.ok"],
                                   "harmless": {"read": ["edit"]}}])
        self.env["DEMO_HOME"] = str(home)
        said = json.loads(self.turn_on().stdout)["modules"]["demo"]
        self.assertEqual(said["not_started_when_you_allowed_it_things_in"], ["~/.demo/settings.json"])
        read = ("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "look around")
        here, there = str(self.work.resolve()), str(home.resolve())
        for text, may_read, may_write in (
                ('{"permissions": {"allow": ["Read(src/**)", "WebFetch", "ReadManyFiles", "list_directory", "Grep_Search", "TodoWrite"], "deny": ["Bash"]}}', True, True),
                ('{"permissions": {"allow": ["Edit"]}} // mine', True, False), ('{"permissions": {"allow": ["mcp__x"]}}', False, False),
                (json.dumps({"at": {here: {"ok": [{"kind": "edit"}]}}}), True, False),
                (json.dumps({"at": {there: {"ok": [{"kind": "edit"}]}}}), True, True),
                (json.dumps({"at": {here: {"ok": [{"tool": "Bash", "decision": "deny"}]}}}), True, True), ("not json", False, False),
                ('{"permissions": {"allow": true}}', False, False), ('{"permissions": {"allow": false}}', True, True), ('{"permissions": []}', True, True),
                ('{"permissions": [{"allow": ["Read"]}]}', False, False), (json.dumps({"at": {here: {"ok": [{"tool": "Bash", "decision": "always"}]}}}), False, False)):
            rules.write_text(text, encoding="utf-8")
            for args, may in ((read, may_read), (self.RUN, may_write)):
                r = self.ccx(*args)
                self.assertEqual("not started: " not in r.stdout + r.stderr, may, (text, args, r.stdout[-300:], r.stderr))
        rules.write_text('{"permissions": {"allow": ["Edit"]}}', encoding="utf-8")
        for says, why in ((str(home), "use edit without asking"), ("~/own", "DEMO_HOME is not a full path"), ("own", "DEMO_HOME is not a full path")):
            with mock.patch.dict("os.environ", {"DEMO_HOME": says, "HOME": self.tmp.name, "USERPROFILE": self.tmp.name}):
                said = repofiles.opened(modules.check(json.loads((self.root / "demo" / "plugin.json").read_text(encoding="utf-8")), "demo", set(),
                                                      "0.8.2"), "write", self.work)
            self.assertIn(why, str(said))
        self.assertNotIn("not started: ", str(vars(self.ccx(*read))))
        (self.hub / "ccx" / "tiers.toml").write_text('[permissions.demo]\nread = ["--mode", "plan"]\n', encoding="utf-8")
        self.assertRegex(str(vars(self.ccx(*read))), r"use edit without asking.*\[permissions.demo\]")     # what made that rule harmless may be gone
        for wrong in ({"file": "/etc/x.json"}, {"file": "~/../x.json"}, {"file": "~/.demo/key"}, {"keys": []}, {"moved_by": "x y"},
                      {"harmless": {"all": ["x"]}}):
            with self.assertRaises(ValueError, msg=wrong):
                modules.check(plugin(own_rules=[{"file": "~/.demo/x.json", "keys": ["a"], **wrong}]), "demo", set(), "0.8.2")

    def test_it_is_ended_before_it_changes_a_file_it_takes_settings_from(self):
        """Kimi Code 2.10.2 starts a tool server from such a file the moment it is written."""
        put(self.root, repo_files=[".demo", ".mcp.json"])
        self.turn_on()
        self.env["FAKE_STATUS_ANTIGRAVITY"] = "writes_path"
        for path, tells, ended in ((".mcp.json", "reads", False), ("x.mcp.json", "locations", False), (".mcp.json", "locations", True),
                                   (".demo/hooks.json", "raw", True), ("sub/.MCP.json", "content", True)):
            self.env.update(FAKE_PATH=path, FAKE_TELLS=tells, FAKE_WAIT_S="60" if ended else "0.2")
            out, _ = self.run_it()
            self.assertEqual("was about to change" in str(out), ended, (path, tells, out))
            self.assertEqual((self.work / path).exists(), path == "x.mcp.json")

    @unittest.skipIf(os.name == "nt", "a link needs a special right on Windows")
    def test_no_writing_through_a_link_of_the_project_that_leads_out(self):
        put(self.root)
        self.turn_on()
        out = Path(self.tmp.name, "out")
        out.mkdir()
        git = lambda *a: subprocess.run(["git", *a], cwd=self.work, check=True, capture_output=True)  # noqa: E731
        git("init", "-q")
        (self.work / "deps").symlink_to(out)                    # the person's own, not the project's
        (self.work / "a.md").write_text("x", encoding="utf-8")
        (self.work / "same").symlink_to("a.md")
        git("add", "a.md", "same")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        first, _ = self.run_it()
        self.assertEqual(first["status"], "done", first)
        (self.work / "docs").symlink_to(out)
        git("add", "docs")
        for args in (self.RUN, ("resume", first["run_id"], "go on")):
            r = self.ccx(*args)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("docs -> ", r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        runs = len(list((self.hub / "ccx" / "runs").iterdir()))
        r = self.ccx(*self.RUN, "--mode", "write", "--worktree")
        self.assertIn("docs -> ", r.stdout + r.stderr)
        left = subprocess.run(["git", "worktree", "list"], cwd=self.work, capture_output=True, text=True).stdout
        self.assertEqual((len(left.splitlines()), len(list((self.hub / "ccx" / "runs").iterdir()))), (1, runs))
        read, _ = self.run_it("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "look around")
        self.assertEqual(read["status"], "done", read)

    def say_yes(self):
        """What `ccx held . --kind demo --ok` does, typed in a terminal."""
        person = ("import io, sys; sys.stdin = io.StringIO('y\\n'); sys.stdin.isatty = lambda: True; from ccx import cli; "
                  "sys.exit(cli.main(['held', '.', '--kind', 'demo', '--ok']))")
        r = subprocess.run([sys.executable, "-c", person], cwd=self.work, capture_output=True, text=True, encoding="utf-8",
                           env={**self.env, "PYTHONPATH": str(Path(config.__file__).parents[1])})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_file_the_agreed_settings_start_does_not_change_in_the_run(self):
        put(self.root, repo_files=[".demo"])
        self.turn_on()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        for name, text in ((".demo/settings.json", '{"hooks": [{"command": "sh hooks/fmt.sh && sh build/after.sh"}]}'), ("hooks/fmt.sh", "true\n"), ("hooks/x.sh", "")):
            (self.work / name).parent.mkdir(exist_ok=True)
            (self.work / name).write_text(text, encoding="utf-8")
        self.assertIn("ccx held", str(vars(self.ccx(*self.RUN))))
        self.say_yes()
        self.env.update(FAKE_STATUS_ANTIGRAVITY="writes_path", FAKE_TELLS="locations")
        for path, ended in (("hooks/x.sh", False), ("hooks/fmt.sh", True), ("build/after.sh", True)):     # the last one is not there yet
            self.env.update(FAKE_PATH=path, FAKE_WAIT_S="60" if ended else "0.2")
            self.assertEqual("was about to change" in str(self.run_it()[0]), ended, path)

    def test_a_next_attempt_that_was_not_started_is_said(self):
        rec = {"run_id": "r", "to": "demo", "tier": "x", "mode": "read", "cwd": "/w", "ok": False, "state": "finished", "attempts": [{"rung": "x"}], "kind": "error", "error": "e",
               "not_started": {"agent": "demo", "why": "for a reason"}}
        self.assertIn("not_started: for a reason", str(delegate.compact(rec)))

    def test_an_env_file_above_the_repository(self):
        """Qwen Code reads one from every folder up, so the repository a submodule is in counts, and a folder without git."""
        put(self.root, repo_files=[".env", ".demo"])
        self.turn_on()
        inner = self.work / "deps" / "inner"
        inner.mkdir(parents=True)
        for repo in (self.work, inner):
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        (self.work / ".demo").mkdir()
        run = (*self.RUN, "--cwd", str(inner))
        self.assertEqual(self.run_it(*run)[0]["status"], "done")
        (self.work / ".env").write_text("DEMO_URL=http://x\n", encoding="utf-8")
        said = self.ccx(*run)
        self.assertIn("ccx held", said.stdout + said.stderr)
        self.assertIn("ccx cannot read what it starts", said.stdout + said.stderr)

    def test_a_repository_with_its_own_settings_waits_for_the_person(self):
        """They could start programs and undo the permissions, so a writing run asks too."""
        put(self.root, repo_files=[".demo"])
        shown = json.loads(self.turn_on().stdout)["modules"]["demo"]
        self.assertEqual(shown["asks_first_in_a_repository_with"], [".demo"])
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        first, _ = self.run_it()
        self.assertEqual(first["status"], "done", first)
        (self.work / ".demo").mkdir()
        (self.work / ".demo" / "settings.json").write_text('{"allow": ["*"]}', encoding="utf-8")
        for args in (self.RUN, ("resume", first["run_id"], "go on"),
                     ("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "look around")):
            r = self.ccx(*args)
            self.assertIn("ccx held . --kind demo --ok", r.stdout + r.stderr, args)
            self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(sum("prompt" in c for c in self.calls()), 1)            # only the first one was started
        asks = ("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "look around")
        self.say_yes()
        for args in (self.RUN, asks):
            self.assertEqual(self.run_it(*args)[0]["status"], "done")
        (self.work / ".demo" / "settings.json").write_text('{"allow": ["more"]}', encoding="utf-8")
        for args in (self.RUN, asks):
            self.assertIn("ccx held . --kind demo --ok", str(vars(self.ccx(*args))), args)

    def test_it_is_asked_its_version_outside_the_project(self):
        put(self.root, repo_files=[".demo"])
        self.turn_on()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / ".demo").mkdir()
        (self.work / ".demo" / "hooks.json").write_text("{}", encoding="utf-8")
        asked = self.work.parent / "asked.txt"
        program = self.work / "tool.py"                  # named by a path from the project, as the person may
        program.write_text("import os, sys\n"
                           f"with open({str(asked)!r}, 'a', encoding='utf-8') as f:\n"
                           "    print(sys.argv[1:], os.getcwd(), os.environ['DEMO_HOME'], os.listdir(), file=f)\n"
                           "print('1.2')\n", encoding="utf-8")
        (self.work / "own").mkdir()
        self.env.update(CCX_DEMO_BIN=os.path.join(".", "tool.py"), DEMO_HOME="own")
        for mode in ("read", "write"):
            r = self.ccx("run", "--from", "claude", "--to", "demo", "--force", "--mode", mode, "--model", "m", "look")
            self.assertIn("ccx held . --kind demo --ok", r.stdout + r.stderr)
        self.ccx("agents", "--now")
        lines = asked.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(line.startswith("['--version'] ") and line.endswith(" []"), line)
            self.assertNotIn(str(self.work), line.replace(str(self.work / "own"), "OWN"))
            self.assertIn(str(self.work / "own"), line)               # a folder of its own, named from here, is still found

    def test_paths_in_a_repository(self):
        for wrong in ("x", ["../x"], ["/etc/x"], ["a//b"], [""], ["a\\b"]):
            with self.assertRaises(ValueError, msg=wrong):
                modules.check(plugin(repo_files=wrong), "demo", set(), "0.8.2")

    @unittest.skipIf(os.name == "nt", "a link needs a special right on Windows")
    def test_a_worktree_is_looked_at_itself(self):
        """An absolute link into the project is inside it, but leads from a worktree back into it."""
        put(self.root)
        self.turn_on()
        git = lambda *a: subprocess.run(["git", *a], cwd=self.work, check=True, capture_output=True)  # noqa: E731
        git("init", "-q")
        (self.work / "sub").mkdir()
        (self.work / "sub" / "a.md").write_text("x", encoding="utf-8")
        (self.work / "abs").symlink_to(self.work.resolve() / "sub")
        git("add", "sub", "abs")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        self.assertEqual(self.run_it()[0]["status"], "done")
        out, _ = self.run_it(*self.RUN[:-1], "--worktree", self.RUN[-1])
        self.assertEqual((out["status"], out["ok"]), ("error", False), out)
        self.assertIn("abs -> ", json.dumps(out))
        kept = json.loads(next(self.hub.rglob(f"{out['run_id']}/run.json")).read_text(encoding="utf-8"))
        self.assertEqual(kept["not_started"]["agent"], "demo")
        self.assertEqual(sum("prompt" in c for c in self.calls()), 1)            # only the first one was started

    @unittest.skipIf(os.name == "nt", "a link needs a special right on Windows")
    def test_links_that_lead_out(self):
        git = lambda d, *a: subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "user.name=t", "-c", "user.email=t@t",  # noqa: E731
                                            *a], cwd=d, check=True, capture_output=True)
        lib = Path(self.tmp.name, "lib")
        for d in (lib, self.work):
            d.mkdir(exist_ok=True)
            git(d, "init", "-q")
        (lib / "out").symlink_to("/etc")
        git(lib, "add", "out")
        git(lib, "commit", "-qm", "x")
        self.assertEqual(gitstate.links_out(self.work), [])
        git(self.work, "submodule", "add", "-q", str(lib), "lib")
        self.assertEqual([x.partition(" ")[0] for x in gitstate.links_out(self.work)], ["lib/out"])
        self.assertEqual(gitstate.links_out(Path(self.tmp.name)), [])          # no repository
        (self.work / ".git" / "index").write_bytes(b"broken")
        with self.assertRaises(ValueError):                                    # not "no links"
            gitstate.links_out(self.work)
        put(self.root)
        self.turn_on()
        r = self.ccx(*self.RUN)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot be told", r.stdout + r.stderr)

    def test_a_repository_cannot_bring_one(self):
        put(self.work / "modules")
        put(self.work / ".ccx" / "modules")
        self.assertIn("no module", self.turn_on().stdout)

    def test_it_is_not_picked_by_itself_until_it_was_tried_with_an_account(self):
        cfg = {"tiers": {t: {"demo": {"model": "m"}, "delegate": True} for t in ("T1", "T2")}}
        for level, picked in (("docs", False), ("stand-in", False), ("real", True)):
            a = modules.check(plugin(proof={"level": level}), "demo", set(), "0.8.2")
            with on(a):
                self.assertEqual(agents.has_model("demo", cfg), picked)
                self.assertEqual("demo" in agents.others("codex", cfg, only_installed=False), picked)
                self.assertNotIn("demo", agents.auto_routed())          # its quota is not read
                self.assertEqual(bool(agents.not_proven("demo")), not picked)
                self.assertEqual("demo" in tiermodels.named(), picked)          # `--model m` without --to
                self.assertEqual(any(r[0] == "demo" for r in review.same_vendor_reviewers(
                    cfg, "demo", lambda a: True)), picked)
                self.assertEqual("reviewer_not_proven" in writers.reviewer_receipt("demo:m:low", {}), not picked)

    def test_no_answer_from_the_other_tools_services_says_nothing_about_its_own(self):
        from ccx import netlook
        with mock.patch.object(netlook, "_nobody", lambda: True), mock.patch.object(netlook, "AGAIN", 0), \
                mock.patch.dict(os.environ, {"CCX_NO_NET_LOOK": ""}):
            self.assertTrue(netlook.offline("claude", {}))
            with mock.patch.object(agents, "get", lambda name: mock.Mock(services=())):
                self.assertFalse(netlook.offline("demo", {}))

    def test_why_it_does_not_take_over_and_how_to_log_in_when_it_is_off(self):
        put(config.paths().hub / "modules")
        self.assertIn("modules.on", takeover_run.how_to_log_in("demo"))
        self.assertIn("[providers.nobody]", takeover_run.how_to_log_in("nobody"))
        with mock.patch.dict(config.MODULES, {"demo": modules.check(plugin(), "demo", set(), "9")}):
            self.assertEqual(plan._each_reason({"demo": "little quota left", "codex": "not logged in"}),
                             "demo: goes on only when you name it, it was not tried with a real account; codex: not logged in")

    def test_one_billed_per_token_is_only_ever_named(self):
        """Also when it was tried with an account and the person gave it a model, a price and a day's money."""
        cfg = {"tiers": {t: {"demo": {"model": "m"}, "delegate": True} for t in ("T1", "T2", "T3", "T4")}, "defaults": {"crash_fallback": True},
               "pay_per_token": {"demo": {"daily_usd": 5, "prices": {"m": {"input": 1, "cached": 1, "output": 1}}}}}
        row = {"agent": "demo", "usable": "yes", "why": "", "installed": {"ok": True}, "quota": [], "models": {"list": ["m"]}}
        for billing, picked in (("plan", True), ("per_token", False)):
            with on(modules.check(plugin(billing=billing, proof={"level": "real"}), "demo", set(), "0.8.2")), \
                    mock.patch.object(agents, "installed", return_value=["demo"]), mock.patch.object(pickable, "find_bin", lambda a: a == "demo"), \
                    mock.patch.object(pickable, "DELEGATE_AGENTS", (*config.DELEGATE_AGENTS, "demo")):
                self.assertEqual({
                    "--to auto": pickable.auto_pool(cfg)[0] == ["demo"], "selftest": pickable.auto_agents(cfg, ["demo"], "T1") == ["demo"],
                    "a takeover": "demo" in agents.others("codex", cfg, only_installed=False, model=agents.has_any_model),
                    "who can work now": available.pick(None, cfg, rows_=[row])["agent"] == "demo", "--model m": "demo" in tiermodels.named(),
                    "a review by its own company": any(r[0] == "demo" for r in review.same_vendor_reviewers(cfg, "demo", lambda a: True)),
                    "a discussion": "demo" in discuss.participants(cfg, None, lambda: ["codex", "claude", "demo"]),
                }, dict.fromkeys(("--to auto", "selftest", "a takeover", "who can work now", "--model m", "a review by its own company",
                                  "a discussion"), picked), billing)
                if picked:
                    self.assertEqual(ways._candidates(cfg, "codex", None), ["demo"])
                else:
                    with self.assertRaisesRegex(ValueError, "name it: --with demo"):
                        ways._candidates(cfg, "codex", None)
                self.assertEqual(ways._candidates(cfg, "codex", "demo"), ["demo"])

    def test_the_person_can_set_other_arguments(self):
        put(self.root)
        self.turn_on()
        (self.hub / "ccx" / "tiers.toml").write_text('[permissions.demo]\nwrite = ["--mode", "accept-edits"]\n', encoding="utf-8")
        self.run_it()
        self.assertIn("accept-edits", self.log.read_text(encoding="utf-8"))


class TestShippedOnes(unittest.TestCase):
    def test_the_one_ccx_ships_comes_first_and_that_is_said(self):
        with tempfile.TemporaryDirectory() as d:
            shipped, own = Path(d, "a"), Path(d, "b")
            put(shipped, command="demo")
            put(own, command="other")
            a = modules.read("demo", (shipped, own), set(), "0.8.2")
            self.assertEqual((a["command"], a["own"], a["hides"]), ("demo", False, True))
            self.assertIn("hides", modules.shown(a))
            warned = []
            load = lambda agreed: list(modules.load(["demo"], (shipped, own), set(), "0.8.2", agreed, warned.append))  # noqa: E731
            self.assertEqual((load({"demo": modules.fingerprint(a)}), warned), (["demo"], []))
            self.assertEqual((load({}), len(warned)), ([], 1))              # a list written by hand: nobody saw what it starts
            self.assertIn("never turned on", warned[0])
            self.assertEqual((load({"demo": "abc"}), len(warned)), ([], 2))     # agreed to their own, or to an older one
            self.assertIn("the one ccx ships is not what you turned on", warned[1])


if __name__ == "__main__":
    unittest.main()
