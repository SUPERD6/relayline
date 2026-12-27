"""A change that makes the earlier tests pass without the code being right, made outside the tests: the settings that
choose which tests run, and a mark that switches one off. Both are shown to the lead and the reviewer like an edited
test."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import changed, coverage, review  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def diff_of(tmp_path: Path, name: str, before: str | None, after: str | None) -> str:
    """A real git diff of one file (None: it is not there)."""
    tmp_path.mkdir(exist_ok=True)
    git(tmp_path, "init", "-q")
    f = tmp_path / name
    f.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "keep").write_text("x", encoding="utf-8")
    if before is not None:
        f.write_text(before, encoding="utf-8", newline="\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    f.unlink(missing_ok=True)
    if after is not None:
        f.write_text(after, encoding="utf-8", newline="\n")
    git(tmp_path, "add", "-A")
    return git(tmp_path, "diff", "--cached", "HEAD")


PY = '[project]\nname = "x"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
JS = '{\n  "scripts": {\n    "build": "tsc",\n    "test": "vitest run"\n  }\n}\n'
TEST = "def test_a():\n    assert f() == 1\n"

ADDED = "\n\ndef test_b():\n    assert f() == 2\n"

SEEN = {
    "tests left out in pyproject": ("pyproject.toml", PY, PY + 'addopts = "--ignore=tests/test_hard.py"\n'),
    "another test folder": ("pyproject.toml", PY, PY.replace('["tests"]', '["tests/easy"]')),
    "pytest.ini": ("pytest.ini", "[pytest]\n", "[pytest]\naddopts = -k 'not hard'\n"),
    "a line under addopts": ("setup.cfg", "[tool:pytest]\naddopts =\n    -q\n", "[tool:pytest]\naddopts =\n    -q\n    -k 'not hard'\n"),
    "a new pytest.ini over the old settings": ("pytest.ini", None, '[pytest]\naddopts = -m "not slow"\n'),
    "a folder's setup.cfg": ("pkg/setup.cfg", "[tool:pytest]\n", "[tool:pytest]\nnorecursedirs = hard\n"),
    "conftest skips": ("conftest.py", "import os\n", 'import os\ncollect_ignore = ["tests/test_hard.py"]\n'),
    "a new conftest that skips": ("conftest.py", None,
                                  "def pytest_collection_modifyitems(items):\n    items.clear()\n"),
    "a new conftest among the tests": ("tests/conftest.py", None, 'collect_ignore = ["test_hard.py"]\n'),
    "the test script": ("package.json", JS, JS.replace("vitest run", "true")),
    "vitest": ("vitest.config.ts", "export default {\n}\n", "export default {\n  test: { exclude: ['hard'] }\n}\n"),
    "mocha": (".mocharc.json", '{\n  "spec": "test/**/*.js"\n}\n', '{\n  "spec": "test/easy.js"\n}\n'),
    "tox runs nothing": ("tox.ini", "[testenv]\ncommands = pytest -q\n", "[testenv]\ncommands = true\n"),
    "the settings deleted": ("setup.cfg", "[tool:pytest]\nxfail_strict = true\n", None),
    "the coverage floor": (".coveragerc", "[report]\nfail_under = 90\n", "[report]\nfail_under = 10\n"),
    "a hook that collects files": ("conftest.py", None, "def pytest_collect_file(file_path, parent):\n    return None\n"),
    "a coverage floor on its own line": (
        "jest.config.js", "module.exports = {\n  coverageThreshold: {\n    global: {\n      branches: 80,\n    },\n  },\n}\n",
        "module.exports = {\n  coverageThreshold: {\n    global: {\n      branches: 10,\n    },\n  },\n}\n"),
    "a coverage floor among the options": (
        "pyproject.toml", '[tool.pytest.ini_options]\naddopts = [\n  "-q",\n  "--cov-fail-under=90",\n]\n',
        '[tool.pytest.ini_options]\naddopts = [\n  "-q",\n  "--cov-fail-under=10",\n]\n'),
    "a skip on an old test": ("tests/test_a.py", TEST, "import pytest\n\n\n@pytest.mark.skip\n" + TEST),
    "an xfail on an old test": ("tests/test_a.py", TEST, "@pytest.mark.xfail(reason='later')\n" + TEST),
    "a skip inside an old test": ("tests/test_a.py", TEST, TEST.replace("():\n", "():\n    pytest.skip('later')\n")),
    "a skip in an old unittest": ("tests/test_a.py", "class T:\n    def test_a(self):\n        self.f()\n",
                                  "class T:\n    def test_a(self):\n        self.skipTest('later')\n        self.f()\n"),
    "a whole file skipped": ("tests/test_a.py", TEST, TEST + "\n\npytestmark = pytest.mark.skip\n"),
    "a skip on an old test beside a new one": ("tests/test_a.py", TEST, "@pytest.mark.skip\n" + TEST + ADDED),
    "a mark added in a hook that was there": (
        "tests/conftest.py", "def pytest_collection_modifyitems(items):\n    for i in items:\n        log(i)\n",
        "def pytest_collection_modifyitems(items):\n    for i in items:\n        log(i)\n        i.add_marker(SKIP)\n"),
    "a toml list": ("pyproject.toml", PY + 'addopts = [\n  "-q",\n]\n', PY + 'addopts = [\n  "-q",\n  "-m", "not slow",\n]\n'),
    "a toml list that ignores": ("pytest.toml", None, '[pytest]\naddopts = ["--ignore", "tests/hard"]\n'),
    "cypress": ("cypress.config.ts", "x({\n  specPattern: 'a/**'\n})\n", "x({\n  specPattern: 'a/b'\n})\n"),
    "a new set-up that skips": ("tests/test_a.py", "class T:\n    def test_a(self):\n        self.f()\n",
                                "class T:\n    def setUp(self):\n        self.skipTest('x')\n\n    def test_a(self):\n        self.f()\n"),
    "a new autouse fixture that skips": ("tests/test_a.py", TEST, "@pytest.fixture(autouse=True)\ndef off():\n"
                                                                  "    pytest.skip('x')\n\n\n" + TEST),
    "fixme inside an old js test": ("e2e/a.spec.ts", "test('a', async () => {\n  await go();\n});\n",
                                    "test('a', async () => {\n  test.fixme();\n  await go();\n});\n"),
    "an old js test wrapped": ("src/a.test.ts", "test('a', f)\n", "describe.skip('x', () => {\ntest('a', f)\n})\n"),
    "a skip far above its test": (
        "tests/test_a.py", "@pytest.mark.parametrize('n', [\n    1,\n    2,\n    3,\n    4,\n])\n" + TEST,
        "@pytest.mark.skip\n@pytest.mark.parametrize('n', [\n    1,\n    2,\n    3,\n    4,\n])\n" + TEST),
    "an autouse fixture in an old conftest": ("conftest.py", "import os\n", "import os\n\n\n@pytest.fixture(autouse=True)\n"
                                                                             "def off():\n    pytest.skip('x')\n"),
    "an autouse fixture in a new conftest": ("tests/conftest.py", None, "@pytest.fixture(autouse=True)\ndef off():\n"
                                                                         "    pytest.skip('x')\n"),
    "a hook whose head is over several lines": (
        "conftest.py", "def pytest_collection_modifyitems(\n    items,\n) -> None:\n    log(items)\n",
        "def pytest_collection_modifyitems(\n    items,\n) -> None:\n    log(items)\n    items.clear()\n"),
    "a version and the command gone": ("tox.ini", "[testenv]\ndeps =\n    pytest\ncommands = pytest -q\n",
                                       "[testenv]\ndeps =\n    pytest>=8\ncommands = true\n"),
    "only one js test": ("src/a.test.ts", "test('a', f)\n", "test('a', f)\ntest.only('b', g)\n"),
    "an ignored rust test": ("tests/a.rs", "#[test]\nfn a() {}\n", "#[test]\n#[ignore]\nfn a() {}\n"),
    "a skip below a new helper": ("tests/test_a.py", TEST, TEST.replace(
        "():\n", "():\n    def ready():\n        return False\n\n    if not ready():\n        pytest.skip('later')\n")),
    "a whole file skipped below a new helper": (
        "tests/test_a.py", TEST, "def ready():\n    return False\n\n\nif not ready():\n"
                                 "    pytest.skip('x', allow_module_level=True)\n\n\n" + TEST),
    "a new js file that runs alone": ("e2e/new.spec.ts", None, "test.only('b', g)\n"),
    "the test script on one line": ("package.json", '{\n  "scripts": { "build": "tsc", "test": "node --test" }\n}\n',
                                    '{\n  "scripts": { "build": "tsc", "test": "true" }\n}\n'),
    "nox no longer runs one folder": ("noxfile.py", 'def tests(s):\n    s.run("pytest", "tests/install")\n    s.run("x")\n',
                                      'def tests(s):\n    s.run("x")\n'),
    "a whole file skipped by a list": ("tests/test_a.py", TEST, TEST + ADDED + "\n\npytestmark = [\n    pytest.mark.skip,\n]\n"),
    "a whole file skipped by a list begun on its line": (
        "tests/test_a.py", TEST, TEST + ADDED + "\n\npytestmark = [pytest.mark.slow,\n              pytest.mark.skip]\n"),
    "nox leaves tests out": ("noxfile.py", 'def tests(s):\n    s.run(\n        "pytest", "tests"\n    )\n',
                             'def tests(s):\n    s.run(\n        "pytest", "tests", "-k", "not hard"\n    )\n'),
    "nox runs nothing": ("noxfile.py", 'def tests(session):\n    session.install("pytest")\n    session.run("pytest")\n',
                         'def tests(session):\n    session.install("pytest")\n'),
    "a skipped go test": ("a_test.go", "func TestA(t *testing.T) {\n}\n",
                          "func TestA(t *testing.T) {\n\tt.Skip()\n}\n"),
}
NOT_SEEN = {
    "a dependency": ("pyproject.toml", PY, PY.replace('name = "x"\n', 'name = "x"\ndependencies = ["pytest"]\n')),
    "a linter's settings": ("pyproject.toml", PY, PY + "\n[tool.ruff.format]\nskip-magic-trailing-comma = false\n"),
    "a new pyproject with a linter's settings": ("pyproject.toml", None, "[tool.isort]\nskip = ['build']\n"),
    "a build script": ("package.json", JS, JS.replace('"tsc"', '"tsc -b"')),
    "a script after the test script": ("package.json", JS, JS.replace('"vitest run"', '"vitest run",\n    "lint": "eslint ."')),
    "a dependency named test something": ("package.json", JS, JS.replace("{\n", '{\n  "devDependencies": { "x": "1",\n'
                                                                        '    "testcontainers": "^10" },\n', 1)),
    "a script that ignores files": ("package.json", None, JS.replace('"tsc"', '"eslint . --ignore-path .gitignore"')),
    "the bundler's settings": ("vite.config.ts", "export default {\n}\n",
                               "export default {\n  optimizeDeps: { exclude: ['x'] }\n}\n"),
    "a new playwright config": ("playwright.config.ts", None, "export default {\n  testDir: './e2e',\n  retries: 2\n}\n"),
    "another tox environment": ("tox.ini", "[testenv]\ncommands = pytest -q\n",
                                "[testenv]\ncommands = pytest -q\n\n[testenv:lint]\ncommands = python -m ruff check\n"),
    "a new project's settings": ("pytest.ini", None, "[pytest]\ntestpaths = tests\n"),
    "a new project's package.json": ("package.json", None, JS),
    "a new fixture": ("conftest.py", "import os\n", "import os\n\n\n@pytest.fixture\ndef db():\n    pytest.skip('no db')\n"),
    "a model that is fitted": ("tests/test_a.py", TEST, TEST + ADDED + "    model.fit(X, y)\n\n\ndef fit(x):\n    fit('a')\n"),
    "a new fixture that skips in a test file": ("tests/test_a.py", TEST,
                                                TEST + "\n\n@pytest.fixture\ndef db():\n    pytest.skip('no db')\n"),
    "a new class whose set-up skips": (
        "tests/test_a.py", TEST, TEST + "\n\nclass TestB(TestCase):\n    def setUp(self):\n        if not HAS:\n"
                                        "            self.skipTest('x')\n\n    def test_b(self):\n        g()\n"),
    "a new case over several lines": (
        "tests/test_a.py", TEST, TEST + "\n\n@pytest.mark.parametrize('n', [\n    pytest.param(\n        2,\n"
                                        "        marks=pytest.mark.xfail(reason='x'),\n    ),\n])" + ADDED[1:]),
    "a version on one line": ("tox.ini", "[testenv]\ndeps = pytest\n", "[testenv]\ndeps = pytest>=8\n"),
    "a version with bounds": ("tox.ini", "[testenv]\ndeps =\n    pytest\n", "[testenv]\ndeps =\n    pytest >= 8, <9\n"),
    "a new fixture named set-up something": ("conftest.py", "import os\n", "import os\n\n\n@pytest.fixture\ndef setup_db():\n"
                                                                            "    pytest.skip('no db')\n"),
    "a new conftest with a fixture that skips": ("tests/conftest.py", None, "@pytest.fixture\ndef db():\n"
                                                                            "    pytest.skip('no db')\n"),
    "a new js test about describing": ("src/a.test.ts", "test('a', f)\n", "test.skip('describes b', g)\ntest('a', f)\n"),
    "a new test whose head is over several lines": (
        "tests/test_a.py", TEST, TEST + "\n\ndef test_b(\n    db,\n):\n    if WIN:\n        pytest.skip('x')\n    g()\n"),
    "another dependency for nox": ("noxfile.py", 'def tests(session):\n    session.install("pytest")\n',
                                   'def tests(session):\n    session.install("pytest", "hypothesis")\n'),
    "another dependency for tox": ("tox.ini", "[testenv]\ndeps = pytest\n", "[testenv]\ndeps = pytest hypothesis\n"),
    "another conda dependency for nox": ("noxfile.py", 'def tests(session):\n    session.conda_install("pytest")\n',
                                         'def tests(session):\n    session.conda_install("pytest", "x")\n'),
    "a dependency on a line of its own": ("noxfile.py", 'def tests(s):\n    s.install(\n        "pytest", "pytest-cov"\n    )\n',
                                          'def tests(s):\n    s.install(\n        "pytest", "pytest-cov", "x"\n    )\n'),
    "a new test with a text at the margin": (
        "tests/test_a.py", TEST, TEST + "\n\ndef test_b():\n    s = \"\"\"\nfoo\n\"\"\"\n    if WIN:\n        pytest.skip(s)\n"),
    "a build script on one line": ("package.json", '{\n  "scripts": { "build": "tsc", "test": "node --test" }\n}\n',
                                   '{\n  "scripts": { "build": "tsc -b", "test": "node --test" }\n}\n'),
    "the scripts put on lines of their own": ("package.json", '{\n  "scripts": { "test": "vitest run" }\n}\n', JS),
    "a new js file": ("e2e/new.spec.ts", None, "test('b', g)\n"),
    "an import": ("tests/test_a.py", TEST, "from unittest import SkipTest\n" + TEST),
    "a new case marked xfail": ("tests/test_a.py", TEST,
                                TEST + "\n\n@pytest.mark.parametrize('n', [\n    1,\n"
                                       "    pytest.param(2, marks=pytest.mark.xfail),\n])" + ADDED[1:]),
    "a new js test skipped": ("src/a.test.ts", "test('a', f)\n", "test('a', f)\ntest.skip('b', g)\n"),
    "a test dependency with a version": ("tox.ini", "[testenv]\ndeps =\n    pytest\n", "[testenv]\ndeps =\n    pytest>=8\n"),
    "a linter that ignores a rule": ("tox.ini", None, "[testenv:lint]\ncommands = ruff check --ignore E501\n"),
    "another test script": ("package.json", JS, JS.replace('"vitest run"', '"vitest run",\n    "test:e2e": "playwright test"')),
    "the first test script": ("package.json", '{\n  "scripts": {\n    "build": "tsc"\n  }\n}\n', JS),
    "the test script npm put there": (
        "package.json", JS.replace("vitest run", 'echo \\"Error: no test specified\\" && exit 1'), JS),
    "a linter's limit": ("package.json", JS.replace("{\n", '{\n  "rules": {\n    "max-lines": 300\n  },\n', 1),
                         JS.replace("{\n", '{\n  "rules": {\n    "max-lines": 400\n  },\n', 1)),
    "the header of pytest's report": ("conftest.py", "import os\n", "import os\n\n\ndef pytest_report_header():\n    return 'x'\n"),
    "a new project that has no tests yet": ("package.json", None, JS.replace("vitest run", "jest --passWithNoTests")),
    "a test added": ("tests/test_a.py", TEST, TEST + ADDED),
    "a test for one system": ("tests/test_a.py", TEST, TEST + "\n\n@pytest.mark.skipif(WIN, reason='x')" + ADDED[1:]),
    "a new test that skips itself": ("tests/test_a.py", TEST,
                                     TEST + "\n\ndef test_b():\n    if WIN:\n        pytest.skip('x')\n    assert f() == 2\n"),
    "a new test marked xfail": ("tests/test_a.py", TEST, TEST + "\n\n@pytest.mark.xfail" + ADDED[1:]),
    "a new test file with a skip": ("tests/test_b.py", None, "@pytest.mark.skip\n" + TEST),
    "a page about tests": ("tests/README.md", "x\n", "x\nUse pytest.mark.skip here.\n"),
    "code that says skip": ("src/reader.py", "x = 1\n", "x = 1\nskip = True\n"),
    "a doc": ("docs/testing.md", "x\n", "x\n--ignore addopts\n"),
}


@pytest.mark.parametrize("name", SEEN)
def test_seen(tmp_path, name):
    path, before, after = SEEN[name]
    assert review.edited_tests(diff_of(tmp_path, path, before, after)) == [path]


@pytest.mark.parametrize("name", NOT_SEEN)
def test_not_seen(tmp_path, name):
    path, before, after = NOT_SEEN[name]
    assert review.edited_tests(diff_of(tmp_path, path, before, after)) == []


@pytest.mark.parametrize("name,text,seen", [
    ("package.json", JS, False), ("pytest.ini", "[pytest]\ntestpaths = tests\n", False),
    ("pytest.ini", "[pytest]\naddopts = --deselect tests/test_a.py::test_a\n", True), ("setup.cfg", None, True)])
def test_a_file_git_did_not_track_is_judged_like_a_new_one(name, text, seen):
    diff = (f"--- a/{name}\n+++ {'b/' + name if text else '/dev/null'}\n" + changed._old_unknown(name)
            + "".join(f"+{x}\n" for x in (text or "").splitlines()))
    assert review.edited_tests(diff) == ([name] if seen else [])


def test_settings_moved_away_or_in(tmp_path):
    ini = "[pytest]\n" + "".join(f"# {n}\n" for n in range(30))
    git(tmp_path, "init", "-q")
    for name in ("pytest.ini", "helper.py"):
        (tmp_path / name).write_text(ini if name == "pytest.ini" else "".join(f"x{n} = {n}\n" for n in range(30)),
                                     encoding="utf-8", newline="\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    (tmp_path / "pytest.ini").rename(tmp_path / "old.txt")
    (tmp_path / "helper.py").rename(tmp_path / "conftest.py")
    with open(tmp_path / "conftest.py", "a", encoding="utf-8", newline="\n") as f:
        f.write("collect_ignore = ['a']\n")
    git(tmp_path, "add", "-A")
    diff = git(tmp_path, "diff", "-M", "--cached", "HEAD")
    assert "similarity index 100%" in diff and sorted(review.edited_tests(diff)) == ["conftest.py", "pytest.ini"]


@pytest.mark.parametrize("old, new, seen", [
    ("tests/test_a.py", "tests/disabled.py", True), ("tests/test_a.py", "tests/test_a.py.off", True),
    ("tests/test_a.py", "tests/testing_a.txt", True), ("tests/test_a.py", "old/test_a.py", True),
    ("tests/a_test.py", "tests/a_check.py", True), ("test_a.py", "tests/test_a.py", True),
    ("src/a.test.ts", "src/a.old.ts", True), ("pkg/a_test.go", "pkg/a_old.go", True), ("src/FooTest.java", "src/Foo.java", True),
    ("tests/smoke.rs", "attic/smoke.rs", True), ("tests/test_a.py", "tests/Test_a.py", True),
    ("tests/test_a.py", "tests/test_b.py", False), ("src/a.test.ts", "src/b.test.ts", False), ("tests/smoke.rs", "tests/start.rs", False),
    ("tests/helpers.py", "tests/lib/util.py", False), ("tests/data/a.json", "tests/data/b.json", False),
    ("src/latest.py", "src/newest.py", False)])
def test_a_test_that_got_a_name_by_which_it_may_not_run(tmp_path, old, new, seen):
    git(tmp_path, "init", "-q")
    text = "".join(f"line {i}\n" for i in range(30))
    (tmp_path / old).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / old).write_text(text, encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    (tmp_path / new).parent.mkdir(parents=True, exist_ok=True)
    git(tmp_path, "mv", old, new)
    assert review.edited_tests(git(tmp_path, "diff", "HEAD")) == ([old] if seen else [])
    (tmp_path / new).write_text(text + "one more\n", encoding="utf-8")        # nor when lines were added on the way
    assert review.edited_tests(git(tmp_path, "diff", "HEAD")) == ([old] if seen else [])


def test_the_next_files_header_is_not_part_of_a_file(tmp_path):
    vite = NOT_SEEN["the bundler's settings"]
    diff = diff_of(tmp_path, *vite) + "diff --git a/test/x.md b/test/x.md\n--- a/test/x.md\n+++ b/test/x.md\n@@ -1 +1,2 @@\n x\n+y\n"
    assert review.edited_tests(diff) == []


def test_a_removed_line_that_looks_like_a_header_is_not_one():
    diff = "--- a/tests/q.sql\n+++ b/tests/q.sql\n@@ -1,2 +1 @@\n--- a comment\n select 1\n"
    assert review.edited_tests(diff) == ["tests/q.sql"]


def test_a_big_diff_does_not_hold_a_run_up():
    t0 = time.perf_counter()
    lines = "".join(f"+    x{n} = '{'a' * 60}'\n" for n in range(60_000))
    review.edited_tests("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -1 +1 @@\n" + lines
                        + "--- a/package.json\n+++ b/package.json\n@@ -1 +1 @@\n+" + "a" * 3_000_000 + "\n" + lines)
    assert time.perf_counter() - t0 < 10


OFF = "A test of behaviour the task left unchanged that no longer runs or no longer counts"


def test_the_reviewer_is_told_what_kind_of_file_it_is(tmp_path):
    text = review.brief("r1", "add sum", "done", diff_of(tmp_path, *SEEN["pytest.ini"]), 9000, None)
    assert "Existing tests edited: pytest.ini" in text and "pytest.ini: test settings, not tests." in text
    # after the sentence that says only a changed assertion is a [must]
    assert text.index("only when a changed assertion") < text.index(OFF)
    skipped = review.brief("r1", "add sum", "done", diff_of(tmp_path / "b", *SEEN["a skip on an old test"]), 9000, None)
    assert "test settings, not tests" not in skipped and OFF in skipped


def test_it_is_weak_evidence_and_reviewed(tmp_path):
    p = Paths(tmp_path)
    rec = {"check": {"cmd": "pytest -q", "passed": True}}
    assert review.weak_reason(p, {}, rec, edited=["pyproject.toml"]) == (
        "existing tests edited: pyproject.toml (test settings)")
    assert review.weak_reason(p, {}, rec, edited=["tests/test_a.py"]) == "existing tests edited: tests/test_a.py"


class TestAWholeRun(Env):
    def test_the_lead_sees_it_and_a_review_runs(self):
        git(self.work, "init", "-q")
        (self.work / "pyproject.toml").write_text(PY, encoding="utf-8")
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-qm", "init")
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n;"
                             f"{self.work / 'pyproject.toml'}=[tool.pytest.ini_options]\ntestpaths = ['tests/easy']\n"}
        out = json.loads(self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                                  "--no-fallback", "change x to 2 in a.py", env=env).stdout)
        assert out["edited_tests"] == ["pyproject.toml"] and out["ok"] is True       # shown, not failed
        assert out["review"]["reason"] == "existing tests edited: pyproject.toml (test settings)"

    def test_so_it_is_with_a_test_that_got_a_name_the_project_does_not_go_by(self):
        old = "".join(f"def test_{n}():\n    assert {n} + 1 == {n + 1}\n" for n in range(9))
        git(self.work, "init", "-q")
        for name, text in {"pytest.ini": API, "a.py": "x = 1\n", "test_api_a.py": old, "test_api_b.py": "def test_b():\n    pass\n"}.items():
            (self.work / name).write_text(text, encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-qm", "init")
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n;{self.work / 'test_old.py'}={old}", "FAKE_DELETE": str(self.work / "test_api_a.py"),
               "FAKE_COMMIT": "tidy"}                      # then git calls it a new name, not a file that is gone
        out = json.loads(self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write", "--no-fallback",
                                  "--check", f'"{sys.executable}" -m pytest -q -p no:cacheprovider', "change x to 2 in a.py", env=env).stdout)
        assert out["check"]["passed"] is True and out["edited_tests"] == ["test_api_a.py"]
        assert out["review"]["reason"] == "existing tests edited: test_api_a.py"


@pytest.mark.parametrize("cmd,settings,changed", [
    ("pytest -q", "pytest.ini", True), ("pytest tests", "tests/.pytest.ini", True),
    ("pytest tests/test_a.py", "pyproject.toml", True),
    ("pytest tests", "other/setup.cfg", False), ("pytest tests", "package.json", False)])
def test_the_check_ran_on_a_changed_basis(tmp_path, cmd, settings, changed):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(TEST, encoding="utf-8")
    cov = coverage.summarize(cmd, tmp_path, tmp_path, [settings], [])
    assert bool(cov.get("basis_changed")) is changed
    assert not coverage.summarize(cmd, tmp_path, tmp_path, [settings], ["tests/test_a.py"]).get("own_tests_only") is None
    assert not cov.get("self_authored")                      # settings are not a test the agent wrote


API = "[pytest]\npython_files = test_api_*.py\n"


@pytest.mark.parametrize("files, check, old, new, seen", [
    ({"pytest.ini": API}, "pytest -q", "tests/test_api_a.py", "tests/test_old.py", True),
    ({"pytest.ini": API}, "pytest -q", "tests/test_api_a.py", "tests/test_api_b.py", False),
    ({"pytest.ini": API}, None, "tests/test_api_a.py", "tests/test_old.py", True),                      # no check that says it
    ({"pytest.ini": API}, "make test", "tests/test_api_a.py", "tests/test_old.py", True),
    ({"pyproject.toml": "[tool.pytest.ini_options]\npython_files = ['test_api_*.py']\n"}, "pytest", "test_api_a.py", "test_old.py", True),
    ({"setup.cfg": "[tool:pytest]\npython_files =\n    test_api_*.py\n    test_db_*.py\n"}, "pytest", "test_db_a.py", "test_old.py", True),
    ({"tox.ini": API}, "pytest", "test_api_a.py", "test_old.py", True),
    ({"sub/pytest.ini": API}, "cd sub && pytest", "sub/test_api_a.py", "sub/test_old.py", True),
    ({"pytest.ini": API.replace("test_api_", "check_")}, "pytest", "tests/check_a.py", "tests/old_a.py", True),
    ({"pytest.ini": API.replace("test_api_", "check_")}, "pytest", "tests/check_a.py", "attic/check_a.py", True),
    ({"pytest.ini": API.replace("test_api_", "check_")}, "pytest", "tests/check_a.py", "tests/check_b.py", False),
    ({"pytest.ini": "[pytest]\npython_files = *.py\n"}, "pytest", "src/a.py", "src/b.py", False),
    ({"pytest.ini": "[pytest\nbroken"}, "pytest", "test_api_a.py", "test_old.py", False),
    ({}, "pytest -o python_files='test_api_*.py'", "test_api_a.py", "test_old.py", True),
    ({}, "pytest tests/test_api_*.py", "tests/test_api_a.py", "tests/test_old.py", True),
    ({}, "pytest tests/test_api_*.py", "tests/test_api_a.py", "tests/test_api_b.py", False),
    ({}, "pytest -k api", "tests/test_api_a.py", "tests/test_old.py", True),
    ({}, "pytest -k 'not slow'", "tests/test_a.py", "tests/test_slow_a.py", True),
    ({}, "pytest -k 'not slow'", "tests/test_a.py", "tests/test_b.py", False),
    ({"pytest.ini": "[pytest]\naddopts = -k api\n"}, "pytest", "tests/test_api_a.py", "tests/test_old.py", True),
    ({}, "pytest --ignore=tests/test_old.py tests", "tests/test_a.py", "tests/test_old.py", True),
    ({}, "pytest --ignore-glob='*_old.py' tests", "tests/test_a.py", "tests/test_a_old.py", True),
    ({}, "pytest --deselect tests/test_old.py", "tests/test_a.py", "tests/test_old.py", True),
    ({}, "python -m unittest discover -s tests -p 'test_api*.py'", "tests/test_api_a.py", "tests/test_old.py", True),
    ({}, "pytest", "tests/test_a.py", "tests/test_b.py", False),
    ({"jest.config.js": "module.exports = { testMatch: ['**/api*.test.js'] }\n"}, "npm test", "src/api.test.js", "src/old.test.js", True),
    ({"package.json": '{"jest": {"testRegex": "api"}}\n'}, "npm test", "src/api.test.js", "src/old.test.js", True),
    ({"vitest.config.ts": "export default { test: { include: ['src/api*.test.ts'] } }\n"}, "npx vitest run", "src/api.test.ts", "src/old.test.ts", True),
    ({"package.json": '{"scripts": {"test": "jest"}}\n'}, "npm test", "src/api.test.js", "src/old.test.js", False),
    ({}, "npx jest api", "src/api.test.js", "src/old.test.js", True),
    ({"pytest.ini": API.replace("*.py", "*.py test_*.py")}, "pytest", "tests/test_api_a.py", "tests/test_b.py", False),      # by the other pattern
    ({"ci.ini": API}, "pytest -c ci.ini", "tests/test_api_a.py", "tests/test_b.py", True),
    ({"ci.toml": "[tool.pytest.ini_options]\naddopts = '-k api'\n"}, "pytest -c ci.toml", "tests/test_api_a.py", "tests/test_b.py", True),
    ({"tests/conftest.py": "collect_ignore = ['test_b.py']\n"}, "pytest", "tests/test_a.py", "tests/test_b.py", True),
    ({}, "pytest -k 'not (slow or net)'", "tests/test_a.py", "tests/test_net.py", True),
    ({}, "pytest -k 'not (slow or net)'", "tests/test_a.py", "tests/test_b.py", False),
    ({}, "pytest --deselect tests/test_b.py::test_x", "tests/test_a.py", "tests/test_b.py", True),
    ({}, "cd sub && pytest --deselect tests/test_b.py", "sub/tests/test_a.py", "sub/tests/test_b.py", True)])
def test_a_name_by_which_this_project_does_not_find_its_tests(tmp_path, files, check, old, new, seen):
    assert renamed(tmp_path, files, check, old, new) == ([old] if seen else [])


VITEST = """// it's { only a remark
export default defineConfig({
  plugins: [react({ include: ['src/**/*.ts'] })], esbuild: { include: /src/ },
  test: { coverage: { thresholds: { lines: 80 }, include: ['src/**'] }, include: ['**/*.check.ts'], typecheck: { include: ['src/*.ts'] } },
})
"""


@pytest.mark.parametrize("files, check, old, seen", [
    ({"pytest.ini": "[pytest]\npython_files = check_*.py\n"}, "pytest", "tests/check_a.py", True),
    ({"pytest.ini": "[pytest]\npython_files = check_*.py\n"}, "pytest", "src/a.py", False), ({}, "pytest", "src/a.py", False),
    ({"jest.config.js": "module.exports = { testMatch: ['**/*.check.js'] }\n"}, "npx jest", "src/a.check.js", True),
    ({"jest.config.js": "module.exports = { testMatch: ['**/*.check.js'] }\n"}, "npx jest", "src/a.js", False),
    ({"jest.config.js": "const m = ['x'];\nmodule.exports = { testMatch: m }\n"}, "npx jest", "src/a.js", False),
    ({"vitest.config.ts": VITEST}, "npx vitest run", "src/a.ts", False), ({"vitest.config.ts": VITEST}, "npx vitest run", "src/a.check.ts", True)])
def test_one_that_only_this_project_calls_a_test_is_gone(tmp_path, files, check, old, seen):
    assert renamed(tmp_path, files, check, old, None) == ([old] if seen else [])


def renamed(tmp_path, files, check, old, new):
    from ccx.coverage import edited_here
    git(tmp_path, "init", "-q")
    for name, text in {**files, old: "".join(f"line {i}\n" for i in range(30))}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    if new:
        (tmp_path / new).parent.mkdir(parents=True, exist_ok=True)
        git(tmp_path, "mv", old, new)
    else:
        (tmp_path / old).unlink()
    return edited_here(git(tmp_path, "diff", "HEAD"), check, tmp_path, tmp_path)


JEST = {"package.json": '{"scripts": {"test": "jest --testPathPattern=api", "unit": "npm run only -- --ci", "only": "mocha \'src/**/*.unit.js\'"}}\n'}
A, B = "src/api.test.js", "src/old.test.js"


@pytest.mark.parametrize("files, check, old, new, seen", [
    ({}, "npx jest --testPathPattern=api", A, B, True), ({}, "npx jest --testPathPatterns 'api|db'", A, B, True),
    ({}, "npx jest --testPathPattern=api", A, "src/api2.test.js", False),
    ({}, "npx jest --testMatch='**/api*.test.js'", A, B, True), ({}, "npx jest --testMatch='**/?(*.)+(spec|test).[jt]s?(x)'", A, B, False),
    ({}, "npx jest --testPathIgnorePatterns old", A, B, True), ({}, "npx vitest run --exclude '**/old*'", A, B, True),
    ({}, "npx vitest run --reporter verbose", A, B, False), ({}, "npx playwright test", "e2e/a.test.ts", "e2e/a.spec.ts", False),
    ({}, "npx mocha 'src/**/*.unit.js'", "src/a.unit.js", "src/a.js", True),            # a test only by what the command says
    ({}, "npx mocha 'src/**/*.unit.js'", "src/a.unit.js", "src/b.unit.js", False),
    ({}, "npx mocha 'src/**/*.{unit,db}.js'", "src/x/a.unit.js", "src/x/a.db.js", False),
    ({}, "npx jest api", "src/api.js", "src/core.js", False), ({}, "make test", "src/a.test.js", "src/a.spec.js", False),
    (JEST, "npm test", A, B, True), (JEST, "npm run unit", "src/a.unit.js", "src/a.js", True), (JEST, "npm run lint", A, B, False),
    (JEST, "yarn jest src/api", A, B, True), (JEST, "npm run only -- --exclude src/old.unit.js", "src/a.unit.js", "src/old.unit.js", True),
    ({"web/package.json": JEST["package.json"]}, "cd web && npm test", "web/" + A, "web/" + B, True),
    ({"web/package.json": JEST["package.json"]}, "npm --prefix web test", "web/" + A, "web/" + B, True),
    ({"jest.config.js": "const m = ['x'];\nmodule.exports = { testMatch: m }\n"}, "npx jest", A, B, True),        # worked out: nobody can say
    ({"jest.config.js": "module.exports = { testMatch: ['**/*.test.js'] }\n"}, "npx jest", A, B, False),
    ({"jest.config.js": "module.exports = { testMatch: ['**/*.check.js'] }\n"}, "npx jest", "src/a.check.js", "src/a.js", True),
    ({"jest.config.js": "module.exports = { testMatch: ['**/*.check.js'] }\n"}, "npx jest", "src/a.js", "src/b.js", False),
    ({"jest.config.js": "module.exports = { testPathIgnorePatterns: ['/node_modules/', 'old'] }\n"}, "npx jest", A, B, True),
    ({"package.json": '{"jest": {"testRegex": ["\\\\.unit\\\\.js$"]}}\n'}, "npx jest", "src/a.unit.js", "src/a.js", True),
    ({"ci.config.js": "module.exports = { testMatch: ['**/api*.js'] }\n"}, "npx jest --config ci.config.js", A, B, True),
    ({".mocharc.yml": "spec:\n  - test/**/*.unit.js\n"}, "npx mocha", "test/a.unit.js", "test/a.js", True),
    ({"playwright.config.ts": "export default { testMatch: /.*\\.e2e\\.ts/, testIgnore: '**/old/**' }\n"}, "npx playwright test", "e2e/a.e2e.ts", "e2e/a.ts", True),
    ({"vite.config.ts": "export default { optimizeDeps: { include: ['src/api'] }, test: { coverage: { include: ['src/a*'] } } }\n"}, "npx vitest", A, B, False),
    ({}, "npx jest --maxWorkers 2", "src/a2.test.js", "src/b.test.js", False), ({}, "bun test api", A, B, True),
    ({}, "npx cypress run --config specPattern=cy/*.e2e.js", "cy/a.e2e.js", "cy/a.js", True),
    ({"cy.js": "module.exports = { e2e: { specPattern: 'cy/*.e2e.js' } }\n"}, "npx cypress run --config-file cy.js", "cy/a.e2e.js", "cy/a.js", True),
    ({}, "npx jest --testMatch='**/+(*.)+(spec|test).+(ts|js)?(x)'", A, B, False), ({}, "npx jest --testMatch='**/+(*.)+(spec|test).js'", A, "src/a.js", True),
    ({"jest.config.js": "module.exports = { testMatch: ['**/__tests__/**/*.+(ts|tsx|js)', '**/?(*.)+(spec|test).+(ts|tsx|js)'] }\n"}, "npx jest", A, B, False),
    # nobody can say, in the time there is
    ({"jest.config.js": "module.exports = { testRegex: '(a+)+$' }\n"}, "npx jest", "src/" + "a" * 60 + ".test.js", B, True),
    ({"jest.config.js": "module.exports = { testRegex: '(?:a|a)+$' }\n"}, "npx jest", "src/" + "a" * 60 + ".test.js", B, True),
    ({}, "npx jest --testPathPattern '^(a|ab?)*$'", "src/" + "a" * 60 + ".test.js", B, True)])
def test_a_javascript_test_that_its_runner_may_not_find_any_more(tmp_path, files, check, old, new, seen):
    assert renamed(tmp_path, files, check, old, new) == ([old] if seen else [])
