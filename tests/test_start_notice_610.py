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
        self.assertEqual(self.start(agy.CID), "")                          # that conversation itself: nothing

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

    def test_a_damaged_file_is_left_alone(self):
        self.hooks().parent.mkdir(parents=True, exist_ok=True)
        self.hooks().write_text("{ not json", encoding="utf-8")
        self.ccx("config", "set", "hooks.antigravity_start", "true")
        self.assertIn("not valid JSON", self.sync())
        self.assertEqual(self.hooks().read_text(encoding="utf-8"), "{ not json")


def test_the_windows_command_keeps_its_quotes_through_cmd():
    from ccx import sync
    cmd = sync.agy_hook_command("mem", "delta", "--as", "antigravity", windows=True)
    inner = sync.ccx_command("mem", "delta", "--as", "antigravity")
    assert cmd == (f'"{inner}"' if inner.startswith('"') else inner)
    assert sync.agy_hook_command("x", windows=False) == sync.ccx_command("x")
