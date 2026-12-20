"""Exercise the contributor script from another checkout, with real Git and pytest."""
import os
import subprocess
import sys

import pytest

from ccx.workspace import canonical


SCRIPT = canonical(__file__).parents[1] / "scripts" / "fail_first.py"


def git(repo, *args):
    return subprocess.check_output(
        ["git", *args], cwd=repo, encoding="utf-8", stderr=subprocess.STDOUT
    ).strip()


def write(repo, name, source):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8", newline="")
    git(repo, "add", "--", name)


@pytest.fixture
def repo(tmp_path):
    root = canonical(tmp_path) / "tiny repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    write(root, "subject.py", "value = 1\n")
    write(root, "tests/test_old.py", "def test_old(): pass\n")
    write(root, "tests/test_untouched.py", "def test_ignore(): pass\n")
    git(root, "commit", "-qm", "base")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(root, "subject.py", "value = 2\n")
    return root


def check(repo, *args, commit=True):
    if commit:
        git(repo, "commit", "-qm", "change")
    before = git(repo, "worktree", "list", "--porcelain")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), *args], cwd=repo,
        env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONPATH=str(repo)),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", timeout=60,
    )
    assert git(repo, "worktree", "list", "--porcelain") == before
    return result


def test_auto_select_added_and_modified_at_merge_base(repo):
    # Advance the upstream independently. Testing its tip would give the wrong answer.
    upstream = git(repo, "commit-tree", git(repo, "write-tree"), "-p", "HEAD", "-m", "upstream")
    git(repo, "update-ref", "refs/remotes/origin/main", upstream)
    write(repo, "tests/test_old.py", "import subject\ndef test_old(): assert subject.value == 2\n")
    write(repo, "tests/sub dir/test_added.py",
          "import subject, pytest\n@pytest.mark.parametrize('n', [2, 3])\ndef test_new(n): assert subject.value * n > n\n")
    write(repo, "tests/helper.py", "raise RuntimeError\n")
    # The modified case keeps its original node ID, so check it in strict mode.
    result = check(repo, "--all-cases")
    assert result.returncode == 0, result.stdout
    base = git(repo, "rev-parse", "--short", "HEAD^")
    head = git(repo, "rev-parse", "--short", "HEAD")
    assert result.stdout.strip() == f"fail-first: 3/3 new tests fail on {base} and pass on {head}"


@pytest.mark.parametrize("strict", [False, True])
def test_add_one_case_to_existing_file(repo, strict):
    path = "tests/test_old.py"
    original = "import subject\ndef test_old(): pass\ndef test_other(): pass\n"
    # Commit just the original tests, leaving the subject change for the branch.
    write(repo, path, original)
    git(repo, "commit", "-qm", "two existing cases", "--", path)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, path, original + "def test_new(): assert subject.value == 2\n")
    result = check(repo, "--all-cases") if strict else check(repo)
    if strict:
        assert result.returncode == 1, result.stdout
        assert "1/3" in result.stdout
        assert "already passed on base: tests/test_old.py::test_old" in result.stdout
        assert "already passed on base: tests/test_old.py::test_other" in result.stdout
        assert "existing tests not counted" not in result.stdout
    else:
        assert result.returncode == 0, result.stdout
        assert "1/1" in result.stdout
        assert result.stdout.splitlines()[1:] == ["existing tests not counted: 2"]


def test_only_existing_cases_say_how_to_check_them(repo):
    path = "tests/test_old.py"
    write(repo, path, "import subject\ndef test_old(): assert subject.value == 1\n")
    git(repo, "commit", "-qm", "one existing case", "--", path)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, path, "import subject\ndef test_old(): assert subject.value == 2\n")
    result = check(repo)
    assert result.returncode == 1, result.stdout
    assert "0/0" in result.stdout and "existing tests not counted: 1" in result.stdout
    assert "--all-cases" in result.stdout
    strict = check(repo, "--all-cases", commit=False)
    assert strict.returncode == 0, strict.stdout
    assert "1/1" in strict.stdout


def test_unimportable_original_has_no_existing_cases(repo):
    path = "tests/test_old.py"
    write(repo, path, "import unavailable_module_1371\ndef test_old(): pass\n")
    git(repo, "commit", "-qm", "unimportable test", "--", path)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, path, "import subject\ndef test_old(): assert subject.value == 2\n")
    result = check(repo)
    assert result.returncode == 0, result.stdout
    assert "1/1" in result.stdout and "existing tests not counted" not in result.stdout


def test_explicit_file_reports_existing_pass_head_failure_and_skip(repo):
    write(repo, "tests/test_mix.py",
          "import subject, pytest\n"
          "def test_good(): assert subject.value == 2\n"
          "def test_existing(): assert subject.value > 0\n"
          "def test_broken(): assert False\n"
          "def test_skipped(): pytest.skip()\n")
    write(repo, "tests/test_other.py", "def test_unselected(): pass\n")
    result = check(repo, "--base", "HEAD^", "tests/test_mix.py")
    assert result.returncode == 1, result.stdout
    assert "1/4" in result.stdout
    assert "already passed on base: tests/test_mix.py::test_existing" in result.stdout
    assert "failed on head: tests/test_mix.py::test_broken" in result.stdout
    assert "test_skipped" in result.stdout
    assert "test_unselected" not in result.stdout


