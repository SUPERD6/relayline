"""`ccx undo` and a version of a file that is only in git's index: `git add`, and then the file was changed again or put back."""
import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import filemoves, lineends, ui, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_undo_exact import write  # noqa: E402
from test_undo_middle import LINES, person, sets  # noqa: E402
from test_undo_whole import refused, undo  # noqa: E402

TWO = LINES.replace(b"line 10\n", b"two\n")


def staged(proj, name="a.txt"):
    return proj.git("show", f":{name}")


def start(proj, c=False):
    proj.put({"a.txt": LINES, **({"c.txt": LINES} if c else {})})
    proj.git("add", "-A")
    proj.git("commit", "-qm", "start")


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


def test_preview_of_a_staged_join_leaves_the_git_object_store_alone(proj):  # noqa: F811
    from ccx import landed

    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    person(proj.work, "a.txt", 30, b"mine\n")
    proj.git("add", "a.txt")
    held = staged(proj)
    objects = proj.work / ".git" / "objects"
    before = {p for p in objects.rglob("*") if p.is_file()}
    assert before
    for preview in (landed.proposed_undo, landed.preview):
        assert preview(Paths(proj.hub), run)["joined"] == ["a.txt"]
        assert staged(proj) == held
        assert {p for p in objects.rglob("*") if p.is_file()} == before
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"], out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip()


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
    with mock.patch.object(lineends, "put_back", side_effect=OSError(28, "no room")):
        out = workspace.undo(Paths(proj.hub), run, True)
    assert out["applied"] is False and proj.git("ls-files", "-s") == was and (proj.work / "a.txt").read_bytes() == now, out


def test_a_later_round_stages_over_what_somebody_had_staged(proj):  # noqa: F811
    """It is put back without the work, and nothing says that it was not."""
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    assert "mine" not in staged(proj)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and not (proj.work / "b.txt").exists(), out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip() and "staged_lost_note" not in out, out
    code, out = undo(proj, run)                                        # asked once more
    assert "git cat-file" not in str(out), out


