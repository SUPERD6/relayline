"""Did the check test what was changed: real Git and commands in disposable repositories, fake agent CLIs."""
import os
import sys
from unittest import mock

import pytest

from ccx import assessment, automerge, check_baseline, check_reach, workspace, worktree_files
from ccx.config import Paths
from test_adapters import AdapterEnv
from test_check_baseline import git

PY = f'"{sys.executable}"'
CALC = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
SAYS = "print('1 test passed')\n"          # a test script that prints nothing is not known to have tested anything (#2314)
TEST = "import calc\nassert calc.add(2, {}) == {}\n" + SAYS


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "work"
    (root / "tests").mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    write(root, {".gitignore": "__pycache__/\nlib/\n", "calc.py": CALC, "other.py": "A = 1\n", "tests/old.py": TEST.format(0, 2)})
    git(root, "add", ".")
    git(root, "commit", "-qm", "start")
    return root


def write(root, files):
    for name, text in files.items():
        f = root / name
        if text is None:
            f.unlink()
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8", newline="")


def looked(repo, files, cmd=f"{PY} tests/test_new.py", *, setting="reach", cwd=None, before=None, runner=workspace.run_check,
           then=lambda: None, **more):
    """The check of a run that made `files`: what its record says, and the Checks."""
    write(repo, before or {})
    cwd, run_dir, record = cwd or repo, repo.parent / "run", {}
    run_dir.mkdir(exist_ok=True)
    snap = workspace.undo_snapshot(cwd)
    write(repo, files)
    then()
    # Python goes by size and whole seconds: a file written twice in one second would run as compiled the first time
    with mock.patch.dict(os.environ, PYTHONPATH=".", PYTHONDONTWRITEBYTECODE="1"):
        checks = check_baseline.Checks({"defaults": {}, "check": {"sensitivity": setting}}, cwd, run_dir, record, runner, True,
                                       reach=lambda: check_reach.before(checks, cwd, snap), **more)
        return checks(cmd), checks


NEW_TEST = {"tests/test_new.py": TEST.format(3, 5)}


@pytest.mark.parametrize("files,reached,why", [
    ({"calc.py": FIXED, **NEW_TEST}, "yes", "it does not pass with 1 changed file as before the run"),
    ({"calc.py": FIXED, "more.py": "B = 2\n", **NEW_TEST}, "yes", "2 changed files"),
    ({"calc.py": None, "sums.py": FIXED, "tests/test_new.py": "import sums\n" + SAYS}, "yes", "2 changed files as before the run (1 of them new, so not there)"),
    ({"other.py": "A = 2\n", "tests/test_new.py": "import calc\n" + SAYS}, "no", "it passes with 1 changed file as before the run too"),
    ({"more.py": "B = 2\n", "tests/test_new.py": "import calc\n" + SAYS}, "no", "1 changed file as before the run (1 of them new, so not there) too"),
    ({"tests/test_new.py": "import calc\n" + SAYS}, "unknown", "nothing but tests, or files the command names, was changed"),
    ({"README.md": "words\n", "tests/test_new.py": "import calc\n" + SAYS}, "unknown", "nothing but documents and tests"),
])
def test_the_change_is_taken_out_and_the_same_command_runs_again(repo, files, reached, why):
    check, checks = looked(repo, files)
    assert (check["passed"], check["reached"]) == (True, reached), check
    assert why in check["reached_why"]
    assert bool(check.get("weak")) == (reached == "no")
    assert {n: (repo / n).read_text() if (repo / n).exists() else None for n in files} == files      # the folder is not touched
    assert not list(checks.run_dir.glob("baseline-tree-*"))
    assert len(checks.record["checks"]) == 1


def test_a_failure_behind_exit_code_0_is_no_pass_without_the_change(repo):
    """`pytest | tail` ends with 0 there too, and its report says that the test failed."""
    says = "import calc\nprint('1 passed in 0.1s' if calc.add(2, 3) == 5 else '1 failed in 0.1s')\n"
    check, _ = looked(repo, {"calc.py": FIXED, "tests/test_new.py": says})
    assert (check["passed"], check["reached"]) == (True, "unknown") and not check.get("weak"), check
    assert "its report says that a test failed" in check["reached_why"]


