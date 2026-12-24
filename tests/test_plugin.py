"""The repo as a plugin marketplace (.claude-plugin/, .codex-plugin/, hooks/claude-hooks.json, bin/ccx), and `ccx sync`
leaving the Claude hooks and the bundled skills to the plugin where it is enabled."""
import json
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import ROOT, Env  # noqa: E402

import ccx  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.doctor import (plugin_ccx, plugin_copy_versions, plugin_version_row,  # noqa: E402
                        standalone_ccx_version)
from ccx.sync import plugin_tools, sync_all  # noqa: E402


def js(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestManifests(unittest.TestCase):
    def test_versions_and_names_agree(self):
        claude, codex = js(ROOT / ".claude-plugin" / "plugin.json"), js(ROOT / ".codex-plugin" / "plugin.json")
        with open(ROOT / "pyproject.toml", "rb") as f:
            version = tomllib.load(f)["project"]["version"]
        self.assertEqual({claude["version"], codex["version"], version}, {ccx.__version__})
        market = js(ROOT / ".claude-plugin" / "marketplace.json")
        entry, old = market["plugins"]
        # an unpinned Claude Code install made before the rename (#1384) looks its plugin up by the old name at every
        # refresh; without this entry it stops loading, hooks and skills included (seen with 2.1.358)
        self.assertEqual((old["name"], old["source"]), ("relayline", entry["source"]))
        self.assertEqual((market["name"], entry["name"], entry["source"]), ("relayo", claude["name"], "./"))
        self.assertEqual(codex["name"], claude["name"])
        self.assertNotIn("hooks", codex)            # Codex's hooks stay with `ccx sync`
        self.assertFalse((ROOT / "hooks" / "hooks.json").exists())   # Codex would find that one by default

    def test_hooks_run_the_bundled_ccx_with_syncs_arguments(self):
        claude = js(ROOT / ".claude-plugin" / "plugin.json")
        hooks = js(ROOT / claude["hooks"])["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "UserPromptSubmit"})
        cmds = {e: g["hooks"][0]["command"] for e, [g] in hooks.items()}
        for event, args in (("SessionStart", "mem delta --as claude"), ("UserPromptSubmit", "turn --as claude")):
            self.assertEqual(cmds[event], f'sh "${{CLAUDE_PLUGIN_ROOT}}/bin/ccx" {args}')

    def test_five_skills(self):
        self.assertEqual(sorted(d.name for d in (ROOT / "skills").iterdir() if (d / "SKILL.md").exists()),
                         ["agent-delegate", "project-manager", "task-checkpoint", "task-routing", "task-split"])

    def test_shim_keeps_lf(self):
        self.assertNotIn(b"\r\n", (ROOT / "bin" / "ccx").read_bytes())    # sh can't run a CRLF script

    @unittest.skipUnless(shutil.which("sh"), "no sh")
    def test_shim_runs_ccx(self):
        r = subprocess.run(["sh", str(ROOT / "bin" / "ccx"), "--version"], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(ccx.__version__, r.stdout)


class TestSyncWithPlugin(Env):
    def enable_plugin(self):
        sj = self.home_claude / "settings.json"
        data = js(sj)
        data["enabledPlugins"] = {"relayo@relayo": True}
        sj.write_text(json.dumps(data), encoding="utf-8")
        ct = self.home_codex / "config.toml"
        ct.write_text(ct.read_text(encoding="utf-8") + '\n[plugins."relayo@relayo"]\nenabled = true\n',
                      encoding="utf-8")

    def test_plugin_takes_the_claude_hooks_and_bundled_skills(self):
        (self.home_codex / "config.toml").write_text('model = "x"\n', encoding="utf-8")
        (self.home_claude / "settings.json").write_text(json.dumps({"language": "zh"}), encoding="utf-8")
        p = Paths(self.hub)
        sync_all(p, apply=True, parts=["skills", "hooks"])
        self.assertIn("mem delta", (self.home_claude / "settings.json").read_text(encoding="utf-8"))
        self.assertTrue((self.home_claude / "skills" / "agent-delegate").exists())
        self.assertEqual(plugin_tools(), set())

        self.enable_plugin()
        self.assertEqual(plugin_tools(), {"claude", "codex"})
        plan = sync_all(p, apply=True, parts=["skills", "hooks"])
        self.assertTrue(any("the relayo plugin runs them" in a for a in plan.actions), plan.actions)
        self.assertEqual(js(self.home_claude / "settings.json"),
                         {"language": "zh", "enabledPlugins": {"relayo@relayo": True}})
        for home in (self.home_claude, self.home_codex):
            self.assertFalse((home / "skills" / "agent-delegate").exists())
        self.assertIn("ccx:begin hooks", (self.home_codex / "config.toml").read_text(encoding="utf-8"))

        plan = sync_all(p, apply=True, parts=["skills", "hooks"])           # nothing comes back
        self.assertIn("(skip) Claude hooks: the relayo plugin runs them", plan.actions)
        self.assertNotIn("hooks", js(self.home_claude / "settings.json"))
        self.assertFalse((self.home_claude / "skills" / "agent-delegate").exists())

    def test_disabled_plugin_changes_nothing(self):
        (self.home_claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"relayo@relayo": False}}), encoding="utf-8")
        self.assertEqual(plugin_tools(), set())
        sync_all(Paths(self.hub), apply=True, parts=["hooks"])
        self.assertIn("mem delta", (self.home_claude / "settings.json").read_text(encoding="utf-8"))


