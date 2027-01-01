"""#2314: a check that passed without a test, or whose output does not show that one ran, is no passed check."""

import sys
import time

import pytest

from ccx import testsran
from ccx.assessment import check_status
from ccx.verdicts import evidence
from ccx.workspace import run_check

PY = sys.executable.replace("\\", "/")
PYTEST = f'"{PY}" -B -m pytest -p no:cacheprovider'
UNITTEST = f'"{PY}" -B -m unittest'
REAL = "def test_real():\n    assert 1 + 1 == 2\n"
SKIP = "import pytest\n\n\n@pytest.mark.skip\ndef test_skipped():\n    assert False\n"
CASE = "import unittest\n\n\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n"
CASE_SKIPPED = CASE.replace("    def", "    @unittest.skip('offline')\n    def")


def ran(folder, cmd):
    """(what the check says of its tests, the record of a run that had it)"""
    check = run_check(cmd, folder)
    assert check["exit"] == 0 and check["passed"], check
    state = "no" if check.get("none_ran") else "unknown" if check.get("unconfirmed") else "yes"
    rec = {"ok": True, "mode": "write", "kind": "ok", "result": {"status": "done"}, "check": check}
    assert (check_status(rec), evidence(rec) is None) == (("passed", False) if state == "yes" else ("unconfirmed", True))
    assert bool(check.get("note")) == (state != "yes")
    return state


