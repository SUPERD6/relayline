"""`ccx undo` and a version of a file that is only in git's index: `git add`, and then the file was changed again or put back."""
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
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


def test_staged_between_two_rounds_of_the_same_work(proj):  # noqa: F811
    """The second round found it staged and left it so: it is not the work's own."""
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    write(proj, "open('b.txt','w').write('b')", "resume", run, "--mode", "write", "--review", "off", "go on")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and not (proj.work / "b.txt").exists(), out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip(), out


@pytest.mark.parametrize("adds", [False, True])
def test_staged_between_two_rounds_of_a_file_that_the_work_never_touches(proj, adds):  # noqa: F811
    """With `git add -A` in the second round, too: what the person had staged is as far back as it goes."""
    start(proj)
    proj.put({"b.txt": b"b\n", "c.txt": LINES})
    proj.git("add", "b.txt", "c.txt")
    proj.git("commit", "-qm", "b, c")
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    held = staged(proj, "c.txt")
    write(proj, "open('b.txt','w').write('B')" + ("; import subprocess; subprocess.run(['git','add','-A'])" if adds else ""),
          "resume", run, "--mode", "write", "--review", "off", "go on")
    assert (staged(proj, "c.txt") == held) is not adds
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and (proj.work / "b.txt").read_bytes() == b"b\n", out
    assert staged(proj, "c.txt") == held and "mine" in held and (proj.work / "c.txt").read_bytes() == LINES, out


ADDS = "import subprocess; subprocess.run(['git','add','-A'])"


def go_on(proj, run, code):
    write(proj, code, "resume", run, "--mode", "write", "--review", "off", "go on")


def test_a_run_that_only_staged_what_was_there(proj):  # noqa: F811
    """No file is the run's: nothing is touched, and it is said, before and with --apply."""
    start(proj)
    person(proj.work, "a.txt", 30, b"mine\n")
    run = proj.run_it(ADDS)[0]["run_id"]                      # "no_changes": not a run that `write` takes
    held = proj.git("ls-files", "-s")
    for how in ([], ["--apply"]):
        code, out = undo(proj, run, *how)
        assert "stays staged" in out["nothing_to_undo"] and "a.txt" in out["nothing_to_undo"] and proj.git("ls-files", "-s") == held, out


def test_what_somebody_staged_later_is_no_run_s_though_a_run_had_staged_the_same(proj):  # noqa: F811
    start(proj)
    person(proj.work, "a.txt", 30, b"mine\n")
    run = write(proj, "open('b.txt','w').write('b'); " + ADDS)
    proj.git("restore", "--staged", "a.txt")
    go_on(proj, run, "open('c.txt','w').write('c')")
    proj.git("add", "a.txt")
    held = staged(proj)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and staged(proj) == held and "mine" in held and not (proj.work / "b.txt").exists(), out


def test_taken_out_of_the_index_by_one_round_and_put_in_by_another(proj):  # noqa: F811
    start(proj)
    person(proj.work, "a.txt", 30, b"staged\n")
    proj.git("add", "a.txt")
    held = staged(proj)
    person(proj.work, "a.txt", 30, b"not staged\n")
    run = write(proj, "open('b.txt','w').write('b'); import subprocess; subprocess.run(['git','rm','-q','--cached','-f','a.txt'])")
    go_on(proj, run, "open('c.txt','w').write('c'); " + ADDS)
    assert "not staged" in staged(proj)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and staged(proj) == held and b"not staged" in (proj.work / "a.txt").read_bytes(), out


def test_no_room_for_a_copy_of_the_index_costs_no_undo(proj, monkeypatch):  # noqa: F811
    def full(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr("tempfile.mkdtemp", full)
    assert workspace._index_tree(proj.work) is None


@pytest.mark.parametrize("where", [10, 30])
def test_a_file_that_git_did_not_track_before(proj, where):  # noqa: F811
    proj.put({"notes.txt": LINES})
    run = write(proj, sets("notes.txt", 10, b"two\n"))
    stage_and_put_back(proj, where, b"mine\n", "notes.txt")
    if where == 10:
        return refused(proj, run, "notes.txt")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "notes.txt").read_bytes() == LINES, out
    assert staged(proj, "notes.txt").encode() == LINES.replace(b"line 30\n", b"mine\n").strip(), out


def test_the_run_staged_a_file_that_it_did_not_write(proj):  # noqa: F811
    start(proj)
    proj.put({"b.txt": b"b\n"})
    proj.git("add", "b.txt")
    proj.git("commit", "-qm", "b")
    person(proj.work, "a.txt", 30, b"staged\n")
    proj.git("add", "a.txt")
    held = proj.git("ls-files", "-s")
    person(proj.work, "a.txt", 30, b"not staged\n")
    was = (proj.work / "a.txt").read_bytes()
    run = write(proj, "open('b.txt','w').write('B'); import subprocess; subprocess.run(['git','add','-A'])")
    assert proj.git("ls-files", "-s") != held
    code, out = undo(proj, run)
    assert "staged again" in out["warning"] and "a.txt" in out["warning"], out
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == was and proj.git("ls-files", "-s") == held, out


@pytest.mark.parametrize("adds", [False, True])
def test_a_new_file_that_was_only_staged_as_the_run_began(proj, adds):  # noqa: F811
    start(proj)
    (proj.work / "new.txt").write_text("mine\n", encoding="utf-8")
    proj.git("add", "new.txt")
    (proj.work / "new.txt").unlink()
    run = write(proj, "open('new.txt','w').write('of the run')" + ("; import subprocess; subprocess.run(['git','add','new.txt'])" if adds else ""))
    code, out = undo(proj, run, "--apply")
    assert code == 0 and staged(proj, "new.txt") == "mine", out                       # on the disk too: git's own copy of the start has it there


@pytest.mark.skipif(os.name == "nt", reason="a hook of the test's own")
def test_what_fails_puts_the_index_back(proj, monkeypatch):  # noqa: F811
    """git cannot write one of the files: every entry is as it was, the one that was staged again too."""
    start(proj)
    person(proj.work, "a.txt", 30, b"staged\n")
    proj.git("add", "a.txt")
    person(proj.work, "a.txt", 30, b"not staged\n")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; import subprocess; subprocess.run(['git','add','a.txt'])")
    was, now = proj.git("ls-files", "-s"), (proj.work / "a.txt").read_bytes()
    with mock.patch.object(workspace, "_git_said", return_value=(1, "no room")):
        out = workspace.undo(Paths(proj.hub), run, True)
    assert out["applied"] is False and proj.git("ls-files", "-s") == was and (proj.work / "a.txt").read_bytes() == now, out
