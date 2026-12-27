"""A Codex sub-agent starts without the MCP servers of the person's ~/.codex/config.toml unless asked (--mcp or
[codex_subagent] mcp = true), as a Claude one already does. Only the servers that config defines are named: an
override for one no loaded config defines stops Codex ("invalid transport", codex-cli 0.177.3)."""
import json
import os
from pathlib import Path
from unittest import mock

from test_adapters import AdapterEnv

from ccx.agents import codex as cx

CONFIG = """model = "m"

[mcp_servers.node_repl]
command = "node"

[mcp_servers.research-literature]
command = "python"

[mcp_servers."odd.name"]
command = "x"

[mcp_servers.already_off]
command = "y"
enabled = false
"""


def _home(tmp_path, monkeypatch, text=CONFIG):
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(home))
    monkeypatch.setenv("CCX_CODEX_BIN", str(Path(__file__).parent / "fakes" / "fake_codex.py"))
    monkeypatch.delenv("CCX_CODEX_ISOLATE", raising=False)


def _off(argv):
    return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-c" and argv[i + 1].startswith("mcp_servers.")]


def _run(tmp_path, **kw):
    return cx.codex_invocation(model="m", effort="low", perm=[], cwd=tmp_path, prompt="do x", run_dir=tmp_path, **kw)


def test_only_the_servers_the_config_starts_are_turned_off(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    assert cx.user_mcp_servers() == ["node_repl", "research-literature"]       # "odd.name" stays on: not a plain name
    inv = _run(tmp_path, mcp=False)
    assert _off(inv.argv) == ["mcp_servers.node_repl.enabled=false", "mcp_servers.research-literature.enabled=false"]
    assert "(node_repl, research-literature)" in inv.stdin and "open_questions" in inv.stdin
    assert "--mcp" in inv.stdin and inv.stdin.endswith("do x")


def test_mcp_on_lean_and_isolate_leave_argv_and_prompt_as_before(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    before = _run(tmp_path)                                  # mcp=True: the default of the function
    assert _off(before.argv) == [] and "[ccx note: tools]" not in before.stdin
    lean = _run(tmp_path, mcp=False, lean=True)              # --ignore-user-config: those servers are not loaded
    assert _off(lean.argv) == [] and "[ccx note: tools]" not in lean.stdin
    monkeypatch.setenv("CCX_CODEX_ISOLATE", "1")
    iso = _run(tmp_path, mcp=False)
    assert _off(iso.argv) == [] and "[ccx note: tools]" not in iso.stdin
    monkeypatch.delenv("CCX_CODEX_ISOLATE")
    own = cx.codex_invocation(model="m", effort="low", perm=["--ignore-user-config"], cwd=tmp_path, prompt="do x",
                              run_dir=tmp_path, mcp=False)              # [permissions] / [providers] args of its own
    assert _off(own.argv) == [] and "[ccx note: tools]" not in own.stdin


def test_a_resumed_run_keeps_them_off_without_saying_it_again(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch)
    again = _run(tmp_path, mcp=False, resume_id="s1")
    assert len(_off(again.argv)) == 2 and "[ccx note: tools]" not in again.stdin


def test_no_config_or_no_servers_changes_nothing(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, 'model = "m"\n')
    inv = _run(tmp_path, mcp=False)
    assert _off(inv.argv) == [] and "[ccx note: tools]" not in inv.stdin
    _home(tmp_path, monkeypatch, "not = [toml")
    assert cx.user_mcp_servers() == []
    monkeypatch.setenv("CODEX_HOME", "relative-home")                # the child would read it from another folder
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "sqlite"))
    assert cx.user_mcp_servers() == []
    _home(tmp_path, monkeypatch, "\ufeff" + CONFIG)                 # a BOM, as Notepad writes it
    assert cx.user_mcp_servers() == ["node_repl", "research-literature"]


