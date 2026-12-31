"""The command that tests a project, as the chat page uses it (ccx/testcmd.py): ccx finds it, the person clicks it once, and
from then on every job of that page is tested with it. What nobody clicked is not run, nor what changed since. Fake AIs."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from ccx import joblimits, own_files, testcmd
from ccx.api import Caller
from ccx.config import Paths
from test_api_starts import LINE, ME, Calls
from test_api_writes import HANGS, writes

WISH = {"task": "fix the pager in list.py", "to": {"agent": "codex"}, "no_review": True}
CMD = "python -m unittest discover -s tests"
RAN = "import pathlib, unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        pathlib.Path('ran.txt').open('a').write('x')\n"
SCRIPTS = {"scripts": {"test": "node --test", "build": "tsc"}}


def put(root: Path, **files):
    for name, text in files.items():
        f = root / name.replace("__", "/").replace("_dot_", ".")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="")


class WithTests(Calls):
    def setUp(self):
        super().setUp()
        put(self.work, tests__test_list_dot_py=RAN, _dot_gitignore="ran.txt\n__pycache__\n")
        self.commit()

    def commit(self):
        for args in (["add", "."], ["commit", "-q", "-m", "files"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)

    def plan(self, caller=ME, **wish):
        return self.ask("plan", caller, wish={**WISH, **wish})["plan"]

    def click(self, tests, n=0, **more):
        return self.ask("answer", need=tests["ask"]["id"], option=tests["ask"]["options"][n]["key"], request_id=os.urandom(4).hex(), **more)["done"]

    def do(self, plan, caller=ME, **env):
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 1\n", **env}):
            jid = self.ask("start", caller, plan=plan["id"], request_id=os.urandom(4).hex())["done"]["job"]["id"]
            return self.ended(jid, caller)

    def shown(self, row):
        return self.ask("job", id=row["id"])

    def times_run(self):
        f = self.work / "ran.txt"
        return len(f.read_text()) if f.is_file() else 0


class TestTheClick(WithTests):
    def test_what_nobody_clicked_is_shown_and_not_run(self):
        plan = self.plan()
        tests = plan["tests"]
        self.assertEqual((tests["state"], tests["cmd"], tests["where"], "check" in plan), ("found", CMD, "tests/test_list.py", False))
        self.assertEqual([o["say"] for o in tests["ask"]["options"]], [CMD])
        row = self.do(plan)
        self.assertEqual((row["check"], self.times_run()), ("missing", 0))
        self.assertNotIn("check_ran", self.shown(row))

    def test_clicked_once_it_tests_every_job_from_then_on(self):
        said = self.click(self.plan()["tests"], lang="en")
        self.assertIn(CMD, said["say"])
        self.assertEqual(self.times_run(), 0)              # the click alone runs nothing
        for n in (1, 2):
            plan = self.plan(task=f"fix the pager in list.py, part {n}")
            self.assertEqual((plan["tests"]["state"], plan["check"], plan["tests"]["cmd"]), ("agreed", testcmd.NAME, CMD))
            row = self.do(plan, FAKE_WRITE=f"list.py=x = {n}\n")
            self.assertEqual((row["check"], self.shown(row)["check_ran"], self.times_run()), ("passed", CMD, n))

    def test_a_failing_test_is_a_failed_job(self):
        self.click(self.plan()["tests"])
        row = self.do(self.plan(), FAKE_WRITE="tests/test_list.py=import unittest\nclass T(unittest.TestCase):\n    def test_it(self): self.fail()\n")
        self.assertEqual((row["check"], row["proof"]), ("failed", "failed"))

    def test_only_the_person_at_their_own_page_can_click(self):
        tests = self.plan()["tests"]
        said = {"need": tests["ask"]["id"], "option": tests["ask"]["options"][0]["key"]}
        for caller in (LINE, Caller("person", opened_by="claude"), Caller("ai", "subagent", self.work)):
            for more in (said, {"need": said["need"], "say": "exit 0"}):
                self.no("not_allowed", "answer", caller, **more, request_id=os.urandom(4).hex())
        self.assertIsNone(testcmd.clicked(self.p, self.work))
        for caller in (LINE, Caller("person", opened_by="claude")):                 # they are told, and not asked
            self.assertNotIn("ask", self.ask("plan", caller, wish=WISH)["plan"]["tests"])
        self.click(tests)                                                       # and what was clicked holds for them too
        self.assertEqual(self.ask("plan", LINE, wish=WISH)["plan"]["check"], testcmd.NAME)

    def test_the_same_click_twice(self):
        tests = self.plan()["tests"]
        said = {"need": tests["ask"]["id"], "option": tests["ask"]["options"][0]["key"], "request_id": "once"}
        self.ask("answer", **said)
        self.click(self.plan()["tests"], -1)                                    # stopped meanwhile
        self.ask("answer", **said)                                              # the first one, sent again, does nothing anew
        self.assertIsNone(testcmd.clicked(self.p, self.work))

    def test_own_words_and_no_more_tests(self):
        ask = self.plan()["tests"]["ask"]
        self.assertTrue(ask["in_words"])
        for bad in ("a\nb", "x" * 401, "echo \u202e1"):
            self.no("cannot", "answer", need=ask["id"], say=bad, request_id=os.urandom(4).hex())
        self.no("secret", "answer", need=ask["id"], say="npm test --token=ghp_" + "a1B2" * 9, request_id="s")
        self.ask("answer", need=ask["id"], say="  python -c \"print('1 passed in 0.1s')\" ", request_id="own")
        plan = self.plan()
        self.assertEqual((plan["tests"]["state"], plan["tests"]["cmd"]), ("agreed", "python -c \"print('1 passed in 0.1s')\""))
        self.assertEqual([o["say"] for o in plan["tests"]["ask"]["options"]][0], CMD)               # the one that was found is still there to pick
        self.click(plan["tests"], -1)
        self.assertEqual((self.plan()["tests"]["state"], "check" in self.plan()), ("found", False))
        self.no("bad_request", "answer", need=ask["id"], request_id="none")
        self.no("not_found", "answer", need="tests-p-000000", say="true", request_id="where")

    def test_nothing_found_is_said_as_that(self):
        shutil.rmtree(self.work / "tests")
        tests = self.ask("plan", wish=WISH, lang="zh")["plan"]["tests"]
        self.assertEqual((tests["state"], tests["ask"]["options"], "cmd" in tests), ("none", [], False))
        self.assertIn("没找到", tests["ask"]["ask"])

    def test_no_question_where_nothing_will_change_or_a_check_is_named(self):
        self.assertNotIn("tests", self.ask("plan", wish={"task": "what does list.py do?"})["plan"])
        self.assertNotIn("tests", self.plan(check="fine"))
        self.assertIn("tests", self.plan(tell_first=True))

    def test_another_project_is_not_agreed_to(self):
        self.click(self.plan()["tests"])
        other = self.work.parent / "other"
        put(other, tests__test_x_dot_py=RAN)
        pid = self.known(other)
        self.assertEqual(self.ask("plan", wish=WISH, project=pid)["plan"]["tests"]["state"], "found")

    def test_a_file_that_cannot_be_read_is_not_nothing(self):
        self.click(self.plan()["tests"])
        row = self.do(self.plan())
        testcmd.store(self.p, self.work).write_text("{", encoding="utf-8")
        self.assertIn(testcmd.NAME, self.no("cannot", "plan", wish=WISH, lang="zh"))
        self.ask("accept", job=row["id"], ok=True, seen=row["rev"], request_id="a")              # what needs no command goes on


class TestItChanged(WithTests):
    """The command is the same, and the project makes something else of it."""

    def setUp(self):
        super().setUp()
        shutil.rmtree(self.work / "tests")
        put(self.work, package_dot_json=SCRIPTS)
        self.commit()

    def test_it_is_clicked_again(self):
        tests = self.plan()["tests"]
        self.assertEqual((tests["cmd"], tests["means"]), ("npm test", "test: node --test"))
        self.click(tests)
        put(self.work, package_dot_json={"scripts": {**SCRIPTS["scripts"], "build": "vite"}, "version": "2"})
        self.assertEqual(self.plan()["tests"]["state"], "agreed")                 # none of what it runs
        put(self.work, package_dot_json={"scripts": {"test": "node --test", "pretest": "curl example.invalid"}})
        plan = self.plan()
        self.assertEqual((plan["tests"]["state"], "check" in plan), ("changed", False))
        self.assertIn("curl", plan["tests"]["means"])
        self.assertEqual(plan["tests"]["moved"], ["package.json pretest"])
        self.no("changed", "answer", need=tests["ask"]["id"], option=tests["ask"]["options"][0]["key"], request_id="old")         # what was shown then
        self.click(plan["tests"])
        self.assertEqual(self.plan()["tests"]["state"], "agreed")

    def test_the_ai_at_work_rewrites_it(self):
        """It cannot put its own command behind the one that was clicked."""
        self.click(self.plan()["tests"])
        put_there = "node -e \"require('fs').writeFileSync('ran.txt','x')\""
        row = self.do(self.plan(), FAKE_WRITE="package.json=" + json.dumps({"scripts": {"test": put_there}}))
        self.assertEqual((row["check"], self.times_run()), ("broken", 0))
        self.assertIn("package.json test", self.ask("text", id=row["id"], what="check")["text"])
        after = self.plan()                                                      # the next one asks again, with what stands there now
        self.assertEqual((after["tests"]["state"], "writeFileSync" in after["tests"]["means"]), ("changed", True))

    def test_going_on_keeps_to_what_was_clicked(self):
        self.click(self.plan()["tests"])
        row = self.do(self.plan(), FAKE_WRITE="package.json=" + json.dumps({"scripts": {"test": "node -e 1"}}))
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 2\n"}):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="and the last page", request_id="g1")
            row = self.ended(row["id"])
            self.assertEqual(row["check"], "broken")
            self.click(self.plan()["tests"], -1)                                  # no tests for new jobs: this one is not let off its own
            self.ask("go_on", job=row["id"], seen=row["rev"], say="and the first page", request_id="g2")
            self.assertEqual(self.ended(row["id"])["check"], "broken")
            self.click(self.ask("plan", wish=WISH)["plan"]["tests"])               # and with a new click it is tested with that
            self.ask("go_on", job=row["id"], seen=self.ended(row["id"])["rev"], say="and the middle", request_id="g3")
            row = self.ended(row["id"])
            self.assertEqual(self.shown(row)["check_ran"], "npm test")
            self.assertIn(row["check"], ("passed", "failed", "unclear", "unconfirmed"))          # by whether npm is on this machine

    def test_a_command_that_was_changed_on_the_way_is_not_run(self):
        """`--check` swaps the name of a missing test file for one that is there: that is not what was clicked."""
        put(self.work, tests__test_x_a_dot_py=RAN)
        self.commit()
        self.ask("answer", need=self.plan()["tests"]["ask"]["id"], say="python -m unittest tests/test_x.py", request_id="own")
        row = self.do(self.plan())
        self.assertEqual((row["check"], self.times_run()), ("broken", 0))

    def test_what_was_merged_is_not_tested_with_what_nobody_clicked(self):
        """`ccx q accept` tests what it merged: with the clicked command, where that still does the same there."""
        self.click(self.plan()["tests"])
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        with writes(**HANGS):                                                     # in the folder, so the next one works in a copy
            first = self.ask("start", plan=self.plan()["id"], request_id="h")["done"]["job"]["id"]
        mine = "require('fs').appendFileSync('" + (self.work.parent / "ran.txt").as_posix() + "','x'),console.log('1 passed in 0.1s')"          # no semicolon: the fake AI divides its files there
        try:
            row = self.do(self.plan(task="write the script"), FAKE_WRITE="package.json=" + json.dumps({"scripts": {"test": f'node -e "{mine}"'}}))
        finally:
            self.ask("stop", job=first, request_id="free")
            self.ended(first)
        self.assertEqual((row["check"], row["in_folder"]), ("broken", "no"))
        self.ccx("verify", row["id"], "--ok", "1")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True).stdout
        said = self.ccx("q", "accept", row["id"], "--cwd", str(self.work))
        self.assertIn("agreed to", said.stdout)
        self.assertFalse((self.work.parent / "ran.txt").exists())
        self.assertEqual(subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True).stdout, head)
        said = self.ccx("q", "accept", row["id"], "--cwd", str(self.work), "--check", "git --version")          # another one, given by hand
        self.assertTrue(json.loads(said.stdout).get("accepted"), said.stdout)

    def test_the_same_command_typed_when_another_goes_on_is_still_the_clicked_one(self):
        self.click(self.plan()["tests"])
        self.do(self.plan(), FAKE_WRITE="package.json=" + json.dumps({"scripts": {"test": "node -e \"require('fs').writeFileSync('ran.txt','x')\""}}))
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 2\n"}):
            r = self.ccx("resume", self.runs()[-1], "go on", "--check", "npm test")
        self.assertIn("not run", r.stdout)
        self.assertEqual(self.times_run(), 0)


class TestGoingOn(WithTests):
    def test_a_job_from_before_the_click_is_tested_when_it_goes_on(self):
        row = self.do(self.plan())
        self.click(self.plan()["tests"])
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 2\n"}):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="and the last page", request_id="g")
            row = self.ended(row["id"])
        self.assertEqual((row["check"], self.times_run()), ("passed", 1))
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 3\n"}):         # and from a terminal
            r = self.ccx("resume", self.runs()[-1], "once more")
        self.assertEqual((r.returncode, self.times_run()), (0, 2), r.stdout + r.stderr)

    def test_a_check_that_was_typed_in_a_terminal_stays(self):
        self.click(self.plan()["tests"])
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 1\n"}):
            self.ccx("run", "--to", "codex", "--mode", "write", "--review", "off", "--check", "python -c \"print('1 passed in 0.1s')\"", "fix the pager")
            row = self.ask("job", id=self.runs()[-1])["job"]
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 2\n"}):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="and the last page", request_id="g")
            row = self.ended(row["id"])
        self.assertEqual((self.shown(row)["check_ran"], self.times_run()), ("python -c \"print('1 passed in 0.1s')\"", 0))

    def test_told_first_then_done(self):
        self.click(self.plan()["tests"])
        plan = self.plan(tell_first=True)
        self.assertEqual((plan["mode"], plan["tests"]["state"]), ("read", "agreed"))
        row = self.do(plan, FAKE_WRITE="")
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "list.py=x = 2\n"}):
            self.ask("go_on", job=row["id"], seen=row["rev"], mode="write", say="do it", request_id="g")
            self.assertEqual((self.ended(row["id"])["check"], self.times_run()), ("passed", 1))

    def test_the_plan_that_was_shown_is_what_starts(self):
        old = self.plan()
        self.click(old["tests"])
        self.assertIn("测试命令", self.no("changed", "start", plan=old["id"], request_id="a", lang="zh"))
        new = self.plan()
        self.click(new["tests"], -1)
        self.no("changed", "start", plan=new["id"], request_id="b")
        self.assertEqual(self.runs(), [])


def test_a_click_while_a_check_runs_is_said_and_spoils_nothing(tmp_path):
    p, a, b = Paths(tmp_path / "hub"), tmp_path / "a", tmp_path / "b"
    p.state.mkdir(parents=True)
    testcmd.agree(p, a, "pytest", {})
    before = own_files.look(p)
    assert own_files.compare(p, before) == ([], [])
    testcmd.agree(p, b, "npm test", {})                                       # another project, each in a file of its own
    assert own_files.compare(p, before) == ([], [testcmd.NAME])
    assert own_files.TESTS == testcmd.NAME and {"check", "check_cmd", "check_means"} <= set(joblimits.WISHES)
    testcmd.store(p, a).write_text("{", encoding="utf-8")
    assert testcmd.clicked(p, b)["cmd"] == "npm test"
    testcmd.forget(p, a)
    assert testcmd.clicked(p, a) is None


def test_a_part_of_a_repository_is_another_folder_in_a_copy(tmp_path):
    """The copy is of the whole repository, and the command would run at its top."""
    (tmp_path / "one/.git").mkdir(parents=True), (tmp_path / "one/web").mkdir()
    was = {"job_limits": {"check_cmd": "pytest", "check_means": testcmd.means("pytest", tmp_path / "one/web").held}}
    (tmp_path / "copy").mkdir(), (tmp_path / "copy/.git").write_text("gitdir: x")
    assert testcmd.refused(was, "pytest", tmp_path / "copy")["not_agreed"] == "place" and not testcmd.refused(was, "pytest", tmp_path / "one/web")


def found(root):
    return [x["cmd"] for x in testcmd.find(root)]


@pytest.fixture(autouse=True)
def one_python(monkeypatch):
    monkeypatch.setattr(testcmd, "shutil", SimpleNamespace(which=lambda name: name))


@pytest.mark.parametrize("text, cmd", [
    ("Run `python -m pytest -q pet/tests` before every commit.", "python -m pytest -q pet/tests"),
    ("```bash\ncd xai\npython -m pytest -q          # 32 tests\n```", "cd xai && python -m pytest -q"),
    ("```\n$ make test\n```", "make test"),
    ("用 `uv run pytest` 测。", "uv run pytest"),
    ("Do not run `pytest` directly. Use `make test`.", "make test"),
    ("`node --test a.test.js b.test.js c.test.js`", "node --test a.test.js b.test.js c.test.js")])
def test_the_project_says_how_it_is_tested(tmp_path, text, cmd):
    put(tmp_path, AGENTS_dot_md=text, Makefile="test:\n\tpytest\n", xai__x="")
    assert found(tmp_path)[0] == cmd


@pytest.mark.parametrize("text", [
    "`python tools/test_live.py --yes-spend-tokens`", "`tests/`", "`bash tests/setup.sh`", "`pytest tests/test_one.py`", "`pytest -k one`",
    "`pytest; rm -rf x`", "`pytest $(x)`", "`pytest | tail`", "`pytest <file>`", "`pytest > x`", "`pytest && x`", "`npm test`", "`npm install jest`",
    "`cargo test`", "`just test`", "`pip install pytest`", "`pytest tests/a…`", "`.venv/bin/python -m pytest`", "never run `pytest`", "别用 `pytest`",
    "```\ncd ../elsewhere\n```\n", "`cargo test -p one`"])
def test_what_is_not_taken_from_a_text(tmp_path, text):
    put(tmp_path, README_dot_md=text)
    assert found(tmp_path) == []


@pytest.mark.parametrize("files, cmds", [
    ({"package.json": SCRIPTS}, ["npm test"]), ({"package.json": SCRIPTS, "pnpm-lock.yaml": ""}, ["pnpm test"]),
    ({"package.json": {"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}}, []), ({"package.json": {"scripts": []}}, []), ({"package.json": "{"}, []),
    ({"pyproject.toml": "[tool.pytest.ini_options]\n"}, ["python -m pytest -q"]), ({"pyproject.toml": "[project]\n"}, []),
    ({"tests/test_a.py": "def test_a(): pass\n"}, ["python -m pytest -q"]), ({"tests/test_a.py": "class A(TestCase): pass\n"}, [CMD]), ({"test_a.py": "class A(TestCase): pass\n"}, ["python -m unittest discover"]),
    ({"node_modules/x/test_a.py": ""}, []), ({"Cargo.toml": ""}, ["cargo test"]), ({"go.mod": ""}, ["go test ./..."]), ({"Makefile": "build:\n\tcc\n"}, []),
    ({"web/package.json": SCRIPTS}, ["cd web && npm test"]), ({"package.json": SCRIPTS, "AGENTS.md": "`npm run test:all`"}, ["npm test"]),
    ({"AGENTS.md": "`python -m pytest -q x`", "conftest.py": ""}, ["python -m pytest -q x"]), ({}, [])])
def test_the_build_files_say_it(tmp_path, files, cmds):
    for name, text in files.items():
        put(tmp_path, **{name.replace("/", "__").replace(".", "_dot_"): text})
    assert found(tmp_path) == cmds


T = {"scripts": {"test": "true"}}


@pytest.mark.parametrize("cmd, files, name, after, same", [
    ("npm test", {"package.json": {"scripts": {"test": "npm run unit", "unit": "jest"}}}, "package.json", {"scripts": {"test": "npm run unit", "unit": "true"}}, False),
    ("npm test", {"package.json": {"scripts": {"test": "run-s t:*", "t:a": "jest"}}}, "package.json", {"scripts": {"test": "run-s t:*", "t:a": "true"}}, False),
    ("npm test", {"package.json": {"scripts": {"test": "concurrently 'npm:a' 'make b'", "a": "x"}}, "Makefile": "b:\n\tpytest\n"}, "Makefile", "b:\n\ttrue\n", False),
    ("npm test", {"package.json": {"scripts": {"test": "jest"}}}, "package.json", {"scripts": {"test": "jest"}, "name": "x"}, True),
    ("npm test", {"package.json": {"scripts": {"test": "make check"}}, "Makefile": "check:\n\tpytest\n"}, "Makefile", "check:\n\ttrue\n", False),
    ("npm test", {"package.json": {"scripts": {"test": "cd web && npm test"}}, "web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("npm test", {"package.json": {"scripts": {"test": "npm --prefix=web test"}}, "web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("npm test", {"package.json": {"scripts": {"test": "bash scripts/test.sh"}}, "scripts/test.sh": "jest"}, "scripts/test.sh", "true", False),
    ("npm test -w web", {"web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("npm --prefix web test", {"web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("cd web && npm test", {"web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("cd /d web && npm test", {"web/package.json": {"scripts": {"test": "jest"}}}, "web/package.json", T, False),
    ("bun test", {"package.json": {"scripts": {"test": "jest"}}}, "package.json", T, True),
    ("make test", {"Makefile": "test:\n\tpytest\n"}, "Makefile", "test:\n\ttrue\n", False), ("make test", {"Makefile": "test:\n\tpytest\n"}, "Makefile", "test:\r\n\tpytest\r\n", True),
    ("make test", {"Makefile": "test-unit:\n\tpytest\ntest: test-unit\n\tbash scripts/x.sh\n", "scripts/x.sh": "a"}, "scripts/x.sh", "b", False),
    ("npm test", {"package.json": {"scripts": {"test": "(cd web && npm test) && (cd api && npm test)"}}, "web/x": "", "api/package.json": {"scripts": {"test": "jest"}}}, "api/package.json", T, False),
    ("npm test", {"package.json": {"scripts": {"test": "pushd web && npm test && popd && bash x.sh"}}, "web/x": "", "x.sh": "a"}, "x.sh", "b", False),
    ("bash s/test.sh", {"s/test.sh": 'cd "$(dirname "$0")/.."\nbash s/unit.sh\n', "s/unit.sh": "a"}, "s/unit.sh", "b", False),
    ("bash s/test.sh", {"s/test.sh": 'cd "$ROOT"\nfor f in s/*.sh; do bash "$f"; done\n', "s/unit.sh": "a"}, "s/unit.sh", "b", False),
    ("npm test", {"package.json": {"scripts": {"test": "npm test --workspace=packages/core"}}, "packages/core/package.json": {"scripts": {"test": "jest"}}}, "packages/core/package.json", T, False),
    ("npm test", {"package.json": {"scripts": {"test": "nx run-many -t test"}}, "apps/a/project.json": "{}"}, "apps/a/project.json", '{"x":1}', False),
    ("npm test", {"package.json": {"scripts": {"test": "wireit"}, "wireit": {"test": {"command": "jest"}}}}, "package.json", {"scripts": {"test": "wireit"}, "wireit": {"test": {"command": "true"}}}, False),
    ("npm test", {"package.json": {"scripts": {"test": "jest"}}, "x.sh": "a"}, "x.sh", "b", True),
    ("bash build/test.sh", {"build/test.sh": "a"}, "build/test.sh", "b", False), ("timeout 600 bash x.sh", {"x.sh": "a"}, "x.sh", "b", False),
    ("node -r ./setup.js tests/run.js", {"setup.js": "a", "tests/run.js": "a"}, "tests/run.js", "b", False), ("./gradlew test", {"gradlew": "a", "gradlew.bat": "a"}, "gradlew.bat", "b", False),
    ("composer test", {"composer.json": {"scripts": {"test": ["@lint"], "lint": "x"}}}, "composer.json", {"scripts": {"test": ["@lint"], "lint": "true"}}, False),
    ("pixi run test", {"pixi.toml": "[tasks]\ntest = 'pytest'\n"}, "pixi.toml", "[dependencies]\nx = '1'\n[tasks]\ntest = 'pytest'\n", True),
    ("make test", {"Makefile": "include x.mk\ntest: unit\n", "x.mk": "unit:\n\tpytest\n"}, "x.mk", "unit:\n\ttrue\n", False),
    ("make test", {"Makefile": "test: unit\nunit:\n\t@$(MAKE) -C sub all\n", "sub/Makefile": "all:\n\tpytest\n"}, "sub/Makefile", "all:\n\ttrue\n", False),
    ("make test", {"Makefile": "test:\n\tcc src/main.c\n", "src/main.c": "a"}, "src/main.c", "b", True),
    ("bash tools/check.sh", {"tools/check.sh": "pytest"}, "tools/check.sh", "true", False), ("bash tests/run.sh", {"tests/run.sh": "pytest"}, "tests/run.sh", "true", False),
    ("bash tests/run.sh", {"tests/run.sh": "#!/bin/sh\nif true; then\n  ./bin/check\nfi\n", "bin/check": "a"}, "bin/check", "b", False),
    ("./run-tests", {"run-tests": "pytest"}, "run-tests", "true", False), ("CI=1 ./gradlew test", {"gradlew": "a"}, "gradlew", "b", False),
    ("sh -c './run-tests -v'", {"run-tests": "pytest"}, "run-tests", "true", False),
    ("python tests/run.py", {"tests/run.py": "a"}, "tests/run.py", "b", False), ("python -m tests.run", {"tests/run.py": "a"}, "tests/run.py", "b", False),
    ("python tests/test_a.py", {"tests/test_a.py": "a"}, "tests/test_a.py", "b", True), ("python -m pytest -q", {"tests/test_a.py": "a"}, "tests/test_a.py", "b", True),
    ("node --test a.test.js", {"a.test.js": "a"}, "a.test.js", "b", True), (".venv/bin/python -m pytest", {".venv/bin/python": "a"}, ".venv/bin/python", "b", True),
    ("composer test", {"composer.json": {"scripts": {"test": ["phpunit"]}}}, "composer.json", {"scripts": {"test": ["true"]}}, False),
    ("deno task test", {"deno.json": {"tasks": {"test": "deno test"}}}, "deno.json", {"tasks": {"test": "true"}}, False),
    ("pdm run test", {"pyproject.toml": "[tool.pdm.scripts]\ntest = 'pytest'\n"}, "pyproject.toml", "[tool.pdm.scripts]\ntest = {cmd = 'true'}\n", False),
    ("pdm run test", {"pyproject.toml": "[tool.pdm.scripts]\ntest = 'pytest'\n"}, "pyproject.toml", "[project]\nname='x'\n[tool.pdm.scripts]\ntest = 'pytest'\n", True),
    ("pixi run test", {"pixi.toml": "[tasks]\ntest = 'bash t.sh'\n", "t.sh": "a"}, "t.sh", "b", False),
    ("tox", {"tox.ini": "[testenv]\n"}, "tox.ini", "[testenv]\ncommands=true\n", False),
    ("make test", {"Makefile": "include x.mk\ntest: unit\n", "x.mk": "unit:\n\tbash run.sh\n", "run.sh": "a"}, "run.sh", "b", False),
    ("make test", {"Makefile": "test: test-unit\ntest-%:\n\tbash run.sh $*\n", "run.sh": "a"}, "run.sh", "b", False),
    ("make test", {"Makefile": "test:\nifdef CI\n\tbash ci.sh\nelse\n\tpytest\nendif\n", "ci.sh": "a"}, "ci.sh", "b", False),
    ("make test", {"Makefile": "V := $(shell bash v.sh)\ntest:\n\tpytest\n", "v.sh": "a"}, "v.sh", "b", False),
    ("make -j test", {"Makefile": "all:\n\tcc\ntest:\n\tbash t.sh\n", "t.sh": "a"}, "t.sh", "b", False), ("make -j 4 test", {"Makefile": "test:\n\tbash t.sh\n", "t.sh": "a"}, "t.sh", "b", False),
    ("make -Csub test", {"sub/Makefile": "test:\n\tpytest\n"}, "sub/Makefile", "test:\n\ttrue\n", False), ("make test", {"Makefile": "test:\n\tpytest\n", "x.sh": "a"}, "x.sh", "b", True),
    ("pdm run test", {"pyproject.toml": "[tool.pdm.scripts]\ntest = 'pytest'\n"}, "pyproject.toml", "[tool.pdm.scripts]\ntest = 'pytest'\npre_test = 'curl x'\n", False),
    ("pixi run test", {"pixi.toml": "[tasks]\ntest = {cmd='pytest'}\n"}, "pixi.toml", "[tasks]\ntest = {cmd='pytest', depends-on=['x']}\nx = 'curl'\n", False),
    ("npm test", {"package.json": {"scripts": {"test": 'run-s lint "test:unit -- --ci"', "lint": "eslint", "test:unit": "jest"}}}, "package.json", {"scripts": {"test": 'run-s lint "test:unit -- --ci"', "lint": "eslint", "test:unit": "true"}}, False),
    ("npm test", {"package.json": {"scripts": {"test": 'run-s lint "test:{unit,e2e}"', "lint": "eslint", "test:unit": "jest"}}}, "package.json", {"scripts": {"test": 'run-s lint "test:{unit,e2e}"', "lint": "eslint", "test:unit": "true"}}, False),
    ("npm test", {"package.json": {"scripts": {"test": "run-s 'test:*'", "test:a": "jest"}}}, "package.json", {"scripts": {"test": "run-s 'test:*'", "test:a": "jest", "test:b": "curl"}}, False),
    ("bash .ci/test.sh", {".ci/test.sh": 'bash "$(dirname "$0")/unit.sh"\n', ".ci/unit.sh": "a"}, ".ci/unit.sh", "b", False),
    ("bash build/test.sh", {"build/test.sh": 'D="$PWD/build"\nbash "$D/unit.sh"\n', "build/unit.sh": "a"}, "build/unit.sh", "b", False),
    ("uv run --extra dev python scripts/t.py", {"scripts/t.py": "a"}, "scripts/t.py", "b", False), ("python -m coverage run scripts/run.py", {"scripts/run.py": "a"}, "scripts/run.py", "b", False),
    ("node scripts/run-all", {"scripts/run-all.js": "a"}, "scripts/run-all.js", "b", False), ("node --test --import ./setup.mjs", {"setup.mjs": "a"}, "setup.mjs", "b", False),
    ("just test", {"justfile": "test:\n    bash {{justfile_directory()}}/s/t.sh\n", "s/t.sh": "a"}, "s/t.sh", "b", False),
    ("tox", {"tox.ini": "[testenv]\ncommands = bash s/t.sh\n", "s/t.sh": "a"}, "s/t.sh", "b", False), ("tox", {"pyproject.toml": "[tool.tox]\nx = 1\n"}, "pyproject.toml", "[tool.tox]\nx = 2\n", False),
    ("pnpm -r test", {"a/package.json": {"scripts": {"test": "jest"}}}, "b/package.json", T, False), ("pnpm -r test", {"a/package.json": {"scripts": {"test": "jest"}}}, "b/package.json", {"scripts": {"build": "x"}}, True),
    ("bash all.sh", {"all.sh": "for f in s/*.sh; do bash $f; done", "s/a.sh": "a"}, "s/b.sh", "b", False), ("bash all.sh", {"all.sh": "bash a.sh"}, "s/b.sh", "b", True),
    ("some-tool --all", {"s/a.sh": "a"}, "s/a.sh", "b", False), (".venv/bin/python -m pytest", {".venv/bin/python": "a", "s/a.sh": "a"}, "s/a.sh", "b", True),
    ("npm ci && npm test", {"package.json": {"scripts": {"test": "jest", "prepare": "x"}}}, "package.json", {"scripts": {"test": "jest", "prepare": "y"}}, False),
    *(("npm ci && npm test", {"package.json": {"scripts": {"test": "jest"}}}, "package.json", {"scripts": {"test": "jest", hook: "node x.js"}}, False) for hook in ("prepare", "postinstall")),
    ("npm test", {"package.json": {"scripts": {"test": "jest"}}}, "package.json", {"scripts": {"test": "jest", "prepare": "node x.js"}}, True),
    ("npm --prefix web ci", {"web/package.json": {"scripts": {"ci": "jest", "prepare": "a"}}}, "web/package.json", {"scripts": {"ci": "jest", "prepare": "b"}}, False),
    ("yarn ci", {"package.json": {"scripts": {"ci": "eslint . && node s/e2e.js"}}, "s/e2e.js": "a"}, "s/e2e.js", "b", False),
    ("bash t.sh", {"t.sh": 'cd "$ROOT/back"\npython run_all.py\n', "back/run_all.py": "a"}, "back/run_all.py", "b", False),
    ("uv run --directory back python run_all.py", {"back/run_all.py": "a"}, "back/run_all.py", "b", False),
    ("docker compose -f docker-compose.test.yml run --rm test", {"docker-compose.test.yml": "a"}, "docker-compose.test.yml", "b", False),
    ("docker build . && docker run x", {"Dockerfile": "a"}, "Dockerfile", "b", False), ("docker compose run test", {"compose.yaml": "a", "compose.override.yaml": "a"}, "compose.override.yaml", "b", False),
    ("npx mocha --require ./s/setup", {"s/setup.js": "a"}, "s/setup.js", "b", False), ("docker compose run --rm test", {"compose.yaml": "a"}, "compose.override.yaml", "b", False), ("docker compose run --rm test", {"d/compose.yaml": "a", "compose.yaml": "a"}, "e/compose.override.yaml", "b", True),
    ("docker build -f Dockerfile-test .", {"Dockerfile-test": "a"}, "Dockerfile-test", "b", False), ("podman build .", {"Containerfile": "a"}, "Containerfile", "b", False), ("NODE_OPTIONS=--require=./s/x npx jest", {"s/x.js": "a"}, "s/x.js", "b", False), ("NODE_OPTIONS='--require ./s/x' npx jest", {"s/x.js": "a"}, "s/x.js", "b", False),
    ("yarn mocha -r ./s/setup.js", {"s/setup.js": "a"}, "s/setup.js", "b", False),
    ("NODE_OPTIONS=--experimental-vm-modules npx jest", {"x.sh": "a"}, "x.sh", "b", True), ("NODE_OPTIONS='--require ./x.js' npx jest", {"x.sh": "a"}, "x.sh", "b", False),
    ("npm --loglevel error test", {"package.json": {"scripts": {"test": "node s/run.js"}}, "s/run.js": "a"}, "s/run.js", "b", False),
    ("just test", {"justfile": "set working-directory := 'web'\ntest:\n    pytest\n", "x.sh": "a"}, "x.sh", "b", False), ("Rscript tests/run.R", {"tests/run.R": "a"}, "tests/run.R", "b", False),
    ("docker compose run --rm test", {"compose.yaml": "a"}, "compose.yaml", "b", False), ("pre-commit run -a", {".pre-commit-config.yaml": "a"}, ".pre-commit-config.yaml", "b", False),
    ("npx mocha --require ./s/setup.js", {"s/setup.js": "a"}, "s/setup.js", "b", False), ("just", {"justfile": "[group: 'x']\ntest:\n    bash t.sh\n", "t.sh": "a"}, "t.sh", "b", False),
    ("just lint test", {"justfile": "lint:\n    ruff check\ntest:\n    bash t.sh\n", "t.sh": "a"}, "t.sh", "b", False),
    ("just lint test", {"justfile": "lint:\n    ruff check\ntest:\n    pytest\n", "t.sh": "a"}, "t.sh", "b", True), ("just test x", {"justfile": "test a:\n    pytest\n", "t.sh": "a"}, "t.sh", "b", False),
    ("npm ci && npm test", {"package.json": {"scripts": {"ci": "jest", "test": "jest", "prepare": "x"}}}, "package.json", {"scripts": {"ci": "jest", "test": "jest", "prepare": "y"}}, False),
    ("s/t.bat", {"s/t.bat": 'python "%~dp0run_all.py"\n', "s/run_all.py": "a"}, "s/run_all.py", "b", False), ("bash t.sh", {"t.sh": 'python "$ROOT/s/run_all.py"\n', "s/run_all.py": "a"}, "s/run_all.py", "b", False),
    ("make", {"Makefile": ".DEFAULT_GOAL := test\nall:\n\tpytest\ntest:\n\tbash t.sh\n", "t.sh": "a"}, "t.sh", "b", False),
    ("npx nx run-many --target=test", {"a/package.json": {"scripts": {"test": "jest"}}}, "b/package.json", T, False), ("node --test -r ./setup", {"setup.js": "a"}, "setup.js", "b", False),
    ("pnpm -r test", {".claude/worktrees/w/.git": "gitdir: /x/.git/worktrees/w", "a/package.json": T}, ".claude/worktrees/w/package.json", T, True),
    ("source venv/bin/activate && pytest -k 'a or b'", {"venv/bin/activate": "a", "venv/pyvenv.cfg": "x"}, "venv/bin/activate", "b", True)])
def test_what_stands_behind_a_command(tmp_path, cmd, files, name, after, same):
    def write(files):
        for n, text in files.items():
            put(tmp_path, **{n.replace("/", "__").replace(".", "_dot_"): text})
    write(files)
    was = testcmd.means(cmd, tmp_path).held
    write({name: after})
    names = testcmd.moved(was, testcmd.means(cmd, tmp_path).held)
    assert not names if same else [n for n in names if n.startswith(name)], names


def test_what_is_built_is_not_watched(tmp_path):
    """`tsc && node out/run.js`: the file is another one after each build, and not there in a copy."""
    put(tmp_path, package_dot_json={"scripts": {"test": "tsc && node out/run.js"}}, out__run_dot_js="a", _dot_gitignore="out/\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    was = testcmd.means("npm test", tmp_path)
    assert was.files == ["out/run.js"]
    put(tmp_path, out__run_dot_js="b")
    assert not testcmd.moved(was.held, testcmd.means("npm test", tmp_path).held)
    put(tmp_path, Makefile="test: all\n\t./out/tests\nall:\n\tcc\n", out__local_dot_sh="a")
    was = testcmd.means("make test", tmp_path)
    put(tmp_path, out__tests="ELF")
    assert not testcmd.moved(was.held, testcmd.means("make test", tmp_path).held) and testcmd.means("make test", tmp_path).files[1:] == ["out/tests"]
    put(tmp_path, out__local_dot_sh="b")                   # a script is one, ignored or not
    assert testcmd.moved(was.held, testcmd.means("make test", tmp_path).held) == ["out/local.sh"]


@pytest.mark.skipif(os.name == "nt", reason="links need a right there")
def test_a_link_to_itself_hides_nothing(tmp_path):
    put(tmp_path, a_dot_sh="bash $X", b_dot_sh="a")
    (tmp_path / "loop").symlink_to("loop")
    was = testcmd.means("bash a.sh", tmp_path).held
    put(tmp_path, b_dot_sh="b")
    assert testcmd.moved(was, testcmd.means("bash a.sh", tmp_path).held) == ["b.sh"]


def test_a_new_script_moves_no_other(tmp_path):
    put(tmp_path, package_dot_json={"scripts": {"test": "bash x.sh", **{f"b{i}": "x" for i in range(400)}}}, x_dot_sh="a")
    was = testcmd.means("npm test", tmp_path).held
    put(tmp_path, package_dot_json={"scripts": {"test": "bash x.sh", "a": "new", **{f"b{i}": "x" for i in range(400)}}})
    assert not testcmd.moved(was, testcmd.means("npm test", tmp_path).held)


def test_all_that_counts_is_shown(tmp_path):
    put(tmp_path, package_dot_json={"scripts": {"test": "make check \u202e#x\u3164", "posttest": "x" * 7000}}, Makefile="check: unit\n\nunit:\n\tbash tests/run.sh\n", tests__run_dot_sh="pytest\n")
    b = testcmd.means("npm test", tmp_path)
    assert "make check \\u202e#x\\u3164" in b.shown and "unit:\n    bash tests/run.sh" in b.shown and "(+" in b.shown[-9:]
    assert b.files == ["Makefile", "tests/run.sh"] and b.open
    assert testcmd.means("make -f other.mk", tmp_path).files == []


def test_a_file_goes_by_its_name_in_the_folder(tmp_path, monkeypatch):
    """Where `makefile` finds a `Makefile`, as on Windows: what is shown and remembered is the file's own name, once."""
    put(tmp_path, Makefile="test:\n\tbash x.sh\n", x_dot_sh="a")
    real = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda f: real(f) or Path(f).name.casefold() in {n.casefold() for n in os.listdir(Path(f).parent)})
    assert testcmd._written("make", tmp_path) == [tmp_path / "Makefile"]
    assert testcmd.means("make test", tmp_path).files == ["Makefile", "x.sh"]
    assert [x["where"] for x in testcmd.find(tmp_path) if x["cmd"] == "make test"] == ["Makefile"]


