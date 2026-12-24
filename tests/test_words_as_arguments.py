"""File names and longer texts reach a program whole."""
import json
import os
import subprocess
import sys

import pytest

from ccx import ghpriv
from ccx.commands.delegation import _check_names_real_tests
from ccx.workspace import _expand_globs, run_check


def test_a_files_name_stays_one_word_of_the_check(tmp_path):
    for n in ("test_a.py", "test_b&c.py", "test_c d.py", "test_e^f.py", "test_你好.py", "test_g(1).py"):
        (tmp_path / n).write_text("")
    assert _expand_globs("python show.py test_*.py", tmp_path) == (
        'python show.py test_a.py "test_b&c.py" "test_c d.py" "test_e^f.py" "test_g(1).py" test_你好.py')


@pytest.mark.parametrize("name", ["test_a_b&c.py", "test_a_b;c.py", "test_a_$b.py", "test_a_b`c.py"])
def test_a_files_name_is_not_written_into_the_check(tmp_path, name):
    """`tests/test_a.py` is not there: a file with a plain name is taken in its place, any other is only listed."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / name).write_text("")
    with pytest.raises(ValueError, match="do not exist"):
        _check_names_real_tests("python -m pytest tests/test_a.py", tmp_path)
    (tmp_path / "tests" / name).rename(tmp_path / "tests" / "test_a_b.py")
    assert _check_names_real_tests("python -m pytest tests/test_a.py", tmp_path) == "python -m pytest tests/test_a_b.py"


@pytest.mark.parametrize("asked, there", [
    ("test_memory", ["test_memory&w.py"]), ("test_board", ["test_boards.py", "test_board_a&x.py"]),
    ("test_memory", ["test_memory_$x.py", "test_memry.py"]), ("test_memory", ["test_memory_a.py", "test_memory_b&c.py"])])
def test_nor_is_another_file_taken_instead(tmp_path, asked, there):
    (tmp_path / "tests").mkdir()
    for n in there:
        (tmp_path / "tests" / n).write_text("")
    with pytest.raises(ValueError, match="do not exist"):
        _check_names_real_tests(f"python -m pytest tests/{asked}.py", tmp_path)


def test_a_percent_sign_in_a_name(tmp_path):
    (tmp_path / "a_100%.csv").write_text("")
    assert _expand_globs("show a_*.csv b_*.csv", tmp_path) == 'show "a_100%.csv" b_*.csv'
    (tmp_path / "b_50%.csv").write_text("")                       # two of them: cmd.exe would fill something in
    assert _expand_globs("show a_*.csv b_*.csv", tmp_path) == "show a_*.csv b_*.csv"
    (tmp_path / "test_%PATH%.py").write_text("")
    assert _expand_globs("pytest test_*.py", tmp_path) == "pytest test_*.py"


def test_a_quote_that_is_still_open(tmp_path):
    """cmd.exe counts every `"`: after an odd number of them one more would end the quoted part, not begin one."""
    (tmp_path / "a b.txt").write_text("")
    assert _expand_globs('show "\\"" *.txt', tmp_path) == 'show "\\"" *.txt'
    assert _expand_globs('show "\\"x\\"" *.txt', tmp_path) == 'show "\\"x\\"" "a b.txt"'
    (tmp_path / "a b.txt").rename(tmp_path / "ab.txt")
    assert _expand_globs('show "\\"" *.txt', tmp_path) == 'show "\\"" ab.txt'


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe is Windows-only")
def test_with_the_real_cmd(tmp_path):
    names = ["t_b&c.py", "t_c d.py", "t_e^f.py"]
    for n in names:
        (tmp_path / n).write_text("")
    (tmp_path / "show.py").write_text("import json, sys; json.dump(sys.argv[1:], open('got.json', 'w'))")
    run_check(f'"{sys.executable}" show.py t_*.py', tmp_path, 60)
    assert json.loads((tmp_path / "got.json").read_text()) == names


@pytest.mark.parametrize("body", ['say "a & b" | more\nsecond line', "%PATH% !x! ^ <b>\r\nthird"])
def test_a_comment_goes_through_stdin(monkeypatch, tmp_path, body):
    fake = tmp_path / "gh.py"
    fake.write_text("import sys\nopen(sys.argv[0] + '.got', 'wb').write(repr(sys.argv[1:]).encode() + b'\\n' + sys.stdin.buffer.read())\n")
    monkeypatch.setenv("CCX_GH_BIN", str(fake))
    ghpriv.comment("me/private", 3, body)
    argv, said = (tmp_path / "gh.py.got").read_bytes().decode("utf-8").split("\n", 1)
    assert argv == repr(["issue", "comment", "3", "-R", "me/private", "--body-file", "-"]) and said == body


def test_a_shim_never_gets_a_word_it_would_split(monkeypatch):
    monkeypatch.setattr("ccx.agents.bin_argv", lambda name: ["C:\\tools\\gh.cmd"])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("started"))
    with pytest.raises(ValueError, match="batch shim"):
        ghpriv.gh(["issue", "create", "--title", "ccx board: R&D"])
