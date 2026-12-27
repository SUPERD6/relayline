"""`ccx undo` takes back the whole of a run or nothing: never half of it, never what somebody did in the same file later, and a
file that git does not track is put back like any other. Real git, the real command line, fake sub-agents."""
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import filemoves, lineends, swap, ui, undoback, untracked, viewdata, viewreader, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.untracked import MARKS_MAX  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import everything, home  # noqa: E402,F401
from test_undo_exact import ALL, FLIP, everything_of, start, write  # noqa: E402,F401

RUN = ("run", "--to", "codex", "--mode", "write", "--no-escalate", "--review", "off", "do it")
SECRET = b"KEY=" + b"x" * 8 + b"\n"


def undo(proj, run, *args):
    r = proj.ccx("undo", run, *args)
    assert r.stdout, r.stderr
    return r.returncode, json.loads(r.stdout)


def refused(proj, run, *names):
    """Asked to, it changes nothing at all, says which files are in the way and ends with 2; the page says the same."""
    def kept():
        return sorted((proj.work / ".ccx/undo").rglob("*"))
    was, status, copies = everything_of(proj), proj.git("status", "--porcelain"), kept()
    code, look = undo(proj, run)
    assert (code, look["applied"], look["restore"], look["move_aside"]) == (0, False, [], []) and all(n in look["apply_blocked"] for n in names)
    code, out = undo(proj, run, "--apply")
    assert code == 2 and out["applied"] is False and "nothing was changed" in out["refused"] and out["changed_since"] == sorted(names), out
    assert not (proj.runs / run / "undone.json").exists()
    assert everything_of(proj) == was and proj.git("status", "--porcelain") == status and kept() == copies
    with pytest.raises(LookupError, match=names[0].replace(".", r"\.")):
        ui.undo_preview(Paths(proj.hub), run)


def undone(proj, run, before):
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"] is True and "refused" not in out, out
    assert everything_of(proj) == before
    return out


# ---- a file the run made ----

@pytest.mark.parametrize("then", ["", "add", "commit"])
def test_what_somebody_wrote_in_a_file_the_run_made_stays(proj, then):  # noqa: F811
    run = write(proj, "open('app.py','w').write('v1\\n'); open('a.txt','w').write('two\\n')")
    proj.put({"app.py": b"v1\nan hour of mine\n"})
    if then:
        proj.git("add", "app.py")
    if then == "commit":
        proj.git("commit", "-qm", "mine", "app.py")
    refused(proj, run, "app.py")


@pytest.mark.parametrize("autocrlf", ["true", "input", "false"])
@pytest.mark.parametrize("was, then", [(b"v1\nv2\n", b"v1\r\nv2\r\n"), (b"v1\r\nv2\r\n", b"v1\nv2\n"), (b"v1\r\nv2\n", b"v1\nv2\r\n")])
def test_line_ends_that_somebody_changed_in_a_file_the_run_made_stay(proj, autocrlf, was, then):  # noqa: F811
    proj.git("config", "core.autocrlf", autocrlf)
    run = write(proj, f"open('app.py','wb').write({was!r}); open('a.txt','w').write('two\\n')")
    snap = json.loads((proj.runs / run / "undo.json").read_text(encoding="utf-8"))
    assert not workspace._written_since(snap)
    proj.put({"app.py": then})
    assert workspace._written_since(snap)                      # what goes on from it does not take that for its own
    refused(proj, run, "app.py")
    proj.put({"app.py": was})                                  # as the run left it
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["move_aside"] == ["app.py"] and not (proj.work / "app.py").exists()


@pytest.mark.parametrize("rules", [{}, {".gitattributes": b"* text=auto\n"}])
def test_line_ends_in_a_folder_without_git(home, rules):  # noqa: F811
    home.put(rules)
    rec, r = home.run_it("open('app.py','wb').write(b'v1\\nv2\\n')")
    assert rec and rec["ok"], r.stdout + r.stderr
    (home.work / "app.py").write_bytes(b"v1\r\nv2\r\n")
    said = home.ccx("undo", rec["run_id"], "--apply")
    assert said.returncode == 2 and "app.py" in said.stdout, said.stdout + said.stderr
    assert (home.work / "app.py").read_bytes() == b"v1\r\nv2\r\n"


def test_a_new_file_that_cannot_be_read_as_the_run_ends(proj, monkeypatch):  # noqa: F811
    """Git stops at it, so nothing is noted of the bytes of any: a gap would look like "the same as git's id"."""
    proj.put({"a.py": b"v1\r\n", "b.py": b"v1\r\n"})
    ids = untracked.blobs(proj.work, ["a.py", "b.py"])
    assert set(undoback.exact(proj.work, {n: "other" for n in ids})) == {"a.py", "b.py"}
    monkeypatch.setattr(undoback, "blobs", lambda *a, **k: {"a.py": ids["a.py"]})
    assert undoback.exact(proj.work, ids) is None


def test_line_ends_in_the_record_of_an_earlier_ccx_are_not_guessed_at(proj):  # noqa: F811
    proj.git("config", "core.autocrlf", "true")
    before = everything_of(proj)
    run = write(proj, "open('app.py','wb').write(b'v1\\r\\n')")
    f = proj.runs / run / "undo.json"
    f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k != "end_raw"}), encoding="utf-8")
    undone(proj, run, before)


@pytest.mark.parametrize("then", ["add", "commit"])
def test_a_file_the_run_made_that_was_only_committed_since_goes(proj, then):  # noqa: F811
    before = everything_of(proj)
    run = write(proj, "open('app.py','w').write('v1\\n')")
    proj.git("add", "app.py")
    if then == "commit":
        proj.git("commit", "-qm", "it is good")
    out = undone(proj, run, before)
    assert out["move_aside"] == ["app.py"] and (Path(out["moved_to"]) / "app.py").read_bytes().split() == [b"v1"]