@pytest.mark.parametrize("by", ["mv", "commit"])
def test_a_rename_git_knows_of_puts_the_old_file_back(repo, by):
    """Renamed and nothing else: the check passes before and after. Without the old file it would fail for that alone."""
    write(repo, {"use.py": "import calc\n", "tests/both.py": "import use\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "use")

    def rename():
        git(repo, "mv", "calc.py", "sums.py")
        write(repo, {"use.py": "import sums\n"})
        if by == "commit":
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "renamed")
    check, _ = looked(repo, {}, f"{PY} tests/both.py", then=rename)
    assert (check["reached"], check["passed"]) == ("no", True), check
    assert "3 changed files" in check["reached_why"]


@pytest.mark.parametrize("cmd,files", [
    ("verify.py", {"calc.py": FIXED, "verify.py": "print(1)\n"}),                          # new: not there without the change
    ("other.py", {"calc.py": FIXED, "other.py": "import calc\nassert calc.add(1, 1) == 2\n"}),
    ("-m tools.verify", {"calc.py": FIXED, "tools/verify.py": "print(1)\n"}),
    ("-m tools.verify", {"calc.py": FIXED, "tools/verify/__main__.py": "print(1)\n"}),
    ("-m tool", {"tool/__init__.py": "", "tool/__main__.py": "print(1)\n"})])        # the program is the change
def test_what_the_command_names_is_kept_like_a_test(repo, cmd, files):
    check, _ = looked(repo, files, f"{PY} {cmd}")
    if cmd == "other.py":
        assert check["reached"] == "yes" and "1 changed file " in check["reached_why"]
    else:
        assert check["reached"] == "unknown" and "was not taken out" in check["reached_why"], check


def test_the_program_the_command_runs_was_changed_too(repo):
    """It stays, so passing without the rest says nothing about it."""
    check, _ = looked(repo, {"calc.py": FIXED, "other.py": "A = 2\nassert A == 2\n"}, f"{PY} other.py")
    assert check["reached"] == "unknown" and "names other.py" in check["reached_why"] and not check.get("weak")


@pytest.mark.parametrize("name", ["CMakeLists.txt", "go.mod", "justfile", "Taskfile.yml", "web/package-lock.json", "All.sln", "Cargo.lock", "app/build.gradle.kts",
                                  "requirements-dev.txt"])
def test_a_build_file_or_dependencies_leave_it_open(repo, name):
    """Put back, new tests are not built; kept, the code may not be: neither copy tells."""
    ran = []

    def counts(cmd, cwd, *args, **kwargs):
        ran.append(cwd)
        return workspace.run_check(cmd, cwd, *args, **kwargs)
    check, _ = looked(repo, {name: "x", "calc.py": FIXED, **NEW_TEST}, runner=counts)
    assert check["reached"] == "unknown" and "build file" in check["reached_why"] and ran == [repo]


def test_files_of_before_that_are_tracked_now_leave_it_open(repo):
    """`git add -A` takes the user's own files along."""
    check, _ = looked(repo, {"calc.py": FIXED, "tests/test_new.py": "import mine\n"}, before={"mine.py": "B = 1\n"},
                      then=lambda: (git(repo, "add", "-A"), git(repo, "commit", "-qm", "all")))
    assert check["reached"] == "unknown" and "there before the run, untracked" in check["reached_why"]


def test_an_untracked_file_the_check_writes_is_no_change_of_the_run(repo):
    test = TEST.format(3, 5) + "open('data.db', 'a').write('x')\n"
    check, _ = looked(repo, {"calc.py": FIXED, "tests/test_new.py": test}, before={"data.db": "x"})
    assert check["reached"] == "yes", check


def test_a_command_that_could_test_nothing_there_is_no_answer(repo):
    def broken(cmd, cwd, *args, **kwargs):
        return workspace.run_check(cmd, cwd, *args, **kwargs) if cwd == repo else {"passed": False, "exit": 4, "broken": True}
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=broken)
    assert check["reached"] == "unknown" and "could not test anything" in check["reached_why"]


@pytest.mark.parametrize("text", ['def add(a, b):\n    """\n    >>> add(1, 1)\n    2\n    """\n    return a + b\n',
                                  FIXED + "# [Fact]\n", FIXED + "#[cfg(test)]\n"])
def test_tests_in_the_file_they_test_leave_it_open(repo, text):
    """Taken out with the code, they cannot fail."""
    check, _ = looked(repo, {"calc.py": text, "tests/test_new.py": "import calc\n" + SAYS})
    assert check["reached"] == "unknown" and "same changed file" in check["reached_why"] and not check.get("weak")