# ---- two pytest runs in one command (the issue has these and more), with a settings file that only lists -------------------------------------------
@pytest.mark.parametrize("cmd", ["{0} --co -qq && {0}", "{0} --co -qq && {0} -qq", "{0} -qq && {0} --co"])
@pytest.mark.parametrize("lists", [True, False])
def test_two_runs_in_one_command(tmp_path, monkeypatch, cmd, lists):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    (tmp_path / "test_x.py").write_text(REAL, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n" + "addopts = --collect-only\n" * lists, encoding="utf-8")
    state = ran(tmp_path, cmd.format(PYTEST))
    assert state in ("no", "unknown") if lists else state == "yes"


@pytest.mark.parametrize("cmd, state", [
    (f"{PYTEST} test_real.py", "yes"), (f"{PYTEST} -q test_real.py", "yes"), (f"{PYTEST} -qq test_real.py", "yes"),
    (f"{PYTEST} -v test_real.py", "yes"), (f"{PYTEST} -q test_real.py test_skip.py", "yes"),
    (f"{PYTEST} -qq test_real.py test_skip.py", "yes"), (f"{PYTEST} -qq -o console_output_style=count test_real.py", "yes"),
    (f"{PYTEST} --color=yes -qq test_real.py", "yes"), (f"{PYTEST} --color=yes test_real.py", "yes"),
    (f"{PYTEST} -q test_skip.py", "no"), (f"{PYTEST} -q test_skip.py && {PYTEST} -q test_skip.py", "no"),
    (f"{PYTEST} -qq test_skip.py", "unknown"), (f"{PYTEST} -q --collect-only", "no"),
    (f"{PYTEST} -q test_skip.py && {PYTEST} -q test_real.py", "yes"),
    (f"{PYTEST} -q test_real.py > out.txt", "unknown"), (f"{PYTEST} -qq -o console_output_style=classic test_real.py", "unknown"),
    (f"{UNITTEST} case_a", "yes"), (f"{UNITTEST} -v case_a", "yes"), (f"{UNITTEST} case_a case_skipped", "yes"),
    (f"{UNITTEST} case_skipped", "unknown"), (f"{UNITTEST} case_a 2> out.txt", "unknown"),
    (f'"{PY}" test_real.py', "unknown"),                 # defines a test and calls none
    (f'"{PY}" check.py', "yes"), (f'"{PY}" check.py && {PYTEST} -q --collect-only', "unknown"),
    (f'"{PY}" check.py && {PYTEST} -q test_real.py', "yes")])
def test_what_real_runs_say(tmp_path, monkeypatch, cmd, state):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    for name, text in (("test_real.py", REAL), ("test_skip.py", SKIP), ("case_a.py", CASE), ("case_skipped.py", CASE_SKIPPED),
                       ("check.py", "print('fine')\n"), ("pytest.ini", "[pytest]\n")):
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert ran(tmp_path, cmd) == state


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_what_a_skipped_test_prints_is_not_the_report(tmp_path, stream):
    (tmp_path / "test_loud.py").write_text(
        "import sys\nimport pytest\n\n\ndef test_a():\n    "
        f"print('\\n1 passed in 0.01s', file=sys.{stream})\n    pytest.skip('offline')\n", encoding="utf-8")
    assert ran(tmp_path, f"{PYTEST} -s -q test_loud.py") == "no"


# ---- a test failed, and the command ended with exit code 0 all the same -------------------------------------------------
FAILS = "def test_bad():\n    assert 1 + 1 == 3\n"


@pytest.mark.parametrize("cmd", [
    f"{PYTEST} -q || echo done", f"{PYTEST} -qq || echo done", f"{PYTEST} || echo done", f"{PYTEST} -q test_bad.py || {PYTEST} -q test_real.py",
    f"{UNITTEST} case_bad || echo done",
    *([] if sys.platform == "win32" else [f"{PYTEST} -q | tail -5", f"{PYTEST} -qq 2>&1 | tail -3", f"{PYTEST} -q; echo done", f"{PYTEST} -q || true",
                                          f"{PYTEST} -q | tee out.txt"])])
def test_a_failed_test_is_no_pass_whatever_the_exit_code(tmp_path, monkeypatch, cmd):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    for name, text in (("test_real.py", REAL), ("test_bad.py", FAILS), ("case_bad.py", CASE.replace("pass", "self.fail()")), ("pytest.ini", "[pytest]\n")):
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert ran(tmp_path, cmd) == "unknown"
    check = run_check(cmd, tmp_path)
    assert check["unconfirmed"].startswith("its report says that a test failed (") and check["note"] == testsran.NOTE_FAILED


@pytest.mark.parametrize("cmd, out, said", [
    ("go test ./... | tail -5", "--- FAIL: TestX (0.00s)\nFAIL\n", "(--- FAIL: TestX (0.00s))"), ("pytest -qq | tail -1", "FAILED test_a.py::test_bad - assert 0\n", "(FAILED test_a.py::test_bad - assert 0)"),
    ("npm test; echo", "not ok 1 - adds two\n", "(not ok 1 - adds two)"), ("make test || true", "==== 1 failed, 2 passed in 0.1s ====\n", "(1 failed, 2 passed in 0.1s)")])
def test_the_line_of_the_report_is_quoted(cmd, out, said):
    assert said in testsran.looked_at(cmd, out, "")["weak"]


def test_what_looks_like_a_key_is_not_quoted():
    key = "ghp_" + "a1B2" * 9
    assert key not in str(testsran.looked_at("npm test | tail", f"not ok 1 - logs in with {key}\n", ""))


def test_a_failure_that_is_expected_or_only_talked_about_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_x.py").write_text(
        "import pytest\n\n\n@pytest.mark.xfail\ndef test_known():\n    assert False\n\n\ndef test_talks():\n"
        "    print('\\n1 failed in 0.01s\\nFAILED a.py::b - no\\n  1 failing')\n", encoding="utf-8")
    assert ran(tmp_path, f"{PYTEST} -q") == ran(tmp_path, f"{PYTEST} -s -q") == ran(tmp_path, f"{PYTEST} -qq") == "yes"
    for cmd, said in (("! pytest -q", "1 failed in 0.1s\n"), ("! pytest -q | tail -5", "1 failed in 0.1s\n"), ("(! pytest -q bad.py)", "1 failed in 0.1s\n"),
                      ("cargo test", "ERROR my_crate::db: connection lost\ntest result: ok. 1 passed; 0 failed; 0 ignored\n"),
                      ("python manage.py test", "ERROR views.py - boom\nRan 3 tests in 0.1s\n\nOK\n"), ("python check.py", "1 failed login, 2 failed jobs\n"),
                      ("npm test", "retry: 1 failed request\n  3 passing (2ms)\n"), ("pytest -q", "ERROR app.py: 3 lost\n3 passed in 0.1s\n"),
                      ("make test", "ERROR app.py: 3 lost\n3 passed in 0.1s\n")):
        assert not testsran.looked_at(cmd, said, ""), cmd
    assert testsran.looked_at("! pytest -q bad.py; pytest -q | tail -5", "1 failed in 0.1s\n1 failed in 0.2s\n", "")      # the second should have passed