STAGED = {"new": "import subprocess as s\nopen('new.py','w').write('v1\\n'); open('a.txt','w').write('two\\n'); s.run(['git','add','new.py'])",
          "moved": "import subprocess as s\ns.run(['git','mv','a.txt','new.py'])"}


@pytest.mark.parametrize("what", STAGED)
@pytest.mark.parametrize("then", ["unstage", "bring back"])
def test_a_file_the_run_gave_to_git_that_is_not_in_the_index_any_more_goes_too(proj, what, then):  # noqa: F811
    before = everything_of(proj)
    run = write(proj, STAGED[what])
    if then == "unstage":
        proj.git("reset", "-q")
    else:
        filemoves.note_undo(Paths(proj.hub), run, undone(proj, run, before), proj.work)
        filemoves.bring_back(Paths(proj.hub), run)
        assert (proj.work / "new.py").exists()
    undone(proj, run, before)


@pytest.mark.parametrize("what", STAGED)
def test_what_was_written_in_it_after_it_was_taken_out_of_the_index_stays(proj, what):  # noqa: F811
    run = write(proj, STAGED[what])
    proj.git("reset", "-q")
    (proj.work / "new.py").write_text("an hour of mine\n", encoding="utf-8")
    refused(proj, run, "new.py")


LOG = "open('build.log','w').write('log\\n'); open('a.txt','w').write('two\\n')"


@pytest.mark.parametrize("where", [".gitignore", ".git/info/exclude"])
@pytest.mark.parametrize("given", [False, True])
def test_a_file_the_run_made_that_git_ignores_since_is_named_and_stays(proj, where, given):  # noqa: F811
    """Whether it was there before, or was written since, is not known for sure."""
    run = write(proj, LOG + ("; import subprocess as s; s.run(['git','add','-f','build.log'])" if given else ""))
    proj.git("reset", "-q")
    (proj.work / where).parent.mkdir(exist_ok=True)
    with (proj.work / where).open("a", encoding="utf-8") as f:
        f.write("*.log\n")
    code, look = undo(proj, run)
    assert look["left_ignored"] == ["build.log"] and "build.log" in look["warning"] and look["restore"] == ["a.txt"]
    code, out = undo(proj, run, "--apply")
    note = json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))
    assert (code, out["applied"], note["left_ignored"], note["as_before"]) == (2, True, ["build.log"], False) and (proj.work / "build.log").exists()


def test_a_later_round_made_git_ignore_what_an_earlier_one_made(proj):  # noqa: F811
    first = write(proj, LOG)
    run = write(proj, "open('.gitignore','a').write('*.log\\n'); open('build.log','w').write('again')", "resume", first, "--review", "off", "again")
    assert "build.log" in ui.undo_preview(Paths(proj.hub), run)["not_checked"]
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], out["left_ignored"]) == (2, True, ["build.log"]) and (proj.work / "a.txt").read_text() == "one\n"


def test_only_a_file_that_git_ignores_was_given_to_it(proj):  # noqa: F811
    proj.commit({".gitignore": "*.log\n"})
    run = write(proj, "open('build.log','w').write('x'); import subprocess as s; s.run(['git','add','-f','build.log'])")
    proj.git("reset", "-q")
    assert "build.log" in undo(proj, run)[1]["nothing_to_undo"]


@pytest.mark.parametrize("what", ["secret.env", "vendor/x"])
def test_an_ignored_file_of_yours_that_the_run_showed_to_git_for_a_while_stays(proj, what):  # noqa: F811
    if what == "secret.env":
        proj.commit({".gitignore": "secret.env\n"})
        proj.put({what: b"mine\n"})
        do = "open('.gitignore','w').write('')"
    else:
        proj.git("init", "-q", "vendor")
        proj.put({what: b"mine\n"})
        do = "import shutil; shutil.rmtree('vendor/.git', onerror=lambda f, p, e: (__import__('os').chmod(p, 0o700), f(p)))"
    run = write(proj, do + "; open('a.txt','w').write('two\\n')")
    if what == "secret.env":
        proj.git("checkout", ".gitignore")
    else:
        (proj.work / ".git/info/exclude").write_text("vendor/\n", encoding="utf-8")
    undo(proj, run, "--apply")
    assert (proj.work / what).read_bytes() == b"mine\n" and (proj.work / "a.txt").read_text() == "one\n"


REPO = """import subprocess as s
s.run(['git', 'init', '-q', 'sub'], check=True)
s.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x', '--allow-empty'], cwd='sub', check=True)
open('a.txt', 'w').write('two\\n')"""


OURS = ("a.txt", "new.py")


def repo_stays(proj, run):  # noqa: F811
    """The rest is undone, and the repository `sub` is as it was, and named."""
    was, entries = everything_of(proj), proj.git("ls-files", "-s", "sub")
    code, out = undo(proj, run, "--apply")
    note = json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))
    assert (code, out["applied"], note["as_before"], [n.rstrip("/") for n in note["left_ignored"]]) == (2, True, False, ["sub"]), out
    assert {n: x for n, x in everything_of(proj).items() if n not in OURS} == {n: x for n, x in was.items() if n not in OURS}
    assert (proj.work / "a.txt").read_text() == "one\n" and proj.git("ls-files", "-s", "sub") == entries


@pytest.mark.parametrize("by", ["run", "me", ""])
@pytest.mark.parametrize("then", ["", "out", "work", "out work"])
def test_a_repository_the_run_made_is_never_moved(proj, by, then):  # noqa: F811
    run = write(proj, REPO + ("\ns.run(['git','add','sub'], check=True)" if by == "run" else ""))
    if by == "me":
        proj.git("add", "sub")
    if "out" in then:
        proj.git("reset", "-q")
    if "work" in then:
        (proj.work / "sub" / "mine").write_text("mine", encoding="utf-8")
    repo_stays(proj, run)