@pytest.mark.parametrize("name", ["src/__snapshots__/x.snap", "pkg/testdata/x.json", "Calc.Tests/Sum.cs", "Calc.UnitTests/TestData/x.json", "src/CalcTests.cs"])
def test_what_tests_compare_with_is_kept_too(repo, name):
    check, _ = looked(repo, {name: "new", "tests/test_new.py": "import calc\n"})
    assert "nothing but tests" in check["reached_why"]


def test_what_the_check_itself_writes_is_no_change_of_the_run(repo):
    test = "from pathlib import Path\nPath('coverage.dat').write_text('x')\n"
    check, _ = looked(repo, {"README.md": "words\n", "tests/test_new.py": test})
    assert check["reached"] == "unknown" and "documents" in check["reached_why"]


@pytest.mark.parametrize("cmd", ["cd /d/work/repo && npm test", "cd ~/repo && npm test", "npm --prefix $HOME/repo test", "C:\\repo\\t.exe",
                                 "docker exec app pytest", "curl -f localhost:3000"])
def test_a_command_that_may_lead_out_of_the_copy_is_not_called_blind(repo, cmd):
    def elsewhere(cmd, cwd, *args, **kwargs):
        return {"cmd": cmd, "passed": True, "exit": 0}                     # no Python: nothing says which files it used
    check, _ = looked(repo, {"calc.py": FIXED}, cmd, runner=elsewhere)
    assert check["reached"] == "unknown" and "outside the copy" in check["reached_why"]
    write(repo, {"calc.py": CALC})
    check, _ = looked(repo, {"calc.py": FIXED}, "npm test > /dev/null", runner=elsewhere)
    assert check["reached"] == "no"


def test_links_are_not_followed_out_of_the_copy(repo):
    git(repo, "update-index", "--add", "--cacheinfo", "120000," + git(repo, "hash-object", "-w", "calc.py") + ",link")
    git(repo, "commit", "-qm", "link")
    git(repo, "update-index", "--skip-worktree", "link")
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST})
    assert check["reached"] == "unknown" and "symlinks" in check["reached_why"]


def test_a_copy_that_stays_is_said_and_each_look_keeps_its_logs(repo, monkeypatch):
    monkeypatch.setattr(check_baseline, "remove_tree", lambda path: (_ for _ in ()).throw(OSError("in use")))
    check, checks = looked(repo, {"calc.py": FIXED, **NEW_TEST})
    assert check["reached"] == "yes" and check["reached_why"].count("a copy could not be removed: ") == 2
    assert {"check.1.without.stdout.log", "check.1.with.stdout.log"} <= {f.name for f in checks.run_dir.iterdir()}


def test_off_it_runs_the_command_once(repo):
    for setting in ("off", "warn"):
        ran = []

        def once(cmd, cwd, *args, **kwargs):
            ran.append(cwd)
            return workspace.run_check(cmd, cwd, *args, **kwargs)
        check, _ = looked(repo, NEW_TEST | {"calc.py": FIXED}, setting=setting, runner=once, start={"status": "Unknown"})
        assert "reached" not in check and ran == [repo]
        assert check_reach.of(check) == ("unknown", check_reach.NOT_LOOKED)
        write(repo, {"calc.py": CALC, "tests/test_new.py": None})


def test_a_check_that_failed_is_not_asked(repo):
    check, _ = looked(repo, NEW_TEST)
    assert check["passed"] is False and "reached" not in check and check_reach.of(check) is None


def test_what_a_copy_does_not_have_leaves_it_open(repo):
    """An ignored folder of installed libraries, say."""
    check, _ = looked(repo, {"calc.py": FIXED, "tests/test_new.py": "import calc, sys\nsys.path.insert(0, 'lib')\nimport dep\n" + SAYS},
                      before={"lib/dep.py": ""})
    assert check["reached"] == "unknown" and "not pass with the change either" in check["reached_why"]
    assert not check.get("weak")


def test_code_of_the_folder_itself_in_the_copy_leaves_it_open(repo):
    test = f"import sys\nsys.path.insert(0, {str(repo)!r})\n" + TEST.format(3, 5)
    check, _ = looked(repo, {"calc.py": FIXED, "tests/test_new.py": test.replace("import calc", "sys.path.remove('.') if '.' in sys.path "
                                                                                "else None\nimport calc")})
    assert check["reached"] == "unknown" and "code of the folder itself" in check["reached_why"]


