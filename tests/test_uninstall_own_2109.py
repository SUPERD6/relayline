"""#2109: `ccx uninstall` takes back what `ccx sync` made (skill links, MCP servers, the look of a settings file) and
nothing else. Fake CLIs that keep their servers in the files the real ones do."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
from unittest import mock

from test_ccx import Env

from ccx.commands import install
from ccx.config import Paths
from ccx.sync import sync_all

SKILL = "---\nname: mine\ndescription: x\n---\n"
CONFIG = b'# my notes\r\nmodel = "x"\r\n\r\n[mcp_servers.docs]\r\ncommand = "node"\r\nargs = ["docs.mjs"]\r\n# the end\r\n'
SETTINGS = b'{"language":"zh","hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo mine"}]}]}}'


class TestUninstallOwn(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.config, self.settings = self.home_codex / "config.toml", self.home_claude / "settings.json"
        self.rules, self.servers = self.home_claude / "CLAUDE.md", self.home_claude / ".claude.json"
        self.link = self.home_claude / "skills" / "mine"
        self.config.write_bytes(CONFIG)
        self.settings.write_bytes(SETTINGS)
        self.rules.write_bytes(b"# my rules, no line end")
        (self.home_codex / "skills" / "mine").mkdir(parents=True)
        (self.home_codex / "skills" / "mine" / "SKILL.md").write_text(SKILL, encoding="utf-8")

    def sync(self):
        return sync_all(self.p, apply=True, parts=["skills", "memory", "hooks", "mcp"])

    def uninstall(self, **env):
        r = self.ccx("uninstall", "--apply", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def claude_servers(self):
        return json.loads(self.servers.read_text(encoding="utf-8"))["mcpServers"]

    def test_everything_is_as_before_the_sync(self):
        self.sync()
        self.assertTrue(self.link.exists() and "docs" in self.claude_servers() and b"ccx" in self.settings.read_bytes())
        self.assertIn("claude mcp remove -s user docs", self.ccx("uninstall").stdout)
        self.assertTrue(self.link.exists() and "docs" in self.claude_servers())            # the dry run did nothing
        self.uninstall()
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual(self.claude_servers(), {})
        self.assertEqual(self.settings.read_bytes(), SETTINGS)
        self.assertEqual(self.config.read_bytes(), CONFIG)
        self.assertEqual(self.rules.read_bytes(), b"# my rules, no line end")
        self.assertTrue((self.home_codex / "skills" / "mine" / "SKILL.md").exists())
        self.assertIn("nothing to remove", self.uninstall())

    def test_a_server_from_the_registry_leaves_codex_too(self):
        self.p.mcp_registry.parent.mkdir(parents=True)
        self.p.mcp_registry.write_text(json.dumps({"servers": {"rea": {"command": "rea", "args": ["--x"]}}}), encoding="utf-8")
        self.sync()
        self.assertIn("mcp_servers.rea", self.config.read_text(encoding="utf-8"))
        self.uninstall()
        self.assertEqual(self.config.read_bytes(), CONFIG)
        self.assertEqual(self.claude_servers(), {})
        self.assertIn("rea", self.p.mcp_registry.read_text(encoding="utf-8"))              # the hub's data stays

    def test_what_the_person_changed_since_stays_and_is_named(self):
        self.sync()
        now = json.loads(self.servers.read_text(encoding="utf-8"))
        now["mcpServers"]["docs"]["env"] = {"TOKEN": "fake-secret"}
        self.servers.write_text(json.dumps(now), encoding="utf-8")
        other = self.work / "other"
        shutil.copytree(self.home_codex / "skills" / "mine", other)
        from ccx.sync import _link, _unlink
        _unlink(self.link)
        _link(other, self.link)
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["language"] = "en"
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        with open(self.rules, "ab") as f:
            f.write(b"one more rule\n")
        out = self.uninstall()
        self.assertEqual(self.claude_servers()["docs"]["env"], {"TOKEN": "fake-secret"})
        self.assertTrue((self.link / "SKILL.md").exists())
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), {**json.loads(SETTINGS), "language": "en"})
        self.assertIn(b"one more rule", self.rules.read_bytes())
        self.assertIn(str(self.link), out)
        self.assertRegex(out, r"WARN .*docs.*claude mcp remove -s user docs")
        self.assertNotIn("fake-secret", out)

    def test_what_was_there_before_the_sync_is_not_ccx_s(self):
        self.servers.write_text(json.dumps({"mcpServers": {"docs": {"command": "node", "args": ["docs.mjs"]}}}), encoding="utf-8")
        from ccx.sync import _link
        _link(self.home_codex / "skills" / "mine", self.link)
        self.sync()
        out = self.uninstall()
        self.assertTrue(self.link.exists() and "docs" in self.claude_servers())
        self.assertRegex(out, r"WARN .*no record")                                         # an older ccx may have made them
        self.assertIn(str(self.link), out)

    def test_a_link_of_the_person_s_to_a_skill_of_ccx_stays(self):
        from ccx.config import data_dir
        from ccx.sync import _link, _unlink
        ours = data_dir("skills") / "agent-delegate"
        _link(ours, self.link)
        self.sync()
        made = self.link.with_name("agent-delegate")
        self.assertTrue(made.exists())
        turned = self.link.with_name("task-split")                                         # made by the sync, led elsewhere since
        _unlink(turned)
        _link(ours, turned)
        self.p.skills.mkdir(parents=True, exist_ok=True)
        shared = self.p.skills / "in-the-hub"
        _link(ours, shared)
        out = self.uninstall()
        self.assertTrue(shared.exists())
        self.assertRegex(out, r"WARN .*in-the-hub")
        self.assertFalse(os.path.lexists(made))
        self.assertTrue(self.link.exists() and turned.exists())
        self.assertRegex(out, r"WARN .*no record.*" + self.link.name)
        self.assertRegex(out, r"WARN .*task-split was made by ccx and leads to")

    def test_a_link_nobody_noted_stays_also_with_the_skill_s_own_name(self):
        from ccx.config import data_dir
        from ccx.sync import _link
        skill = data_dir("skills") / "agent-delegate"
        same = self.home_codex / "skills" / "agent-delegate"
        _link(skill, same)                                                                 # named as ccx names its own
        self.sync()
        out = self.uninstall()
        self.assertTrue((same / "SKILL.md").exists())
        self.assertIn(str(same), out)
        self.assertFalse(os.path.lexists(self.home_claude / "skills" / "agent-delegate"))

    def test_the_folder_put_aside_comes_back_when_ccx_stands_elsewhere_by_now(self):
        from ccx.config import data_dir
        old = self.work / "old" / "skills"
        shutil.copytree(data_dir("skills"), old)
        own = self.p.skills / "agent-delegate"
        own.mkdir(parents=True)
        (own / "SKILL.md").write_text("mine", encoding="utf-8")
        from ccx.sync import _link
        unnoted = self.home_codex / "skills" / "task-split"
        _link(old / "task-split", unnoted)
        with mock.patch("ccx.commands.install.data_dir", lambda *a: old), contextlib.redirect_stdout(io.StringIO()):
            install._skills_install(self.p, True, apply=True)
        self.assertNotEqual((own / "SKILL.md").read_text(encoding="utf-8"), "mine")
        out = self.uninstall()
        self.assertEqual((own / "SKILL.md").read_text(encoding="utf-8"), "mine")
        self.assertRegex(out, "restore .*skill-backups")
        self.assertRegex(out, "no record.*" + re.escape(str(unnoted)))
        self.assertTrue(unnoted.exists())

    def test_a_link_an_older_ccx_made_elsewhere_stays_and_what_it_put_aside_is_named(self):
        from ccx.config import data_dir
        from ccx.sync import _link
        old = self.work / "old" / "ccx" / "_skills"                                        # as a pip install has them
        shutil.copytree(data_dir("skills"), old)
        aside = self.p.state / "skill-backups" / "task-split-20260101000000"
        aside.mkdir(parents=True)
        link, other = self.p.skills / "task-split", self.home_codex / "skills" / "agent-delegate"
        _link(old / "task-split", link)
        _link(old / "agent-delegate", other)
        out = self.uninstall()
        self.assertTrue(link.exists() and other.exists() and aside.is_dir())
        self.assertRegex(out, "no record.*" + re.escape(str(other)) + ".*" + re.escape(str(link)))
        self.assertRegex(out, "put aside for it is " + re.escape(str(aside)))

    def test_a_noted_link_that_leads_elsewhere_stays_and_what_was_put_aside_for_it_is_named(self):
        from ccx.sync import _link, _unlink
        own, link = self.p.skills / "agent-delegate", self.p.skills / "task-split"
        own.mkdir(parents=True)
        with contextlib.redirect_stdout(io.StringIO()):
            install._skills_install(self.p, True, apply=True)
        aside = next((self.p.state / "skill-backups").iterdir())
        for turned in (own, link):
            _unlink(turned)
            _link(self.home_codex / "skills" / "mine", turned)
        out = self.uninstall()
        self.assertTrue(own.exists() and link.exists() and aside.is_dir())
        self.assertRegex(out, "WARN .*agent-delegate was made by ccx.*left there. The folder .* put aside for it is " + re.escape(str(aside)))
        self.assertRegex(out, r"WARN .*task-split was made by ccx.*left there\n")

    def test_links_of_the_person_s_own_sync_are_not_called_unknown(self):
        from ccx.sync import _link
        layout = self.hub / "ccx" / "layout.toml"
        layout.parent.mkdir(parents=True, exist_ok=True)
        layout.write_text('[layout]\nexternal_sync = "tools/sync.py"\n', encoding="utf-8")
        self.assertTrue(Paths(self.hub).layout.get("external_sync"))
        mine = self.p.skills / "task-split"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text(SKILL, encoding="utf-8")
        _link(mine, self.home_claude / "skills" / "task-split")
        self.assertNotIn("no record", self.uninstall())

    def put_back(self, was):
        self.settings.write_bytes(was)
        self.sync()
        self.assertIn(b"ccx", self.settings.read_bytes())
        self.uninstall()
        self.assertEqual(self.settings.read_bytes(), was)

    def test_empty_hooks_are_put_back(self):
        self.put_back(b'{"language":"zh","hooks":{}}')

    def test_an_empty_list_of_hooks_is_put_back(self):
        self.put_back(b'{"hooks":{"SessionStart":[]},"language":"zh"}')

    def test_nothing_but_empty_hooks_is_put_back(self):
        self.put_back(b'{"hooks":{"UserPromptSubmit":[],"Stop":[]}}')

    def test_an_empty_file_is_put_back(self):
        self.put_back(b"")

    def test_a_record_that_cannot_be_read_takes_nothing_away(self):
        self.sync()
        (self.p.state / "sync-made.json").write_text("{", encoding="utf-8")
        out = self.uninstall()
        self.assertTrue(self.link.exists() and "docs" in self.claude_servers())
        self.assertIn("sync-made.json", out)

    def test_a_server_that_cannot_be_removed_is_named_and_the_rest_goes_on(self):
        self.sync()
        out = self.uninstall(FAKE_MCP_FAILS="1")
        self.assertRegex(out, r"WARN .*claude mcp remove -s user docs")
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual(self.settings.read_bytes(), SETTINGS)
        self.assertIn("docs", self.claude_servers())
        self.uninstall()                                                                   # still known: a second try takes it
        self.assertEqual(self.claude_servers(), {})

    def test_a_hook_of_the_person_s_in_ccx_s_group_stays(self):
        self.sync()
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        mine = {"type": "command", "command": "echo good morning"}
        data["hooks"]["SessionStart"][0]["hooks"].append(mine)
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.uninstall()
        left = json.loads(self.settings.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual([h for g in left["SessionStart"] for h in g["hooks"]], [mine])
        self.assertNotIn("UserPromptSubmit", left)

    def test_a_program_that_is_gone_does_not_stop_the_rest(self):
        self.sync()
        out = self.uninstall(CCX_CLAUDE_BIN="none")
        self.assertRegex(out, r"WARN .*claude mcp remove -s user docs")
        self.assertEqual(self.settings.read_bytes(), SETTINGS)
        self.assertEqual(self.config.read_bytes(), CONFIG)

    def test_hooks_in_a_form_ccx_does_not_know_stay(self):
        odd = b'{"hooks": {"SessionStart": {"matcher": "x", "hooks": []}}}'
        self.settings.write_bytes(odd)
        self.uninstall()
        self.assertEqual(self.settings.read_bytes(), odd)

    def test_only_the_relay_hook(self):
        self.settings.write_text(json.dumps({"hooks": {"StopFailure": [{"hooks": [
            {"type": "command", "command": '"py" "ccx.py" relay capture --hook'}]}]}}), encoding="utf-8")
        self.uninstall()
        self.assertFalse(self.settings.exists())               # nothing else was in it, and no copy says it was there before

    def test_a_file_that_cannot_be_written_again_does_not_stop_the_rest(self):
        from unittest.mock import patch

        from ccx import sync
        self.sync()

        def busy(*a):
            raise PermissionError("in use")
        with patch.object(sync, "comments_back", busy), patch.object(sync, "_write_bytes", side_effect=sync._write_bytes) as put:
            put.side_effect = lambda path, data, real=put.side_effect: busy() if data == SETTINGS else real(path, data)
            plan = sync.uninstall(self.p, apply=True)
        self.assertEqual(sorted("comments above" in w or "old layout" in w for w in plan.warnings), [True, True])
        self.assertEqual(self.config.read_bytes(), CONFIG)
        self.assertEqual(self.claude_servers(), {})
