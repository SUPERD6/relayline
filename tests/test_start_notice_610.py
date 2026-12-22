"""#610: Antigravity's SessionStart hook (`ccx mem delta --as antigravity`) shows only the takeover notice and a
handoff to it, as `injectSteps` JSON, and nothing at all with nothing to take over. Synthetic records, isolated
homes and hub; no real CLI is started and no real hooks.json is touched."""
import json

from test_takeover import Base as ClaudeCodexBase, claude_lines, TOOL, QUOTA_CLAUDE, CSID
import test_takeover_antigravity as agy

STOPPED_CLAUDE = "claude's session in this folder stopped mid-task"


class Base(ClaudeCodexBase, agy.Base):
    def start(self, cid="conv-0001", cwd=None, **extra):
        hook = {"conversationId": cid, "hookEventName": "SessionStart", "cwd": cwd or self.cwd,
                "workspacePaths": [cwd or self.cwd], "transcriptPath": "x", **extra}
        r = self.ccx("mem", "delta", "--as", "antigravity", stdin=json.dumps(hook))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def told(self, out):
        """The text Antigravity is given, from its hook output."""
        steps = json.loads(out)["injectSteps"]
        self.assertEqual(len(steps), 1)
        return steps[0]["systemMessage"]["systemMessage"]