@pytest.mark.parametrize("parts", [(2, 1), (1, 2)], ids=["first", "last"])
def test_failed_subtest_counts_once_for_the_method(repo, parts):
    write(repo, "tests/test_limit.py",
          "import subject, unittest\n"
          "class TestLimit(unittest.TestCase):\n"
          "    def test_limit(self):\n"
          f"        for x in {parts}:\n"
          "            with self.subTest(part=x):\n"
          "                self.assertLess(x, subject.value + 1)\n")
    result = check(repo)
    assert result.returncode == 0, result.stdout
    assert "1/1" in result.stdout


def test_subtests_still_failing_and_always_passing_are_distinguished(repo):
    write(repo, "tests/test_limit.py",
          "import unittest\n"
          "class TestLimit(unittest.TestCase):\n"
          "    def test_broken(self):\n"
          "        for x in (1, 2):\n"
          "            with self.subTest(part=x):\n"
          "                self.assertLess(x, 2)\n"
          "    def test_ok(self):\n"
          "        for x in (1, 2):\n"
          "            with self.subTest(part=x):\n"
          "                self.assertLess(x, 3)\n")
    result = check(repo)
    assert result.returncode == 1, result.stdout
    assert "0/2" in result.stdout
    assert result.stdout.splitlines()[1:] == [
        "failed on head: tests/test_limit.py::TestLimit::test_broken",
        "already passed on base: tests/test_limit.py::TestLimit::test_ok",
    ]


def test_import_error_counts_each_head_test_and_other_files_still_run(repo):
    write(repo, "new_module.py", "value = 2\n")
    write(repo, "tests/test_new.py",
          "import new_module\ndef test_one(): assert new_module.value\ndef test_two(): pass\n")
    write(repo, "tests/test_value.py", "import subject\ndef test_value(): assert subject.value == 2\n")
    result = check(repo)
    assert result.returncode == 0, result.stdout
    line = result.stdout.splitlines()[0]
    assert "3/3" in line and "import error" in line and "tests/test_new.py" in line


def test_import_error_even_when_nothing_can_run_on_base(repo):
    write(repo, "new_module.py", "value = 2\n")
    write(repo, "tests/test_new.py", "import new_module\ndef test_one(): assert new_module.value\n")
    result = check(repo)
    assert result.returncode == 0, result.stdout
    assert "1/1" in result.stdout and "import error" in result.stdout


def test_head_collection_error_cannot_disappear_from_total(repo):
    write(repo, "tests/test_bad.py", "import missing_on_head_1371\n")
    write(repo, "tests/test_value.py", "import subject\ndef test_value(): assert subject.value == 2\n")
    result = check(repo)
    assert result.returncode != 0
    assert "tests/test_bad.py" in result.stdout


def test_empty_file_and_fixture_error_do_not_prove_a_failure(repo):
    write(repo, "tests/test_empty.py", "# no cases\n")
    write(repo, "tests/test_setup.py",
          "import subject, pytest\n"
          "@pytest.fixture\ndef prepared(): assert subject.value == 2\n"
          "def test_use(prepared): pass\n")
    result = check(repo)
    assert result.returncode == 1, result.stdout
    assert "no tests collected: tests/test_empty.py" in result.stdout
    assert "setup error on base: tests/test_setup.py::test_use" in result.stdout


def test_interrupted_pytest_removes_detached_worktree(repo):
    marker = repo.parent / "detached"
    write(repo, "tests/test_interrupt.py",
          "from pathlib import Path\n"
          "def test_interrupt():\n"
          f"    Path({str(marker)!r}).write_text(str(Path.cwd()), encoding='utf-8')\n"
          "    raise KeyboardInterrupt\n")
    result = check(repo)
    assert result.returncode != 0
    assert marker.exists(), result.stdout
    assert not canonical(marker.read_text(encoding="utf-8")).exists()


def test_interrupt_in_parent_removes_only_its_worktree(repo, monkeypatch):
    from scripts import fail_first

    write(repo, "tests/test_parent.py", "def test_case(): pass\n")
    git(repo, "commit", "-qm", "change")
    before = git(repo, "worktree", "list", "--porcelain")
    detached = []

    def interrupt(tree, files, scratch):
        assert canonical(tree) != repo
        assert git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
        detached.append(tree)
        raise KeyboardInterrupt

    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    monkeypatch.setattr(fail_first, "run_tests", interrupt)
    with pytest.raises(KeyboardInterrupt):
        fail_first.main()
    assert not detached[0].exists()
    assert git(repo, "worktree", "list", "--porcelain") == before