def without_end(proj, run, *keys):
    note = proj.runs / run / "undo.json"
    snap = json.loads(note.read_text(encoding="utf-8"))
    for k in keys:
        if k == "gone":                                                     # git cleaned up what the run left
            snap["end_index"] = snap["after"]["tree"] = "1" * 40
        else:
            snap.pop(k)
    note.write_text(json.dumps(snap), encoding="utf-8")


@pytest.mark.parametrize("then", ["", "out"])
@pytest.mark.parametrize("keys", [["end_index"], ["end_index", "end_ts", "end_stamps"], ["after"], ["gone"]])
def test_a_repository_whose_end_is_not_on_record_is_never_moved(proj, then, keys):  # noqa: F811
    """A run of an older ccx, and one that was killed."""
    proj.put({"sub/x.txt": b"mine\n"})
    run = write(proj, REPO + "\ns.run(['git','add','sub'], check=True)")
    without_end(proj, run, *keys)
    if then:
        proj.git("reset", "-q")
    repo_stays(proj, run)


def test_a_repository_the_run_only_added_that_git_ignores_since_is_named(proj):  # noqa: F811
    run = write(proj, REPO.replace("a.txt", "new.py") + "\ns.run(['git','add','sub'], check=True)")
    proj.git("reset", "-q")
    (proj.work / ".git/info").mkdir(exist_ok=True)
    (proj.work / ".git/info/exclude").write_text("sub/\n", encoding="utf-8")
    repo_stays(proj, run)
    assert not (proj.work / "new.py").exists()


@pytest.mark.parametrize("name", ["sub/x.txt", "sub/deep/x.csv"])
@pytest.mark.parametrize("then", ["", "add", "add out"])
def test_a_folder_of_yours_that_the_run_made_a_repository_stays(proj, then, name):  # noqa: F811
    proj.commit({".gitignore": "*.csv\n"})                                  # which git lists nowhere, before the run and after
    proj.put({name: b"mine\n"})
    run = write(proj, REPO + ("\ns.run(['git','add','sub'], check=True)" if then else ""))
    if "out" in then:
        proj.git("reset", "-q")
    repo_stays(proj, run)


@pytest.mark.parametrize("does", ["open('a.txt','w').write('two\\n')", "open('a.txt','w').write('two\\n'); open('new.py','w').write('x')"])
def test_a_repository_that_you_gave_to_git_before_the_run_stays(proj, does):  # noqa: F811
    proj.git("init", "-q", "sub")
    proj.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty", cwd=proj.work / "sub")
    proj.put({"sub/x": b"mine\n"})
    proj.git("add", "sub")
    run = write(proj, does)
    was = proj.git("ls-files", "-s", "sub")
    assert was and undo(proj, run, "--apply")[1]["applied"] is True
    assert (proj.work / "sub/x").read_bytes() == b"mine\n" and proj.git("ls-files", "-s", "sub") == was and not (proj.work / "new.py").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="a name that is not text")
def test_a_repository_with_a_name_that_is_not_text_does_not_stop_the_undo(proj):  # noqa: F811
    run = write(proj, "open('a.txt','w').write('two\\n')")
    odd = os.fsencode(proj.work) + b"/r\xff"
    os.mkdir(odd)
    subprocess.run(["git", "init", "-q"], cwd=odd, check=True)
    assert undo(proj, run, "--apply")[1]["applied"] is True and os.path.isdir(odd) and (proj.work / "a.txt").read_text() == "one\n"


def test_a_repository_from_before_the_run_that_you_gave_to_git_after_it_stays_so(proj):  # noqa: F811
    proj.git("init", "-q", "own")
    proj.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty", cwd=proj.work / "own")
    run = write(proj, "open('a.txt','w').write('two\\n')")
    proj.git("add", "own")
    was = proj.git("ls-files", "-s", "own")
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], out["left_alone"]) == (0, True, ["own"]) and was and proj.git("ls-files", "-s", "own") == was


@pytest.mark.parametrize("given", [False, True])
def test_a_folder_that_you_made_a_repository_after_the_run_is_yours(proj, given):  # noqa: F811
    proj.put({"notes/x.txt": b"mine\n"})
    run = write(proj, "open('a.txt','w').write('two\\n')")
    proj.git("init", "-q", "notes")
    proj.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty", cwd=proj.work / "notes")
    if given:
        proj.git("add", "notes")
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], [n.rstrip("/") for n in out["left_alone"]]) == (0, True, ["notes"]) and (proj.work / "notes/x.txt").exists()


def test_a_repository_of_yours_that_you_gave_to_git_after_the_run_stays(proj):  # noqa: F811
    run = write(proj, "open('a.txt','w').write('two\\n')")
    proj.git("init", "-q", "own")
    (proj.work / "own" / "x").write_text("x", encoding="utf-8")
    proj.git("add", ".", cwd=proj.work / "own")
    proj.git("commit", "-qm", "x", cwd=proj.work / "own")
    proj.git("add", "own")
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], out["left_alone"]) == (0, True, ["own"]) and (proj.work / "own" / "x").exists()


