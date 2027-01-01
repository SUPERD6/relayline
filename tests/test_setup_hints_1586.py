"""#1586, with #1585, #2151 and #2163 of #2363: what a person reads when a tool is missing.

`ccx setup`, `ccx doctor`, `ccx agents --now` and a refused run look for a tool in one way and give one line to follow
for each that is missing: its maker's install command, and the variable for a program ccx did not find. Stand-in tools
and homes of their own only; nothing is installed and no real tool is started."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, Env

from ccx import agents

OFFICIAL = ("codex", "claude")
COMMAND = {name: agents.get(name).install_how[1 if os.name == "nt" else 0] for name in agents.NAMES if agents.get(name).install_how}


class Missing(Env):
    def with_only(self, *names, **more):
        """Every tool this test does not name is not there. A name ccx was told to hide (`none`) would read otherwise,
        so nothing is set for it and PATH has no tool."""
        env = {f"CCX_{a.upper()}_BIN": str(FAKES / f"fake_{a}.py") if a in names else "" for a in agents.NAMES}
        empty = Path(self.tmp.name) / "no-tools"
        empty.mkdir(exist_ok=True)
        path = [str(empty)] + [d for d in os.environ["PATH"].split(os.pathsep)
                               if d and not any(shutil.which(agents.command_name(a), path=d) for a in agents.NAMES)]
        return {**env, "PATH": os.pathsep.join(path), "CCX_NO_LOCATE": "1", **more}

    def said(self, *args, env):
        r = self.ccx(*args, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_every_combination_reads_the_same_in_setup_doctor_and_agents(self):
        for here in (("codex", "claude"), ("claude",), ("codex",), ()):
            env = self.with_only(*here)
            code, setup = self.said("setup", env=env)
            _, doctor = self.said("doctor", env=env)
            _, now = self.said("agents", "--now", env=env)
            self.assertEqual(code, 0 if here else 2, setup)
            for name in OFFICIAL:
                with self.subTest(here=here, name=name):
                    for text in (setup, doctor, now):
                        self.assertEqual(COMMAND[name] in text, name not in here, text)
                        self.assertEqual(f"CCX_{name.upper()}_BIN" in text, name not in here, text)

    def test_one_tool_is_enough_and_setup_says_what_it_lacks(self):
        code, out = self.said("setup", env=self.with_only("claude"))
        self.assertEqual(code, 0, out)
        self.assertIn("Found: Claude Code. Not found: Codex, Gemini CLI (optional). With this alone ccx gives work to Claude Code", out)
        self.assertIn("another company's AI", out)
        code, out = self.said("setup", env=self.with_only("codex", "claude"))
        self.assertIn("Found: Codex, Claude Code. Not found: Gemini CLI (optional).", out)
        self.assertNotIn("With this alone", out)

    def test_with_none_setup_changes_nothing_and_asks_for_one_only(self):
        before = sorted(self.hub.rglob("*"))
        code, out = self.said("setup", "--yes", env=self.with_only())
        self.assertEqual(code, 2, out)
        self.assertIn("one tool is enough to start", out)
        self.assertIn("Nothing was changed", out)
        self.assertEqual(sorted(self.hub.rglob("*")), before)
        self.assertIn("one of the 2 is enough", self.said("doctor", env=self.with_only())[1])
        self.assertNotIn("is enough", self.said("doctor", "--codex-lead", env=self.with_only())[1])      # that one needs Codex

    def test_gemini_is_never_needed_and_its_unknown_login_is_said_to_be_unchecked(self):
        _, out = self.said("setup", env=self.with_only("claude"))
        self.assertIn("not installed (optional)", next(x for x in out.splitlines() if x.strip().startswith("gemini")))
        _, out = self.said("doctor", env=self.with_only("claude"))
        self.assertNotIn("gemini", out)
        _, out = self.said("setup", env=self.with_only("claude", "gemini"))
        self.assertIn("ccx has no way to check it", next(x for x in out.splitlines() if x.strip().startswith("gemini")))

    def test_a_variable_that_names_no_program_is_not_an_installed_tool(self):
        """setup said "installed", doctor could not start it, and a run stopped halfway."""
        gone = str(Path(self.tmp.name) / "gone" / "claude")
        env = self.with_only("codex", CCX_CLAUDE_BIN=gone)
        for args in (("setup",), ("doctor",), ("agents", "--now"), ("run", "--to", "claude", "--mode", "read", "look")):
            with self.subTest(args=args):
                _, out = self.said(*args, env=env)
                self.assertIn("CCX_CLAUDE_BIN", out)
                self.assertTrue(gone in out or json.dumps(gone)[1:-1] in out, out)
                self.assertNotIn(COMMAND["claude"], out)              # it is there, somewhere else
        self.assertIn("claude  not found", self.said("setup", env=env)[1])
        self.assertFalse([c for c in self.calls() if c.get("prompt")])

    def test_a_folder_is_no_program(self):
        """The folder the program is in, written into the variable."""
        here = str(Path(self.tmp.name))
        code, out = self.said("setup", env=self.with_only("codex", CCX_CLAUDE_BIN=here))
        self.assertIn(f"it says {here}, and there is no such program", out)
        self.assertIn("Not found: Claude Code", out)

    def test_a_mistyped_optional_tool_is_said_everywhere_too(self):
        gone = str(Path(self.tmp.name) / "gone")
        for name in ("gemini", "antigravity", "dsh"):
            env = self.with_only("claude", **{f"CCX_{name.upper()}_BIN": gone})
            for args in (("setup",), ("doctor",), ("agents", "--now")):
                with self.subTest(name=name, args=args):
                    _, out = self.said(*args, env=env)
                    self.assertIn(f"CCX_{name.upper()}_BIN", out)
                    self.assertIn(gone, out)

    def test_sync_writes_nothing_for_a_tool_whose_variable_names_no_program(self):
        env = self.with_only("codex", CCX_CLAUDE_BIN=str(Path(self.tmp.name) / "gone"))
        self.said("sync", "--apply", env=env)
        self.assertFalse((self.home_claude / "CLAUDE.md").exists())

    def test_a_mistyped_path_does_not_change_who_works_unsaid(self):
        gone = str(Path(self.tmp.name) / "gone")
        _, out = self.said("run", "--to", "auto", "--dry-run", "--mode", "read", "look", env=self.with_only("codex", CCX_CLAUDE_BIN=gone))
        self.assertIn("--to auto leaves out claude: correct CCX_CLAUDE_BIN", out)

    def test_with_only_a_mistyped_tool_auto_says_that_and_not_to_install_the_other(self):
        gone = str(Path(self.tmp.name) / "gone")
        for rated in ([], ["--b", "4"], ["--minutes", "20"]):
            with self.subTest(rated=rated):
                _, out = self.said("run", "--to", "auto", "--force", "--mode", "read", *rated, "look",
                                   env=self.with_only(CCX_CLAUDE_BIN=gone))
                self.assertIn("claude CLI not found. Correct CCX_CLAUDE_BIN", out)
                self.assertNotIn("codex", out)

    def test_a_refused_run_says_how_to_get_the_tool(self):
        _, out = self.said("run", "--to", "codex", "--mode", "read", "look", env=self.with_only("claude"))
        self.assertIn("codex CLI not found on PATH", out)
        want = "`ccx setup` shows how to install it" if '"' in COMMAND["codex"] else COMMAND["codex"]
        self.assertIn(want, out)

    # ---- #1585
    def test_doctor_does_not_ask_for_a_skill_of_a_tool_that_is_not_here(self):
        env = self.with_only("claude")
        self.assertEqual(self.said("setup", "--yes", env={**env, "CCX_NO_SELFTEST": "1"})[0], 0)
        shutil.rmtree(self.home_codex, ignore_errors=True)
        _, out = self.said("doctor", env=env)
        row = next(x for x in out.splitlines() if x.startswith("codex has agent-delegate"))
        self.assertIn("skipped", row)
        self.assertNotIn("ccx sync", out)
        # its own folder without its program: the desktop app keeps it, and sync links the skill there
        self.home_codex.mkdir()
        _, out = self.said("doctor", env=env)
        self.assertIn("missing", next(x for x in out.splitlines() if x.startswith("codex has agent-delegate")))
        self.assertIn("ccx sync", out)

    # ---- #2151
    def test_a_settings_file_that_is_no_toml_gets_a_row_and_the_others_stay(self):
        env = self.with_only("claude")
        whole = [x.split("  ")[0] for x in self.said("doctor", "--verbose", env=env)[1].split("\n\n")[0].splitlines()]
        for name in ("tiers.toml", "settings.toml"):
            f = self.hub / "ccx" / name
            for bad in (b"[tiers.T1\n", b"\xff\xfe[tiers]\n"):
                with self.subTest(name=name, bad=bad):
                    f.write_bytes(bad)
                    try:
                        code, out = self.said("doctor", "--verbose", env=env)
                    finally:
                        f.unlink()
                    row = next(x for x in out.splitlines() if x.startswith(name))
                    self.assertIn("FAIL", row)
                    self.assertIn(str(f), row)
                    self.assertEqual(code, 1, out)
                    self.assertIn(f"repair {name}", out)
                    self.assertIn("do not just delete it", out)
                    self.assertIn("not known", next(x for x in out.splitlines() if x.startswith("goes on by itself")))
                    rows = [x.split("  ")[0] for x in out.split("\n\n")[0].splitlines()]
                    self.assertEqual([x for x in whole if x not in rows and x != name], [])


# ---- what every adapter gives
class Commands(unittest.TestCase):
    def test_each_shipped_command_comes_with_the_page_it_is_from(self):
        for name in OFFICIAL:
            self.assertTrue(agents.get(name).install_how, name)
        for name in COMMAND:
            unix, windows, page = agents.get(name).install_how
            self.assertTrue(unix and windows and page.startswith("https://"), name)

    def test_the_command_is_the_one_for_this_system(self):
        for system, at in (("nt", 1), ("posix", 0)):
            with mock.patch.object(agents.os, "name", system), \
                    mock.patch.dict(os.environ, {"CCX_CLAUDE_BIN": ""}):
                self.assertEqual(agents.how_to_get("claude")["command"], agents.get("claude").install_how[at])
                self.assertEqual("PowerShell" in agents.get_it("claude"), system == "nt")

    def test_on_windows_a_path_without_an_ending_is_the_exe_or_cmd_beside_it(self):
        """npm puts `claude` (a shell script Windows cannot start) next to `claude.cmd`."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(agents.os, "name", "nt"):
            said = os.path.join(tmp, "claude")
            with mock.patch.dict(os.environ, {"CCX_CLAUDE_BIN": said}):
                open(said, "w").close()             # (a Path made while the system is said to be "nt" is a Windows one)
                self.assertEqual((agents.find_bin("claude"), agents.wrong_bin("claude")), (None, said))
                open(said + ".cmd", "w").close()
                self.assertEqual((agents.find_bin("claude"), agents.wrong_bin("claude")), (said + ".cmd", None))
                os.environ["CCX_CLAUDE_BIN"] = said + ".cmd"
                self.assertEqual(agents.find_bin("claude"), said + ".cmd")

    def test_a_refusal_shown_inside_json_holds_no_command_with_quotes(self):
        with mock.patch.object(agents.os, "name", "nt"), mock.patch.dict(os.environ, {"CCX_CODEX_BIN": ""}), \
                mock.patch.object(agents, "find_bin", lambda a: None):
            said = agents.missing("codex")
        self.assertNotIn('"', said)
        self.assertIn("`ccx setup` shows how to install it", said)

    def test_a_tool_without_a_known_command_still_gets_a_line(self):
        with mock.patch.dict(os.environ, {"CCX_DSH_BIN": ""}):
            self.assertEqual(agents.get_it("dsh"), "install it, or set CCX_DSH_BIN to the full path of its program")


if __name__ == "__main__":
    unittest.main()
