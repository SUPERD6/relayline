"""`ccx undo` and a version of a file that is only in git's index: `git add`, and then the file was changed again or put back."""
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from test_accept_run import proj  # noqa: E402,F401
from test_undo_exact import write  # noqa: E402
from test_undo_middle import LINES, person, sets  # noqa: E402
from test_undo_whole import refused, undo  # noqa: E402

TWO = LINES.replace(b"line 10\n", b"two\n")


def staged(proj, name="a.txt"):
    return proj.git("show", f":{name}")


def start(proj):
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")


def stage_and_put_back(proj, i, to, name="a.txt"):
    was = (proj.work / name).read_bytes()
    person(proj.work, name, i, to)
    proj.git("add", name)
    (proj.work / name).write_bytes(was)


def test_staged_in_the_same_line_stops_it(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    stage_and_put_back(proj, 10, b"mine\n")
    held = staged(proj)
    refused(proj, run, "a.txt")
    assert staged(proj) == held and "mine" in held


def test_staged_in_another_line_it_stays_staged(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    stage_and_put_back(proj, 30, b"mine\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and not (proj.work / "new.txt").exists() and (proj.work / "a.txt").read_bytes() == LINES, out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip(), out


def test_staged_of_a_file_that_the_run_made(proj):  # noqa: F811
    start(proj)
    run = write(proj, "open('new.txt','w').write('1\\n2\\n3\\n')")
    stage_and_put_back(proj, 1, b"mine\n", "new.txt")
    refused(proj, run, "new.txt")


@pytest.mark.parametrize("how", ["as it is", "committed", "the run staged a part"])
def test_a_version_that_is_also_elsewhere_stops_nothing(proj, how):  # noqa: F811
    start(proj)
    does = sets("a.txt", 10, b"two\n")
    if how == "the run staged a part":
        does = sets("a.txt", 10, b"half\n") + "; import subprocess; subprocess.run(['git','add','a.txt']); " + does
    run = write(proj, does + "; open('new.txt','w').write('n')")
    if how == "as it is":
        proj.git("add", "a.txt")
    if how == "committed":
        proj.git("add", "a.txt")
        proj.git("commit", "-qm", "kept")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and not (proj.work / "new.txt").exists(), out


@pytest.mark.parametrize("adds", [False, True])
def test_what_was_staged_before_the_run_is_staged_again(proj, adds):  # noqa: F811
    start(proj)
    person(proj.work, "a.txt", 30, b"staged\n")
    proj.git("add", "a.txt")
    held = staged(proj)
    person(proj.work, "a.txt", 30, b"not staged\n")
    was = (proj.work / "a.txt").read_bytes()
    run = write(proj, sets("a.txt", 10, b"two\n") + ("; import subprocess; subprocess.run(['git','add','a.txt'])" if adds else ""))
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == was, out
    assert staged(proj) == held, (staged(proj)[180:290], out)