@pytest.mark.parametrize("then", ["saved", "text"])
def test_line_ends_the_run_changed_in_a_file_that_was_saved_since(proj, then):  # noqa: F811
    proj.git("config", "core.autocrlf", "true")
    proj.commit({"b.txt": "x"})
    (proj.work / "b.txt").write_bytes(b"one\ntwo\n")
    proj.git("add", "b.txt")
    proj.git("commit", "-qm", "b")
    before = everything_of(proj)
    run = write(proj, "open('b.txt','wb').write(b'one\\r\\ntwo\\r\\n'); open('new.txt','w').write('n')")
    os.utime(proj.work / "b.txt", (time.time() + 5, time.time() + 5))
    if then == "text":
        (proj.work / "b.txt").write_bytes(b"one\r\nmine\r\n")
        code, out = undo(proj, run, "--apply")
        assert (code, out["applied"], out["joined"]) == (0, True, ["b.txt"]) and not (proj.work / "new.txt").exists()
        assert (proj.work / "b.txt").read_bytes() == b"one\nmine\n"            # its line ends as before the run, and the later text
    else:
        undone(proj, run, before)


def test_a_file_that_you_had_git_put_back_yourself_does_not_stop_the_rest(proj):  # noqa: F811
    proj.git("config", "core.autocrlf", "true")
    (proj.work / "b.txt").write_bytes(b"one\ntwo\n")
    proj.git("add", "b.txt")
    proj.git("commit", "-qm", "b")
    run = write(proj, "open('b.txt','wb').write(b'other\\n'); open('a.txt','w').write('two\\n')")
    proj.git("checkout", "b.txt")
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], out["restore"], out["line_ends_left"]) == (0, True, ["a.txt"], ["b.txt"])


@pytest.mark.parametrize("did", ["open('b.txt','w').write('other\\n')", "import os; os.remove('b.txt')"])
def test_a_file_that_a_later_round_put_back_and_you_changed_does_not_stop_the_rest(proj, did):  # noqa: F811
    proj.commit({"b.txt": "b\n"})
    first = write(proj, did + "; open('a.txt','w').write('two\\n')")
    run = write(proj, "open('b.txt','w').write('b\\n')", "resume", first, "--review", "off", "again")
    proj.put({"b.txt": b"mine\n"})
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"], out["left_alone"]) == (0, True, ["b.txt"]) and (proj.work / "a.txt").read_text() == "one\n"


def test_a_second_undo_leaves_a_new_file_of_the_same_name(proj):  # noqa: F811
    before = everything_of(proj)
    run = write(proj, "open('app.py','w').write('v1\\n'); open('a.txt','w').write('two\\n')")
    undone(proj, run, before)
    proj.put({"app.py": b"my own\n", "a.txt": b"mine\n"})
    mine = everything_of(proj)
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"]) == (0, False) and "undone already" in out["nothing_to_undo"] and out["changed_since"] == ["a.txt", "app.py"]
    assert everything_of(proj) == mine


def test_going_on_after_the_person_wrote_in_it_is_a_work_of_its_own(proj):  # noqa: F811
    first = write(proj, "open('app.py','w').write('v1\\n')")
    proj.put({"app.py": b"v1\nmine\n"})
    mine = everything_of(proj)
    second = write(proj, "open('app.py','a').write('v2\\n')", "resume", first, "--review", "off", "more")
    undone(proj, second, mine)
    refused(proj, first, "app.py")


def test_going_on_with_nothing_in_between_is_undone_together(proj):  # noqa: F811
    before = everything_of(proj)
    first = write(proj, "open('app.py','w').write('v1\\n')")
    second = write(proj, "open('app.py','a').write('v2\\n')", "resume", first, "--review", "off", "more")
    undone(proj, second, before)


# ---- files that were there before, and are not in git ----

LOOSE = {"notes.txt": b"my\nnotes\n", "win.txt": b"one\r\ntwo\r\n", "pic.bin": bytes(range(256)) * 5, "\u7b14\u8bb0/a b.txt": b"no end"}
SPOIL = "import os\nopen('notes.txt','w').write('gone wrong'); os.remove('win.txt'); os.remove('pic.bin'); open('\u7b14\u8bb0/a b.txt','a').write('!')"


@pytest.mark.parametrize("autocrlf", ["true", "false"])
def test_untracked_files_that_were_spoiled_or_deleted_are_put_back(proj, autocrlf):  # noqa: F811
    proj.git("config", "core.autocrlf", autocrlf)
    proj.put(LOOSE)
    before = everything_of(proj)
    run = write(proj, SPOIL + "; open('new.txt','w').write('n')")
    after = everything_of(proj)
    code, look = undo(proj, run)
    assert code == 0 and look["restore"] == sorted(LOOSE) and look["move_aside"] == ["new.txt"] and everything_of(proj) == after
    page = ui.undo_preview(Paths(proj.hub), run)
    assert page["restore"] == sorted(LOOSE)
    out = undone(proj, run, before)
    note = json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))
    assert note["as_before"] is True and (Path(out["moved_to"]) / "notes.txt").read_bytes() == b"gone wrong"
    p = Paths(proj.hub)
    filemoves.note_undo(p, run, out, proj.work)                          # as the page does
    filemoves.bring_back(p, run)
    assert everything_of(proj) == after


def test_the_work_of_another_run_that_git_does_not_track_yet(proj):  # noqa: F811
    write(proj, "open('app.py','w').write('good\\n')")
    good = everything_of(proj)
    second = write(proj, "open('app.py','w').write('BROKEN')")
    undone(proj, second, good)


def test_an_untracked_file_that_was_changed_again_since(proj):  # noqa: F811
    proj.put(LOOSE)
    run = write(proj, SPOIL)
    proj.put({"notes.txt": b"mine again\n"})
    refused(proj, run, "notes.txt")


def test_an_untracked_file_that_the_person_put_back_already(proj):  # noqa: F811
    proj.put(LOOSE)
    before = everything_of(proj)
    run = write(proj, SPOIL)
    proj.put({"notes.txt": LOOSE["notes.txt"]})
    assert "notes.txt" not in undone(proj, run, before)["restore"]


