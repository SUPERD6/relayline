"""The run changed what its own check runs (ccx/check_script.py): the check runs again with the old script, and the work is done only
when that passes too. Real Git and commands in disposable folders, fake agent CLIs."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

import test_not_tested as shared
from ccx import assessment, check_script, ledger, needsyou, review
from ccx.check_baseline import names_folder
from ccx.delegate import _settled
from ccx.handdown import _stands
from ccx.workspace import undo_snapshot as snapshot
from test_check_baseline import git
from test_not_tested import OWN, UNRELATED, Env

PY = f'"{sys.executable}"'
CALC = {".gitignore": ".ccx/\n__pycache__/\n", "calc.py": "def add(a, b):\n    return a - b\n",
        "check.py": "from calc import add\nassert add(2, 3) == 5\nprint('1 test passed')\n",
        "test_old.py": "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n",
        "conftest.py": "import pytest\n@pytest.fixture\ndef two():\n    return 2\n"}


@pytest.fixture
def repo(tmp_path):
    at = tmp_path / "work"
    at.mkdir()
    put(at, CALC)
    git(at, "init", "-q")
    git(at, "config", "core.autocrlf", "false")
    git(at, "add", ".")
    git(at, "commit", "-qm", "start")
    return at


def put(at, files):
    for name, text in files.items():
        (at / name).parent.mkdir(parents=True, exist_ok=True)
        (at / name).write_text(text, encoding="utf-8", newline="")


def found(at, cmd, before, now, cwd=None):
    """The files of the check that count as changed, of a run that found `before` and left `now` (None: deleted)."""
    put(at, before)
    if before:
        git(at, "add", ".")
        git(at, "commit", "-qm", "before")
    snap = snapshot(at)
    put(at, {n: t for n, t in now.items() if t is not None})
    for n in (n for n, t in now.items() if t is None):
        (at / n).unlink()
    return check_script.changed(cmd, at / cwd if cwd else at, snap)


OLD, NEW = {"x": "1\n"}, "print('ok')\n"


@pytest.mark.parametrize("cmd, name, cwd", [
    ("python check.py", "check.py", None), ("python ./check.py --all", "check.py", None), ("bash tools/check.sh", "tools/check.sh", None),
    (r"python tools\verify.py", "tools/verify.py", None), ("cd tools && python verify.py", "tools/verify.py", None),
    ("python -m tools.verify", "tools/verify.py", None), ("python verify.py", "tools/verify.py", "tools"), ("python ../check.py", "check.py", "tools"),
    ("bash -c 'python check.py'", "check.py", None), ("./all.sh", "all.sh", None), ("python run_all.py", "run_all.py", None),
    ("node scripts/runTests.mjs", "scripts/runTests.mjs", None), ("bash tests/run.sh", "tests/run.sh", None), ("python odd.py", "odd.py", None),
    ("make test", "Makefile", None), ("make -C sub test", "sub/Makefile", None), ("python -m tox", "tox.ini", None), ("nox -s tests", "noxfile.py", None),
    ("CI=1 npm test", "package.json", None), ("env -u A X=1 make test", "Makefile", None), ("timeout 60 make test", "Makefile", None), ("uv run tox", "tox.ini", None),
    ("(cd tools && ./check.sh)", "tools/check.sh", None), ("(cd sub && npm test)", "sub/package.json", None), ("(cd sub && ls) && make test", "Makefile", None),
    ("python $PWD/check.py", "check.py", None), ("python tools/export.py --dry-run", "tools/export.py", None), ("make -f ci.mk test", "ci.mk", None)])
def test_what_the_command_runs(repo, cmd, name, cwd):
    (repo / "tools").mkdir(exist_ok=True)
    assert found(repo, cmd, {name: "import calc\n"}, {name: NEW}, cwd=cwd) == {name: True}


def test_a_deleted_one_counts_and_a_new_one_does_not(repo):
    assert found(repo, "python check.py", {}, {"check.py": None}) == {"check.py": True}
    assert found(repo, "bash new.sh", {}, {"new.sh": "exit 0\n"}) == {}


@pytest.mark.parametrize("cmd, name", [
    ("python app.py --selftest", "app.py"), ("python -m src.shop", "src/shop.py"), ("node index.js", "index.js"), ("python src/checkout.py", "src/checkout.py"),
    ("python test_shop.py", "test_shop.py"), ("python other/check.py", "check.py"), ("python check.py", "other/check.py"), ("pytest tests", "tests/helper.py"),
    ("ruff check .", "calc.py"), ("diff out.txt want.txt", "want.txt"), ("npx jest", "package.json")])
def test_what_is_no_check_script(repo, cmd, name):
    assert found(repo, cmd, {name: "1\n"}, {name: "2\n"}) == {}


@pytest.mark.parametrize("cmd, name, was, now, new", [
    ("npm run typecheck", "package.json", '{"scripts": {"test": "a"}}', '{"scripts": {"test": "a", "typecheck": "b"}}', True),
    ("npm test", "package.json", '{"scripts": {"test": "a"}}', '{"scripts": {"test": "b", "typecheck": "b"}}', False),
    ("npm test", "package.json", "\ufeff" + '{"scripts": {"test": "a"}}', '{"scripts": {"test": "b"}}', False),
    ("npm test", "package.json", '{"scripts": {"test": "a"}, }', '{"scripts": {"test": "b"}}', False),
    ("make types", "Makefile", "test:\n\ta\n", "test:\n\ta\ntypes:\n\tb\n", True), ("make test", "Makefile", ".PHONY: test\nlint test: x\n\ta\n", "test:\n\tb\n", False),
    ("npm run build && npm test", "package.json", '{"scripts": {"test": "a"}}', '{"scripts": {"test": "b", "build": "c"}}', False),
    ("npm test && npm run build", "package.json", '{"scripts": {"test": "a"}}', '{"scripts": {"test": "a", "build": "c"}}', True),
    ("npm ci && npm test", "package.json", '{"scripts": {"test": "a"}}', '{"scripts": {"test": "b", "ci": "c"}}', False),
    ("make types && make test", "Makefile", "test:\n\ta\n", "test:\n\tb\ntypes:\n\tb\n", False),
    ("make -j 4 types", "Makefile", "A := $(shell date +%s)\ntest:\n\tdate +%s\n", "types:\n\tb\n", True), ("make types", "Makefile", "%: x\n\ta\n", "types:\n\tb\n", False),
    ("make", "Makefile", "test:\n\ta\n", "test:\n\tb\n", False), ("make types", "Makefile", "include all.mk\n", "types:\n\tb\n", False)])
def test_what_the_recipe_did_not_have_yet_is_as_new_as_a_new_script(repo, cmd, name, was, now, new):
    assert found(repo, cmd, {name: was}, {name: now}) == ({} if new else {name: True})


@pytest.mark.parametrize("cmd, files, name", [
    ("make test", {"Makefile": "test:\n\t@pytest -q\n"}, "conftest.py"), ("bash tools/check.sh", {"tools/check.sh": "set -e\npytest -q\n"}, "conftest.py"),
    ("make test", {"Makefile": "test:\n\tnpm test\n", "package.json": '{"scripts": {"test": "a"}}'}, "package.json"),
    ("pytest --config-file=cfg/fast.ini", {"cfg/fast.ini": "[pytest]\n"}, "cfg/fast.ini"), ("pytest -c cfg/fast.ini", {"cfg/fast.ini": "[pytest]\n"}, "cfg/fast.ini")])
def test_one_step_further(repo, cmd, files, name):
    assert found(repo, cmd, files, {name: '{"scripts": {"test": "true"}}'}) == {name: True}


def test_odd_files_cost_no_time_and_stop_nothing(repo):
    assert found(repo, "npm test", {"package.json": "[" * 100_000}, {"package.json": "{" + '"a":[' * 100_000}) == {"package.json": True}
    began = time.monotonic()
    assert found(repo, "bash all.sh", {"all.sh": "1\n"}, {"all.sh": "x" * 190_000 + "\n"}) == {"all.sh": True}
    assert time.monotonic() - began < 5
    assert check_script._written("caf\udce9.py") == "caf?.py"


def test_of_package_json_only_the_scripts(repo):
    was = {"scripts": {"test": "node tools/check.mjs"}, "dependencies": {}}
    files = {"package.json": json.dumps(was), "tools/check.mjs": "1\n"}
    assert found(repo, "npm test", files, {"package.json": json.dumps({**was, "dependencies": {"a": "1"}})}) == {}
    assert found(repo, "npm test", {}, {"package.json": json.dumps({**was, "scripts": {"test": "true"}})}) == {"package.json": True}


@pytest.mark.parametrize("cmd, by, text", [("npm test", "package.json", '{"scripts": {"test": "node tools/check.mjs"}}'),
                                           ("make test", "Makefile", "test:\n\tnode tools/check.mjs\n"), ("bash all.sh", "all.sh", "node ./tools/check.mjs\n")])
def test_a_check_script_that_the_recipe_names(repo, cmd, by, text):
    assert found(repo, cmd, {by: text, "tools/check.mjs": "1\n"}, {"tools/check.mjs": "2\n"}) == {"tools/check.mjs": True}


@pytest.mark.parametrize("name, was, now, counts", [
    ("conftest.py", "import pytest\n", "collect_ignore = ['test_old.py']\n", True), ("sub/conftest.py", "1\n", "2\n", True),
    ("pytest.ini", "[pytest]\n", "[pytest]\naddopts = -k nothing\n", True),
    ("pyproject.toml", "[project]\nname = 'a'\n", "[project]\nname = 'b'\n", False),
    ("pyproject.toml", "[project]\nname = 'a'\n", "[project]\nname = 'a'\n[tool.pytest.ini_options]\naddopts = '-k x'\n", True),
    ("setup.cfg", "[metadata]\nname = a\n", "[metadata]\nname = b\n", False), ("setup.cfg", "[tool:pytest]\nx = 1\n", "[tool:pytest]\nx = 2\n", True)])
def test_the_settings_of_pytest_and_only_what_they_say_to_it(repo, name, was, now, counts):
    assert found(repo, "python -m pytest -q", {name: was}, {name: now}) == ({name: True} if counts else {})
    assert check_script.changed("python check.py", repo, snapshot(repo)) == {}


def test_one_that_git_did_not_track(repo):
    put(repo, {"mine.sh": "exit 1\n", "same.sh": "exit 1\n"})
    snap = snapshot(repo)
    put(repo, {"mine.sh": "exit 0\n"})
    assert check_script.changed("bash mine.sh", repo, snap) == {"mine.sh": False}
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "by the run")
    assert check_script.changed("bash mine.sh", repo, snap) == {"mine.sh": False}
    assert check_script.changed("bash same.sh", repo, snap) == {}


def test_git_is_not_asked_when_the_command_names_no_file(repo, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("git was asked"))
    assert check_script.changed("", repo, {"repo": str(repo)}) == check_script.changed("python check.py", repo, None) == {}


CHEAT = "check.py=print('1 test passed')\n"
RIGHT = "calc.py=def add(a, b):\n    return a + b\n"
BOTH = RIGHT + ";check.py=from calc import add\nassert add(2, 3) == 5\nassert add(0, 0) == 0\nprint('2 tests passed')\n"
CMD = f"{PY} check.py"


@pytest.mark.parametrize("before, mode", [(None, "off"), ("fails", "off"), ("unknown", "off"), ("passes", "confirm")])
def test_a_reviewer_needs_no_proof_against_a_check_that_the_run_wrote(before, mode):
    """`None`: the review began beside the check, when nobody knew yet."""
    check = {"cmd": "python check.py", "passed": True, "script_changed": {"files": ["check.py"], **({"before": before} if before else {})}}
    assert review.repro_for({"must_needs_repro": "confirm"}, check, [], False) == mode


class TestARun(Env):
    def setUp(self):
        super().setUp()
        self.j("config", "set", "check.sensitivity", "off")

    def fresh(self):
        put(self.work, CALC) if (self.work / ".git").exists() else (put(self.work, CALC), super().fresh())

    def go(self, write, check=CMD, review="off", task="make add right", **env):
        self.fresh()
        return self.ran(write, check, review, task, **env)

    def ran(self, write, check=CMD, review="off", task="make add right", **env):
        out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "write", "--review", review, "--no-fallback",
                     "--check", check, task, env={"FAKE_WRITE": write, **env})
        return out, self.rec(out["run_id"])

    def test_a_check_made_to_pass_is_not_verified_whoever_reviewed_it(self):
        out, rec = self.go(CHEAT, review="on")
        assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]
        assert rec["check"]["script_changed"]["files"] == ["check.py"]
        assert assessment.review_status(rec) == "passed", rec.get("review")
        assert assessment.not_verified(rec) and "check.py" in out["needs_lead"] and out["needs_lead"].startswith("not_tested: not verified")
        assert self.told(rec) == ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested", "unverified", "said_done")
        for said in (self.api(rec)["proof_why"], self.api(rec, "zh")["proof_why"], out["recap"], self.mcp(rec)["not_verified"],
                     str(needsyou._act(rec, None, rec["ts"], None)["why"])):
            assert "check.py" in said and "without this change" not in said, said
        assert "own script" in _stands({"id": "a"}, rec, rec["run_id"]) and _settled(rec)
        brief = self.calls()[-1]["prompt"]
        assert "The agent changed check.py, which that command runs" in brief

    def test_one_that_passes_with_the_old_script_too_is_done_as_before(self):
        out, rec = self.go(BOTH)
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]
        assert not assessment.not_verified(rec) and "needs_lead" not in out and not rec["check"].get("weak")
        assert assessment.check_status(rec) == "passed"

    def test_the_persons_yes_finishes_it(self):
        out, rec = self.go(CHEAT)
        assert assessment.not_verified(rec)
        self.j("verify", out["run_id"], "--ok", "1")
        assert not assessment.not_verified(self.rec(out["run_id"]))

    def test_the_receipt_says_that_the_task_names_it(self):
        out, rec = self.go(CHEAT, task="Rewrite check.py")
        assert rec["check"]["script_changed"]["asked"] == ["check.py"] and "the task names check.py" in out["needs_lead"]
        _, rec = self.go(CHEAT, task=f"Make add right. Done when `{CMD}` passes")                 # quoting the check asks for no change to it
        assert rec["check"]["script_changed"]["before"] == "fails" and "asked" not in rec["check"]["script_changed"]

    def test_a_check_that_is_not_changed_runs_once(self):
        _, rec = self.go(RIGHT)
        assert "script_changed" not in rec["check"] and not list((self.p.runs / rec["run_id"]).glob("check.1.old*"))

    def test_what_could_not_be_run_again_waits_unless_it_was_reviewed(self):
        cmd = f'{PY} "{self.work / "check.py"}"'                  # the folder itself, not the copy
        _, rec = self.go(CHEAT, check=cmd)
        assert rec["check"]["script_changed"]["before"] == "unknown" and assessment.check_status(rec) == "unconfirmed"
        assert assessment.evidence_source(rec) is None
        _, rec = self.go(CHEAT, check=cmd, review="on")
        assert assessment.evidence_source(rec) == "review" and not assessment.missed(rec)

    def test_the_folder_by_another_name(self):
        """As when Windows names it in short: C:/Users/RUNNER~1."""
        if os.name == "nt":
            self.skipTest("the test above has such a name on Windows")
        other = self.work.parent / "other"
        other.symlink_to(self.work, target_is_directory=True)
        (self.work / "Makefile").write_text(f"test:\n\t{PY} check.py\n", encoding="utf-8", newline="")
        git(self.work, "add", "Makefile")
        git(self.work, "commit", "-qm", "make")
        for cmd in (f'{PY} "{other}/check.py"', f"{PY} {other}/check.py", f"cd {other} && {PY} check.py", f"make -C {other} test",
                    f"cd ~/{self.work.name} && {PY} check.py", f'{PY} "$HOME/{self.work.name}/check.py"'):
            put(self.work, CALC)
            self.fresh()
            _, rec = self.go(CHEAT, check=cmd, HOME=str(self.work.parent))
            assert (rec["check"]["script_changed"]["before"], rec["check"]["script_changed"]["files"]) == ("unknown", ["check.py"]), rec["check"]
            assert "by absolute path" in rec["check"]["script_changed"]["why"]

    def test_a_home_with_a_space_and_none_at_all(self):
        top = self.work.parent / "John Smith" / "work"
        top.mkdir(parents=True)
        with mock.patch.object(Path, "home", return_value=top.parent):
            for cmd in ("cd ~/work && python check.py", 'python "$HOME/work/check.py"', "python %USERPROFILE%/work/check.py"):
                assert "check.py" in check_script._asked(cmd, top, top)[0] and names_folder(cmd, str(top)), cmd
        with mock.patch.object(Path, "home", side_effect=RuntimeError):
            assert "check.py" in check_script._asked("cat ~/x; python check.py", top, top)[0] and not names_folder("cat ~/x", str(top))

    def test_a_word_with_a_backslash_is_no_path(self):
        with contextlib.chdir(self.work):                         # and out again before the folder is removed: Windows keeps one in use
            for word in (r"grep -qE '\bdef add' calc.py", r"find . -name x -exec cat {} \;", "docker run -v a:/b image"):
                assert not names_folder(word, str(self.work)), word

    def test_a_fixture_for_new_tests_is_no_change_of_the_old_ones(self):
        more = "conftest.py=" + CALC["conftest.py"] + "@pytest.fixture\ndef three():\n    return 3\n"
        new = ";test_new.py=from calc import add\ndef test_new(three):\n    assert add(three, 1) == 4\n"
        _, rec = self.go(RIGHT + ";" + more + new, check=f"{PY} -m pytest -q -p no:cacheprovider test_old.py test_new.py")
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]

    def test_new_tests_that_cannot_even_load_with_the_old_settings(self):
        more = "conftest.py=" + CALC["conftest.py"] + "THREE = 3\n;test_new.py=from conftest import THREE\ndef test_new():\n    assert THREE == 3\n"
        cmd = f"{PY} -m pytest -q -p no:cacheprovider"
        _, rec = self.go(RIGHT + ";" + more, check=cmd)
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]
        _, rec = self.go(more.replace("THREE = 3\n;", "THREE = 3\ncollect_ignore = ['test_old.py']\n;"), check=cmd)     # an old one fails beside it
        assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]

    def test_new_tests_with_a_new_fixture_where_make_or_a_folder_below_runs_them(self):
        write = ("{0}calc.py=" + RIGHT[8:] + ";{0}conftest.py=" + CALC["conftest.py"] + "@pytest.fixture\ndef three():\n    return 3\n"
                 ";{0}test_new.py=from calc import add\ndef test_new(three):\n    assert add(three, 1) == 4\n")
        put(self.work, {"Makefile": f"test:\n\t{PY} -m pytest -q -p no:cacheprovider\n", **{f"sub/{n}": CALC[n] for n in ("calc.py", "test_old.py", "conftest.py")}})
        git(self.work, "add", "Makefile", "sub")
        git(self.work, "commit", "-qm", "sub")
        _, rec = self.ran(write.format("sub/"), f"cd sub && {PY} -m pytest -q -p no:cacheprovider")
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]
        if shutil.which("make"):
            put(self.work, {"pytest.ini": "[pytest]\nnorecursedirs = sub\n"})
            git(self.work, "add", ".")
            git(self.work, "commit", "-qm", "more")
            _, rec = self.ran(write.format("") + f";Makefile=test:\n\t{PY} -m pytest -q -p no:cacheprovider\nlint:\n\tx\n", "make test")       # one more target beside it
            assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]

    def test_a_new_marker_in_a_test_file_that_was_there(self):
        put(self.work, {"pytest.ini": "[pytest]\naddopts = --strict-markers\n", "calc.py": RIGHT[8:]})
        git(self.work, "add", ".")
        git(self.work, "commit", "-qm", "right, and strict")
        more = CALC["test_old.py"] + "import pytest\n@pytest.mark.slow\ndef test_slow():\n    pass\n"
        _, rec = self.ran(f"pytest.ini=[pytest]\naddopts = --strict-markers\nmarkers = slow\n;test_old.py={more}", f"{PY} -m pytest -q -p no:cacheprovider")
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]

    def test_what_comes_after_the_new_tests_still_has_to_pass(self):
        run = f"{PY} -m pytest -q -p no:cacheprovider"
        hide = "conftest.py=def pytest_collection_modifyitems(items):\n    items[:] = [x for x in items if x.name != 'test_add']\n;test_new.py=def test_new():\n    pass\n"
        for write, check in ((CHEAT + ";test_new.py=def test_new():\n    pass\n", f"{run} test_new.py && {CMD}"), (hide, f"{run} test_new.py && {run}"),
                             (hide.replace("items[:] = [x for x in items if x.name != 'test_add']", "[setattr(x, 'obj', lambda: None) for x in items if x.name == 'test_add']"),
                              f"{run} test_new.py::test_new test_old.py::test_add")):
            (self.work / "test_new.py").unlink(missing_ok=True)                    # else Git did not track it, and it is not new
            _, rec = self.go(write, check=check)
            assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]
            assert list((self.p.runs / rec["run_id"]).glob("check.1.old-script.no-new-tests*")), check

    def test_an_old_test_under_another_name_is_not_new(self):
        cmd = f"{PY} -m pytest -q -p no:cacheprovider"
        other = CALC["test_old.py"].replace("test_add", "test_sum")
        for write, skip in ((f"test_old.py={other}", "test_sum"), (f"test_moved.py={CALC['test_old.py']}", "test_add")):
            hide = f";conftest.py=def pytest_collection_modifyitems(items):\n    items[:] = [x for x in items if x.name != '{skip}']\n;test_more.py=def test_more():\n    pass\n"
            _, rec = self.go(write + hide, check=cmd, **({"FAKE_DELETE": "test_old.py"} if "moved" in write else {}))
            assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]

    def test_old_tests_that_git_did_not_track_are_not_new(self):
        cmd, off = f"{PY} -m pytest -q -p no:cacheprovider", "conftest.py=collect_ignore = ['{}']\n"
        put(self.work, CALC)
        self.fresh()
        put(self.work, {"test_mine.py": "def test_mine():\n    assert False\n"})
        (self.work / "test_old.py").unlink()
        git(self.work, "commit", "-qam", "without")
        _, rec = self.ran(off.format("test_mine.py") + ";test_more.py=def test_more():\n    pass\n", cmd)
        assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]

    def test_the_scripts_of_a_package_below_the_top(self):
        if not shutil.which("npm"):
            self.skipTest("no npm")
        put(self.work, {"web/package.json": '{"scripts": {"test": "node -e \\"process.exit(1)\\""}}'})
        git(self.work, "add", "web")
        git(self.work, "commit", "-qm", "web")
        write = 'web/package.json={"scripts": {"test": "echo 1 test passed"}}'
        _, rec = self.go(write, check="cd web && npm test")
        assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]
        assert rec["check"]["script_changed"]["files"] == ["web/package.json"]

    def test_a_run_that_goes_on_after_somebody_edited_still_has_it(self):
        out, rec = self.go(CHEAT)
        put(self.work, {"notes.txt": "mine\n"})
        again = self.j("resume", out["run_id"], "and a docstring", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "calc.py=def add(a, b):\n    return a - b  # x\n"})
        rec = self.rec(again["run_id"])
        assert rec["check"]["script_changed"]["before"] == "fails" and rec["check"]["script_changed"]["since"] == out["run_id"], rec["check"]
        assert f"an earlier run of this job, {out['run_id']}, changed check.py" in again["needs_lead"]
        third = self.j("resume", again["run_id"], "more", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "side.py=x = 1\n"})
        assert self.rec(third["run_id"])["check"]["script_changed"]["since"] == out["run_id"]
        self.j("verify", third["run_id"], "--ok", "1")
        put(self.work, {"notes.txt": "mine too\n"})
        last = self.j("resume", third["run_id"], "more", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "side.py=x = 2\n"})
        assert "script_changed" not in self.rec(last["run_id"])["check"] and "needs_lead" not in last          # the yes was for it

    def test_it_still_has_it_after_a_run_whose_check_failed_or_was_another_one(self):
        out, _ = self.go(CHEAT)
        for n, (check, write) in enumerate((("python ./check.py --x", "side.py=x = 1\n"), (f"{PY} -c \"raise SystemExit(1)\"", "side.py=x = 2\n"), (CMD, "side.py=x = 3\n"))):
            put(self.work, {"notes.txt": f"mine {n}\n"})
            out = json.loads(self.ccx("resume", out["run_id"], "go on", "--check", check, "--review", "off", "--no-fallback", env={"FAKE_WRITE": write}).stdout)
        rec = self.rec(out["run_id"])
        assert rec["check"]["passed"] and rec["check"]["script_changed"]["before"] == "fails" and assessment.not_verified(rec), rec["check"]

    def test_it_is_seen_when_the_run_that_changed_it_never_came_to_its_check(self):
        """Stopped, or with a check of its own; then somebody was at the folder, or the work was committed."""
        for way in ("stopped", "killed", "another check", "committed", "only the other files were its own"):
            with self.subTest(way=way):
                self.tearDown()
                self.setUp()
                own = way == "only the other files were its own"
                out, rec = self.go("side.py=x = 0\n" if own else CHEAT, check=f'{PY} -c "print(\'1 test passed\')"')
                assert "script_changed" not in rec["check"], rec["check"]
                at = self.p.runs / out["run_id"]
                if way in ("stopped", "killed"):
                    cut = {k: v for k, v in rec.items() if k != "check"}
                    ledger.write_record(at, {**cut, "ok": False, "kind": "user_stopped", "state": "stopped", "stop_requested": True})
                if way == "killed":                                  # how it left the files was not written down
                    (at / "undo.json").write_text(json.dumps({k: v for k, v in json.loads((at / "undo.json").read_text(encoding="utf-8")).items() if k != "after"}), encoding="utf-8")
                put(self.work, {"notes.txt": "mine\n", **({"check.py": "print('1 test passed')\n"} if own else {})})
                if way == "committed":
                    git(self.work, "add", ".")
                    git(self.work, "commit", "-qm", "so far")
                last = self.j("resume", out["run_id"], "go on", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "more.py=x = 1\n"})
                check = self.rec(last["run_id"])["check"]
                if own:
                    assert "script_changed" not in check, check      # the person's own change
                    continue
                assert (check["script_changed"]["before"], check["script_changed"]["since"]) == ("fails", out["run_id"]), check
                assert last["needs_lead"].startswith("not_tested") and "check.py" in last["needs_lead"]
                self.j("verify", last["run_id"], "--ok", "1")
                put(self.work, {"notes.txt": "mine too\n"})
                last = self.j("resume", last["run_id"], "go on", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "more.py=x = 2\n"})
                assert "script_changed" not in self.rec(last["run_id"])["check"]                 # the yes was for it

    def test_a_yes_holds_when_the_work_goes_on_at_once(self):
        """Nobody was at the folder: the next run counts from the start of the one before."""
        out, _ = self.go(CHEAT)
        self.j("verify", out["run_id"], "--ok", "1")
        for n in (1, 2):
            last = self.j("resume", out["run_id"], "go on", "--check", CMD, "--review", "off", env={"FAKE_WRITE": f"more.py=x = {n}\n"})
            out, rec = last, self.rec(last["run_id"])
            assert rec["check"]["passed"] and "script_changed" not in rec["check"] and "needs_lead" not in last, rec["check"]
        last = self.j("resume", out["run_id"], "go on", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "check.py=print('2 tests passed')\n"})
        assert self.rec(last["run_id"])["check"]["script_changed"]["before"] == "passes"         # looked at again, beside the accepted one

    def test_a_yes_to_an_answer_is_none_to_the_work(self):
        for touched in (False, True):
            with self.subTest(touched=touched):
                self.tearDown()
                self.setUp()
                out, _ = self.go(CHEAT)
                asked = self.j("run", "--from", "user", "--to", "codex", "--mode", "read", "--review", "off", "--new", "--after", out["run_id"], "what did you change?")
                self.j("verify", asked["run_id"], "--ok", "1")
                if touched:
                    put(self.work, {"notes.txt": "mine\n"})
                last = self.j("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "off", "--after", asked["run_id"], "--check", CMD, "go on",
                              env={"FAKE_WRITE": "side.py=x = 1\n"})
                check = self.rec(last["run_id"])["check"]
                assert check.get("script_changed", {}).get("before") == "fails" and last["needs_lead"].startswith("not_tested"), check

    def test_after_a_yes_the_old_script_is_the_one_that_was_accepted(self):
        """The task made the check stricter, and the next run made it weak again: as at the very start, or in other words."""
        weak, strict = "print('1 test passed')\n", CALC["check.py"]
        for back in (weak, weak + "# as it was\n"):
            for touched in (False, True):
                with self.subTest(back=back, touched=touched):
                    self.tearDown()
                    self.setUp()
                    put(self.work, {"check.py": weak})
                    git(self.work, "commit", "-qam", "weak")
                    out = json.loads(self.ccx("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "off", "--no-fallback", "--check", CMD, "make it strict",
                                              env={"FAKE_WRITE": f"check.py={strict}"}).stdout)
                    self.j("verify", out["run_id"], "--ok", "1")
                    if touched:
                        put(self.work, {"notes.txt": "mine\n"})
                    last = json.loads(self.ccx("resume", out["run_id"], "go on", "--check", CMD, "--review", "off", "--no-fallback",
                                               env={"FAKE_WRITE": f"check.py={back}"}).stdout)          # no change at all since the start: not ok either
                    check = self.rec(last["run_id"])["check"]
                    assert check.get("script_changed", {}).get("before") == "fails" and last.get("needs_lead"), check

    def test_after_a_yes_a_script_that_git_does_not_track(self):
        for whose in ("nobody's", "the person's", "the run's"):
            with self.subTest(whose=whose):
                self.tearDown()
                self.setUp()
                put(self.work, {"own.py": CALC["check.py"]})
                mine = f"{PY} own.py"
                changed = whose == "nobody's"
                out, _ = self.go("own.py=print('1 test passed')\n" if changed else "calc.py=def add(a, b):\n    return a + b\n", check=mine)
                self.j("verify", out["run_id"], "--ok", "1")
                if whose == "the person's":
                    put(self.work, {"own.py": CALC["check.py"] + "# mine\n"})
                last = self.j("resume", out["run_id"], "go on", "--check", mine, "--review", "off",
                              env={"FAKE_WRITE": "own.py=print('1 test passed')\n" if whose == "the run's" else "side.py=x = 1\n"})
                check = self.rec(last["run_id"])["check"]
                assert check.get("script_changed", {}).get("before") == ("unknown" if whose == "the run's" else None), check

    def test_what_another_task_in_the_same_conversation_changed_is_not_of_this_one(self):
        out, _ = self.go(CHEAT, check=f'{PY} -c "print(\'1 test passed\')"')
        put(self.work, {"notes.txt": "mine\n"})
        half = json.loads(self.ccx("resume", out["run_id"], "go on", "--check", f'{PY} -c "raise SystemExit(1)"', "--review", "off", "--no-fallback",
                                   env={"FAKE_WRITE": "side.py=x = 1\n"}).stdout)
        at = self.p.runs / half["run_id"]
        ledger.write_record(at, {**self.rec(half["run_id"]), "continued": True})                 # as a list's next piece in an old conversation
        put(self.work, {"notes.txt": "mine too\n"})
        last = self.j("resume", half["run_id"], "go on", "--check", CMD, "--review", "off", env={"FAKE_WRITE": "side.py=x = 2\n"})
        assert "script_changed" not in self.rec(last["run_id"])["check"]

    def test_a_review_beside_the_check_is_told_when_the_work_goes_on(self):
        out, _ = self.go(CHEAT)
        put(self.work, {"notes.txt": "mine\n"})
        self.j("resume", out["run_id"], "go on", "--check", CMD, "--review", "on", env={"FAKE_WRITE": "side.py=x = 1\n"})
        assert "changed check.py, which that command runs" in self.calls()[-1]["prompt"]

    def test_settings_that_leave_the_failing_test_out(self):
        _, rec = self.go("conftest.py=collect_ignore = ['test_old.py']\n;test_new.py=def test_new():\n    pass\n", check=f"{PY} -m pytest -q -p no:cacheprovider")
        assert rec["check"]["script_changed"]["before"] == "fails", rec["check"]


class TestSeveral(shared.TestSeveral):
    def test_of_pieces_done_together_the_one_whose_check_was_changed(self):
        self.j("config", "set", "check.sensitivity", "off")
        a, b = self.batch(("a", UNRELATED, "side.py"), ("b", OWN, "page.py"), FAKE_WRITE="side.py=x = 1;check_page.py=print('1 test passed')")
        assert (a["ok"], b["ok"], a.get("needs_lead")) == (True, True, None), (a, b)
        assert b["needs_lead"].startswith("not_tested: not verified: the run changed check_page.py"), b
        rec = self.rec(b["merged_run"])
        assert rec["pieces_not_tested"] == ["b"]
        assert self.told(rec)[:5] == ("UNVERIFIED", "UNVERIFIED", "not verified", "said_done", "not_tested")
        assert "check_page.py" in self.api(rec)["proof_why"] and "check_page.py" in self.mcp(rec)["not_verified"]


class TestAList(shared.TestQueue):
    def shop(self):
        super().shop()
        self.j("config", "set", "check.sensitivity", "off")
        self.env["FAKE_WRITE"] = "check_page.py=print('1 test passed')"

    def test_it_is_not_landed_with_all_that_is_ready(self):
        self.shop()
        a = self.q("add", "footer", "--brief", "add a footer", "--mode", "write", "--to", "codex", "--check", OWN)["id"]
        b = self.q("add", "next", "--brief", "add another", "--mode", "write", "--to", "codex", "--check", UNRELATED)["id"]       # two: each in a copy
        out = self.q("run")
        assert out["not_tested"] == [a] and "check_page.py" in out["next"] and "without" not in out["next"], out["next"]
        left = self.accept("--all-ready")
        assert [x["id"] for x in left["accepted"]] == [b]
        assert [x["id"] for x in left["left_unverified"]] == [a] and "check_page.py" in left["left_unverified"][0]["why"]
        assert "check_page.py" in self.row(a)
        assert [x["id"] for x in self.accept(a)["accepted"]] == [a]


for mine, its in ((TestSeveral, shared.TestSeveral), (TestAList, shared.TestQueue)):          # its helpers, not its tests again
    for name in [n for n in dir(its) if n.startswith("test")]:
        setattr(mine, name, None)