def test_a_changed_file_git_did_not_track_leaves_it_open(repo):
    check, _ = looked(repo, {"calc.py": FIXED, "notes.py": "new\n", **NEW_TEST}, before={"notes.py": "old\n"})
    assert check["reached"] == "unknown" and "did not track" in check["reached_why"]


def test_what_was_changed_before_the_run_stays(repo):
    """Uncommitted work and files of before are not the run's change: they are there both times."""
    check, _ = looked(repo, {"calc.py": FIXED + "# more\n", **NEW_TEST}, before={"calc.py": FIXED, "mine.py": "C = 3\n"})
    assert check["reached"] == "no"
    check, _ = looked(repo, {"other.py": "A = 7\n", "tests/test_new.py": "import mine, other\nassert other.A == 7 and mine.C == 3\n"})
    assert check["reached"] == "yes"


def test_a_commit_of_the_run_counts(repo):
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, then=lambda: (git(repo, "add", "."), git(repo, "commit", "-qm", "work")))
    assert check["reached"] == "yes"


def test_in_a_folder_of_the_repository(repo):
    (repo / "sub").mkdir()
    check, _ = looked(repo, {"sub/calc.py": FIXED, "sub/test_new.py": TEST.format(3, 5)}, f"{PY} test_new.py", cwd=repo / "sub")
    assert check["reached"] == "yes"
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "sub")
    check, _ = looked(repo, {"sub/calc.py": FIXED + "# more\n", "beside.py": "B = 2\n"}, f"{PY} test_new.py", cwd=repo / "sub")
    assert check["reached"] == "unknown" and "outside the folder of the run" in check["reached_why"]


def test_names_git_would_read_as_patterns(repo):
    """`:other.py` goes back; `other.py`, which Git would take it for, is what the command names and stays."""
    name = ":other.py" if os.name != "nt" else "[o]ther.py"
    write(repo, {name: "A = 0\n", "other.py": "raise SystemExit(1)\n"})
    git(repo, "add", "--", ".")
    git(repo, "commit", "-qm", "names")
    check, _ = looked(repo, {name: "A = 1\n", "other.py": "print(1)\n"}, f"{PY} other.py")
    assert check["reached"] == "unknown" and "names other.py" in check["reached_why"], check


def test_compiled_files_are_no_change(repo):
    write(repo, {".gitignore": ""})
    check, _ = looked(repo, {"__pycache__/calc.cpython-313.pyc": "x", "__pycache__/calc.add.py313.nbi": "x", "tests/test_new.py": "import calc\n"})
    assert check["reached"] == "unknown" and "nothing but tests" in check["reached_why"], check
    check, _ = looked(repo, {"__pycache__/calc.cpython-313.pyc": "y", "calc.py": FIXED, "tests/test_new.py": TEST.format(3, 5)})
    assert check["reached"] == "yes", check                                    # there before, untracked, and written again
    check, _ = looked(repo, {"tool/__init__.py": "", "tool/__pycache__/x.cpython-313.pyc": "x", "tests/test_new.py": "import tool\n"})
    assert check["reached"] == "yes", check


def test_a_name_that_only_ends_like_tests_is_code(repo):
    check, _ = looked(repo, {"contests.py": "A = 1\n", "tests/test_new.py": "import contests\n"})
    assert check["reached"] == "yes", check


def test_before_the_first_commit(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {"calc.py": CALC})
    git(root, "add", ".")
    check, _ = looked(root, {"calc.py": FIXED, **NEW_TEST})
    assert check["reached"] == "yes", check


def test_a_new_folder_is_gone_with_its_files(repo):
    check, _ = looked(repo, {"made/deep/b.py": "B = 1\n", "tests/test_new.py": "import os\nassert os.path.isdir('made')\n"})
    assert check["reached"] == "yes"


def test_stopped_or_out_of_time_is_no_answer(repo):
    stop = repo.parent / "stop.request"

    def stops(cmd, cwd, *args, **kwargs):
        out = workspace.run_check(cmd, cwd, *args, **kwargs)
        stop.write_text("")
        return out
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=stops, stop_file=stop)
    assert (check["passed"], check["reached"]) == (True, "unknown") and "ccx stop" in check["reached_why"]
    stop.unlink()

    def slow(cmd, cwd, *args, **kwargs):
        return workspace.run_check(cmd, cwd, *args, **kwargs) if cwd == repo else {"passed": False, "exit": -1}
    write(repo, {"calc.py": CALC, "tests/test_new.py": None})
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=slow)
    assert check["reached"] == "unknown" and "did not run to its end" in check["reached_why"]
    write(repo, {"calc.py": CALC, "tests/test_new.py": None})

    def ended(cmd, cwd, *args, **kwargs):
        return workspace.run_check(cmd, cwd, *args, **kwargs) if cwd == repo else {"passed": False, "exit": 1, "stopped": True}
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=ended)
    assert check["reached"] == "unknown" and "ccx stop" in check["reached_why"]