@pytest.mark.parametrize("then", ["add", "commit"])
def test_an_untracked_file_that_was_given_to_git_since(proj, then):  # noqa: F811
    proj.put(LOOSE)
    before = everything_of(proj)
    run = write(proj, SPOIL)
    proj.git("add", "notes.txt")
    if then == "commit":
        proj.git("commit", "-qm", "notes")
    undone(proj, run, before)
    assert proj.git("status", "--porcelain", "--", "notes.txt") == ("M notes.txt" if then == "commit" else "?? notes.txt")      # .git() strips


def test_a_big_file_is_put_back_run_by_run(proj):  # noqa: F811
    """One over 1 MB is known by its size and time: what puts it back gives it the time it had."""
    proj.put({"big.bin": b"x" * (1 << 20) + b"!"})
    before = everything_of(proj)
    first = write(proj, "open('big.bin','ab').write(b'1')")
    between = everything_of(proj)
    second = write(proj, "open('big.bin','ab').write(b'2'); open('made.bin','wb').write(b'm')")
    undone(proj, second, between)
    undone(proj, first, before)
    assert all(json.loads((proj.runs / x / "undone.json").read_text(encoding="utf-8"))["as_before"] is True for x in (first, second))


def test_files_past_the_number_that_is_read(proj):  # noqa: F811
    """What a run did to them is seen like in any other: put back run by run, refused when somebody wrote there since."""
    (proj.work / "many").mkdir()
    proj.put({**{f"many/{i:04}": b"." for i in range(MARKS_MAX)}, "z1.txt": b"one\n", "z2.txt": b"two\n", "z3.txt": b"three\n", ".zkey.pem": SECRET})
    os.utime(proj.work / "z3.txt", (1e9, 1e9))
    before = everything_of(proj)
    first = write(proj, "import os, shutil\nshutil.copy2('z3.txt', 'z1.txt'); os.remove('z2.txt')")       # with the old time of the other
    between = everything_of(proj)
    second = write(proj, "open('z1.txt','a').write(' twice'); open('a.txt','w').write('A')")
    assert undo(proj, second)[1]["restore"] == ["a.txt", "z1.txt"]
    undone(proj, second, between)
    undone(proj, first, before)
    run = write(proj, "open('z1.txt','w').write('gone wrong'); open('a.txt','w').write('A')")
    proj.put({"z3.txt": b"mine\n"})                                         # one that the run left alone
    undone(proj, run, {**before, "z3.txt": b"mine\n"})
    run = write(proj, "open('z1.txt','w').write('gone wrong'); open('a.txt','w').write('A')")
    proj.put({"z1.txt": b"mine\n"})
    refused(proj, run, "z1.txt")
    f = proj.runs / run / "undo.json"                                       # an older ccx had no mark of it: it is named
    snap = json.loads(f.read_text(encoding="utf-8"))
    assert snap["untracked_marks"].pop("z1.txt") and snap["end_marks"].pop("z1.txt")
    f.write_text(json.dumps(snap), encoding="utf-8")
    code, out = undo(proj, run, "--apply")
    assert code == 2 and out["applied"] is True and "z1.txt" in out["cannot_undo"] and "z3.txt" not in out["cannot_undo"], out


@pytest.mark.parametrize("name", ["notes.txt", "a.txt"])
def test_a_folder_where_a_file_was_is_said_before_anybody_agrees(proj, name):  # noqa: F811
    proj.put({"notes.txt": b"mine\n"})
    run = write(proj, f"import os\nos.remove('{name}'); os.mkdir('{name}'); open('{name}/x','w').write('x'); open('b.txt','w').write('b')")
    was = everything_of(proj)
    assert name in undo(proj, run)[1]["apply_blocked"]
    with pytest.raises(LookupError, match="folder"):
        ui.undo_preview(Paths(proj.hub), run)
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "are folders now" in out["refused"] and everything_of(proj) == was


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("by", ["run", "me"])
def test_what_has_no_copy_stays_on_the_record(proj, by, ignored):  # noqa: F811
    """The rest goes; and whoever asks later is told that it was not all. Who changed it, ccx does not know for sure."""
    if ignored:
        proj.commit({".gitignore": ".env\n"})
    proj.put({".env": SECRET})
    run = write(proj, "open('a.txt','w').write('A')" + ("; open('.env','a').write('more')" if by == "run" else ""))
    if by == "me":
        (proj.work / ".env").write_bytes(SECRET + b"more")
    code, out = undo(proj, run, "--apply")
    note = json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))
    assert code == 2 and out["applied"] is True and note["not_restored"] == [".env"] and note["as_before"] is False
    said = viewdata.undo_state(viewreader.Reader(Paths(proj.hub)), {"run_id": run, "mode": "write", "state": "done"})[1]
    assert said["undo_left"]["not_restored"] == [".env"] and "as_before" not in said


@pytest.mark.parametrize("what", ["number", "size"])
def test_an_older_file_of_yours_put_over_a_new_one_of_the_run_is_seen(proj, monkeypatch, what):  # noqa: F811
    """Also when the run's file was too big to be read at its end, or came after those that are."""
    run = write(proj, "open('y.py','w').write('y'); open('z.py','w').write('its own')")
    note = proj.runs / run / "undo.json"
    snap = json.loads(note.read_text(encoding="utf-8"))
    monkeypatch.setattr("ccx.untracked.MARKS_MAX" if what == "number" else "ccx.untracked.MARK_HASH_TOTAL", 1)
    left = untracked.blobs(proj.work, snap["after"]["untracked"])
    assert list(left) == ["y.py"]
    snap |= {"end_blobs": left, "end_stamps": undoback.stamps(proj.work, snap["after"]["untracked"], left)}
    note.write_text(json.dumps(snap), encoding="utf-8")
    old = proj.work.parent / "z.py"
    old.write_text("mine", encoding="utf-8")
    os.utime(old, (1_600_000_000, 1_600_000_000))
    shutil.copy2(old, proj.work / "z.py")
    was = everything_of(proj)
    code, out = undo(proj, run, "--apply")
    assert code == 2 and "z.py" in str(out["changed_since"]) and everything_of(proj) == was


