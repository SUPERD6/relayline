"""The run changed what its own check runs (ccx/check_script.py): the check runs again with the old script, and the work is done only
when that passes too. Real Git and commands in disposable folders, fake agent CLIs."""
import json
import subprocess
import sys

import pytest

import test_not_tested as shared
from ccx import assessment, check_script, needsyou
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


def found(at, cmd, before, now, task="make it right", cwd=None):
    """The files of the check that count as changed, of a run that found `before` and left `now` (None: deleted)."""
    put(at, before)
    if before:
        git(at, "add", ".")
        git(at, "commit", "-qm", "before")
    snap = snapshot(at)
    put(at, {n: t for n, t in now.items() if t is not None})
    for n in (n for n, t in now.items() if t is None):
        (at / n).unlink()
    return check_script.changed(cmd, at / cwd if cwd else at, snap, task)


OLD, NEW = {"x": "1\n"}, "print('ok')\n"


@pytest.mark.parametrize("cmd, name, cwd", [
    ("python check.py", "check.py", None), ("python ./check.py --all", "check.py", None), ("bash tools/check.sh", "tools/check.sh", None),
    (r"python tools\verify.py", "tools/verify.py", None), ("cd tools && python verify.py", "tools/verify.py", None),
    ("python -m tools.verify", "tools/verify.py", None), ("python verify.py", "tools/verify.py", "tools"), ("python ../check.py", "check.py", "tools"),
    ("bash -c 'python check.py'", "check.py", None), ("./all.sh", "all.sh", None), ("python run_all.py", "run_all.py", None),
    ("node scripts/runTests.mjs", "scripts/runTests.mjs", None), ("bash tests/run.sh", "tests/run.sh", None), ("python odd.py", "odd.py", None),
    ("make test", "Makefile", None), ("make -C sub test", "sub/Makefile", None), ("python -m tox", "tox.ini", None), ("nox -s tests", "noxfile.py", None)])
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


def test_a_program_by_any_name_is_none_when_the_task_names_it(repo):
    assert found(repo, "python hello.py", {"hello.py": "1\n"}, {"hello.py": "2\n"}, "Make hello.py greet in French") == {}
    assert found(repo, "python check.py", {}, {"check.py": NEW}, "Make check.py faster") == {"check.py": True}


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
    assert check_script.changed("python check.py", repo, snapshot(repo), "") == {}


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


class TestARun(Env):
    def setUp(self):
        super().setUp()
        self.j("config", "set", "check.sensitivity", "off")

    def fresh(self):
        put(self.work, CALC) if (self.work / ".git").exists() else (put(self.work, CALC), super().fresh())

    def go(self, write, check=CMD, review="off", task="make add right", **env):
        self.fresh()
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

    def test_a_fixture_for_new_tests_is_no_change_of_the_old_ones(self):
        more = "conftest.py=" + CALC["conftest.py"] + "@pytest.fixture\ndef three():\n    return 3\n"
        new = ";test_new.py=from calc import add\ndef test_new(three):\n    assert add(three, 1) == 4\n"
        _, rec = self.go(RIGHT + ";" + more + new, check=f"{PY} -m pytest -q -p no:cacheprovider test_old.py test_new.py")
        assert rec["check"]["script_changed"]["before"] == "passes", rec["check"]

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
