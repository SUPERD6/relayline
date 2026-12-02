"""#834: a Windows `--check` spelled with backslashes, as the Git Bash sub-agent can write it (fake CLIs only)."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx.workspace import bash_form  # noqa: E402
from test_ccx import Env  # noqa: E402

WIN = r".venv\Scripts\python.exe -B -m unittest -v"
WIN_SLASH = ".venv/Scripts/python.exe -B -m unittest -v"


class TestBashForm(unittest.TestCase):
    def f(self, cmd):
        return bash_form(cmd, windows=True)

    def test_plain_paths_get_slashes(self):
        self.assertEqual(self.f(WIN), WIN_SLASH)
        self.assertEqual(self.f(r"C:\py\python.exe C:\x\check.py"), "C:/py/python.exe C:/x/check.py")
        self.assertEqual(self.f(r"sub\.venv\Scripts\python.exe -m unittest tests\test_a.py -v"),
                         "sub/.venv/Scripts/python.exe -m unittest tests/test_a.py -v")
        self.assertEqual(self.f(r"..\bin\run.exe  x"), "../bin/run.exe  x")      # spacing kept

    def test_other_platforms_unchanged(self):
        self.assertEqual(bash_form(WIN, windows=False), WIN)

    def test_no_backslash_unchanged(self):
        for c in ("pytest -q", "python -m unittest -v", "C:/py/python.exe x.py"):
            self.assertEqual(self.f(c), c)

    def test_uncertain_input_is_returned_unchanged(self):
        for c in (
            r'"C:\Program Files\py\python.exe" -m unittest',          # quotes
            r"'C:\py\python.exe' x.py",
            r'python -c "print(1)\n" ' + WIN,                          # escape in a quoted argument
            r'python -c "a\tb"',
            r"python x.py --msg a\ b",                                 # escaped space
            r"\\server\share\python.exe x.py",                         # UNC
            r"python x.py \\server\share\f.txt",
            r"C:\\py\\python.exe x.py",                                # doubled backslashes
            "python x.py C:\\py\\",                                    # trailing backslash
            "python x.py tests\\",
            r"grep -E a\d+ f.txt",                                     # regex argument
            r"python -m pytest tests\sub",                             # no drive, dot or extension
            r"python x.py a\.\b.txt",                                  # empty or dot segment
            r"grep a\|b f.txt",                                        # escaped operator
            r"grep a\.b f.txt",                                        # a regex, not a path
            r"findstr x\.y f.txt",
            r"python x.py a\.b",
            r"X=1 C:\py\python.exe x.py",                              # ccx runs it under Git Bash as written
            r"export A=1 && C:\py\python.exe x.py",
            "python x.py\u00a0tests\\a.py",                            # a space bash does not split on
            "python x.py\u3000tests\\a.py",
            "python x.py\x0btests\\a.py",
            "python\x0c.venv\\Scripts\\python.exe",
            r".venv\Scripts\python.exe x.py && C:\py\b.exe",           # compound is left to #852
            r".venv\Scripts\python.exe x.py | tail -3",
            r".venv\Scripts\python.exe x.py $HOME\a.txt",
            r".venv\Scripts\python.exe x.py *.py\b.txt",
            ".venv\\Scripts\\python.exe x.py\nC:\\py\\b.exe",          # newline
            r".venv\Scripts\python.exe --x=a\b.txt",                   # not a path token (the =)
        ):
            self.assertEqual(self.f(c), c, c)

    def test_added_rule_is_the_same_command(self):
        # same text apart from the backslashes of path tokens: no word is added, dropped or reordered
        for c in (WIN, r"C:\py\python.exe C:\x\check.py"):
            self.assertEqual(self.f(c).replace("/", "\\"), c)


@unittest.skipUnless(os.name == "nt", "the added rule exists on Windows only")
class TestRuleOnWindows(Env):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def run_claude(self, check, mode="write", to="claude"):
        extra = ["--model", "haiku", "--effort", "low"] if to == "claude" else ["--model", "gpt-6-luna", "--effort", "low"]
        args = ["run", "--to", to, *extra, "--mode", mode, "--no-fallback", "--review", "off"]
        if check:
            args += ["--check", check]
        r = self.ccx(*args, "change x")
        call = [c for c in self.calls() if c["agent"] == to and "change x" in c["prompt"]
                and "[ccx escalation" not in c["prompt"]][0]   # the first attempt; an escalation follows a failed check
        return call

    def rules(self, call):
        argv = call["argv"]
        return argv[argv.index("--allowed-tools") + 1] if "--allowed-tools" in argv else ""

    def test_write_gets_both_rules_and_a_slash_prompt(self):
        call = self.run_claude(WIN)
        rules = self.rules(call)
        self.assertIn(f"Bash({WIN})", rules)
        self.assertTrue(rules.endswith(f"Bash({WIN_SLASH})"), rules)
        self.assertEqual(rules.count("Bash("), 7)
        self.assertIn(f"`{WIN_SLASH}`", call["prompt"])
        self.assertNotIn(WIN, call["prompt"])
        self.assertIn("exactly as written", call["prompt"])
        self.assertNotIn("Bash(python:*) Bash(python", rules)      # nothing wider than before

    def test_uncertain_check_adds_no_rule_and_keeps_prompt(self):
        chk = r'"C:\py\python.exe" -m unittest -q'
        call = self.run_claude(chk)
        rules = self.rules(call)
        self.assertTrue(rules.endswith(f"Bash({chk})"), rules)
        self.assertEqual(rules.count(chk), 1)
        self.assertIn(chk, call["prompt"])
        self.assertNotIn("exactly as written", call["prompt"])

    def test_no_backslash_check_unchanged(self):
        call = self.run_claude("python -m unittest -q")
        self.assertTrue(self.rules(call).endswith("Bash(python -m unittest -q)"))
        self.assertNotIn("exactly as written", call["prompt"])

    def test_read_mode_unchanged(self):
        call = self.run_claude(WIN, mode="read")
        rules = self.rules(call)
        self.assertIn(f"Bash({WIN})", rules)
        self.assertNotIn(WIN_SLASH, rules)
        self.assertNotIn("exactly as written", call["prompt"])

    def test_codex_unchanged(self):
        call = self.run_claude(WIN, to="codex")
        self.assertNotIn(WIN_SLASH, call["prompt"])
        self.assertNotIn("exactly as written", call["prompt"])
        self.assertNotIn(WIN_SLASH, " ".join(call["argv"]))

    def test_no_check_has_no_added_rule(self):
        call = self.run_claude("")
        self.assertEqual(self.rules(call).count("Bash("), 5)


if __name__ == "__main__":
    unittest.main()