def test_git_settings_changed_in_the_copy_end_it(repo):
    """No answer, and no second run there: ccx gives no git command from then on (#1656)."""
    ran = []

    def runner(*args, **kwargs):
        ran.append(args)
        if len(ran) == 2:
            checks[0].record["git_held"] = ["core.fsmonitor"]
        return workspace.run_check(*args, **kwargs)

    checks = []
    real = check_reach.before
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(check_reach, "before", lambda c, *a: checks.append(c) or real(c, *a))
        chk, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=runner)
    assert check_reach.of(chk)[0] == "unknown" and len(ran) == 2, chk


def test_ccx_own_files_changed_there_count_against_the_check(repo):
    def meddles(cmd, cwd, *args, **kwargs):
        return workspace.run_check(cmd, cwd, *args, **kwargs) | ({} if cwd == repo else {"own_files_changed": ["settings"]})
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST}, runner=meddles)
    assert check["passed"] is False and check["broken"] and check["reached"] == "unknown"


def test_git_trouble_never_fails_the_run(repo, monkeypatch):
    def no(*args):
        raise OSError("git commit-tree failed")
    monkeypatch.setattr(check_reach, "pinned", no)
    check, _ = looked(repo, {"calc.py": FIXED, **NEW_TEST})
    assert check["passed"] and check["reached"] == "unknown" and "commit-tree" in check["reached_why"]
    check_reach.look(check, None, repo, None, None)
    assert check["reached_why"] == "no snapshot from before the run"


class TestRun(AdapterEnv):
    def setUp(self):
        super().setUp()
        (self.work / "tests").mkdir(parents=True, exist_ok=True)
        write(self.work, {".gitignore": ".ccx/\n__pycache__/\n", "state.txt": "old", "see.py": "assert open('state.txt').read() == 'new'\n",
                          "blind.py": "print(1)\n"})
        git(self.work, "init", "-q")
        git(self.work, "config", "core.autocrlf", "false")
        git(self.work, "add", ".")
        git(self.work, "commit", "-qm", "start")

    def ran(self, check):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", "off", "--no-fallback",
                     "--check", f"{PY} {check}", "change state.txt", env={"FAKE_WRITE": "state.txt=new"})
        return out, self.rec(out["run_id"])

    def test_the_receipt_and_the_merge_go_by_it(self):
        out, rec = self.ran("see.py")
        self.assertEqual(check_reach.of(rec["check"])[0], "unknown")                        # as shipped: nobody looked
        self.assertNotIn("reached", out["check"])
        self.j("config", "set", "check.sensitivity", "reach")
        (self.work / "state.txt").write_text("old")
        out, rec = self.ran("see.py")
        self.assertEqual((out["check"]["reached"], assessment.check_status(rec)), ("yes", "passed"), out["check"])
        self.assertIn("(did it test the change: yes)", out["recap"])
        (self.work / "state.txt").write_text("old")
        out, rec = self.ran("blind.py")
        self.assertEqual((out["check"]["reached"], out["check"]["passed"], assessment.check_status(rec)), ("no", True, "weak"))
        self.assertIn("UNVERIFIED", out["recap"] + out.get("headline", ""))
        merge = automerge.merge(Paths(self.hub), rec["run_id"], {"level": "L2"})
        self.assertIn("the check is weak here (it passes without this change too)", merge["why_not"])
        self.assertNotIn("check_sensitivity", rec)


if __name__ == "__main__":
    pytest.main([__file__])


