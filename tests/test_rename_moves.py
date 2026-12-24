"""The rename relayline -> relayo (#1384): what an install made under the old name is told to do, and whether doing it ends
in one working plugin. The printed commands are run against a small model of the two tools' plugin commands, whose rules
were seen in Claude Code 2.1.358 and codex-cli 0.180.0. No real CLI, network or home."""
import io
import itertools
import json
from contextlib import redirect_stdout
from unittest import mock

from test_ccx import Env

from ccx import __version__, doctor, plugintag, sync
from ccx.config import paths

TAG = f"v{__version__}"
NEW, OLD = "relayo@relayo", "relayline@relayline"
CROSSED = "relayline@relayo"        # the install command of 0.8.2 run after the rename (Claude Code only)
HALF = "relayo@relayline"           # `claude plugin install relayo` while the marketplace still has the old name
OLD_SRC, NEW_SRC = "SUPERD6/relayline", "SUPERD6/relayo"


class Model:
    """Which plugins are enabled and where each marketplace came from; `run` fails where the real tool refuses."""

    def __init__(self, tool, keys, markets):
        self.tool, self.keys, self.markets = tool, set(keys), dict(markets)

    def add_market(self, source):
        assert self.markets.get("relayo", source) == source, f"refused: relayo is already added from {self.markets}"
        self.markets["relayo"] = source

    def run(self, command):
        tool, plugin, *a = command.split()
        assert (tool, plugin) == (self.tool, "plugin"), command
        if a[:2] == ["marketplace", "remove"]:
            assert a[2] in self.markets, f"no such marketplace: {command}"
            del self.markets[a[2]]
            if tool == "claude":
                self.keys = {k for k in self.keys if not k.endswith("@" + a[2])}
        elif a[0] == ("uninstall" if tool == "claude" else "remove"):
            self.keys.remove(a[1])
        elif tool == "claude" and a[:3] == ["install", "relayo", "--marketplace"]:
            self.add_market(a[3])
            self.keys.add(NEW)
        elif tool == "codex" and a[:2] == ["marketplace", "add"]:
            self.add_market(a[2])
        elif tool == "codex" and a == ["add", NEW]:
            assert "relayo" in self.markets, "marketplace not found"
            self.keys.add(NEW)
        else:
            raise AssertionError(f"not a command this model knows: {command}")


