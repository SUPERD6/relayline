"""`ccx undo` gives the files back byte for byte, whatever line ends git would write them with, and says so only when that was
compared. Real git, the real command line, a fake sub-agent."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import filemoves, lineends, ui, workspace  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_folders_no_git import everything, home  # noqa: E402,F401

FILES = {"index.html": b"<p>\none\n</p>\n", "win.txt": b"one\r\ntwo\r\n", "mixed.txt": b"one\r\ntwo\nthree\r\n", "sub/run.sh": b"#!/bin/sh\necho\n",
         "one line.txt": b"no end", "none.txt": b"", "pic.bin": bytes(range(256)) * 9, "\u4e2d \u6587.txt": b"a\nb\n"}
ALL = "import os\nfor at, _, names in os.walk('.'):\n  if '.git' not in at and '.ccx' not in at:\n    for n in names:\n" \
      "      if n not in ('.gitignore', '.gitattributes'): open(os.path.join(at, n), 'ab').write(b'more\\n')"
RUN = ("run", "--to", "codex", "--mode", "write", "--no-escalate", "--review", "off", "do it")
GIT = [("true", ""), ("input", ""), ("false", ""), ("true", "* text=auto eol=lf\n"), ("false", "* text=auto eol=crlf\n"),
       ("false", "*.sh text eol=lf\n*.txt text eol=crlf\n*.bin -text\n")]


def start(proj, autocrlf="true", attributes=""):
    proj.git("config", "core.autocrlf", autocrlf)
    proj.git("config", "core.safecrlf", "false")
    proj.put({**FILES, "a.txt": b"one\n", ".gitignore": b"*.log\n", **({".gitattributes": attributes.encode()} if attributes else {})})
    proj.git("add", "-A")
    proj.git("commit", "-qm", "files")
    proj.put(FILES)
    return everything_of(proj)


def everything_of(proj):
    return {k: v for k, v in everything(proj.work).items() if v is not None and not k.startswith(".git/")}


def write(proj, do=ALL, *args):
    if "resume" in args:                                     # of two rounds of one second undo counts both ends (`_run_ends`)
        time.sleep(1 - time.time() % 1)
    rec, r = proj.run_it(do, *(args or RUN))
    assert rec and (rec["ok"] or FLIP in do and rec["kind"] == "no_changes"), r.stdout + r.stderr          # which git does not see
    return rec["run_id"]


def undo(proj, run):
    r = proj.ccx("undo", run, "--apply")
    assert r.stdout, r.stderr
    out = json.loads(r.stdout)
    assert out["applied"], out
    return out, json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("autocrlf, attributes", GIT)
def test_byte_for_byte(proj, autocrlf, attributes):  # noqa: F811
    before = start(proj, autocrlf, attributes)
    run = write(proj)
    after = everything_of(proj)
    assert all(after[n] == before[n] + b"more\n" for n in FILES)
    out, note = undo(proj, run)
    assert everything_of(proj) == before
    assert note["not_compared"] == [] and note["as_before"] is True and "not_compared" not in out
    assert proj.git("status", "--porcelain") == ""                       # and nothing of ccx's own to commit by mistake
    p = Paths(proj.hub)
    filemoves.note_undo(p, run, out, proj.work)                          # as the page does
    assert filemoves.bring_back(p, run) == len(after) - len([n for n in after if n.startswith(".git")])
    assert everything_of(proj) == after


def test_changes_of_the_persons_that_were_not_committed(proj):  # noqa: F811
    start(proj)
    proj.put({"index.html": b"mine\nand mine\n", "mixed.txt": b"mine\nand\r\nmine\n", "win.txt": b"mine\r\n"})
    before = everything_of(proj)
    out, note = undo(proj, write(proj))
    assert everything_of(proj) == before and note["not_compared"] == []


def test_a_deleted_and_a_renamed_file(proj):  # noqa: F811
    before = start(proj)
    out, note = undo(proj, write(proj, "import os; os.remove('index.html'); os.rename('mixed.txt', 'other.txt'); os.remove('sub/run.sh')"))
    assert everything_of(proj) == before and note["not_compared"] == []


def test_two_rounds_go_back_to_the_first(proj):  # noqa: F811
    before = start(proj)
    first = write(proj)
    out, note = undo(proj, write(proj, "open('index.html', 'wb').write(b'x\\r\\ny\\r\\n')", "resume", first, "--review", "off", "again"))
    assert everything_of(proj) == before and note["not_compared"] == []


def test_the_settings_were_changed_since(proj):  # noqa: F811
    before = start(proj, "false")
    run = write(proj)
    proj.git("config", "core.autocrlf", "true")
    undo(proj, run)
    assert everything_of(proj) == before


@pytest.mark.parametrize("bad", ["none", "damaged", "short of time"])
def test_not_known_is_said(proj, bad):  # noqa: F811
    """Without the note of how the files were: their text is back, and `ccx undo` names those it cannot vouch for."""
    before = start(proj)
    run = write(proj)
    f = proj.runs / run / lineends.FILE
    if bad == "none":
        f.unlink()
    elif bad == "damaged":
        f.write_text("{", encoding="utf-8")
    else:                                                               # only the sizes were kept
        note = json.loads(f.read_text(encoding="utf-8"))
        note.update(sizes={"win.txt": len(FILES["win.txt"]), "mixed.txt": len(FILES["mixed.txt"])}, other=[], less=[])
        f.write_text(json.dumps(note), encoding="utf-8")
    out, note = undo(proj, run)
    now = everything_of(proj)
    assert {n: x.replace(b"\r\n", b"\n") for n, x in now.items() if n != "pic.bin"} == {
        n: x.replace(b"\r\n", b"\n") for n, x in before.items() if n != "pic.bin"}
    assert note["not_compared"] == out["not_compared"] and note["as_before"] is False and "mixed.txt" in out["warning"]
    assert {n for n in FILES if now[n] != before[n]} <= set(out["not_compared"])
    assert set(out["not_compared"]).isdisjoint({"one line.txt", "none.txt", "pic.bin"})
    if bad == "short of time":
        assert out["not_compared"] == ["mixed.txt"]


FLIP = "import re\nfor n in ('index.html', 'win.txt', 'mixed.txt'):\n  x = open(n, 'rb').read()\n" \
       "  open(n, 'wb').write(x.replace(b'\\r\\n', b'\\n') if n == 'win.txt' else re.sub(b'\\r?\\n', b'\\r\\n', x))"


@pytest.mark.parametrize("more", ["", "; open('new.txt', 'w').write('n')"])
@pytest.mark.parametrize("autocrlf, attributes", GIT)
def test_only_the_line_ends_were_changed(proj, autocrlf, attributes, more):  # noqa: F811
    """git shows nothing of that, in `git status` or in a diff."""
    before = start(proj, autocrlf, attributes)
    proj.put({"index.html": b"mine\nnot committed\n"})
    before = everything_of(proj)
    run = write(proj, FLIP + more)
    after = everything_of(proj)
    assert {n for n in FILES if after[n] != before[n]} == {"index.html", "win.txt", "mixed.txt"}
    if more:
        assert set(ui.undo_preview(Paths(proj.hub), run, full=True)["restore"]) == {"index.html", "win.txt", "mixed.txt"}
    out, note = undo(proj, run)
    assert everything_of(proj) == before and note["as_before"] is True
    assert (Path(out["moved_to"]) / "win.txt").read_bytes() == after["win.txt"]
    p = Paths(proj.hub)
    filemoves.note_undo(p, run, out, proj.work)
    filemoves.bring_back(p, run)
    assert everything_of(proj) == after


def test_line_ends_that_the_person_changed_after_the_run_stay(proj):  # noqa: F811
    start(proj)
    run = write(proj, "open('mixed.txt', 'ab').write(b'more\\n')")
    proj.put({"index.html": FILES["index.html"].replace(b"\n", b"\r\n")})
    p = Paths(proj.hub)
    assert ui.undo_preview(p, run)["restore"] == ["mixed.txt"]                   # the page still offers it
    out, note = undo(proj, run)
    assert out["restore"] == ["mixed.txt"] and out["line_ends_left"] == ["index.html"] and note["as_before"] is False
    assert everything_of(proj)["index.html"].count(b"\r\n") == 3 and everything_of(proj)["mixed.txt"] == FILES["mixed.txt"]


def test_line_ends_that_the_person_changed_between_two_rounds_stay(proj):  # noqa: F811
    before = start(proj)
    first = write(proj, "open('mixed.txt', 'ab').write(b'more\\n')")
    proj.put({"index.html": FILES["index.html"].replace(b"\n", b"\r\n")})
    run = write(proj, "open('win.txt', 'ab').write(b'more\\n')", "resume", first, "--review", "off", "again")
    out, note = undo(proj, run)
    assert out["line_ends_left"] == ["index.html"] and note["as_before"] is False
    assert everything_of(proj) == {**before, "index.html": FILES["index.html"].replace(b"\n", b"\r\n")}


@pytest.mark.parametrize("notes", [True, False])
def test_a_later_round_that_is_undone_along(proj, notes):  # noqa: F811
    """A file that turned up between two rounds: the second counts on its own, and is undone with the first."""
    start(proj)
    proj.put({"notes.txt": b"mine\n"})
    before = everything_of(proj)
    first = write(proj, FLIP + "; open('new.txt', 'w').write('n')")
    proj.put({"cache.tmp": b"c"})
    run = write(proj, "open('mixed.txt', 'ab').write(b'more\\n')" + ("; open('notes.txt', 'wb').write(b'y')" if notes else ""),
                "resume", first, "--review", "off", "again")
    out, note = undo(proj, first)
    assert out["also_undone"] == [run]
    assert everything_of(proj) == {**before, "cache.tmp": b"c"} and note["as_before"] is True
    assert json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))["as_before"] is True


def test_a_hidden_file_that_is_gone(proj):  # noqa: F811
    start(proj)
    proj.git("update-index", "--assume-unchanged", "one line.txt")
    out, note = undo(proj, write(proj, "import os; os.remove('one line.txt'); open('index.html', 'ab').write(b'x')"))
    assert not (proj.work / "one line.txt").exists() and note["as_before"] is False and out["hidden_from_git"] == ["one line.txt"]


@pytest.mark.parametrize("then", ["open('one line.txt', 'wb').write(b'other')", "os.remove('one line.txt')"])
@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_a_file_that_the_run_hid_from_git(proj, flag, then):  # noqa: F811
    start(proj)
    run = write(proj, f"import os, subprocess; subprocess.run(['git', 'update-index', '{flag}', 'one line.txt'], check=True); "
                      f"{then}; open('index.html', 'ab').write(b'x')")
    out, note = undo(proj, run)
    assert out["hidden_from_git"] == note["not_restored"] == ["one line.txt"] and "one line.txt" in out["warning"]
    assert note["as_before"] is False and "one line.txt" in json.loads(proj.ccx("undo", run, "--apply").stdout)["nothing_to_undo"]


HIDE = "import subprocess; subprocess.run(['git', 'update-index', '--skip-worktree', 'one line.txt'], check=True); "


def test_only_a_file_that_the_run_hid_from_git(proj):  # noqa: F811
    start(proj)
    run = proj.run_it(HIDE + "open('one line.txt', 'wb').write(b'other')", *RUN)[0]["run_id"]
    for args in ((), ("--apply",), ("--apply", "--wrong")):
        out = json.loads(proj.ccx("undo", run, *args).stdout)
        assert "one line.txt" in out["nothing_to_undo"] and "after it ended" not in out["nothing_to_undo"] and not out["applied"]
    assert out["verdict"] and not (proj.runs / run / "undone.json").exists()
    with pytest.raises(LookupError, match="one line.txt"):
        ui.undo_preview(Paths(proj.hub), run)


def test_a_file_that_was_hidden_before_and_the_run_changed(proj):  # noqa: F811
    start(proj)
    proj.git("update-index", "--skip-worktree", "one line.txt")
    run = proj.run_it("open('one line.txt', 'wb').write(b'other')", *RUN)[0]["run_id"]
    out = json.loads(proj.ccx("undo", run, "--apply").stdout)
    assert out["hidden_from_git"] == ["one line.txt"] and not out["applied"] and not (proj.runs / run / "undone.json").exists()
    with pytest.raises(LookupError, match="one line.txt"):
        ui.undo_preview(Paths(proj.hub), run)


def test_a_file_that_one_round_took_away_and_the_next_brought_back(proj):  # noqa: F811
    before = start(proj)
    first = write(proj, "import os; os.remove('index.html')")
    run = write(proj, "import subprocess; subprocess.run(['git', 'checkout', '--', 'index.html'], check=True); open('a.txt', 'a').write('x')",
                "resume", first, "go on", "--mode", "write", "--review", "off")
    assert everything_of(proj)["index.html"] != before["index.html"]
    out, note = undo(proj, run)
    assert everything_of(proj) == before and "line_ends_left" not in out and note["as_before"] is True


def test_through_a_round_that_only_read(proj):  # noqa: F811
    before = start(proj)
    first = write(proj, FLIP)
    look = proj.run_it("", "run", "--after", first, "--to", "codex", "--mode", "read", "--review", "off", "look")[0]
    assert not (proj.runs / look["run_id"] / "undo.json").exists()
    last = write(proj, "open('win.txt', 'ab').write(b'more\\n')", "run", "--after", look["run_id"], "--to", "codex", "--mode", "write",
                 "--no-escalate", "--review", "off", "again")
    assert json.loads((proj.runs / last / "undo.json").read_text(encoding="utf-8"))["chain_from"] == look["run_id"]
    out, note = undo(proj, last)
    assert everything_of(proj) == before and out["line_ends"] and "not_compared" not in out and note["as_before"] is True


def test_a_key_file_changed_before_a_round_that_only_read(proj):  # noqa: F811
    start(proj)
    (proj.work / ".gitignore").write_bytes(b".env\n*.log\n")
    proj.git("commit", "-qam", "ignore")
    proj.put({".env": b"A=placeholder\n"})
    first = write(proj, "open('.env', 'ab').write(b'B=1'); open('index.html', 'ab').write(b'x')")
    look = proj.run_it("", "run", "--after", first, "--to", "codex", "--mode", "read", "--review", "off", "look")[0]
    last = write(proj, "open('index.html', 'ab').write(b'y')", "run", "--after", look["run_id"], "--to", "codex", "--mode", "write",
                 "--no-escalate", "--review", "off", "again")
    out, note = undo(proj, last)
    assert ".env" in out["cannot_undo"] and note["as_before"] is False


def test_a_file_that_the_run_took_away_and_the_person_brought_back(proj):  # noqa: F811
    start(proj)
    run = write(proj, "import os; os.remove('index.html'); open('a.txt', 'a').write('x')")
    proj.git("checkout", "--", "index.html")
    assert ui.undo_preview(Paths(proj.hub), run)["restore"] == ["a.txt"]                     # the page offers the rest
    out, note = undo(proj, run)
    assert out["line_ends_left"] == ["index.html"] and note["as_before"] is False and "not_undone" not in note


@pytest.mark.parametrize("then", ["; open('one line.txt', 'wb').write(b'new')", ""])
def test_a_file_that_the_run_showed_to_git_again(proj, then):  # noqa: F811
    """What the person had in it was not looked at, and git has another text."""
    start(proj, "false")
    proj.git("update-index", "--skip-worktree", "one line.txt")
    proj.put({"one line.txt": b"mine"})
    out, note = undo(proj, write(proj, "import subprocess; subprocess.run(['git', 'update-index', '--no-skip-worktree', 'one line.txt'], check=True)" + then))
    assert note["not_compared"] == ["one line.txt"] and note["as_before"] is False
    assert then or (Path(out["moved_to"]) / "one line.txt").read_bytes() == b"mine"


def test_a_hidden_file_that_was_not_there_and_the_run_made(proj):  # noqa: F811
    start(proj)
    proj.git("update-index", "--skip-worktree", "one line.txt")
    (proj.work / "one line.txt").unlink()
    out, note = undo(proj, write(proj, "open('one line.txt', 'wb').write(b'x'); open('index.html', 'ab').write(b'x')"))
    assert out["hidden_from_git"] == ["one line.txt"] and note["as_before"] is False


def test_a_file_hidden_from_git_that_the_person_changed_later(proj):  # noqa: F811
    start(proj)
    proj.git("update-index", "--assume-unchanged", "one line.txt")
    run = write(proj, "open('index.html', 'ab').write(b'x')")
    (proj.work / "one line.txt").unlink()
    assert "hidden_from_git" not in ui.undo_preview(Paths(proj.hub), run)
    out, note = undo(proj, run)
    assert "hidden_from_git" not in out and "not_restored" not in note and note["as_before"] is False


def test_line_ends_changed_with_the_old_time_put_back(proj):  # noqa: F811
    before = start(proj)
    out, note = undo(proj, write(proj, "import os\n" + FLIP + "\nfor n in ('index.html', 'win.txt', 'mixed.txt'): os.utime(n, (1e9, 1e9))"))
    assert everything_of(proj) == before and note["as_before"] is True


def test_reading_has_a_time_limit(proj, monkeypatch):  # noqa: F811
    start(proj)
    run = write(proj, FLIP + "; open('new.txt', 'w').write('n')")
    monkeypatch.setattr(lineends, "READ_S", -1.0)
    out = workspace.undo(Paths(proj.hub), run, True)
    assert "line_ends" not in out and json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))["as_before"] is False


def test_a_repository_inside_is_not_vouched_for(proj, tmp_path):  # noqa: F811
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "x.txt").write_bytes(b"x\n")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        proj.git(*args, cwd=inner)
    start(proj)
    proj.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "sub2"), proj.git("commit", "-qm", "sub")
    out, note = undo(proj, write(proj, "import os, shutil, stat\ndef rw(f, p, _): os.chmod(p, stat.S_IWRITE); f(p)\n"
                                       "shutil.rmtree('sub2', onerror=rw)"))
    assert out["not_compared"] == ["sub2"] and note["as_before"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="making a link needs a right there")
def test_a_link(proj):  # noqa: F811
    start(proj)
    (proj.work / "link").symlink_to("index.html")
    proj.git("add", "link"), proj.git("commit", "-qm", "link")
    out, note = undo(proj, write(proj, "import os; os.remove('link'); open('link', 'w').write('x')"))
    assert (proj.work / "link").is_symlink() and note["as_before"] is True


def test_a_file_that_cannot_be_written(proj, monkeypatch):  # noqa: F811
    """In use by another program, on Windows: nothing is undone, every file is as the run left it, and that is what is said."""
    start(proj)
    run = write(proj, FLIP + "; open('new.txt', 'w').write('n')")

    def busy(*_):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(lineends, "_write", busy)
    left = everything_of(proj)
    out = workspace.undo(Paths(proj.hub), run, True)
    assert set(out["not_restored"]) == {"index.html", "win.txt", "mixed.txt"} and "not_compared" not in out
    assert not out["applied"] and "every file is as it was" in out["refused"] and everything_of(proj) == left


def test_an_undo_that_was_cut_off_does_not_say_so_the_next_time(proj):  # noqa: F811
    """Killed after git wrote the files: the next one finds nothing changed that git would show."""
    before = start(proj)
    run = write(proj)
    proj.git("checkout", "HEAD", "--", ".")
    out = json.loads(proj.ccx("undo", run, "--apply").stdout)
    assert not out["applied"] and "index.html" in out["nothing_to_undo"] and "index.html" in out["line_ends_left"]
    assert not (proj.runs / run / "undone.json").exists() and everything_of(proj) != before


def test_what_is_hidden_from_git_is_not_kept(proj):  # noqa: F811
    """A committed file that git was told to take for unchanged, with something else in it since; and a committed one that looks like
    it holds a key, with both kinds of line ends."""
    start(proj)
    proj.put({".env": b"A=1\r\nB=placeholder-in-git\n", "conf.ini": b"a\nb\n"})
    proj.git("add", "-f", ".env", "conf.ini"), proj.git("commit", "-qm", "conf")
    proj.put({"conf.ini": b"a\r\nnot-a-real-secret-1\n", ".env": b"A=1\r\nB=placeholder-in-git\n"})
    proj.git("update-index", "--assume-unchanged", "conf.ini")
    mine = everything_of(proj)
    run = write(proj)
    ids = proj.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)").splitlines()
    texts = [subprocess.run(["git", "cat-file", "blob", x.split()[0]], cwd=proj.work, capture_output=True).stdout for x in ids if x.endswith("blob")]
    assert not [x for x in texts if b"not-a-real-secret-1" in x or b"A=1\r\n" in x]
    out, note = undo(proj, run)
    assert note["as_before"] is False and out["not_compared"] == [".env"] and out["hidden_from_git"] == note["not_restored"] == ["conf.ini"]
    assert everything_of(proj)["conf.ini"] == mine["conf.ini"] + b"more\n"            # git does not show that one


def test_an_error_after_git_wrote_the_files_does_not_stop_the_undo(proj, monkeypatch):  # noqa: F811
    start(proj)
    run = write(proj, ALL + "\nopen('new.txt', 'w').write('n')")

    def full(*_):
        raise MemoryError
    monkeypatch.setattr(lineends, "_texts", full)
    out = workspace.undo(Paths(proj.hub), run, True)
    assert out["applied"] and set(out["not_compared"]) >= set(FILES) and not (proj.work / "new.txt").exists()
    assert json.loads((proj.runs / run / "undone.json").read_text(encoding="utf-8"))["as_before"] is False


@pytest.mark.parametrize("ours", [True, False])
def test_a_file_of_the_persons_that_git_does_not_track(proj, ours):  # noqa: F811
    """`ccx undo` puts such a file back from the copy of the start: then the folder is as it was."""
    start(proj)
    proj.put({"notes.txt": b"mine\n"})
    out, note = undo(proj, write(proj, "open('index.html', 'wb').write(b'x')" + ("; open('notes.txt', 'wb').write(b'y')" if ours else "")))
    assert note["not_compared"] == [] and note["as_before"] is True and (proj.work / "notes.txt").read_bytes() == b"mine\n"


def test_a_program_of_the_projects_writes_the_file(proj):  # noqa: F811
    """What a filter keeps out of git is not kept by ccx either: such a file is as the filter writes it, and named."""
    start(proj)
    proj.put({".gitattributes": b"index.html filter=up\n"})
    proj.git("config", "filter.up.clean", "git stripspace"), proj.git("config", "filter.up.smudge", "cat")
    proj.git("add", "-A"), proj.git("commit", "-qm", "filter")
    out, note = undo(proj, write(proj))
    assert out["not_compared"] == ["index.html"]


def test_a_folder_without_git(home):  # noqa: F811
    home.put({"win.txt": b"one\r\ntwo\r\n", "lf.txt": b"one\ntwo\n", "mixed.txt": b"one\r\ntwo\n"})        # .gitattributes there: *.txt eol=crlf
    before = everything(home.work)
    run = write(home, ALL, "run", "--to", "codex", "--mode", "write", "--no-escalate", "do it")
    after = everything(home.work)
    out, note = undo(home, run)
    assert everything(home.work) == before and note["not_compared"] == [] and note["as_before"] is True
    filemoves.note_undo(Paths(home.hub), run, out, home.work)
    filemoves.bring_back(Paths(home.hub), run)
    assert everything(home.work) == after


def test_the_copies_are_not_the_projects(proj):  # noqa: F811
    """A project that does not ignore .ccx: `git add .` after an undo takes nothing of ccx's."""
    start(proj)
    undo(proj, write(proj))
    assert (proj.work / ".ccx/undo").is_dir()
    assert ".ccx/undo" not in proj.git("status", "--porcelain", "-uall")
    (proj.work / ".ccx/undo/.gitignore").write_text("mine\n", encoding="utf-8")            # what is there stays
    undo(proj, write(proj))
    assert (proj.work / ".ccx/undo/.gitignore").read_text(encoding="utf-8") == "mine\n"