# ---- which commands say that they run tests --------------------------------------------------------------------------
@pytest.mark.parametrize("cmd", [
    "pytest", "uv run pytest", "timeout 60 pytest", "coverage run -m pytest", "py -3.12 -m unittest", "bash -lc 'cd x && pytest -q'",
    "npm test", "npm --prefix web test", "npm run test:unit", "CI=1 npm test", "(cd web && npm test)", "npx vitest run", "node --test",
    "cargo test", "cargo nextest run", "go test ./...", "./gradlew clean test", "mvn -q test", "make test", "make check",
    "npm t", "yarn workspace web test", "yarn workspace web run test", "yarn workspaces foreach -A run test", "pnpm recursive run test",
    "npm run lint-and-test", "pnpm typecheck-and-test", "npm run --silent test", "cargo --locked test", "yarn workspaces foreach --include web run test",
    "dotnet watch test", "cargo miri test", "npm --loglevel error test", "./gradlew :app:test", "./gradlew :app:core:check", "gradle testDebugUnitTest", "gradle :app:integrationTest",
    "gradle connectedDebugAndroidTest", "uv run --group ci pytest -qq -s", "docker compose run --rm ci npm test", "timeout 60 ./run-tests.sh",
    "timeout -k 5 60 bash -c 'npm test > log'", "uv run test_it.py", "uv run --with x python tests/run.py", "docker compose exec app sh -c 'pytest -qq -s'",
    "pdm run test", "uv run poe test", "python -m django test", "zig build test", "cargo +nightly test",
    "./gradlew check", "docker compose run web npm test", "npx nx run-many -t test", "find tests -name 'test_*.py' -exec pytest -qq -s {} +",
    "cargo test add", "go test ./... -run add", "pytest -q -k add > log.txt", "python test_a.py", "python -X utf8 tests/run.py", "./run-tests.sh", "python manage.py test", "docker compose exec app pytest"])
def test_a_test_command_that_prints_nothing_is_not_known(cmd):
    assert testsran.answer(cmd) == ("unknown", testsran.NOT_SEEN)


@pytest.mark.parametrize("cmd", [
    "python check.py", "true", "exit 0", "make", "make -C test all", "npm run build", "npm install jest", "npm ci",
    "uv add pytest", "poetry add pytest", "yarn workspace web add jest", "uv tool install pytest", "npm run build -- --mode test",
    "ng build --configuration test", "python manage.py makemigrations --check --settings config.settings_test", "uv run bandit -r src tests",
    "uv run python scripts/seed.py test", "gradle testClasses", "python -m pip install pytest", "gradle assembleAndroidTest", "gradle compileTestJava",
    "timeout 60 ./build.sh", "uv run", "uv run check.py", "timeout 60", "npm run lint:test", "cargo clippy test", "docker compose exec app sh -c 'make build'",
    "npm run lint tests", "dart analyze test", "uv run ruff check tests", "poetry run pylint tests", "rails db:test:prepare", "find tests -name x", "cargo build --tests",
    "cargo check", "mvn package -DskipTests", "git diff --check", "ruff check tests/test_a.py", "python -m py_compile test_a.py",
    "node --check a.test.js", "eslint a.test.js", "tsc -p jest.config.json", "pip install pytest", "python -m pip install pytest",
    "grep -q pytest setup.cfg", "test -f x", "[ -f test_a.py ]", "python -c 'import test'", "echo pytest"])