def test_only_the_spelling_of_its_name_was_changed(proj):  # noqa: F811
    """Where case does not count, that is no new file of the run: it stays, and is named."""
    proj.put({"Notes.txt": b"mine\n"})
    if not (proj.work / "NOTES.txt").exists():
        pytest.skip("needs a case-insensitive file system")
    run = write(proj, "import os\nos.rename('Notes.txt', 'notes.txt'); open('new.txt','w').write('n')")
    code, out = undo(proj, run, "--apply")
    assert code == 2 and out["applied"] is True and out["move_aside"] == ["new.txt"] and "Notes.txt (now notes.txt)" in out["cannot_undo"], out
    assert (proj.work / "Notes.txt").read_bytes() == b"mine\n" and not (proj.work / "new.txt").exists()


def test_a_link_that_git_does_not_track(proj):  # noqa: F811
    try:
        os.symlink("a.txt", proj.work / "link")
    except OSError:
        pytest.skip("no links here")
    run = write(proj, "import os\nos.remove('link'); open('link','w').write('x')")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"] and os.readlink(proj.work / "link") == "a.txt"


def test_a_file_without_a_copy_is_named_and_never_called_nothing(proj):  # noqa: F811
    proj.put({".env": SECRET})
    run = write(proj, "open('.env','a').write('more')")
    was = everything_of(proj)
    code, out = undo(proj, run, "--apply")
    assert code == 2 and out["applied"] is False and ".env" in out["cannot_undo"] and ".env" in out["refused"]
    assert everything_of(proj) == was and not (proj.runs / run / "undone.json").exists()


# ---- several works in the project folder, one after another ----

def test_the_same_line_changed_again(proj):  # noqa: F811
    first = write(proj, "open('a.txt','w').write('A\\n'); open('h.py','w').write('h\\n')")
    write(proj, "open('a.txt','w').write('B\\n')")
    refused(proj, first, "a.txt")


def test_what_others_did_elsewhere_stays_and_is_no_reason_to_refuse(proj):  # noqa: F811
    proj.commit({"b.txt": "b\n", "c.txt": "c\n"})
    run = write(proj, "open('a.txt','w').write('A\\n'); open('h.py','w').write('h\\n')")
    write(proj, "open('b.txt','w').write('B\\n'); open('new.txt','w').write('n\\n')")
    os.remove(proj.work / "c.txt")                                       # by the person, on purpose
    after = everything_of(proj)
    assert ui.undo_preview(Paths(proj.hub), run)["restore"] == ["a.txt"]
    undone(proj, run, {**{k: v for k, v in after.items() if k != "h.py"}, "a.txt": b"one\n" if b"\r" not in after["b.txt"] else b"one\r\n"})


# ---- what goes wrong half-way is taken back ----

def three(proj):
    """A run that changed two tracked files, one that git does not track, and made one that is in the index."""
    proj.git("config", "core.autocrlf", "false")
    kept = {n: (proj.work / n).read_bytes().replace(b"\r\n", b"\n") for n in ("a.txt", ".gitignore")}       # as git has them, on Windows too
    proj.put({**kept, "b.txt": b"b\r\nb\n"})
    proj.git("add", "b.txt", *kept)
    proj.git("commit", "-qm", "b")
    (proj.work / "notes.txt").write_bytes(b"mine\n")
    rec, r = proj.run_it("open('a.txt','w').write('2\\n'); open('b.txt','w').write('2\\n'); open('notes.txt','w').write('2\\n'); "
                         "open('new.py','w').write('2\\n'); import subprocess; subprocess.run(['git', 'add', 'new.py', 'b.txt'], check=True)", *RUN)
    assert rec["ok"], r.stdout + r.stderr
    return rec["run_id"]


def tried(proj, run, before, *words):
    """It did nothing, and says why; when nothing is in the way any more it does all."""
    was, entries = everything_of(proj), proj.git("ls-files", "-s")
    with before:
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    assert out["applied"] is False and "every file is as it was" in out["refused"] and all(w in out["refused"] for w in words), out
    assert everything_of(proj) == was and proj.git("ls-files", "-s") == entries and not (proj.runs / run / "undone.json").exists()
    assert not (proj.runs / run / "undo-work").exists()
    code, out = undo(proj, run, "--apply")
    assert (code, out["applied"]) == (0, True), out
    assert (proj.work / "b.txt").read_bytes() == b"b\r\nb\n" and (proj.work / "notes.txt").read_bytes() == b"mine\n"
    assert not (proj.work / "new.py").exists() and proj.git("status", "--porcelain").split() == ["??", "notes.txt"]


def git_said(when, then):
    real = workspace._git_said
    return mock.patch.object(workspace, "_git_said", lambda cwd, *a: then(real, cwd, *a) if when in a else real(cwd, *a))


def after_the_files(then):
    """They are back, nothing else is done yet."""
    real = undoback.Back.do

    def do(back):
        real(back)
        then()
    return mock.patch.object(undoback.Back, "do", do)


@pytest.mark.parametrize("why", [PermissionError(13, "in use"), OSError(28, "No space left")], ids=["in use", "full"])
def test_one_of_the_files_cannot_be_written(proj, why):
    run, real, asked = three(proj), swap.put, []

    def put(new, target):
        if target.name == "b.txt" and not asked:
            asked.append(new)
            raise why
        real(new, target)
    tried(proj, run, mock.patch.object(swap, "put", put), f"{why.strerror}: b.txt")


