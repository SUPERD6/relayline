"""P1-10: a passed check says which tests it ran and whether the run changed or wrote them (display only)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import coverage as cv  # noqa: E402
from ccx.assessment import check_status  # noqa: E402
from ccx.check_shell import only_commands  # noqa: E402
from ccx.dispatch import baseline_capable  # noqa: E402
from ccx.receipt import evidence  # noqa: E402
from ccx.testsran import answer  # noqa: E402
from test_ccx import Env  # noqa: E402


class TestTargets(unittest.TestCase):
    def test_pytest_paths_options_and_chains(self):
        self.assertEqual(cv.targets("python -m pytest -q tests/test_a.py tests/test_b.py::T::test_x -k foo"),
                         ["tests/test_a.py", "tests/test_b.py"])
        self.assertEqual(cv.targets("pytest -q"), ["."])                       # no path: the whole folder
        self.assertEqual(cv.targets('"C:\\py\\python.exe" -m pytest tests\\test_a.py -p no:cacheprovider'),
                         ["tests/test_a.py"])
        self.assertEqual(cv.targets("ruff check . && python -m pytest -q tests/x_test.py --maxfail 1"),
                         ["tests/x_test.py"])
        self.assertEqual(cv.targets("uv run pytest --deselect tests/test_c.py::t tests"), ["tests"])
        # a value attached to a short option does not eat the next path; a cluster ending in one does
        self.assertEqual(cv.parse("pytest -ktest_io tests/test_x.py"), (["tests/test_x.py"], ["-k test_io"]))
        self.assertEqual(cv.parse("pytest -nauto tests/test_x.py"), (["tests/test_x.py"], []))
        self.assertEqual(cv.parse("pytest -xk foo tests/test_x.py"), (["tests/test_x.py"], ["-k foo"]))
        self.assertEqual(cv.targets("cd sub && pytest && cd .. && pytest tests"), ["sub", "tests"])

    def test_each_of_several_commands_counts(self):
        """However they are put after one another: `&`, a new line."""
        for cmd in ("pytest tests/a & pytest tests/b", "pytest tests/a&pytest tests/b", "pytest tests/a\npytest tests/b", "pytest tests/a\r\n\r\npytest tests/b\r\n",
                    "pytest tests/a |& tail -3; pytest tests/b", "pytest tests/a > out.txt 2>&1 &\npytest tests/b 2>&1\nwait",
                    "# don't stop ^\npytest tests/a  # both\npytest tests/b", "pytest \\\n  tests/a\npytest tests/b", "bash -e <<'E'\npytest tests/a\n# no\nE\npytest tests/b",
                    "cat <<E | sh\npytest tests/a\nE\npytest tests/b", "pytest tests/a &&\npytest tests/b",
                    "cat <<EOF > x\npytest tests/c\nEOF\npytest tests/a\npytest tests/b", "cat <<-'E' <<F\npytest c\n\tE\npytest d\nF\npytest tests/a; pytest tests/b"):
            with self.subTest(cmd=cmd):
                self.assertEqual((cv.targets(cmd), cv.asked(cmd).runs), (["tests/a", "tests/b"], 2))
        for cmd in ("pytest tests/a -k 'x & y'", 'pytest tests/a -k "x\ny"', "pytest tests/a >& out.txt", "pytest tests/a &> out.txt", "pytest tests/a &"):
            self.assertEqual((cv.targets(cmd), cv.asked(cmd).runs), (["tests/a"], 1), cmd)

    def test_a_command_beside_the_tests_is_seen(self):
        for more in ("make test", "python check.py"):
            for between in (" & ", "\n", " &\n"):
                self.assertFalse(cv.only_tests(f"pytest tests{between}{more}"), between)
                self.assertFalse(baseline_capable(f"pytest tests{between}{more}"), between)
                self.assertEqual(answer(f"pytest --co tests{between}{more}").ran, "unknown")
        self.assertTrue(cv.only_tests("cd sub\npytest a &\npytest b | tail -1"))
        self.assertTrue(cv.only_tests("pytest a & pytest b & wait"))
        self.assertIn("only lists", answer("pytest --co tests & wait").why)
        self.assertTrue(baseline_capable("pytest a\npytest b"))
        self.assertEqual(cv.names_of("bash tools/a.sh & bash tools/b.sh\nbash tools/c.sh", ["tools/a.sh", "tools/b.sh", "tools/c.sh"]),
                         ["tools/a.sh", "tools/b.sh", "tools/c.sh"])

    def test_the_folder_of_each_command(self):
        self.assertEqual(cv.targets("cd sub\npytest\ncd ..\npytest tests"), ["sub", "tests"])
        with mock.patch.object(cv.os, "name", "posix"):
            self.assertEqual(cv.targets("cd sub && pytest x & pytest tests"), ["sub/x", "tests"])      # a shell of its own
        with mock.patch.object(cv.os, "name", "nt"):
            self.assertEqual(cv.targets("cd sub && pytest x & pytest tests"), ["sub/x", "sub/tests"])
        self.assertEqual(only_commands("cd tests\\\npytest", True), "cd tests/\npytest\n")
        self.assertEqual(only_commands("rem it goes on ^\npytest ^\n a\r\n:: pytest b\necho ^^\nmake test\n", True), "pytest  a\necho ^^\nmake test\n\n")
        self.assertEqual(only_commands("pytest te\\\nsts", False), "pytest tests")

    def test_what_runs_no_test_is_no_run(self):
        for cmd in ("pytest --collect-only -q tests/test_x.py", "python -m pytest --co tests", "pytest -qV", "pytest --fixtures",
                    "PYTEST_ADDOPTS='--collect-only -q' pytest tests", "export PYTEST_ADDOPTS=--co; pytest tests",
                    "pytest -o addopts=--collect-only tests", "pytest --setup-plan tests | tail -3", "python -m unittest -h"):
            self.assertEqual(answer(cmd).ran, "no", cmd)
            self.assertIn("only lists", answer(cmd).why, cmd)
            self.assertIsNone(cv.parse(cmd), cmd)
        # one part that runs them is enough, once its output says so; a value is no option; and what else a command does is not known
        for cmd in ("pytest --co tests && pytest tests", "pytest -k --collect-only tests", "pytest tests", "ruff . && pytest --co tests"):
            self.assertEqual((answer(cmd).ran, answer(cmd, "3 passed in 0.01s").ran), ("unknown", "yes"), cmd)
        self.assertEqual(cv.parse("pytest --co tests/b && pytest tests/a"), (["tests/a"], []))

    def test_what_the_output_says_when_the_settings_file_lists_only(self):
        for said in ("13 tests collected in 0.02s", "===== 2/3 tests collected (1 deselected) in 0.01s =====", "no tests ran in 0.00s",
                     "sss\n3 skipped in 0.01s", "== 3 skipped, 1 warning in 0.01s ==", "Ran 0 tests in 0.000s\n\nOK"):
            self.assertEqual(answer("pytest tests", said).ran, "no", said)
            self.assertIn("ran no test", answer("pytest tests", said).why, said)
        for said in ("3 passed in 0.01s", "=== 1 passed, 3 skipped in 0.01s ===", "1 xfailed in 0.01s", "Ran 2 tests in 0.000s\n\nOK (skipped=1)",
                     "3 skipped in 0.01s\n1 passed in 0.02s"):
            self.assertEqual(answer("pytest tests", said), ("yes", ""), said)
        # #2314: not known is an answer of its own, and never a pass
        for cmd, said in (("pytest tests", ""), ("pytest tests", "I waited 3 skipped steps"), ("make test", "3 skipped in 0.01s"),
                          ("pytest tests/a; pytest tests/b", "3 skipped in 0.01s"),                # one report of two
                          ("python -m unittest", "Ran 2 tests in 0.000s\n\nOK (skipped=2)")):      # a skipped class counts as skipped only
            self.assertEqual(answer(cmd, said).ran, "unknown", (cmd, said))

    def test_what_may_leave_tests_out(self):
        self.assertEqual(cv.parse("pytest --lf tests"), (["tests"], ["--lf"]))
        self.assertEqual(cv.asked("cd sub && pytest --ignore=slow --ignore-glob '*_db.py' .").left_out,
                         [("--ignore", "sub/slow"), ("--ignore-glob", "sub/*_db.py")])

    def test_unittest(self):
        self.assertEqual(cv.targets("python -m unittest -q"), ["."])
        self.assertEqual(cv.targets("python -m unittest discover -s tests"), ["tests"])
        self.assertEqual(cv.targets("python -m unittest tests.test_a.T.test_x"), ["tests/test_a/T/test_x"])

    def test_other_commands_are_unknown(self):
        for cmd in ("npm test", "make test", "go test ./...", ""):
            self.assertIsNone(cv.targets(cmd), cmd)
        self.assertEqual(cv.summarize("npm test", Path("."), Path("."), [], [])["unknown"][:9], "not a pyt")


class TestSummarize(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for f in ("tests/test_a.py", "tests/test_b.py", "tests/helpers.py", "src/m.py", "src/latest.py", "tests/conftest.py", "tests/sub/test_c.py"):
            (self.root / f).parent.mkdir(parents=True, exist_ok=True)
            (self.root / f).write_text("", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_files_and_folders(self):
        c = cv.summarize("pytest tests/test_a.py", self.root, self.root, [], [])
        self.assertEqual((c["files"], c["n_files"]), (["tests/test_a.py"], 1))
        c = cv.summarize("pytest tests", self.root, self.root, [], [])
        self.assertEqual(c["files"], ["tests/test_a.py", "tests/test_b.py", "tests/sub/test_c.py"])
        self.assertEqual(c["dirs"], ["tests/"])
        # a dotted unittest name: the longest prefix that is a file
        c = cv.summarize("python -m unittest tests.test_a.T.test_x", self.root, self.root, [], [])
        self.assertEqual(c["files"], ["tests/test_a.py"])

    def test_check_in_a_subfolder_gives_repo_paths(self):
        c = cv.summarize("pytest test_a.py", self.root / "tests", self.root, ["tests/test_a.py"], [])
        self.assertEqual((c["files"], c["edited"], c["basis_changed"]), (["tests/test_a.py"], ["tests/test_a.py"], True))

    def test_what_the_settings_leave_out_was_not_run(self):
        name = "tests/test_b.py"
        for file, text in (("pytest.ini", "[pytest]\naddopts = -q --ignore={}\n"), ("tox.ini", "[pytest]\naddopts =\n  -q\n  --ignore={}\n"),
                           ("setup.cfg", "[tool:pytest]\naddopts = --ignore={}\n"),
                           ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '--ignore={}'\n"),
                           ("pyproject.toml", "[tool.pytest]\naddopts = ['--ignore={}']\n")):
            (self.root / file).write_text(text.format(name), encoding="utf-8")
            c = cv.summarize("pytest tests", self.root, self.root, [], [])
            self.assertEqual((c["left_out"], name in c["files"]), ([name], False), file)
            self.assertNotIn("left_out", cv.summarize("pytest -o addopts= tests", self.root, self.root, [], []), file)
            self.assertNotIn("left_out", cv.summarize("python -m unittest discover tests", self.root, self.root, [], []), file)
            (self.root / file).write_text("[pytest" if file.endswith("ini") else "[", encoding="utf-8")       # nobody can read it
            self.assertNotIn("left_out", cv.summarize("pytest tests", self.root, self.root, [], []), file)
            (self.root / file).unlink()
        (self.root / "tests/conftest.py").write_text("collect_ignore = ['test_b.py']\n", encoding="utf-8")
        c = cv.summarize("pytest tests/sub", self.root, self.root, [], [])
        self.assertEqual((c["may_leave_out"], "filtered" in c), (["tests/conftest.py"], False))
        self.assertIn("a list in tests/conftest.py may leave some out", cv.text(c))
        self.assertEqual(evidence({"check": {"passed": True, "covers": c}})["evidence_level"], "unverified")
        (self.root / "tests/conftest.py").unlink()
        (self.root / "tests/sub/pytest.ini").write_text("[pytest]\naddopts = --ignore=tests/sub/test_c.py\n", encoding="utf-8")
        self.assertEqual(cv.summarize("pytest tests/sub", self.root, self.root, [], [])["left_out"], ["tests/sub/test_c.py"])       # its own settings
        self.assertNotIn("left_out", cv.summarize("pytest tests", self.root, self.root, [], []))

    def test_a_file_that_is_left_out_was_not_run(self):
        whole = cv.summarize("pytest tests", self.root, self.root, [], [])
        self.assertGreater(whole["n_files"], 1)
        name = whole["files"][0]
        for opt in (f"--ignore={name}", f"--ignore {self.root / name}", f"--ignore-glob='*{name.rsplit('/', 1)[1]}'"):
            c = cv.summarize(f"pytest {opt} tests", self.root, self.root, [name], [])
            self.assertEqual((c["left_out"], c["n_files"]), ([name], whole["n_files"] - 1), opt)
            self.assertNotIn(name, c["files"])
            self.assertTrue(c["basis_changed"], opt)              # it may have run all the same (a second command, a duplicate name)
            self.assertIn(f"without {name}", cv.text(c))
        # what the command names is run although it is left out: pytest 9.1.1 does so
        for cmd in ("pytest --ignore=tests tests", "pytest --ignore=tests tests/test_a.py", "pytest --ignore-glob='*_a.py' tests/test_a.py::test_x"):
            self.assertNotIn("left_out", cv.summarize(cmd, self.root, self.root, [], []), cmd)
        for cmd in ("tests tests/sub/test_c.py", "tests/sub/test_c.py::test_x tests", "tests tests/sub"):       # one lies in the other
            c = cv.summarize("pytest --ignore=tests/sub " + cmd, self.root, self.root, ["tests/sub/test_c.py"], [])
            self.assertEqual((c["left_out"], c["basis_changed"]), (["tests/sub/test_c.py"], True), cmd)
        # what else is in the command may have run it, so an edit of it still counts
        for more in ("pytest tests/sub/test_c.py", "pytest tests", "pytest", "python tests/sub/test_c.py", "make test"):
            c = cv.summarize(f"pytest --ignore=tests/sub tests {'&' if more == 'make test' else '&&'} {more}", self.root, self.root, ["tests/sub/test_c.py"], [])
            self.assertEqual((c["left_out"], c.get("basis_changed")), (["tests/sub/test_c.py"], True), more)
        for cmd in ("python -m unittest tests.test_a && pytest --ignore=tests/test_a.py tests/test_b.py",
                    "pytest --ignore=tests/test_a.py tests/test_b.py ; python -m unittest tests.test_a"):
            c = cv.summarize(cmd, self.root, self.root, ["tests/test_a.py"], [])
            self.assertTrue(c["basis_changed"], cmd)
            self.assertEqual(evidence({"check": {"passed": True, "covers": c}})["evidence_level"], "unverified")
            self.assertEqual(cv.summarize(cmd, self.root, self.root, [], ["tests/test_a.py"])["written"], ["tests/test_a.py"], cmd)
        c = cv.summarize("pytest tests/* --ignore=tests/sub/test_c.py", self.root, self.root, ["tests/sub/test_c.py"], [])
        self.assertTrue(c["basis_changed"], c)
        c = cv.summarize("pytest --ignore=tests/sub/test_c.py tests/sub && pytest tests/sub/test_c.py", self.root, self.root, [], ["tests/sub/test_c.py"])
        self.assertTrue(c["own_tests_only"] and c["self_authored"], c)
        c = cv.summarize("pytest --ignore=tests/sub tests/sub/test_c.py", self.root, self.root, [], ["tests/sub/test_c.py"])
        self.assertTrue(c["own_tests_only"], c)
        c = cv.summarize("pytest --ignore-glob='*.py' tests", self.root, self.root, [], [])
        self.assertEqual(c["files"], [])
        self.assertEqual(evidence({"check": {"passed": True, "covers": c}})["evidence_level"], "unverified")

    def test_a_check_that_ran_none_is_no_evidence(self):
        c = cv.summarize("pytest --collect-only tests", self.root, self.root, [], [])
        self.assertTrue(c["none_ran"])
        self.assertIn("covers: nothing", cv.text(c))
        self.assertEqual(evidence({"check": {"passed": True, "covers": c}})["evidence_level"], "unverified")
        c = cv.summarize("pytest @more.txt tests", self.root, self.root, [], [])
        self.assertIn("reads its arguments", cv.text(c))

    def test_basis_changed_and_written(self):
        c = cv.summarize("pytest tests", self.root, self.root, ["tests/test_a.py", "other/test_z.py"],
                         ["tests/sub/test_c.py"])
        self.assertEqual(c["edited"], ["tests/test_a.py"])          # one outside what the check ran is not listed
        self.assertTrue(c["basis_changed"])
        self.assertEqual(c["written"], ["tests/sub/test_c.py"])
        self.assertNotIn("own_tests_only", c)
        t = cv.text(c)
        self.assertIn("covers: tests/test_a.py, tests/test_b.py, tests/sub/test_c.py |", t)
        self.assertNotIn(";", t)                        # the recap line uses ';' as its own separator
        self.assertEqual(cv.text(c, limit=2)[:32], "covers: tests/ (3 test files) | ")
        self.assertIn("basis changed: tests/test_a.py edited by the sub-agent", t)
        self.assertIn("written by the sub-agent: tests/sub/test_c.py", t)

    def test_only_its_own_tests(self):
        c = cv.summarize("pytest tests/sub/test_c.py", self.root, self.root, [], ["tests/sub/test_c.py"])
        self.assertTrue(c["own_tests_only"])
        self.assertNotIn("basis_changed", c)
        self.assertIn("only tests the sub-agent wrote", cv.text(c))

    def test_untouched_check_says_nothing_more(self):
        c = cv.summarize("pytest tests/test_b.py", self.root, self.root, ["tests/test_a.py"], ["tests/x/test_n.py"])
        self.assertEqual(set(c), {"files", "n_files"})
        self.assertEqual(cv.text(c), "covers: tests/test_b.py")

    def test_review_findings(self):
        # a filter runs only part of the file: shown (the audit's one C1 case was `-k doctor`)
        c = cv.summarize("pytest tests/test_a.py -k doctor", self.root, self.root, [], [])
        self.assertEqual(c["filtered"], ["-k doctor"])
        self.assertEqual(cv.text(c), "covers: tests/test_a.py (only -k doctor)")
        self.assertEqual(cv.summarize("pytest tests/test_a.py::test_x", self.root, self.root, [], [])["filtered"],
                         ["tests/test_a.py::test_x"])
        # redirections and option values are not paths; a folder walk keeps to pytest's file names
        for cmd in ("pytest -q 2>&1", "pytest -q > out.txt", "pytest --reruns 3 -q", "pytest --color yes"):
            c = cv.summarize(cmd, self.root, self.root, [], [])
            self.assertEqual(c["dirs"], ["."], cmd)
            self.assertNotIn("src/latest.py", c["files"])
            self.assertNotIn("tests/conftest.py", c["files"])
        # `unittest discover .` stays in the folder (it once became '/', the whole drive)
        c = cv.summarize("python -m unittest discover . -p 'test_a*.py'", self.root, self.root, [], [])
        self.assertEqual((c["files"], c["dirs"]), (["tests/test_a.py"], ["."]))
        # `cd sub && pytest ...`
        c = cv.summarize("cd tests && python -m pytest test_b.py", self.root, self.root, ["tests/test_b.py"], [])
        self.assertEqual((c["files"], c["basis_changed"]), (["tests/test_b.py"], True))
        # tests only added to an existing file, and a changed conftest above what ran
        c = cv.summarize("pytest tests/test_a.py", self.root, self.root, ["tests/conftest.py"], [], ["tests/test_a.py"])
        self.assertEqual((c["added_to"], c["edited"]), (["tests/test_a.py"], ["tests/conftest.py"]))
        self.assertIn("tests added by the sub-agent in tests/test_a.py", cv.text(c))
        self.assertNotIn("basis_changed", cv.summarize("pytest src", self.root, self.root, ["tests/conftest.py"], []))
        # a bare pytest does not count edited non-Python files
        self.assertNotIn("edited", cv.summarize("pytest", self.root, self.root, ["web/foo.test.js"], []))

    def test_added_to_tests(self):
        diff = ("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -3,0 +4,2 @@\n+def test_new():\n+    pass\n"
                "--- a/tests/test_b.py\n+++ b/tests/test_b.py\n@@ -1 +1 @@\n-    assert x\n+    assert y\n")
        self.assertEqual(cv.added_to_tests(diff), ["tests/test_a.py"])

    def test_new_tests_from_a_diff(self):
        diff = ("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@\n-x\n+y\n"
                "--- /dev/null\n+++ b/tests/test_new.py\n@@\n+def test_z(): pass\n"
                "--- /dev/null\n+++ b/src/new.py\n@@\n+x = 1\n")
        self.assertEqual(cv.new_tests(diff), ["tests/test_new.py"])


class TestReceipt(Env):
    """End to end with the fake Codex: the receipt, the recap line and the ledger row."""

    def setUp(self):
        super().setUp()
        self.g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.work / "test_a.py").write_text("import a\n\n\ndef test_x():\n    assert a.x in (1, 2)\n",
                                               encoding="utf-8")
        subprocess.run([*self.g, "add", "."], cwd=self.work, check=True)
        subprocess.run([*self.g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def go(self, writes, check):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     "--no-fallback", "--review", "off", "--check", check, "change x to 2 in a.py",
                     env={"FAKE_WRITE": writes})
        self.assertIn(r.returncode, (0, 2), r.stderr)
        return json.loads(r.stdout), r

    def ledger_check(self):
        rows = [json.loads(ln) for ln in (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()]
        return [r for r in rows if not r.get("type")][-1]["check"]

    def test_check_on_an_edited_test_is_flagged(self):
        py = sys.executable.replace("\\", "/")
        out, r = self.go(f"{self.work / 'a.py'}=x = 2\n;{self.work / 'test_a.py'}=import a\ndef test_x():\n    assert a.x == 2\n",
                         f'"{py}" -m pytest -q -p no:cacheprovider test_a.py')
        self.assertTrue(out["check"]["passed"], out)
        self.assertEqual(out["check"]["basis_changed"], ["test_a.py"])
        self.assertIn("covers: test_a.py | basis changed: test_a.py edited by the sub-agent", out["check"]["covers"])
        self.assertTrue(out["ok"])                                  # the verdict itself is unchanged
        self.assertIn("check=passed (covers: test_a.py | basis changed", r.stdout + r.stderr)
        lc = self.ledger_check()
        self.assertEqual((lc["covers_n"], lc.get("basis_changed")), (1, True))

    def test_check_on_untouched_tests(self):
        py = sys.executable.replace("\\", "/")
        out, _ = self.go(f"{self.work / 'a.py'}=x = 2\n", f'"{py}" -m pytest -q -p no:cacheprovider test_a.py')
        self.assertEqual(out["check"]["covers"], "covers: test_a.py")
        self.assertNotIn("basis_changed", out["check"])
        self.assertNotIn("basis_changed", self.ledger_check())

    def test_a_check_that_only_lists_the_tests_is_weak(self):
        py = sys.executable.replace("\\", "/")
        checks = [f'"{py}" -m pytest -q -p no:cacheprovider --collect-only test_a.py', f'"{py}" -m pytest -p no:cacheprovider test_a.py']
        (self.work / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        for i, check in enumerate(checks):
            if i:                                   # the same, by the project's own settings
                (self.work / "pytest.ini").write_text("[pytest]\naddopts = --collect-only\n", encoding="utf-8")
            out, _ = self.go(f"{self.work / 'a.py'}=x = {i + 2}\n", check)
            self.assertTrue(out["check"]["passed"], out)
            self.assertIn("test", out["check"]["weak"])
            self.assertIn("covers: nothing", out["check"]["covers"])
            rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
            self.assertEqual((check_status(rec), evidence(rec)["evidence_level"]), ("unconfirmed", "unverified"))


if __name__ == "__main__":
    unittest.main()