class TestDelegatedCodexRun(AdapterEnv):
    def setUp(self):
        super().setUp()
        home = Path(self.env.get("CODEX_HOME") or os.environ["CODEX_HOME"])
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.env["CODEX_HOME"] = str(home)
        self.env["CODEX_SQLITE_HOME"] = str(home)

    def test_off_by_default_on_with_mcp(self):
        first = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "review x")
        c = self.calls()[-1]
        self.assertEqual(len(_off(c["argv"])), 2)
        self.assertIn("[ccx note: tools]", c["prompt"])
        self.assertEqual(first.get("mcp_off"), ["node_repl", "research-literature"])   # ccx says it, not the sub-agent
        self.assertIn("started without MCP servers: node_repl, research-literature",
                      self.ccx("show", first["run_id"]).stdout)
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "--mcp",
                     "look up the papers this cites")
        c = self.calls()[-1]
        self.assertEqual(_off(c["argv"]), [])
        self.assertNotIn("[ccx note: tools]", c["prompt"])
        self.assertNotIn("mcp_off", out)
        self.j("resume", out["run_id"], "and the fourth one")             # the session keeps its MCP tools
        self.assertEqual(_off(self.calls()[-1]["argv"]), [])
        lead = {"CCX_LEAD_SESSION": "lead-1"}                           # a new task that continues that session too
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "--mcp",
               "look it up", env=lead)
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "and a new task", env=lead)
        c = self.calls()[-1]
        self.assertIn("resume", c["argv"])
        self.assertEqual(_off(c["argv"]), [])

    def test_a_later_attempt_without_them_takes_the_line_away(self):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "review x",
                     env={"FAKE_STATUS_CODEX": "quota"})                 # Codex out of quota: Claude takes it on
        self.assertEqual(len(_off(self.calls()[0]["argv"])), 2)           # the Codex attempt went without them
        self.assertNotEqual(out.get("agent"), "codex")
        self.assertNotIn("mcp_off", out)
        self.assertNotIn("started without MCP servers", self.ccx("show", out["run_id"]).stdout)

    def test_a_named_server_it_went_without_brings_them_back_once(self):
        ask = {"FAKE_STATUS_CODEX": "blocked_then_done", "FAKE_QUESTION": "I need Research-Literature to look them up"}
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "check the cites",
                     env=ask)
        first, second = self.calls()[-2:]
        self.assertEqual(len(_off(first["argv"])), 2)
        self.assertIn("resume", second["argv"])                          # the same session goes on, servers on
        self.assertEqual(_off(second["argv"]), [])
        self.assertIn("You said you need research-literature", second["prompt"])
        self.assertEqual(out.get("status"), "done")
        self.assertEqual(out["mcp_retry"]["servers"], ["research-literature"])
        self.assertEqual(out["mcp_retry"]["off"], ["node_repl", "research-literature"])
        self.assertNotIn("mcp_off", out)
        self.assertNotIn("escalated", out)                                # the same rung, not a climb
        self.assertIn("started without MCP servers: node_repl, research-literature; went on with them on after the "
                      "sub-agent asked for: research-literature", self.ccx("show", out["run_id"]).stdout)
        self.j("resume", out["run_id"], "and the next one")              # the session keeps them: not off, not asked
        self.assertEqual(_off(self.calls()[-1]["argv"]), [])

    def test_the_go_on_of_a_write_run_keeps_it_in_its_folder(self):
        # write_reach (batch 20): the go-on turns the servers on, not the network or other folders. Codex starts its MCP
        # servers itself, outside the sandbox of the sub-agent's commands: with network_access=false a stdio server
        # started, reached 127.0.0.1 and was offered to the model (codex-cli 0.177.3, a stand-in model, Windows,
        # 2026-12-24; a host outside the machine not tried)
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "write", "fix the cites",
               env={"FAKE_STATUS_CODEX": "blocked_then_done", "FAKE_QUESTION": "need node_repl"})
        first, second = self.calls()[-2:]
        self.assertEqual(len(_off(first["argv"])), 2)
        self.assertEqual(_off(second["argv"]), [])
        for c in (first, second):
            self.assertIn("sandbox_workspace_write.network_access=false", c["argv"])
            self.assertIn("sandbox_workspace_write.writable_roots=[]", c["argv"])

    def test_the_next_leg_of_a_job_goes_by_its_own_mcp(self):
        one = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--mcp", "look it up")
        self.assertEqual(_off(self.calls()[-1]["argv"]), [])
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--after", one["run_id"],
               "now the next part")
        c = self.calls()[-1]
        self.assertNotIn("resume", c["argv"])                              # a conversation of its own
        self.assertEqual(len(_off(c["argv"])), 2)                          # no --mcp here: they are off

    def test_a_step_handed_over_after_quota_keeps_its_mcp(self):
        import subprocess
        import sys
        from test_delegate_v02 import CHECKPOINT
        tid = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "job", "--step", "part a"],
                             cwd=self.work, capture_output=True, text=True, env=self.env).stdout.strip()
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--no-fallback", "--mcp", "--task", tid,
               "--step", "1", "part a", env={"FAKE_STATUS": "quota"}, code=2)
        out = self.j("task", "resume", tid)
        self.assertEqual(out["handoff"], "codex -> claude (quota)")
        self.assertTrue(self.rec(out["run_id"])["mcp_asked"])            # the step had --mcp: so does its next leg

    def test_the_asked_attempt_is_not_the_models_failure(self):
        from ccx import learn, ways
        self.assertIn("mcp", learn.NOT_ABILITY)
        self.assertIn("mcp", ways.NOT_THE_AGENTS)
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "check x",
                     env={"FAKE_STATUS_CODEX": "blocked_then_done", "FAKE_QUESTION": "need node_repl"})
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual([a.get("kind") for a in rec["attempts"]][0], "mcp")
        self.assertEqual(rec["mcp_asked"], "codex")                       # and a Claude that goes on is not given its own
        self.assertTrue(rec["mcp_retry"]["started"])
        n = len(self.calls())
        again = self.j("resume", out["run_id"], "and y")
        self.assertEqual(self.rec(again["run_id"])["mcp_asked"], "codex")
        self.assertNotIn("mcp_off", self.rec(again["run_id"]))

    def test_the_run_ends_before_it_goes_on_with_them(self):
        from ccx import leadview, readmcp
        rec = {"attempts": [{"agent": "codex"}], "mcp_off": ["papers"]}
        last = {"mcp_off": ["papers"], "attempts": [{"agent": "codex", "kind": "ok"}]}         # it may not be called again now
        self.assertEqual(readmcp.go_on(last, {"open_questions": ["I need papers"]}, "blocked", False, "codex:m:low", True), [])
        self.assertEqual((last["mcp_asked"], last["mcp_retry"]["started"], last["attempts"][0]["kind"]), ("codex", False, "mcp"))        # who goes on later has them
        self.assertEqual(readmcp.go_on(rec, {"open_questions": ["I need papers"]}, "blocked", False, "codex:m:low"), ["papers"])
        went, other = json.loads(json.dumps([rec, rec]))
        with mock.patch.dict(os.environ, {"CODEX_HOME": "x", "CODEX_SQLITE_HOME": "x"}):
            # other: a provider whose own config has none of them
            for r, extra in ((went, {}), (other, {"CODEX_HOME": "its own", "CODEX_SQLITE_HOME": "its own"})):
                cx.launch_kw(None, {}, extra, {"codex_memories": True, "clean": True}, r)
        self.assertEqual([readmcp.own(x) for x in ("codex", True, False, None)], [None, True, False, None])
        for r in (rec, went, other):
            readmcp.not_gone_on(r)
        for r in (rec, other):
            self.assertIn("asked for: papers, but did not go on with them", "; ".join(leadview.receipt_notes(r)))
        self.assertIn("; went on with them on after the sub-agent asked for: papers", "; ".join(leadview.receipt_notes(went)))

    def test_only_once_and_only_for_a_server_it_went_without(self):
        n = len(self.calls())
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "review x",
                     env={"FAKE_STATUS_CODEX": "blocked", "FAKE_QUESTION": "need node_repl"})
        asked = [c for c in self.calls()[n:] if "You said you need" in c["prompt"]]
        self.assertEqual(len(asked), 1)                                   # still blocked after it: not a second time
        self.assertEqual(out["mcp_retry"]["servers"], ["node_repl"])
        n = len(self.calls())
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "review y",
                     env={"FAKE_STATUS_CODEX": "blocked", "FAKE_QUESTION": "need node_replay or a browser"})
        self.assertFalse([c for c in self.calls()[n:] if "You said you need" in c["prompt"]])
        self.assertNotIn("mcp_retry", out)

    def test_one_that_ended_early_takes_its_own_way(self):
        n = len(self.calls())
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--no-fallback", "review z",
                     env={"FAKE_STATUS_CODEX": "blocked_then_auth", "FAKE_QUESTION": "need node_repl"}, code=2)
        self.assertFalse([c for c in self.calls()[n:] if "You said you need" in c["prompt"]])
        self.assertNotIn("mcp_retry", out)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["attempts"][0].get("kind"), "auth")

    def test_a_child_with_another_home_gets_no_override(self):
        home = self.hub / "user"                     # ccx would read <home>/.codex, the child <agent home>/.codex
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "config.toml").write_text(CONFIG, encoding="utf-8")
        own = {"CODEX_HOME": "", "CODEX_SQLITE_HOME": str(home / ".codex"), "HOME": str(home), "USERPROFILE": str(home)}
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "review x", env=own)
        self.assertEqual(len(_off(self.calls()[-1]["argv"])), 2)              # the same home: turned off
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "review y",
               env={**own, "CCX_AGENT_HOME": str(self.hub / "agent-home")})
        self.assertEqual(_off(self.calls()[-1]["argv"]), [])                  # another one: nothing named

    def test_config_true_keeps_them(self):
        cfg = self.hub / "ccx" / "tiers.toml"
        text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(text + "\n[codex_subagent]\nmcp = true\n", encoding="utf-8")
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "review x")
        self.assertEqual(_off(self.calls()[-1]["argv"]), [])
        cfg.write_text(text + '\n[codex_subagent]\nmcp = "false"\n', encoding="utf-8")   # a string is not a yes
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--new", "review y")
        self.assertEqual(len(_off(self.calls()[-1]["argv"])), 2)