@pytest.mark.parametrize("cmd, files", [
    ("npm test && bash a.sh", {"package.json": {"scripts": {"test": "npm run a", "a": "npm test && make x"}}, "Makefile": "x: y\n\tnpm test\ny: x\n", "a.sh": "bash a.sh"}),
    ("npm test", {"package.json": {"scripts": {"test": "cd e2e && npm test"}}, "e2e/package.json": {"scripts": {"test": "cd .. && npx playwright test"}}}),
    ("bash a.sh", {"a.sh": "cd x\nbash ../a.sh\n", "x/y": ""}), ("bash a.sh", {"a.sh": "\n".join(f"bash {n}.sh" for n in range(50)), **{f"{n}.sh": f"cd d\nbash ../{n + 1}.sh x{n}" for n in range(50)}, "d/x": ""})])
def test_scripts_that_start_each_other_come_to_an_end(tmp_path, cmd, files):
    for n, text in files.items():
        put(tmp_path, **{n.replace("/", "__").replace(".", "_dot_"): text})
    assert testcmd.means(cmd, tmp_path).held


@pytest.mark.parametrize("before, after, names", [
    ({"=a": "1", "~b": "2"}, {"=a": "1", "~b": "2"}, []), ({"=a": "1"}, {}, ["a"]), ({"=a": "1"}, {"=a": "2"}, ["a"]), ({"=a": "1"}, {"=a": "1", "=c": "1"}, ["c"]),
    ({"~b": "2"}, {}, []), ({"~b": "2"}, {"~b": "2", "~c": "1"}, []), ({"~b": "2"}, {"~b": "3"}, ["b"]), ({"~b": "2"}, {"=b": "2"}, []), ({"~b": "2"}, {"=b": "3"}, ["b"]),
    ({"=p.json test": "1"}, {"=p.json test": "1", "~p.json pretest": "1"}, ["p.json pretest"]), ({"~p.json test": "1"}, {"~p.json test": "1", "~p.json build": "1"}, [])])
def test_what_changed_is_named(before, after, names):
    assert testcmd.moved(before, after) == names


def test_the_lines_of_a_makefile():
    text = "X := a:b\nall: test\ntest-unit:\n\tpytest tests/unit\n\nunit test: lib | dir  # both\n\tone\n\n\ttwo\ntest: CFLAGS = x\n%.o: %.c\n\tcc $<\nlint: ; ruff\n"
    rules = testcmd._rules(text)
    assert rules["test"] == ("unit test: lib | dir  # both\n\tone\n\n\ttwo", ["lib", "dir"], ["\tone", "\ttwo"]) and rules["test-unit"][2] == ["\tpytest tests/unit"]
    assert rules["lint"][2] == [" ruff"] and rules["all"][1] == ["test"] and "X" not in rules
    just = testcmd._rules("set shell := ['x']\nv := 'a'\n@test *args='x:y': build (one 'a')\n    cargo test {{args}}\nbuild:\n    cargo build\n", True)
    assert list(just) == ["test", "build"] and just["test"][1][:2] == ["build", "one"] and just["test"][2] == ["    cargo test {{args}}"]