class TestDoctorPluginRow(Env):
    def test_ccx_installed_on_its_own_or_not(self):
        inside = str(self.home_claude / "plugins" / "cache" / "relayo" / "bin" / "ccx")
        self.assertEqual(plugin_ccx(["claude"], which=lambda _: None)[0], "WARN")
        self.assertEqual(plugin_ccx(["claude"], which=lambda _: inside)[0], "WARN")
        state, detail = plugin_ccx(["claude"], which=lambda _: "/usr/local/bin/ccx")
        self.assertEqual(state, "ok")
        self.assertIn("pipx install", plugin_ccx(["claude"], which=lambda _: None)[1])


class TestPluginVersionDrift(Env):
    def make_copy(self, home, version):
        root = home / "plugins" / "cache" / "relayo" / "relayo" / version
        (root / "ccx").mkdir(parents=True)
        (root / "ccx" / "__init__.py").write_text(f'__version__ = "{version}"' + chr(10), encoding="utf-8")
        return root

    def test_copy_versions_are_read_from_the_cache(self):
        root = self.make_copy(self.home_claude, "0.7.0")
        self.assertEqual(plugin_copy_versions([self.home_claude]), {str(root.resolve()): "0.7.0"})
        self.assertEqual(plugin_copy_versions([self.home_codex]), {})

    def test_installed_plugins_json_install_path(self):
        root = self.make_copy(self.home_claude, "0.6.0")
        (self.home_claude / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"relayo@relayo": [{"installPath": str(root)}]}}), encoding="utf-8")
        self.assertEqual(set(plugin_copy_versions([self.home_claude]).values()), {"0.6.0"})

    def test_different_versions_warn_same_do_not(self):
        root = self.make_copy(self.home_claude, "0.7.0")
        copies = plugin_copy_versions([self.home_claude])
        status, msg = plugin_version_row("0.8.0", copies, "/elsewhere/ccx/doctor.py", standalone="0.8.0")
        self.assertEqual(status, "WARN")
        self.assertIn("0.7.0", msg)
        self.assertIn("same hub", msg)
        for running, found, at in (("0.7.0", copies, "/elsewhere/ccx/doctor.py"),
                                   ("0.8.0", {}, "/elsewhere/ccx/doctor.py"),
                                   # running from the plugin copy itself, and the ccx on PATH is the same version
                                   ("0.8.0", copies, str(root / "ccx" / "doctor.py"))):
            self.assertEqual(plugin_version_row(running, found, at, standalone=running)[0], "ok", (running, at))

    def test_sibling_prefix_is_not_the_running_copy(self):
        a = self.make_copy(self.home_claude, "0.7.0")
        b = self.make_copy(self.home_claude, "0.7.0-rc1")
        copies = {str(a.resolve()): "0.7.0"}
        # running from .../0.7.0-rc1 is not running from .../0.7.0: the terminal direction applies and warns
        status, msg = plugin_version_row("0.8.0", copies, str(b / "ccx" / "doctor.py"), standalone="0.8.0")
        self.assertEqual(status, "WARN")
        self.assertIn("0.7.0", msg)

    def test_cache_is_only_a_fallback(self):
        self.make_copy(self.home_claude, "0.6.0")
        new = self.make_copy(self.home_claude, "0.7.0")
        (self.home_claude / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"relayo@relayo": [{"installPath": str(new)}]}}), encoding="utf-8")
        self.assertEqual(set(plugin_copy_versions([self.home_claude]).values()), {"0.7.0"})

    def test_copy_under_the_old_name_is_still_read(self):
        # installed before the rename (#1384): the cache folder and the record are named relayline
        root = self.home_claude / "plugins" / "cache" / "relayline" / "relayline" / "0.8.2"
        (root / "ccx").mkdir(parents=True)
        (root / "ccx" / "__init__.py").write_text('__version__ = "0.8.2"' + chr(10), encoding="utf-8")
        self.assertEqual(plugin_copy_versions([self.home_claude]), {str(root.resolve()): "0.8.2"})
        (self.home_claude / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"plugins": {"relayline@relayline": [{"installPath": str(root)}]}}), encoding="utf-8")
        self.assertEqual(set(plugin_copy_versions([self.home_claude]).values()), {"0.8.2"})

    def test_package_name_is_told_apart(self):
        from unittest import mock
        from ccx import doctor
        for found, want in ((["relayo"], {"relayo"}), (["relayline"], {"relayline"}),
                            (["relayline", "relayo"], {"relayline", "relayo"}), (["other"], set()), (None, set())):
            with mock.patch("importlib.metadata.packages_distributions", lambda f=found: {"ccx": f} if f else {}):
                with mock.patch("ccx.config.FROM_SOURCE", False):
                    self.assertEqual(doctor.ccx_dists(), want, found)
                # a clone works under either name, and an old .egg-info stays behind in it: nothing to say
                with mock.patch("ccx.config.FROM_SOURCE", True):
                    self.assertEqual(doctor.ccx_dists(), set(), found)
        self.assertIsNone(doctor.package_name_row(set()))
        self.assertIsNone(doctor.package_name_row({"relayo"}))
        for tool, first, then in (("pipx", "`pipx uninstall relayline`", "`pipx install --force relayo`"),
                                  ("uv tool", "`uv tool uninstall relayline`", "`uv tool install --force relayo`"),
                                  (None, "`python -m pip uninstall relayline`", "`python -m pip install relayo`")):
            with mock.patch.object(doctor, "tool_env", lambda tool=tool: tool):
                _, old = doctor.package_name_row({"relayline"})
            self.assertLess(old.index(first), old.index(then))
        # both hold the same files: taking the old one away alone removes ccx, so both go and one comes back
        _, both = doctor.package_name_row({"relayline", "relayo"})
        self.assertLess(both.index("pip uninstall relayline relayo"), both.index("pip install relayo"))

    def test_plugin_copy_direction_compares_with_standalone(self):
        root = self.make_copy(self.home_claude, "0.7.0")
        copies = plugin_copy_versions([self.home_claude])
        me = str(root / "ccx" / "doctor.py")
        st, msg = plugin_version_row("0.7.0", copies, me, standalone="0.8.0")
        self.assertEqual(st, "WARN")
        self.assertIn("0.8.0", msg)
        self.assertEqual(plugin_version_row("0.7.0", copies, me, standalone="0.7.0")[0], "ok")
        # standalone not found: must not claim the versions match
        st, msg = plugin_version_row("0.7.0", copies, me, standalone=None)
        self.assertEqual(st, "ok")
        self.assertIn("running from the plugin copy", msg)
        self.assertNotIn("same version", msg)

    # #686: a plugin pinned to a tag does not move with `plugin update`; the hint says remove + add with the new tag
    def test_pinned_plugin_hint_is_remove_and_add_with_the_new_tag(self):
        copies = {"/p/0.8.2": "0.8.2"}
        pins = {"claude": {"ref": "v0.8.2", "version": "0.8.2"}, "codex": {"ref": "v0.8.2", "version": None}}
        st, msg = plugin_version_row("0.8.3", copies, "/elsewhere/ccx/doctor.py", pins=pins, checkout=False)
        self.assertEqual(st, "WARN")
        self.assertIn("claude plugin marketplace remove relayo", msg)
        self.assertIn("claude plugin install relayo --marketplace SUPERD6/relayo#v0.8.3", msg)
        self.assertIn("codex plugin marketplace add SUPERD6/relayo@v0.8.3", msg)
        self.assertIn("`claude plugin update` stays there", msg)
        self.assertNotIn("claude plugin update relayo", msg)

    def test_no_tag_to_move_to_when_this_ccx_has_no_release_tag(self):
        copies = {"/p/0.8.2": "0.8.2"}
        pins = {"claude": {"ref": "v0.8.2", "version": "0.8.2"}}
        for running, checkout in (("0.9.0.dev1", False), ("0.8.2+local", False), ("0.8.3", True)):
            msg = plugin_version_row(running, copies, "/elsewhere/ccx/doctor.py", pins=pins, checkout=checkout)[1]
            self.assertNotIn("#v", msg, running)
            self.assertNotIn("marketplace remove", msg, running)
            self.assertIn("pinned to v0.8.2", msg)
            self.assertIn("does not match a release tag", msg)
        msg = plugin_version_row("0.8.3", copies, "/e/ccx/doctor.py", pins=pins, checkout=True)[1]
        self.assertIn("source checkout", msg)
        self.assertIn("`git pull`", msg)                              # no package of either name to upgrade

    def test_a_branch_ref_keeps_the_update_hint(self):
        msg = plugin_version_row("0.8.3", {"/p/0.8.2": "0.8.2"}, "/e/ccx/doctor.py", checkout=False,
                                 pins={"claude": {"ref": "main", "version": None}})[1]
        self.assertIn("`claude plugin update relayo`", msg)
        self.assertNotIn("marketplace remove", msg)

    def test_unpinned_or_unknown_plugin_keeps_the_update_hint(self):
        copies = {"/p/0.8.2": "0.8.2"}
        for pins in (None, {}, {"claude": {"ref": None, "version": "0.8.2"}}):
            msg = plugin_version_row("0.8.3", copies, "/elsewhere/ccx/doctor.py", pins=pins)[1]
            self.assertIn("`claude plugin update relayo`", msg)
            self.assertNotIn("marketplace remove", msg)

    def test_standalone_version_skips_plugin_copy_and_reads_version(self):
        root = self.make_copy(self.home_claude, "0.7.0")
        copies = plugin_copy_versions([self.home_claude])
        ok = lambda argv, timeout=10: (0, "ccx 0.8.0")  # noqa: E731
        self.assertEqual(standalone_ccx_version(copies, which=lambda _: "/usr/bin/ccx", run=ok), "0.8.0")
        self.assertIsNone(standalone_ccx_version(copies, which=lambda _: None, run=ok))
        self.assertIsNone(standalone_ccx_version(copies, which=lambda _: str(root / "bin" / "ccx"), run=ok))
        self.assertIsNone(standalone_ccx_version(copies, which=lambda _: "/usr/bin/ccx",
                                                 run=lambda a, timeout=10: (1, "boom")))

    def test_cache_fallback_keeps_only_newest_folder(self):
        import os
        old = self.make_copy(self.home_claude, "0.6.0")
        new = self.make_copy(self.home_claude, "0.7.0")
        os.utime(old, (1, 1))
        self.assertEqual(set(plugin_copy_versions([self.home_claude]).values()), {"0.7.0"})

    def run_doctor(self):
        import contextlib
        import io
        from unittest import mock
        from ccx import doctor as dmod
        buf = io.StringIO()
        with mock.patch.object(dmod, "_run", return_value=(-1, "skipped")), contextlib.redirect_stdout(buf):
            dmod.doctor(Paths(self.hub))
        return [ln for ln in buf.getvalue().splitlines() if "plugin version" in ln]

    def test_doctor_row_warns_on_drift(self):
        sj = self.home_claude / "settings.json"
        sj.write_text(json.dumps({"enabledPlugins": {"relayo@relayo": True}}), encoding="utf-8")
        self.make_copy(self.home_claude, "0.0.1")
        [row] = self.run_doctor()
        self.assertIn("WARN", row)
        self.assertIn("0.0.1", row)

    def test_doctor_row_ok_without_a_copy(self):
        sj = self.home_claude / "settings.json"
        sj.write_text(json.dumps({"enabledPlugins": {"relayo@relayo": True}}), encoding="utf-8")
        [row] = self.run_doctor()
        self.assertNotIn("WARN", row)


if __name__ == "__main__":
    unittest.main()