class TestStartHook(Base):
    def test_nothing_to_take_over_prints_nothing_at_all(self):
        self.assertEqual(self.start(), "")

    def test_a_claude_stop_is_told_once_as_inject_steps(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        text = self.told(self.start())
        self.assertIn(STOPPED_CLAUDE, text)
        self.assertIn(f"--from-transcript claude --session {CSID} --to antigravity --print", text)
        self.assertEqual(self.start("conv-0002"), "")                      # the same stop: once

    def test_a_conversation_seen_before_counts_as_resumed(self):
        self.assertEqual(self.start("conv-0001"), "")                      # seen, nothing to say then
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        self.assertEqual(self.start("conv-0001"), "")                      # resumed: not told
        self.assertIn(STOPPED_CLAUDE, self.told(self.start("conv-0002")))  # a new one is

    def test_its_own_earlier_conversation_stopped_mid_task(self):
        self.conversation(agy.user(agy.ASK), agy.step(agy.EDIT), agy.result(), age=20 * 60)
        text = self.told(self.start("conv-0002"))
        self.assertIn("an earlier antigravity conversation in this folder", text)
        self.assertIn(agy.ASK, text)

    def test_that_conversation_itself_is_not_told_of_its_own_stop(self):
        self.conversation(agy.user(agy.ASK), agy.step(agy.EDIT), agy.result(), age=20 * 60)
        self.assertEqual(self.start(agy.CID), "")                          # first start of that id, nothing else

    def test_a_handoff_to_antigravity_or_any_is_shown_whole_once(self):
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        for to, note in (("antigravity", "parser half done; run the tests next"), ("any", "docs left to write")):
            r = self.ccx("handoff", "--by", "claude", "--to", to, note)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn(note, self.told(self.start(f"conv-{to}")))
            self.assertEqual(self.start(f"conv-{to}-2"), "")                # shown: not again

    def test_a_handoff_to_another_tool_is_one_line_and_stays_unread_for_it(self):
        self.assertEqual(self.ccx("project", "init").returncode, 0)
        body = "parser half done; run the tests next\n\n" + "a long plan line\n" * 40
        self.assertEqual(self.ccx("handoff", "--by", "claude", "--to", "codex", body).returncode, 0)
        text = self.told(self.start())
        self.assertEqual(text.count("\n"), 0, text)
        self.assertIn("handoff(s) to codex not shown to them", text)
        self.assertNotIn("a long plan line", text)
        self.assertEqual(self.start("conv-0002"), "")                      # once for Antigravity
        out = self.ccx("mem", "delta", "--as", "codex").stdout
        self.assertIn("parser half done", out)                             # codex still gets it whole

    def test_peek_marks_nothing(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        hook = {"conversationId": "conv-0001", "cwd": self.cwd}
        r = self.ccx("mem", "delta", "--as", "antigravity", "--peek", stdin=json.dumps(hook))
        self.assertIn(STOPPED_CLAUDE, self.told(r.stdout))
        self.assertIn(STOPPED_CLAUDE, self.told(self.start("conv-0001")))  # neither the stop nor the id was kept

    def test_a_unc_file_uri_keeps_its_server(self):
        from ccx.start_notice import _path
        self.assertEqual(_path("file://server/share/proj"), "//server/share/proj")
        self.assertEqual(_path("file://wsl%24/Ubuntu/x"), "//wsl$/Ubuntu/x")

    def test_a_file_uri_folder_is_read_as_a_path(self):
        from pathlib import Path
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        uri = Path(self.cwd).resolve().as_uri()
        hook = {"conversationId": "conv-0001", "workspacePaths": [uri]}
        r = self.ccx("mem", "delta", "--as", "antigravity", stdin=json.dumps(hook))
        self.assertIn(STOPPED_CLAUDE, self.told(r.stdout))

    def test_no_conversation_id_or_bad_input_prints_nothing(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        for stdin in ("", "not json", "[]", json.dumps({"cwd": self.cwd})):
            r = self.ccx("mem", "delta", "--as", "antigravity", stdin=stdin)
            self.assertEqual((r.returncode, r.stdout), (0, ""), stdin)

    def test_switched_off_with_the_takeover_switch(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        self.assertEqual(self.ccx("config", "set", "hooks.takeover", "false").returncode, 0)
        self.assertEqual(self.start(), "")

    def test_a_sub_agent_is_told_nothing(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        hook = {"conversationId": "conv-0001", "cwd": self.cwd}
        r = self.ccx("mem", "delta", "--as", "antigravity", stdin=json.dumps(hook), env={"CCX_ROLE": "subagent"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class TestGoalThroughAntigravity(Base):
    """#1694 across tools with #1220's reader: a "continue" session finds its goal in Antigravity, and back."""
    NEW = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

    def handoff(self, agent, sid):
        r = self.ccx("handoff", "--from-transcript", agent, "--session", sid, "--to", "any", "--print")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.split("## Plan", 1)[0]

    def test_claude_continuing_antigravity_gets_its_goal(self):
        self.conversation(agy.user(agy.ASK), agy.step(agy.EDIT), agy.result(), age=20 * 60)
        self.assertIn("antigravity's session", self.delta("claude", hook={"source": "startup", "session_id": self.NEW}))
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="继续"), age=60, sid=self.NEW)
        goal = self.handoff("claude", self.NEW)
        self.assertIn(f"## Goal (from antigravity session {agy.CID}, which this session continued)", goal)
        self.assertIn(agy.ASK, goal)

    def test_antigravity_continuing_claude_gets_its_goal(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        self.assertIn(STOPPED_CLAUDE, self.told(self.start(agy.CID)))
        self.conversation(agy.user("接着做"), agy.step(agy.EDIT), agy.result(), age=60)
        goal = self.handoff("antigravity", agy.CID)
        self.assertIn(f"## Goal (from claude session {CSID}, which this session continued)", goal)
        self.assertIn("fix the parser", goal)


class TestInstall(Base):
    def hooks(self):
        return self.agy / "config" / "hooks.json"

    def sync(self):
        r = self.ccx("sync", "--only", "hooks", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_off_by_default_nothing_is_written(self):
        self.sync()
        self.assertFalse(self.hooks().exists())

    def test_on_adds_only_its_own_group_and_off_takes_it_out(self):
        self.hooks().parent.mkdir(parents=True, exist_ok=True)
        theirs = {"personal": {"enabled": True, "PreToolUse": [{"type": "command", "command": "x"}]}}
        self.hooks().write_text(json.dumps(theirs), encoding="utf-8")
        self.assertEqual(self.ccx("config", "set", "hooks.antigravity_start", "true").returncode, 0)
        self.assertIn("ccx-takeover", self.sync())
        d = json.loads(self.hooks().read_text(encoding="utf-8"))
        self.assertEqual(d["personal"], theirs["personal"])
        group = d["ccx-takeover"]
        self.assertTrue(group["enabled"])
        self.assertIn("mem", group["SessionStart"][0]["command"])
        self.assertIn("--as", group["SessionStart"][0]["command"])
        self.assertNotIn("ccx-takeover", self.sync())                      # already there: nothing to do
        self.assertEqual(self.ccx("config", "set", "hooks.antigravity_start", "false").returncode, 0)
        self.sync()
        self.assertEqual(json.loads(self.hooks().read_text(encoding="utf-8")), theirs)

    def test_uninstall_takes_its_group_out(self):
        self.hooks().parent.mkdir(parents=True, exist_ok=True)
        theirs = {"personal": {"enabled": True, "PreToolUse": [{"type": "command", "command": "x"}]}}
        self.hooks().write_text(json.dumps(theirs), encoding="utf-8")
        self.ccx("config", "set", "hooks.antigravity_start", "true")
        self.sync()
        self.assertIn("ccx-takeover", json.loads(self.hooks().read_text(encoding="utf-8")))
        r = self.ccx("uninstall", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(self.hooks().read_text(encoding="utf-8")), theirs)

    def test_off_and_a_damaged_file_says_nothing(self):
        self.hooks().parent.mkdir(parents=True, exist_ok=True)
        self.hooks().write_text("{ not json", encoding="utf-8")
        self.assertNotIn("Antigravity start hook", self.sync())
        self.assertEqual(self.hooks().read_text(encoding="utf-8"), "{ not json")

    def test_a_damaged_file_is_left_alone(self):
        self.hooks().parent.mkdir(parents=True, exist_ok=True)
        self.hooks().write_text("{ not json", encoding="utf-8")
        self.ccx("config", "set", "hooks.antigravity_start", "true")
        self.assertIn("not valid JSON", self.sync())
        self.assertEqual(self.hooks().read_text(encoding="utf-8"), "{ not json")


def test_the_windows_command_does_not_start_with_a_quote():
    """cmd.exe strips the first and last quote of a line that starts with one (`/c` and `/s /c` alike); `call `
    in front keeps every quote of the command as written."""
    from ccx import sync
    cmd = sync.agy_hook_command("mem", "delta", "--as", "antigravity", windows=True)
    assert cmd.startswith("call ") and not cmd.startswith('call ""')
    assert cmd.removeprefix("call ") == sync.ccx_command("mem", "delta", "--as", "antigravity")
    assert cmd.endswith(" mem delta --as antigravity")
    assert sync.agy_hook_command("x", windows=False) == sync.ccx_command("x")


def test_cmd_passes_every_argument_through_with_call(tmp_path):
    """Windows only: both ways cmd.exe may be given the line keep a quoted path and a spaced argument (#613)."""
    import os
    import subprocess
    import sys
    import pytest
    if os.name != "nt":
        pytest.skip("cmd.exe")
    echo = tmp_path / "a dir" / "echo args.py"
    echo.parent.mkdir()
    echo.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    line = f'call "{sys.executable}" "{echo}" mem "a b" --as antigravity'
    for argv in (f"cmd /d /c {line}", f'cmd /d /s /c "{line}"'):        # a string: no list2cmdline re-quoting
        r = subprocess.run(argv, capture_output=True, text=True)
        assert json.loads(r.stdout) == ["mem", "a b", "--as", "antigravity"], (argv, r.stdout, r.stderr)