def test_the_copy_has_the_dependencies_the_project_names(repo):
    """Else no check of such a project could say anything: it fails in the copy, with the change too."""
    write(repo, {".gitignore": "__pycache__/\nnode_modules/\n.env\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ignore")
    dep = {"node_modules/dep/dep.py": "OK = 1\n", ".env": "KEY=1\n"}
    test = {"tests/test_new.py": "import sys\nsys.path.insert(0, 'node_modules/dep')\nimport dep\n" + TEST.format(3, 5)}
    check, _ = looked(repo, {"calc.py": FIXED, **test}, before=dep)
    assert (check["passed"], check["reached"]) == (True, "unknown")
    check, _ = looked(repo, {"calc.py": FIXED + "# again\n", **test}, before={"calc.py": CALC, ".worktreeinclude": "node_modules/\n.env\n"})
    if os.name == "nt" and check["reached"] == "unknown" and not os.environ.get("CI"):
        pytest.skip("this account cannot make symbolic links")
    assert (check["reached"], check.get("weak")) == ("yes", None), check["reached_why"]
    check, _ = looked(repo, {"other.py": "A = 2\n"}, before={"calc.py": FIXED})
    assert check["reached"] == "no", check["reached_why"]           # from the folder itself came only what is installed
    assert (repo / "node_modules/dep/dep.py").is_file()             # the copy is gone, and nothing else


def test_a_failure_before_the_work_says_nothing_when_the_copy_lacks_a_file(repo):
    write(repo, {".gitignore": "__pycache__/\n.env\n", ".worktreeinclude": ".env\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ignore")
    write(repo, {".env": "KEY=1\n"})
    start = check_baseline.capture(repo)
    (repo.parent / "run").mkdir()
    out = check_baseline.run_baseline(start, f"{PY} -c \"open('.env')\"", repo.parent / "run", 60, workspace.run_check)
    assert (out["status"], out["reason"]) == ("Unknown", "named in .worktreeinclude but not in the worktree: .env: may hold keys")


def test_it_says_nothing_either_when_only_the_first_checkout_has_that_file(repo):
    """`ccx run --worktree`: the key stayed behind there, so it is not in the folder the copy is made from."""
    test_a_failure_before_the_work_says_nothing_when_the_copy_lacks_a_file(repo)
    wt = repo.parent / "wt"
    git(repo, "worktree", "add", "-q", "-b", "w", str(wt))
    record = {"worktree_files": worktree_files.bring(repo, wt)}
    (repo.parent / "run2").mkdir()
    checks = check_baseline.Checks({"defaults": {}, "check": {"baseline": "on_fail"}}, wt, repo.parent / "run2", record,
                                   workspace.run_check, enabled=True)
    checks(f"{PY} -c \"open('.env')\"")
    assert record["check_baseline"]["status"] == "Unknown" and ".env: may hold keys" in record["check_baseline"]["reason"]


def test_the_list_is_the_one_from_before_the_work(repo):
    """A run that takes a line out of it does not make the copy fail for want of what the line named."""
    write(repo, {".gitignore": "__pycache__/\n*.local\n", ".worktreeinclude": "a.local\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ignore")
    write(repo, {"a.local": "1\n"})
    (repo.parent / "run").mkdir()
    checks = check_baseline.Checks({"defaults": {}, "check": {"baseline": "on_fail"}}, repo, repo.parent / "run", record := {},
                                   workspace.run_check, enabled=True)
    write(repo, {".worktreeinclude": "*.txt\n", "new.txt": "of the work\n"})
    checks(f"{PY} -c \"open('a.local'); assert not __import__('os').path.exists('new.txt')\"")
    assert record["check_baseline"]["status"] == "Pass"
    git(repo, "rm", "-qf", "--cached", ".worktreeinclude")
    git(repo, "commit", "-qm", "no list")
    (repo / ".worktreeinclude").unlink()
    (repo / "new.txt").unlink()
    (repo.parent / "run2").mkdir()
    checks = check_baseline.Checks({"defaults": {}, "check": {"baseline": "on_fail"}}, repo, repo.parent / "run2", record := {},
                                   workspace.run_check, enabled=True)
    write(repo, {".worktreeinclude": "a.local\n"})                    # one that the run wrote
    checks(f"{PY} -c \"assert not __import__('os').path.exists('a.local')\"")
    assert record["check_baseline"]["status"] == "Pass"


def test_a_new_file_of_the_work_that_the_list_names_is_not_missing(repo):
    write(repo, {".gitignore": "__pycache__/\n*.local\n", ".worktreeinclude": "conf/\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ignore")
    start = check_baseline.capture(repo)
    write(repo, {"conf/new.json": "{}\n"})
    (repo.parent / "run").mkdir()
    out = check_baseline.run_baseline(start, f"{PY} -c \"import json; assert 0\"", repo.parent / "run", 60, workspace.run_check)
    assert out["status"] == "Fail"
