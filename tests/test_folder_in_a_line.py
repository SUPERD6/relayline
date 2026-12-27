"""A folder in a command that ccx prints for somebody to copy (ccx/printed.py folder)."""
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

import ccx
from ccx import autonomy, firstchange, holds, printed, receipt, runroot, takeout
from ccx.commands import workqueue

ODD = ["a$b", "a`b", 'a"b', "a%b%", "a!b", "a\nb", "a\u00a0b", "a\\\\b", "a\u201db", "a&b", "R&D notes", "a|b", "a<b", "a>b", "a^b", "a;b", "ends\\", "C:\\ends\\"]
PLAIN = ["a b", "笔记 (1)", "it's more, #1", "C:\\my notes", "C:\\"]


@pytest.mark.parametrize("name", PLAIN)
def test_a_folder_is_one_word_and_the_same_in_bash(name):
    word = printed.folder(name)
    assert shlex.split(word) == [name]
    if os.name != "nt" and (bash := shutil.which("bash")):
        got = subprocess.run([bash, "-c", f"printf %s {word}"], capture_output=True, encoding="utf-8").stdout
        assert got == name


LINES = {
    "a queue": lambda x: runroot.in_folder(x),
    "a hold": lambda x: holds.to_type({"cwd": x, "kind": "first"}),
    "a first change": lambda x: firstchange.line(x),
    "a merge": lambda x: autonomy.by_hand(x, "main", x),
    "a way back": lambda x: autonomy.back_out_text(x, "main", "main", "1" * 40, "2" * 40),
    "a commit": lambda x: receipt.commit_note(x, {"uncommitted": ["a"]})["next"],
    "a piece": lambda x: workqueue._unfinished_next({"id": "q1", "branch": "b", "status": "failed", "worktree": x}),
    "files": lambda x: takeout._put_back(x, ["a"], []),
}


@pytest.mark.parametrize("what", LINES)
def test_each_line_has_a_folder_only_when_it_reads_the_same_everywhere(what):
    for name in ODD:
        said = LINES[what](name)
        assert not re.search(f"`[^`]*{re.escape(name)}[^`]*`", said) and "FOLDER" in said, (what, name)
    for name in PLAIN:
        assert printed.folder(name) in LINES[what](name) and "FOLDER" not in LINES[what](name)


def test_no_line_puts_a_folder_between_quotes_by_itself():
    by_itself = re.compile(r"""(--[a-z-]+|git -C|worktree remove|ccx held|\bcd)[ =]\\?["']\{""")
    seen = [(f.name, line.strip()) for f in Path(ccx.__file__).parent.rglob("*.py") for line in f.read_text(encoding="utf-8").splitlines()
            if by_itself.search(line)]
    assert not seen