@pytest.mark.parametrize("last", [False, True])
def test_a_later_round_goes_on_in_the_same_file_and_stages_it(proj, last):  # noqa: F811
    """What the second round did is not in the version that was staged before it, though it is in the line of the first."""
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, run, sets("a.txt", 10, b"three\n") + "; " + ADDS)
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    if last:
        person(proj.work, "a.txt", 50, b"later\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == (LINES.replace(b"line 50\n", b"later\n") if last else LINES), out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip(), out


def test_a_later_round_takes_its_work_back_and_stages_the_file(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('b.txt','w').write('b')")
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, run, sets("a.txt", 10, b"line 10\n") + "; " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES, out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip(), out


def test_a_later_round_stages_over_the_same_line(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 10, b"mine\n")
    held = proj.git("rev-parse", ":a.txt")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    now = proj.git("ls-files", "-s")
    refused(proj, run, "a.txt")
    out = undo(proj, run)[1]
    assert held[:12] in out["apply_blocked"] and proj.git("ls-files", "-s") == now, out
    assert "mine" in proj.git("cat-file", "blob", held[:12])


@pytest.mark.parametrize("later", [False, True])
def test_an_empty_version_that_somebody_staged(proj, later):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    was = (proj.work / "a.txt").read_bytes()
    (proj.work / "a.txt").write_bytes(b"")
    proj.git("add", "a.txt")
    (proj.work / "a.txt").write_bytes(was)
    if later:
        go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    now = proj.git("ls-files", "-s")
    refused(proj, run, "a.txt")
    assert proj.git("ls-files", "-s") == now and (later or staged(proj) == "")


def test_a_file_that_git_was_only_told_of(proj):  # noqa: F811
    """`git add -N` stages no text: it stops nothing."""
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    proj.git("rm", "-q", "--cached", "a.txt")
    proj.git("add", "-N", "a.txt")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and not (proj.work / "new.txt").exists(), out


@pytest.mark.parametrize("later", [False, True])
def test_that_a_file_can_be_run_was_only_staged(proj, later):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    proj.git("update-index", "--chmod=+x", "a.txt")
    if later:
        go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
        if os.name == "nt":                                   # git takes it from the index there, and it stays
            return
        assert proj.git("ls-files", "-s", "a.txt").startswith("100644")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES, out
    assert proj.git("ls-files", "-s", "a.txt").startswith("100755") and staged(proj).encode() == LINES.strip(), out


@pytest.mark.parametrize("which", ["first", "second"])
def test_a_later_run_of_its_own_stages_over_it(proj, which):  # noqa: F811
    """Undoing the later one puts it back; undoing the first alone leaves what the later one staged, and says what is gone."""
    start(proj)
    first = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    held = proj.git("rev-parse", ":a.txt")
    second = write(proj, "open('b.txt','w').write('b'); " + ADDS)
    code, out = undo(proj, first if which == "first" else second, "--apply")
    assert code == 0, out
    if which == "second":
        assert proj.git("rev-parse", ":a.txt") == held and "staged_lost_note" not in out, out
        code, out = undo(proj, first, "--apply")                       # and then the one before: it takes only its own out
        assert code == 0 and staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip() and "staged_lost_note" not in out, out
    else:
        assert held[:12] in out["staged_lost_note"] and (proj.work / "a.txt").read_bytes() == LINES, out
        code, out = undo(proj, second, "--apply")
        assert code == 0 and (proj.git("rev-parse", ":a.txt") == held) != (held[:12] in out.get("staged_lost_note", "")), out


def test_what_somebody_staged_is_told_when_there_are_new_commits(proj):  # noqa: F811
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    held = proj.git("rev-parse", ":c.txt")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    proj.put({"d.txt": b"d\n"})
    proj.git("add", "d.txt")
    proj.git("commit", "-qm", "d", "--", "d.txt")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.git("rev-parse", ":c.txt") == held) != (held[:12] in out.get("staged_lost_note", "")), out


def test_nothing_is_said_of_versions_that_are_not_lost(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"half\n") + "; " + ADDS)
    proj.git("add", "a.txt")
    go_on(proj, run, sets("a.txt", 10, b"two\n") + "; " + ADDS)
    write(proj, sets("a.txt", 40, b"other\n") + "; " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "git cat-file" not in str(out) and (proj.work / "a.txt").read_bytes() == LINES.replace(b"line 40\n", b"other\n"), out


def test_somebody_staged_the_work_itself_and_it_was_taken_back(proj):  # noqa: F811
    """Nothing of the work is left, in the index neither."""
    start(proj)
    person(proj.work, "a.txt", 30, b"staged\n")
    proj.git("add", "a.txt")
    held = staged(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    proj.git("add", "a.txt")
    go_on(proj, run, sets("a.txt", 10, b"line 10\n") + "; open('b.txt','w').write('b'); " + ADDS + "; open('a.txt','ab').write(b'end\\n'); " + ADDS)
    go_on(proj, run, "t=open('a.txt','rb').read(); open('a.txt','wb').write(t.removesuffix(b'end\\n')); " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and staged(proj) == held and not (proj.work / "b.txt").exists(), (staged(proj)[60:110], out)


def test_a_later_round_removes_the_file(proj):  # noqa: F811
    """The page says what is not put back, too."""
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    held = proj.git("rev-parse", ":a.txt")
    go_on(proj, run, "import os; os.remove('a.txt'); " + ADDS)
    assert held[:12] in ui.undo_preview(Paths(proj.hub), run)["staged_lost_note"]
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and held[:12] in out["staged_lost_note"], out


def test_a_commit_after_a_start_with_changes_loses_nothing(proj):  # noqa: F811
    proj.put({"c.txt": LINES})
    proj.git("add", "c.txt")
    start(proj)
    person(proj.work, "c.txt", 30, b"mine\n")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; " + ADDS)
    proj.git("commit", "-qm", "all of it")
    write(proj, "open('b.txt','w').write('b'); " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "staged_lost_note" not in out, out


def cut_off(proj, note, *gone):  # noqa: F811
    snap = json.loads(note.read_text(encoding="utf-8"))
    note.write_text(json.dumps({k: v for k, v in snap.items() if k not in ("end_index", *gone)}), encoding="utf-8")


@pytest.mark.parametrize("gone", ["end_index", "after"])
def test_a_round_that_was_cut_off_after_it_had_staged(proj, gone):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    held = proj.git("rev-parse", ":a.txt")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    cut_off(proj, max(proj.runs.glob("*/undo.json")), gone)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and ("mine" in staged(proj)) != (held[:12] in out.get("staged_lost_note", "")), out


@pytest.mark.parametrize("gone", ["index_began", "end_index"])
def test_git_has_cleaned_up_what_the_index_was(proj, gone):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('b.txt','w').write('b'); " + ADDS)
    note = proj.runs / run / "undo.json"
    note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), gone: "1" * 40}), encoding="utf-8")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES and not (proj.work / "b.txt").exists(), out