@pytest.mark.skipif(os.name == "nt", reason="links")
@pytest.mark.parametrize("wrote", [True, False])
def test_git_stops_at_a_link(proj, wrote):
    """Links are what git itself still puts back."""
    os.symlink("a.txt", proj.work / "link")
    proj.git("add", "link")
    proj.git("commit", "-qm", "link")
    three(proj)
    run = write(proj, "import os; open('a.txt','w').write('3'); os.remove('link'); os.symlink('b.txt', 'link'); import subprocess; subprocess.run(['git', 'add', 'link'])")
    was, entries = everything_of(proj), proj.git("ls-files", "-s")

    def stops(real, cwd, *a):
        assert a[-1] == "link"
        if wrote:
            real(cwd, *a)
        return 1, "error: no room"
    with git_said("checkout", stops):
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    assert "git checkout failed: error: no room" in out["refused"] and (everything_of(proj), proj.git("ls-files", "-s")) == (was, entries), out
    code, out = undo(proj, run, "--apply")
    assert code == 0 and os.readlink(proj.work / "link") == "a.txt", out


def test_the_index_is_in_use_when_the_files_are_back(proj):
    run = three(proj)
    tried(proj, run, git_said("update-index", lambda *_: (128, "index.lock: File exists")), "git update-index failed", "index.lock")


def test_a_new_file_is_in_use(proj):
    def held(repo, src, dst):
        raise PermissionError(13, "in use")
    run = three(proj)
    tried(proj, run, mock.patch.object(workspace, "_move_new", held), "new.py: PermissionError")


def test_stopped_by_the_person_in_the_middle(proj):
    def stop():
        raise KeyboardInterrupt
    run = three(proj)
    was, entries = everything_of(proj), proj.git("ls-files", "-s")
    with after_the_files(stop), pytest.raises(KeyboardInterrupt):
        workspace.undo(Paths(proj.hub), run, apply=True)
    assert everything_of(proj) == was and proj.git("ls-files", "-s") == entries


def test_what_somebody_saved_in_the_middle_stays_and_is_named(proj):
    def meanwhile(real, cwd, *a):
        real(cwd, *a)
        (proj.work / "a.txt").write_bytes(b"saved just now\n")
        return 1, "error"
    run = three(proj)
    with git_said("update-index", meanwhile), pytest.raises(RuntimeError, match=r"half-way.*: a\.txt\. The copies .* are in "):
        workspace.undo(Paths(proj.hub), run, apply=True)
    assert (proj.work / "a.txt").read_bytes() == b"saved just now\n"
    assert (proj.work / "b.txt").read_bytes() == (proj.work / "notes.txt").read_bytes() == b"2" + os.linesep.encode()


def test_one_that_is_not_in_git_saved_in_the_middle_does_not_keep_the_others(proj):
    proj.put({"more.txt": b"more\n"})
    run = three(proj)
    proj.put({"a.txt": b"one\n"})                                           # by hand, back to what it was
    again = write(proj, "open('a.txt','w').write('3'); open('notes.txt','w').write('3'); open('more.txt','w').write('3')")
    was = everything_of(proj)

    def meanwhile(*_):
        (proj.work / "notes.txt").write_bytes(b"saved just now\n")
        raise OSError(5, "error")
    with mock.patch.object(lineends, "put_back", meanwhile), pytest.raises(RuntimeError, match=r"half-way.*: notes\.txt\. The copies .* are in "):
        workspace.undo(Paths(proj.hub), again, apply=True)
    assert everything_of(proj) == {**was, "notes.txt": b"saved just now\n"} and run != again


@pytest.mark.parametrize("name", ["a.txt", "notes.txt"], ids=["git has it", "git does not"])
def test_a_file_saved_while_the_others_were_written(proj, name):
    run = three(proj)
    was = everything_of(proj)
    with after_the_files(lambda: (proj.work / name).write_bytes(b"saved just now\n")):
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    assert out["not_restored"] == [name] and "every file is as it was" in out["refused"]
    assert everything_of(proj) == {**was, name: b"saved just now\n"} and not (proj.runs / run / "undo-work").exists()


@pytest.mark.parametrize("at", ["update-index", "move"])
def test_stopped_right_after_a_step(proj, at):
    """Neither had said yet that it was done; and a second Ctrl+C does not stop what puts it back."""
    run, back, move = three(proj), undoback.Steps.back, workspace._move_new
    was, entries = everything_of(proj), proj.git("ls-files", "-s")

    def stop(real, *a):
        real(*a)
        raise KeyboardInterrupt

    def again(*a):
        signal.raise_signal(signal.SIGINT)
        return back(*a)
    first = git_said(at, stop) if at == "update-index" else mock.patch.object(
        workspace, "_move_new", lambda repo, src, dst: stop(move, repo, src, dst) if ".ccx" in dst.parts else move(repo, src, dst))
    with first, mock.patch.object(undoback.Steps, "back", again), pytest.raises(KeyboardInterrupt):
        workspace.undo(Paths(proj.hub), run, apply=True)
    assert everything_of(proj) == was and proj.git("ls-files", "-s") == entries


def test_a_file_in_the_index_where_a_folder_was(proj):
    (proj.work / "d").mkdir()
    proj.put({"d/a": b"a\n"})
    proj.git("add", "d/a")
    proj.git("commit", "-qm", "d")
    os.remove(proj.work / "d/a")
    (proj.work / "d").rmdir()
    proj.put({"d": b"x\n"})
    proj.git("add", "-A", "d")
    os.remove(proj.work / "d")
    entries = proj.git("ls-files", "-s")
    none = mock.Mock(git_has={}, done=False)
    steps = undoback.Steps(proj.work, "HEAD", proj.hub / "none", ["d/a"], ["d"], lambda: workspace._undo_index(proj.work, ["d/a", "d"]), none, {}, [])
    steps.git_wrote = True
    proj.git("checkout", "HEAD", "--", "d/a")                                # which takes `d` out of the index
    assert proj.git("ls-files", "-s") != entries and steps.back(None) == []
    assert proj.git("ls-files", "-s") == entries and not (proj.work / "d").exists()


