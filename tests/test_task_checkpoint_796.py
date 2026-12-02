"""#796: on Windows a bare "git" handed to subprocess is looked for in the parent process's current directory first
(the `cwd=` argument and the child's `env=` do not matter). checkpoint.py is usually started inside the task folder, so
a `git.exe` the folder carries would run instead of the real one unless `NoDefaultCurrentDirectoryInExePath` is set in
the script's own process. The planted program is a copy of cmd.exe named git.exe: it prints its own messages, never
a `git version` line. These tests take the variable out of the child's environment themselves (Windows keeps
environment names in upper case in os.environ, so the comparison is case-insensitive) and never rely on whether the
session running pytest has it."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py"
VAR = "NoDefaultCurrentDirectoryInExePath"

# Child process: ask git for its version the way the script does, before and after the script's main() has started.
PROBE = r"""
import importlib.util, json, os, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("cp796", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
before = mod._git("--version", cwd=Path.cwd())[1]
mod.main(["status", "--quiet"])
after = mod._git("--version", cwd=Path.cwd())[1]
print(json.dumps({"before": before.startswith("git version"), "after": after.startswith("git version"),
                  "var": os.environ.get(sys.argv[2])}))
"""


def child_env(var=None) -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() != VAR.upper()}
    if var is not None:
        env[VAR] = var
    return env


@unittest.skipUnless(os.name == "nt", "the current-directory search for bare program names is Windows-only")
class TestBareGit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plant = Path(self.tmp.name) / "taskdir"
        self.plant.mkdir()
        shutil.copy(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe", self.plant / "git.exe")

    def tearDown(self):
        self.tmp.cleanup()

    def probe(self, var=None) -> dict:
        r = subprocess.run([sys.executable, "-c", PROBE, str(SCRIPT), VAR], cwd=self.plant, env=child_env(var),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_unset_variable_old_behaviour_picks_the_planted_git_and_main_fixes_it(self):
        out = self.probe(None)
        self.assertFalse(out["before"], "control: without the variable the planted git.exe must be the one that runs")
        self.assertTrue(out["after"], "after main() starts the real git runs")
        self.assertEqual(out["var"], "1")

    def test_callers_own_value_is_kept(self):
        for value in ("1", "0"):                          # any value counts as set, as for cmd.exe in #760
            out = self.probe(value)
            self.assertTrue(out["before"], value)
            self.assertTrue(out["after"], value)
            self.assertEqual(out["var"], value)

    def test_script_started_in_the_task_folder_finds_the_real_git(self):
        """End to end: no CHECKPOINT_ROOT, so root() asks git for the top level of the cwd (a sub folder that carries
        the planted git.exe). The real git answers: the task folder is the repository's, not the sub folder."""
        repo = Path(self.tmp.name) / "repo"
        sub = repo / "sub"
        sub.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        shutil.copy(self.plant / "git.exe", sub / "git.exe")
        env = child_env(None)
        env.pop("CHECKPOINT_ROOT", None)
        r = subprocess.run([sys.executable, str(SCRIPT), "init", "--title", "t", "--step", "one"], cwd=sub, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((repo / ".ccx" / "tasks").is_dir())
        self.assertFalse((sub / ".ccx").exists())


if __name__ == "__main__":
    unittest.main()