def test_a_command_that_does_not_say_so_is_taken_at_its_exit_code(cmd):
    assert testsran.answer(cmd, "fine\n") == ("", "")


def test_a_line_that_only_looks_like_a_report_is_none():
    for said in ("3 files checked in 0.2s\n", "10 records loaded in 0.5s\n", "2 skipped rows in 0.1s\n", "0 errors in 0.4s\n", "12 warnings in 3.4s\n"):
        assert testsran.answer("python check.py", said) == ("", ""), said
        assert testsran.answer("python -m unittest", said, "Ran 3 tests in 0.6s\n\nOK\n").ran == "yes", said
        assert testsran.answer("pytest", said + "3 passed in 0.6s\n").ran == "yes", said
        assert testsran.answer("pytest", "3 passed in 0.6s\n", said).ran == "yes", said
    assert testsran.answer("python -m unittest", "1 passed in 0.1s\n", "Ran 0 tests in 0.0s\n\nOK\n").ran == "no"


@pytest.mark.parametrize("line", ["." * 100_000, "." * 900, "a:" * 450, "xX" * 450, "1 failed, " * 90, "FAILED " * 140, "Executed 1 of 1 " * 60, "a > " * 220, "x::" + "a PASSED " * 100, "3 passed, " * 90, '{"Action":"pass"' * 50])
def test_a_long_output_is_read_in_no_time(line):
    text = (line + "\n") * (1_000_000 // len(line))
    began = time.monotonic()
    assert testsran.answer("make test", text, text).ran == "unknown"
    assert not testsran.one_failed(text)
    assert time.monotonic() - began < 20                                    # a second here; hours if it went by the square


@pytest.mark.parametrize("word", ["a_" * 5000, "a:" * 5000, "a-" * 5000 + "!", "a." * 5000, "assembleA" * 1000])
def test_a_long_word_in_the_command_is_read_in_no_time(word):
    began = time.monotonic()
    assert testsran.answer(f"cargo nextest run {word}").ran == "unknown"
    assert testsran.answer(f"cargo {word}").ran == testsran.answer(f"gradle {word}").ran == ""
    assert time.monotonic() - began < 20


def test_but_not_when_all_it_prints_is_a_report_of_no_test():
    assert testsran.answer("python check.py", "no tests ran in 0.01s\n").ran == "unknown"
    assert testsran.answer("python check.py", "no tests ran in 0.01s\n1 passed in 0.01s\n").ran == "yes"


# ---- the reports of other runners, as they print them. Those marked * were copied from a real run on 2026-12-30 ------
REPORTS = [
    ("npx jest", "Tests:       1 skipped, 1 passed, 2 total\n", True), ("npx jest", "Tests:       1 skipped, 1 total\n", False),               # *
    ("npx jest", "No tests found, exiting with code 0\n", False),                                                                          # *
    ("npx vitest run", " Test Files  1 passed (1)\n      Tests  1 passed | 1 skipped (2)\n", True),                                        # *
    ("npx vitest run", " Test Files  1 skipped (1)\n      Tests  1 skipped (1)\n", False),                                                 # *
    ("npx turbo run test", "web:test:       Tests  3 passed (3)\n", True),
    ("npx mocha", "  1 passing (2ms)\n  1 pending\n", True), ("npx mocha", "  0 passing (1ms)\n  1 pending\n", False),                      # *
    ("npx jasmine", "2 specs, 0 failures, 1 pending spec\n", True), ("npx jasmine", "1 spec, 0 failures, 1 pending spec\n", False),        # *
    ("npx ava", "  1 test passed\n", True), ("npx ava", "  1 test skipped\n", False),                                                      # *
    ("npx playwright test", "  1 passed (1.2s)\n", True), ("npx playwright test", "  1 skipped\n", False),
    ("node --test", "# Subtest: x\nok 1 - x\n# tests 1\n# pass 1\n# fail 0\n", True),                                                      # *
    ("node --test", "ok 1 - x # SKIP\n# tests 1\n# pass 0\n# skipped 1\n", False),                                                         # *
    ("node --test", "# Subtest: empty.test.js\nok 1 - empty.test.js\n# tests 1\n# pass 1\n", False),        # * a file with no test in it
    ("node --test", "1..0\n# tests 0\n# pass 0\n", False),                                                                                 # *
    ("node a.test.js", "TAP version 13\n# x\nok 1 should be truthy\n\n1..1\n# tests 1\n# pass  1\n", True),                                # *
    ("bun test", "\n 1 pass\n 0 fail\nRan 1 test across 1 file. [131.00ms]\n", True),                                                      # *
    ("bun test", "\n 0 pass\n 1 skip\n 0 fail\nRan 1 test across 1 file. [3.00ms]\n", False),                                              # *
    ("cargo test", "test result: ok. 1 passed; 0 failed; 0 ignored\ntest result: ok. 0 passed; 0 failed; 0 ignored\n", True),              # *
    ("cargo test", "running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 1 filtered out\n", False),              # *
    ("go test ./...", "ok  \tex/a\t(cached)\n?   \tex/b\t[no test files]\n", True),                                                        # *
    ("go test ./b", "?   \tex/b\t[no test files]\n", False), ("go test ./a", "ok  \tex/a\t0.002s [no tests to run]\n", False),             # *
    ("go test -v ./c", "=== RUN   TestC\n--- SKIP: TestC (0.00s)\nPASS\nok  \tex/c\t0.002s\n", False),                                     # *
    ("mvn test", "[WARNING] Tests run: 2, Failures: 0, Errors: 0, Skipped: 1\n", True),                                                    # *
    ("mvn test", "[WARNING] Tests run: 1, Failures: 0, Errors: 0, Skipped: 1\n", False),
    ("ruby test_a.rb", "1 runs, 1 assertions, 0 failures, 0 errors, 0 skips\n", True),                                                     # *
    ("ruby test_a.rb", "1 tests, 1 assertions, 0 failures, 0 errors, 0 pendings, 0 omissions, 0 notifications\n", True),                   # *
    ("ruby test_a.rb", "1 runs, 0 assertions, 0 failures, 0 errors, 1 skips\n", False),
    ("prove a.t", "Files=1, Tests=1,  0 wallclock secs\n", True), ("prove a.t", "Files=1, Tests=0,  0 wallclock secs\n", False),           # *
    ("ctest", "1/2 Test #1: foo ..............................   Passed    0.00 sec\n", True),                                            # *
    ("ctest", "1/1 Test #2: sk ...............................***Skipped   0.00 sec\n\n100% tests passed, 0 tests failed out of 1\n", False),  # *
    ("rspec", "3 examples, 0 failures, 1 pending\n", True), ("rspec", "1 example, 0 failures, 1 pending\n", False),
    ("phpunit", "OK (3 tests, 5 assertions)\n", True), ("phpunit", "Tests: 1, Assertions: 0, Skipped: 1.\n", False),
    ("dotnet test", "Passed!  - Failed:     0, Passed:     3, Skipped:     0, Total:     3, Duration: 5 ms\n", True),
    ("dotnet test", "Skipped! - Failed:     0, Passed:     0, Skipped:     3, Total:     3, Duration: 5 ms\n", False),
    ("swift test", "\t Executed 2 tests, with 0 failures (0 unexpected) in 0.002 seconds\n", True),
    ("swift test", "\t Executed 1 test, with 1 test skipped and 0 failures (0 unexpected) in 0.002 seconds\n", False),
    ("mix test", "3 tests, 0 failures, 1 skipped\n", True), ("mix test", "2 tests, 0 failures, 2 excluded\n", False),
    ("gradle test", "BUILD SUCCESSFUL in 1s\n3 actionable tasks: 3 executed\n", False), ("gradle test", "ATest > a() PASSED\n", True),
    ("lein test", "Ran 3 tests containing 5 assertions.\n0 failures, 0 errors.\n", True), ("lein test", "Ran 0 tests containing 0 assertions.\n", False),
    ("cabal test", "1 of 1 test suites (1 of 1 test cases) passed.\n", True),
    ("gotestsum", "DONE 3 tests in 0.5s\n", True), ("gotestsum", "DONE 2 tests, 2 skipped in 0.5s\n", False), ("gotestsum", "DONE 0 tests in 0.5s\n", False),
    ("mix test", "1 doctest, 1 test, 0 failures\n", True), ("mix test", "2 tests, 0 failures, 2 skipped\n", False), ("mix test", "3 doctests, 0 failures\n", True),
    ("mix test", "5 tests, 0 failures, 3 excluded, 2 skipped\n", False), ("mix test", "5 tests, 0 failures, 3 excluded, 1 skipped\n", True),
    ("./build/tests", "All tests passed (5 assertions in 3 test cases)\n", True), ("./build/tests", "[doctest] test cases: 3 | 3 passed | 0 failed | 0 skipped\n", True),
    ("zig build test", "2 passed; 1 skipped; 0 failed.\n", True), ("zig build test", "0 passed; 3 skipped; 0 failed.\n", False),
    ("npx turbo run test", "api:test: 3 passed in 0.10s\n", True), ("npx turbo run test", "api:test: === 1 skipped in 0.10s ===\n", False),
    ("pnpm -r test", "packages/a test: Ran 3 tests in 0.1s\npackages/a test: \npackages/a test: OK\n", True),
    ("go test -json ./a", '{"Time":"x","Action":"pass","Package":"ex/a","Test":"TestA","Elapsed":0}\n', True),
    ("go test -json ./a", '{"Time":"x","Action":"skip","Package":"ex/a","Test":"TestA"}\n{"Action":"pass","Package":"ex/a","Elapsed":0.1}\n', False),
    ("npx ng test", "Chrome 120.0 (Linux): Executed 3 of 3 SUCCESS (0.01 secs / 0.005 secs)\n", True),
    ("npx ng test", "Chrome 120.0 (Linux): Executed 0 of 3 (skipped 3) SUCCESS (0.01 secs / 0 secs)\n", False),
    ("zig build test", "All 3 tests passed.\n", True), ("swift test", "✔ Test run with 3 tests passed after 0.001 seconds.\n", True),
    ("sbt test", "[info] Tests: succeeded 2, failed 0, canceled 0, ignored 0, pending 0\n", True),
    ("bazel test //...", "//a:b_test                    PASSED in 0.3s\n\nExecuted 1 out of 1 test: 1 test passes.\n", True),
    ("make test", "== 4 passed in 0.10s ==\n", True), ("make test", "nothing to do\n", False)]


@pytest.mark.parametrize("cmd, said, passed", REPORTS)
def test_the_report_of_another_runner(cmd, said, passed):
    assert testsran.answer(cmd, said).ran == ("yes" if passed else "unknown")
    assert testsran.answer(cmd, "", said).ran == ("yes" if passed else "unknown")
    assert not testsran.one_failed(said)


# the same runners when a test failed; the ones with a file or a package that could not even be loaded too
FAILURES = [
    ("pytest -q", "1 failed, 2 passed in 0.12s\n"), ("pytest -qq", ".F.x                       [100%]\n"), ("pytest -qq", "FAILED t/test_a.py::test_b - assert 0\n"),
    ("pytest -v", "test_a.py::test_b FAILED                [ 50%]\n"), ("pytest -qq", "!!!!!!! Interrupted: 1 error during collection !!!!!!!!\n"),
    ("python -m unittest", "Ran 2 tests in 0.1s\n\nFAILED (failures=1)\n"), ("python -m unittest", "Ran 2 tests in 0.1s\n\nFAILED (skipped=1, unexpected successes=1)\n"),
    ("npx jest", "Tests:       1 failed, 2 passed, 3 total\n"), ("npx jest", "Test Suites: 1 failed, 1 passed, 2 total\nTests:       3 passed, 3 total\n"),
    ("npx vitest run", "      Tests  1 failed | 3 passed (4)\n"), ("npx vitest run", " Test Files  1 failed | 1 passed (2)\n      Tests  3 passed (3)\n"),
    ("npx turbo run test", "web:test:       Tests  1 failed (1)\n"), ("pnpm -r test", "packages/a test: Ran 3 tests in 0.1s\npackages/a test: \npackages/a test: FAILED (errors=1)\n"),
    ("npx mocha", "  1 passing (2ms)\n  1 failing\n"), ("npx jasmine", "2 specs, 1 failure\n"), ("npx ava", "  1 test failed\n"),
    ("npx playwright test", "  1 failed\n    [chromium] \u203a a.spec.ts:3:1\n  2 passed (1.2s)\n"),
    ("node --test", "# pass 1\n# fail 1\n"), ("node --test", "\u2139 pass 1\n\u2139 fail 0\n\u2139 cancelled 1\n"), ("node a.test.js", "ok 1 - x\nnot ok 2 - y\n"), ("bun test", "\n 1 pass\n 1 fail\n"),
    ("cargo test", "test result: FAILED. 1 passed; 1 failed; 0 ignored\n"), ("go test ./...", "--- FAIL: TestX (0.00s)\nFAIL\tex/a\t0.002s\nok  \tex/b\t0.1s\n"),
    ("go test ./...", "FAIL\tex/a [build failed]\nok  \tex/b\t0.1s\n"), ("go test -json ./a", '{"Time":"x","Action":"fail","Package":"ex/a","Test":"TestA","Elapsed":0}\n'),
    ("mvn test", "[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0\n"), ("gradle test", "ATest > a() FAILED\n"), ("gradle test", "12 tests completed, 1 failed\n"),
    ("ruby test_a.rb", "3 runs, 4 assertions, 1 failures, 0 errors, 0 skips\n"), ("ruby test_a.rb", "3 tests, 4 assertions, 0 failures, 1 errors, 0 pendings\n"),
    ("prove a.t", "Files=1, Tests=1,  0 wallclock secs\nResult: FAIL\n"), ("ctest", "50% tests passed, 1 tests failed out of 2\n"),
    ("rspec", "3 examples, 1 failure\n"), ("rspec", "3 examples, 0 failures, 1 error occurred outside of examples\n"), ("phpunit", "Tests: 3, Assertions: 3, Failures: 1.\n"),
    ("dotnet test", "Failed!  - Failed:     1, Passed:     2, Skipped:     0\n"), ("dotnet test", "Total tests: 3\n     Passed: 2\n     Failed: 1\n"),
    ("swift test", "\t Executed 2 tests, with 1 failure (0 unexpected) in 0.002 seconds\n"), ("swift test", "\u2718 Test run with 3 tests failed after 0.001 seconds with 1 issue.\n"),
    ("mix test", "3 tests, 1 failure\n"), ("mix test", "1 doctest, 3 tests, 1 failure\n"), ("mix test", "3 doctests, 1 failure\n"),
    ("lein test", "Ran 3 tests containing 5 assertions.\n1 failures, 0 errors.\n"), ("cabal test", "1 of 2 test suites (1 of 2 test cases) passed.\n"),
    ("gotestsum", "DONE 3 tests, 1 failure in 0.5s\n"), ("cargo nextest run", "     Summary [   0.01s] 3 tests run: 2 passed, 1 failed, 0 skipped\n"),
    ("./build/tests", "test cases: 3 | 2 passed | 1 failed\n"), ("./build/tests", "[doctest] test cases: 3 | 2 passed | 1 failed | 0 skipped\n"),
    ("./build/tests", "[  PASSED  ] 2 tests.\n[  FAILED  ] 1 test, listed below:\n"), ("zig build test", "2 passed; 1 skipped; 1 failed.\n"),
    ("npx ng test", "Chrome 120.0 (Linux): Executed 3 of 3 (1 FAILED) (0.01 secs / 0 secs)\n"), ("deno test", "FAILED | 2 passed | 1 failed (5ms)\n"),
    ("flutter test", "00:01 +2 -1: Some tests failed.\n"), ("sbt test", "[info] Tests: succeeded 2, failed 1, canceled 0\n"), ("sbt test", "[error] Failed: Total 3, Failed 1, Errors 0, Passed 2\n"),
    ("bazel test //...", "//a:b_test                    FAILED in 0.3s\n"), ("bazel test //...", "//a:x_test   FAILED TO BUILD\n//c:y_test   PASSED in 0.3s\n"),
    ("bazel test //...", "//a:x_test   TIMEOUT in 60.0s\n//c:y_test   PASSED in 0.3s\n"), ("go test ./...", "ok  \tex/b\t0.1s\nok  \tex/c\t0.1s\nFAIL\n"),
    ("bazel test //...", "Executed 2 out of 2 tests: 1 test passes and 1 fails locally.\n"), ("gradle test", "ATest > Nested > a() FAILED\nATest > b() PASSED\n"), ("gotestsum", "DONE 3 tests, 1 error in 0.5s\n"),
    ("cargo nextest run", "     Summary [   0.01s] 3 tests run: 2 passed, 1 timed out, 0 skipped\n"),
    ("cargo nextest run", "     Summary [   0.01s] 3 tests run: 2 passed, 1 exec failed, 0 skipped\n"),
    ("sbt test", "[info] Tests: succeeded 2, failed 0, canceled 0\n[info] *** 1 SUITE ABORTED ***\n"),
    ("sbt test", "[error] Error: Total 3, Failed 0, Errors 1, Passed 2\n"),
    ("npx playwright test", "  1 passed (1.2s)\n  1 error was not a part of any test, see above for details\n"),
    ("make test", "== 1 failed, 4 passed in 0.10s ==\n")]


@pytest.mark.parametrize("cmd, said", FAILURES)
def test_the_report_of_another_runner_with_a_failed_test(cmd, said):
    for got in (testsran.looked_at(f"{cmd} | tail -5", said, ""), testsran.looked_at(f"{cmd} || true", "", said)):
        assert "its report says that a test failed" in got.get("unconfirmed", ""), got


def test_each_runner_that_is_known_to_pass_is_known_to_fail():
    assert {cmd for cmd, _, _ in REPORTS} <= {cmd for cmd, _ in FAILURES} | {"go test ./b", "go test ./a", "go test -v ./c"}


@pytest.mark.parametrize("text", [
    "1 failed, 2 passed in 0.12s", "=== 1 failed in 0.1s ===", "2 passed, 1 error in 1.20s", "Ran 1 test in 0.001s\n\nFAILED (failures=1)",
    "Tests:       1 failed, 2 passed, 3 total", "      Tests  1 failed | 3 passed (4)", "  1 failing", "--- FAIL: TestX (0.00s)",
    "test result: FAILED. 0 passed; 1 failed;", "not ok 1 - x", "# fail 1", "3 examples, 1 failure", "12 tests completed, 1 failed",
    "[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0", "Failed!  - Failed:     1, Passed:     2, Skipped: 0",
    "[  FAILED  ] 1 test, listed below:", "web:test: Tests:       1 failed, 1 total"])
def test_a_report_says_that_a_test_failed(text):
    assert testsran.one_failed(f"something before\n{text}\nand after")


@pytest.mark.parametrize("text", [
    None, "", "Error: Cannot find module '../client'", "3 passed in 0.1s", "# fail 0", "Tests run: 3, Failures: 0, Errors: 0, Skipped: 0", "0 failing",
    "python: can't open file 'verify.py'", "1 failed login", "3 examples, 0 failures", "Failed: 0, Passed: 3,", "not ok 1 - x # TODO later",
    "test cases: 2 | 1 passed | 1 failed as expected", "DONE 3 tests in 0.5s", "//a:b_test   FLAKY, failed in 1 out of 2 in 0.3s",
    "[info] *** 1 test pending ***", "# cancelled 0", "Executed 2 out of 2 tests: 2 tests pass.", "status: FAIL"])
def test_no_report_says_that_one_failed(text):
    assert not testsran.one_failed(text)