@pytest.mark.skipif(os.name == "nt", reason="there no file says whether it can be run")
def test_where_git_was_told_not_to_ask_who_may_run_a_file(proj):  # noqa: F811
    start(proj)
    proj.git("config", "core.fileMode", "false")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    for name in ("a.txt", "new.txt"):
        os.chmod(proj.work / name, 0o755)
    proj.git("add", "a.txt", "new.txt")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and not (proj.work / "new.txt").exists() and b"two" not in (proj.work / "a.txt").read_bytes(), out


def test_who_may_run_it_was_staged_before_the_run_did_the_same(proj):  # noqa: F811
    start(proj)
    proj.git("update-index", "--chmod=+x", "a.txt")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; import os; os.chmod('a.txt', 0o755)")
    person(proj.work, "a.txt", 30, b"mine\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and proj.git("ls-files", "-s", "a.txt").startswith("100755"), out


@pytest.mark.parametrize("then", ["open('b.txt','w').write('b'); ", "import os; os.remove('c.txt'); "])
def test_a_round_was_cut_off_before_somebody_staged(proj, then):  # noqa: F811
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    cut_off(proj, proj.runs / run / "undo.json", "after")
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    held = proj.git("rev-parse", ":c.txt")
    go_on(proj, run, then + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0, out
    if "remove" in then:
        assert held[:12] in out["staged_lost_note"] and "cut off" in out["staged_lost_note"], out
    else:
        assert proj.git("rev-parse", ":c.txt") == held and "staged_lost_note" not in out and "may be from the run" in out["warning"], out


def test_nothing_is_left_to_undo_but_a_version_was_staged_over(proj):  # noqa: F811
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    held = proj.git("rev-parse", ":c.txt")
    rec, r = proj.run_it(sets("a.txt", 10, b"line 10\n") + "; " + ADDS, "resume", run, "--mode", "write", "--review", "off", "go on")
    assert rec["kind"] == "no_changes", r.stdout
    code, out = undo(proj, run)
    assert held[:12] in out["nothing_to_undo"], out


def test_a_version_that_a_round_committed_is_not_lost(proj):  # noqa: F811
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    commits = "import subprocess as s; s.run(['git','commit','-qm','x'], check=True); "
    go_on(proj, run, commits + "open('b.txt','w').write('b')")
    go_on(proj, run, ADDS + "; " + commits.replace("'x'", "'y'"))
    code, out = undo(proj, run)
    assert "git cat-file" not in str(out), out


def test_a_script_where_no_file_says_whether_it_can_be_run(proj):  # noqa: F811
    start(proj)
    proj.git("config", "core.fileMode", "false")
    proj.git("update-index", "--chmod=+x", "a.txt")
    proj.git("commit", "-qm", "a script")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; " + ADDS)
    cut_off(proj, proj.runs / run / "undo.json", "after")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == LINES, out


@pytest.mark.parametrize("first, then", [
    ("open('n.txt','w').write('half')", "open('n.txt','w').write('whole')"),
    (sets("a.txt", 10, b"half\n"), sets("a.txt", 10, b"whole\n")),
    (sets("a.txt", 10, b"half\n"), sets("a.txt", 10, b"line 10\n") + "; open('b.txt','w').write('b')"),
])
def test_what_a_round_had_staged_before_it_was_cut_off_is_no_persons(proj, first, then):  # noqa: F811
    """It goes with the rest. That nobody can be sure whose it was is said."""
    start(proj)
    was = proj.git("ls-files", "-s")
    run = write(proj, first + "; " + ADDS)
    cut_off(proj, proj.runs / run / "undo.json", "after")
    go_on(proj, run, then + "; " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "or a run that was cut off" in out["staged_lost_note"] and "may be from the run" not in out["warning"], out
    assert proj.git("ls-files", "-s") == was and proj.git("status", "--porcelain") == "" and (proj.work / "a.txt").read_bytes() == LINES, out


def test_a_round_went_on_after_it_had_staged_and_was_cut_off(proj):  # noqa: F811
    """Nobody can tell whose the staged version is: nothing is touched, and that is said. Out of the index, all of it goes."""
    start(proj)
    run = write(proj, "open('n.txt','w').write('half'); " + ADDS + "; open('n.txt','w').write('more')")
    cut_off(proj, proj.runs / run / "undo.json", "after")
    go_on(proj, run, "open('n.txt','w').write('whole'); " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "may be from the run that was cut off" in out["refused"] and (proj.work / "n.txt").read_text() == "whole", out
    proj.git("restore", "--staged", "n.txt")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and not (proj.work / "n.txt").exists(), out


@pytest.mark.parametrize("later", [False, True])
def test_a_run_went_on_after_it_had_staged_and_nobody_staged_since(proj, later):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"half\n") + "; " + ADDS + "; " + sets("a.txt", 10, b"more\n"))
    cut_off(proj, proj.runs / run / "undo.json", "after")
    if later:
        go_on(proj, run, "open('b.txt','w').write('b')")
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "may be from the run that was cut off" in out["refused"] and b"more" in (proj.work / "a.txt").read_bytes(), out


def test_what_fits_together_may_be_from_the_run_that_was_cut_off(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    cut_off(proj, proj.runs / run / "undo.json", "after")
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "\nmine\n" in staged(proj) and "may be from the run that was cut off" in out["joined_note"], out


def test_somebody_edited_and_staged_after_a_round_was_cut_off(proj):  # noqa: F811
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    cut_off(proj, proj.runs / run / "undo.json", "after")
    person(proj.work, "c.txt", 30, b"mine\n")
    proj.git("add", "c.txt")
    held = proj.git("rev-parse", ":c.txt")
    go_on(proj, run, sets("c.txt", 10, b"two\n") + "; " + ADDS)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and held[:12] in out["staged_lost_note"], out


@pytest.mark.parametrize("unread", [False, True])
def test_a_job_that_went_on_after_it_was_undone(proj, unread):  # noqa: F811
    """What was said at that undo is not all there is to say."""
    start(proj, c=True)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    cut_off(proj, proj.runs / run / "undo.json", "after")
    assert undo(proj, run, "--apply")[0] == 0
    stage_and_put_back(proj, 30, b"mine\n", "c.txt")
    held = proj.git("rev-parse", ":c.txt")
    go_on(proj, run, "import os; os.remove('c.txt'); " + ADDS)
    last = max(d.name for d in proj.runs.iterdir())
    if unread:                                   # when it began is not on record
        note = proj.runs / last / "run.json"
        note.write_text(json.dumps({k: v for k, v in json.loads(note.read_text(encoding="utf-8")).items() if k != "ts"}), encoding="utf-8")
        (proj.runs / f"{last}x").mkdir()
        (proj.runs / f"{last}x" / "undone.json").write_text("[1]", encoding="utf-8")
        (proj.runs / f"{last}x" / "undo.json").write_text(json.dumps({"repo": str(proj.work.resolve()), "index_began": "1" * 40}), encoding="utf-8")
    code, out = undo(proj, last, "--apply")
    assert code == 0 and held[:12] in out["staged_lost_note"], out


def test_undone_and_brought_back_and_undone(proj):  # noqa: F811
    start(proj)
    run = write(proj, sets("a.txt", 10, b"two\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, run, "open('b.txt','w').write('b'); " + ADDS)
    p = Paths(proj.hub)
    out = undo(proj, run, "--apply")[1]
    filemoves.note_undo(p, run, out, proj.work)
    assert filemoves.bring_back(p, run) == 2
    code, out = undo(proj, run, "--apply")
    assert code == 0 and "git cat-file" not in str(out) and "\nmine\n" in staged(proj), out


def test_a_later_job_of_two_rounds_was_undone_by_its_first(proj):  # noqa: F811
    start(proj)
    first = write(proj, sets("a.txt", 10, b"two\n"))
    later = write(proj, sets("a.txt", 40, b"other\n"))
    stage_and_put_back(proj, 30, b"mine\n")
    go_on(proj, later, "open('b.txt','w').write('b'); " + ADDS)
    for run in (later, first):
        code, out = undo(proj, run, "--apply")
        assert code == 0 and "git cat-file" not in str(out) and "\nmine\n" in staged(proj), out
    assert staged(proj).encode() == LINES.replace(b"line 30\n", b"mine\n").strip()


def test_what_a_job_that_was_undone_had_staged_is_no_persons(proj):  # noqa: F811
    start(proj)
    first = write(proj, sets("a.txt", 10, b"two\n"))
    later = write(proj, sets("a.txt", 40, b"half\n") + "; " + ADDS + "; " + sets("a.txt", 40, b"other\n"))
    write(proj, "open('b.txt','w').write('b'); " + ADDS)
    for run in (later, first):
        code, out = undo(proj, run, "--apply")
        assert code == 0 and "git cat-file" not in str(out), out


def test_somebody_staged_what_another_job_had_left(proj):  # noqa: F811
    start(proj)
    first = write(proj, sets("a.txt", 10, b"two\n"))
    later = write(proj, sets("a.txt", 40, b"other\n"))
    proj.git("add", "a.txt")
    go_on(proj, later, sets("a.txt", 42, b"more\n") + "; " + ADDS)
    code, out = undo(proj, first, "--apply")
    assert code == 0 and "git cat-file" not in str(out), out