@pytest.mark.parametrize("does", [ALL, FLIP], ids=["text", "line ends only"])
@pytest.mark.parametrize("fails", ["the new file is in use", "Ctrl+C"])
def test_it_goes_wrong_after_the_line_ends_are_back_too(proj, does, fails):
    """git would write these files with other line ends: what undo wrote is known all the same, and goes again."""
    before = start(proj)
    run = write(proj, does + "\nopen('new.txt','w').write('n')")
    was, entries = everything_of(proj), proj.git("ls-files", "-s")

    def held(repo, src, dst):
        raise PermissionError(13, "in use") if fails != "Ctrl+C" else KeyboardInterrupt
    with mock.patch.object(workspace, "_move_new", held):
        if fails == "Ctrl+C":
            with pytest.raises(KeyboardInterrupt):
                workspace.undo(Paths(proj.hub), run, apply=True)
        else:
            assert "every file is as it was" in workspace.undo(Paths(proj.hub), run, apply=True)["refused"]
    assert everything_of(proj) == was and proj.git("ls-files", "-s") == entries
    assert undo(proj, run, "--apply")[0] == 0 and everything_of(proj) == before


def test_one_that_cannot_be_read_does_not_keep_the_others_from_going_back(proj):
    """In use (Windows) just as all is to be as before: that one is named, the others and the index are."""
    start(proj)
    run = write(proj, ALL + "\nopen('new.txt','w').write('n')")
    was, entries, real, busy = everything_of(proj), proj.git("ls-files", "-s"), swap.print_of, []

    def print_of(f):
        if busy and f.name == "index.html":
            raise PermissionError(13, "in use")
        return real(f)

    def held(repo, src, dst):
        busy.append(1)
        raise PermissionError(13, "in use")
    with mock.patch.object(workspace, "_move_new", held), mock.patch.object(swap, "print_of", print_of):
        with pytest.raises(RuntimeError, match=r"half-way.*just before: index\.html\. The copies"):
            workspace.undo(Paths(proj.hub), run, apply=True)
    now = everything_of(proj)
    assert {n for n in was if now[n] != was[n]} == {"index.html"} and proj.git("ls-files", "-s") == entries


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such bit")
@pytest.mark.parametrize("fails", [False, True])
def test_a_disk_where_every_file_may_be_run(proj, fails):
    """A Windows folder seen from Linux, say: what was just written there has a bit that nobody gave it."""
    run, real = three(proj), os.lstat

    def lstat(f, *a, **kw):
        st = real(f, *a, **kw)
        if stat.S_ISREG(st.st_mode) and Path(os.fsdecode(f)).is_relative_to(proj.work):
            st = os.stat_result((st.st_mode | 0o111, *st[1:]), {k: getattr(st, k) for k in ("st_mtime_ns", "st_atime_ns", "st_ctime_ns")})
        return st

    def held(repo, src, dst):
        raise PermissionError(13, "in use")
    was = everything_of(proj)
    with mock.patch.object(swap.os, "lstat", lstat), mock.patch.object(workspace, "_move_new", held if fails else workspace._move_new):
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    if fails:
        assert "every file is as it was" in out["refused"] and everything_of(proj) == was, out
    else:
        assert out["applied"] is True and (proj.work / "a.txt").read_bytes() == b"one\n", out


@pytest.mark.parametrize("said", [b"\ta.txt\0", b".\ta.txt\0", b"sub/.merge_file_x\ta.txt\0", b"b.txt\ta.txt\0"])
def test_a_git_that_does_not_say_where_it_wrote(proj, said):
    """An older one ends well and gives no name. Nothing else is taken for it."""
    run, real = three(proj), undoback.subprocess.run
    was = everything_of(proj)

    def run_it(argv, **kw):
        done = real(argv, **kw)
        return subprocess.CompletedProcess(argv, 0, said, b"") if "checkout-index" in argv else done
    with mock.patch.object(undoback.subprocess, "run", run_it):
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    assert "git could not make these files as they were: a.txt" in out["refused"] and everything_of(proj) == was, out
    assert undo(proj, run, "--apply")[1]["applied"] is True


def test_the_index_cannot_be_read_as_it_starts(proj):
    run, was = three(proj), everything_of(proj)
    with mock.patch.object(undoback.Steps, "__init__", lambda s, repo, base, copies, tracked, unstage, index, *a, real=undoback.Steps.__init__:
                           real(s, repo, base, copies, tracked, unstage, lambda: None, *a)):
        out = workspace.undo(Paths(proj.hub), run, apply=True)
    assert "what is in its index" in out["refused"] and everything_of(proj) == was, out


# ---- runs that are undone together ----

@pytest.mark.parametrize("then", ["open('app.py','w').write('2\\n')", "import os; os.remove('app.py')"])
def test_a_later_round_at_a_file_that_the_first_one_made(proj, then):
    rec, _ = proj.run_it("open('app.py','w').write('1\\n')", *RUN)
    (proj.work / "tool.cache").write_bytes(b"x")                             # the chain breaks at it, and the two are undone together
    two, r = proj.run_it(then, "resume", rec["run_id"], "--review", "off", "more")
    assert two["ok"], r.stdout + r.stderr
    code, out = undo(proj, rec["run_id"], "--apply")
    assert (code, out["applied"], out.get("also_undone")) == (0, True, [two["run_id"]]), out
    assert not (proj.work / "app.py").exists() and (proj.work / "tool.cache").exists()