class RenameMoves(Env):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(plugintag, "_in_source_checkout", lambda: False)
        p.start()
        self.addCleanup(p.stop)

    def write(self, tool, keys, markets):
        """`markets`: {name: owner/repo with an optional #tag / @tag}, as the tools record them."""
        split = {n: s.replace("@", "#").partition("#")[::2] for n, s in markets.items()}
        if tool == "claude":
            d = self.home_claude / "plugins"
            d.mkdir(parents=True, exist_ok=True)
            (d / "known_marketplaces.json").write_text(json.dumps(
                {n: {"source": {"source": "github", "repo": r, **({"ref": t} if t else {})}}
                 for n, (r, t) in split.items()}), encoding="utf-8")
            (d / "installed_plugins.json").write_text(json.dumps(
                {"plugins": {k: [{"version": "0.8.2"}] for k in keys}}), encoding="utf-8")
            (self.home_claude / "settings.json").write_text(
                json.dumps({"enabledPlugins": {k: True for k in keys}}), encoding="utf-8")
        else:
            (self.home_codex / "config.toml").write_text("".join(
                f'[marketplaces.{n}]\nsource = "https://github.com/{r}.git"\n' + (f'ref = "{t}"\n' if t else "")
                for n, (r, t) in split.items()) + "".join(f'[plugins."{k}"]\nenabled = true\n' for k in keys), encoding="utf-8")

    def steps(self, note):
        return [x.strip() for x in note.splitlines()[1:]]

    def test_every_state_with_the_old_name_ends_in_one_plugin(self):
        seen = 0
        for tool, names in (("claude", (OLD, CROSSED, HALF, NEW)), ("codex", (OLD, NEW))):
            sep = "#" if tool == "claude" else "@"
            for n in range(1, len(names) + 1):
                for keys in itertools.combinations(names, n):
                    used = {k.partition("@")[2] for k in keys}
                    # Claude Code cannot have a plugin without its marketplace; Codex can (half a switch)
                    for present in ({"relayline"}, {"relayo"}, {"relayline", "relayo"}, set()):
                        if tool == "claude" and not used <= present:
                            continue
                        for pin in ("", sep + "v0.8.2"):
                            markets = {m: (OLD_SRC if m == "relayline" or CROSSED in keys else NEW_SRC) + pin for m in present}
                            with self.subTest(tool=tool, keys=keys, markets=markets):
                                self.write(tool, keys, markets)
                                note = plugintag.plugin_name_note(tool)
                                if set(keys) == {NEW}:
                                    self.assertIsNone(note)
                                    continue
                                model = Model(tool, keys, markets)
                                for c in self.steps(note):
                                    model.run(c)
                                self.assertEqual(model.keys, {NEW}, note)
                                seen += 1
        self.assertGreater(seen, 20)

    def test_the_commands_of_the_plain_case(self):
        self.write("claude", [OLD], {"relayline": OLD_SRC})
        self.write("codex", [OLD], {"relayline": OLD_SRC + "@v0.8.2"})
        self.assertEqual(sync.plugin_tools(), {"claude", "codex"})
        self.assertEqual(sync.plugin_pins()["codex"], {"ref": "v0.8.2", "version": None, "name": "relayline"})
        self.assertEqual(self.steps(plugintag.plugin_name_note("claude")), [
            "claude plugin marketplace remove relayline", f"claude plugin install relayo --marketplace {NEW_SRC}#{TAG}"])
        self.assertEqual(self.steps(plugintag.plugin_name_note("codex")), [
            f"codex plugin remove {OLD}", "codex plugin marketplace remove relayline",
            f"codex plugin marketplace add {NEW_SRC}@{TAG}", f"codex plugin add {NEW}"])

    # a marketplace that is only *named* like ours is somebody else's, and an unreadable record is no reason to be silent
    def test_a_foreign_marketplace_gets_no_advice(self):
        for tool in ("claude", "codex"):
            self.write(tool, [OLD], {"relayline": "someone/fork"})
            self.assertIsNone(plugintag.plugin_name_note(tool), tool)
        self.write("claude", ["relayline@elsewhere"], {})
        self.assertIsNone(plugintag.plugin_name_note("claude"))
        self.write("claude", [OLD], {})
        (self.home_claude / "plugins" / "known_marketplaces.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.steps(plugintag.plugin_name_note("claude"))[0], f"claude plugin uninstall {OLD}")

    def doctor_rows(self, dists):
        out = io.StringIO()
        with mock.patch.object(doctor, "ccx_dists", lambda: dists), mock.patch.object(doctor, "tool_env", lambda: "pipx"), \
                redirect_stdout(out):
            doctor.doctor(paths(), verbose=True)
        return out.getvalue().splitlines()

    def row(self, lines, name):
        return next((x for x in lines if x.startswith(name + " ")), "")

    # one correct set of commands: the `plugin version` row comes first and used to name a plugin that is not installed
    def test_doctor_says_it_once_and_right(self):
        self.ccx("init")
        for pin in ("", "#v0.8.2"):
            self.write("claude", [OLD], {"relayline": OLD_SRC + pin})
            copy = self.home_claude / "plugins" / "cache" / "relayline" / "relayline" / "0.7.0"
            (copy / "ccx").mkdir(parents=True, exist_ok=True)
            (copy / "ccx" / "__init__.py").write_text('__version__ = "0.7.0"\n', encoding="utf-8")
            lines = self.doctor_rows({"relayline"})
            version = self.row(lines, "plugin version")
            self.assertIn("WARN", version)
            self.assertIn("`claude plugin name` row", version)
            for wrong in ("pipx upgrade", "plugin update relayo", "marketplace remove relayo"):
                self.assertNotIn(wrong, version)
            self.assertIn("claude plugin marketplace remove relayline", self.row(lines, "claude plugin name"))
            package = self.row(lines, "package name")
            order = [package.index(x) for x in ("pipx uninstall relayline", "pipx install --force relayo", "ccx sync --apply")]
            self.assertEqual(order, sorted(order))
        lines = self.doctor_rows({"relayo"})
        self.assertEqual(self.row(lines, "package name"), "")
        self.assertIn("`pipx upgrade relayo`", self.row(lines, "plugin version"))

    # `pipx uninstall relayline` deletes the environment ccx's hooks start and its skill links point into
    def test_sync_repairs_what_the_old_package_took_with_it(self):
        self.ccx("init")
        gone = self.work / "venvs" / "relayline"
        python = str(gone / "bin" / "python")
        with mock.patch.object(sync, "ccx_argv", lambda: [python, "-m", "ccx"]):
            plan = sync.Plan(apply=True)
            sync.sync_hooks(paths(), plan)
        lines = self.doctor_rows(set())
        for name in ("Claude SessionStart hook", "Codex SessionStart hook"):
            self.assertIn("WARN", self.row(lines, name))
            self.assertIn("ccx sync --apply", self.row(lines, name))
        skills = self.home_claude / "skills"
        packaged = gone / "lib" / "ccx" / "_skills" / "agent-delegate"
        other = self.work / "unplugged-drive" / "skills" / "task-split"
        hub = paths().skills / "agent-delegate"                      # `ccx skills install` made this one
        for target, link in ((packaged, skills / "agent-delegate"), (packaged, hub), (other, skills / "task-split")):
            target.mkdir(parents=True)
            sync._link(target, link)
            target.rmdir()
        plan = sync.sync_all(paths(), True, ["skills"])
        self.assertTrue((hub / "SKILL.md").exists(), plan.actions)
        self.assertTrue((skills / "agent-delegate" / "SKILL.md").exists(), plan.actions)
        self.assertFalse((skills / "task-split").exists())           # not ccx's folder: left as it was
        self.assertTrue(any("task-split links elsewhere" in w for w in plan.warnings), plan.warnings)
        sync.sync_hooks(paths(), plan)
        lines = self.doctor_rows(set())
        self.assertNotIn("WARN", self.row(lines, "Claude SessionStart hook"))
        self.assertNotIn("WARN", self.row(lines, "Codex SessionStart hook"))

    def test_a_gone_hook_is_ccx_s_own_and_really_gone(self):
        here, gone = str(self.work / "python"), str(self.work / "gone" / "python")
        (self.work / "python").write_text("", encoding="utf-8")
        script = str(self.work / "gone" / "ccx.py")
        for command, want in ((f'"{gone}" -m ccx mem delta --as claude', gone),
                              (f'& "{gone}" -m ccx mem delta --as codex', gone),
                              (f'"{here}" "{script}" mem delta --as claude', script),       # the clone was moved
                              (f'"{here}" -m ccx mem delta --as claude', None),
                              ('"python3" -m ccx mem delta --as claude', None),             # looked up on PATH
                              (f'"{gone}" "{self.work / "myccx.py"}" mem delta', None)):    # somebody else's program
            hooks = {"SessionStart": [{"hooks": [{"command": "echo hi"}]}, {"hooks": [{"command": command}]}]}
            self.assertEqual(doctor.gone_hook_program(hooks), want, command)


if __name__ == "__main__":
    import unittest
    unittest.main()
