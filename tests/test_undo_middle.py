"""Undoing a piece of work that is not the last one. Where the later changes, another AI's or the person's own, are in other lines
of the same file, it is taken out from under them and not a character of them is lost; in the same line or the one next to it, the
undo is refused and nothing at all is touched. Real git, the real command line, fake sub-agents."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import filemoves, swap, ui, without  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401
from test_filemoves import Copy, git  # noqa: E402
from test_folders_no_git import AGENT, everything, home  # noqa: E402,F401
from test_undo_exact import write  # noqa: E402
from test_undo_whole import refused, undo  # noqa: E402

LINES = "".join(f"line {i}\n" for i in range(60)).encode()
SETS = "import pathlib; f = pathlib.Path({name!r}); r = f.read_bytes().splitlines(True); r[{i}] = {to!r}; f.write_bytes(b''.join(r))"
TEAM = ("codex", "claude", "antigravity")


def sets(name, i, to):
    return SETS.format(name=name, i=i, to=to)


def person(top, name, i, to):
    f = Path(top) / name
    rows = f.read_bytes().splitlines(True)
    rows[i] = to
    f.write_bytes(b"".join(rows))


def three(e, tmp_path):
    """The three of them, each does what $DO says and then answers as its fake does."""
    for agent in TEAM:
        f = tmp_path / f"{agent}.py"
        said = AGENT.replace("fake_codex.py", f"fake_{agent}.py")
        assert said.count('if "exec" in sys.argv and ') == 1
        f.write_text(said.replace('if "exec" in sys.argv and ', 'if os.environ.get("DO") and not {"--version", "--help", "models", "auth", "login"} & {*sys.argv} and '),
                     encoding="utf-8")
        e.env[f"CCX_{agent.upper()}_BIN"] = str(f)
    e.agent = tmp_path / "codex.py"
    return e


def turn(e, agent, do):
    rec, r = e.run_it(do, "run", "--to", agent, "--mode", "write", "--no-escalate", "--review", "off", "do it")
    assert rec and rec["ok"] and rec["agent"] == agent, r.stdout + r.stderr
    return rec["run_id"]


@pytest.mark.parametrize("kept", ["as it is", "each committed", "not in git", "a folder without git"])
def test_ten_turns_and_the_one_in_the_middle_goes(tmp_path, kept, request):
    e = three(request.getfixturevalue("home" if kept == "a folder without git" else "proj"), tmp_path)
    e.put({"app.txt": LINES})
    in_git = kept in ("as it is", "each committed")
    if in_git:
        e.git("add", "app.txt"), e.git("commit", "-qm", "start")
    want, runs = [], []
    for n in range(10):
        if n == 6:                                         # the person, in between
            person(e.work, "app.txt", 58, b"my own line\n")
            (e.work / "mine.txt").write_bytes(b"mine\n")
        runs.append(turn(e, TEAM[n % 3], sets("app.txt", 5 * n + 2, b"turn %d\n" % n) + f"; open('made{n}.txt', 'w').write('{n}')"))
        if kept == "each committed":
            e.git("add", "-A"), e.git("commit", "-qm", f"turn {n}")
    everywhere = {k: v for k, v in everything(e.work).items() if not k.startswith(".git/")}
    want = {**everywhere, "app.txt": everywhere["app.txt"].replace(b"turn 4\n", LINES.splitlines(True)[22])}
    del want["made4.txt"]
    code, look = undo(e, runs[4])
    assert code == 0 and look["joined"] == ["app.txt"] and "app.txt" in look["joined_note"] and "apply_blocked" not in look, look
    code, out = undo(e, runs[4], "--apply")
    assert code == 0 and out["applied"] and out["joined"] == ["app.txt"] and out["move_aside"] == ["made4.txt"], out
    now = {k: v for k, v in everything(e.work).items() if not k.startswith(".git/")}
    assert now == want
    note = json.loads((e.runs / runs[4] / "undone.json").read_text("utf-8"))
    assert note["joined"] == ["app.txt"] and not note["as_before"]
    # the next one: the person wrote in the line right after it, so nobody can tell whose is what
    person(e.work, "app.txt", 5 * 7 + 3, b"right below\n")
    now = {k: v for k, v in everything(e.work).items() if not k.startswith(".git/")}
    code, out = undo(e, runs[7], "--apply")
    assert code == 2 and not out["applied"] and out["changed_since"] == ["app.txt"], out
    assert {k: v for k, v in everything(e.work).items() if not k.startswith(".git/")} == now


# ---- one file, all the ways it can have changed ----

HERE = {"the same line": (10, b"three\n"), "the line above": (9, b"three\n"), "the line below": (11, b"three\n"),
        "a new line right below": (10, b"two\nnew\n"), "a new line right above": (10, b"new\ntwo\n")}


@pytest.mark.parametrize("where", HERE)
def test_right_there_nothing_is_touched(proj, where):  # noqa: F811
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    person(proj.work, "a.txt", *HERE[where])
    refused(proj, run, "a.txt")


@pytest.mark.parametrize("ends", [b"\r\n", b"\n"])
def test_the_line_ends_of_every_line_stay(proj, ends):  # noqa: F811
    mixed = LINES.replace(b"line 3\n", b"line 3" + ends).replace(b"line 40\n", b"line 40\r\n")
    proj.put({"a.txt": mixed})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n"))
    person(proj.work, "a.txt", 30, b"mine\r\n")
    want = (proj.work / "a.txt").read_bytes().replace(b"two\n", b"line 10\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == want, out


@pytest.mark.parametrize("start, end", [(b"\r\n", b"\n"), (b"\n", b"\r\n")])
def test_line_ends_the_run_changed_everywhere_go_back(proj, start, end):  # noqa: F811
    was = LINES.replace(b"\n", start)
    proj.git("config", "core.autocrlf", "false")
    proj.put({"a.txt": was})
    proj.git("commit", "-qam", "start")
    run = write(proj, f"import pathlib; f = pathlib.Path('a.txt'); f.write_bytes(f.read_bytes().replace({start!r}, {end!r}).replace(b'line 10' + {end!r}, b'two' + {end!r}))")
    person(proj.work, "a.txt", 30, b"mine" + end)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == was.replace(b"line 30" + start, b"mine" + start), out


def test_line_ends_of_lines_that_nobody_touched_stay_beside_the_same_line_again(proj):  # noqa: F811
    was = b"".join(b"l%d\r\n" % i for i in range(10)) + b"\r\nc\r\nd\r\ne\r\n"
    proj.git("config", "core.autocrlf", "true")
    proj.put({"a.txt": was})
    proj.git("commit", "-qam", "start")
    run = write(proj, "f = open('a.txt','rb').read(); open('a.txt','wb').write(f.replace(b'l9\\r\\n', b'l9\\r\\n\\nX\\n'))")
    (proj.work / "a.txt").write_bytes((proj.work / "a.txt").read_bytes().replace(b"e\r\n", b"E\r\n"))
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == was.replace(b"e\r\n", b"E\r\n"), out


@pytest.mark.parametrize("auto", ["true", "false"])
def test_a_line_that_comes_back_has_the_line_end_it_had(proj, auto):  # noqa: F811
    """In a file with both kinds, of which the line had the rarer one."""
    was = LINES.replace(b"\n", b"\r\n").replace(b"line 10\r\n", b"line 10\n")
    proj.git("config", "core.autocrlf", auto)
    proj.put({"a.txt": was})
    proj.git("commit", "-qam", "start")
    (proj.work / "a.txt").write_bytes(was)
    run = write(proj, sets("a.txt", 10, b"two\r\n"))
    person(proj.work, "a.txt", 30, b"mine\r\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and (proj.work / "a.txt").read_bytes() == was.replace(b"line 30\r\n", b"mine\r\n"), out


def test_a_file_with_both_line_ends_of_which_the_run_made_one_is_not_guessed_at(proj):  # noqa: F811
    was = LINES.replace(b"line 20\n", b"line 20\r\n")
    proj.git("config", "core.autocrlf", "false")
    proj.put({"a.txt": was})
    proj.git("commit", "-qam", "start")
    run = write(proj, "b = open('a.txt','rb').read(); open('a.txt','wb').write(b.replace(b'\\r\\n', b'\\n').replace(b'\\n', b'\\r\\n').replace(b'line 10', b'two'))")
    person(proj.work, "a.txt", 30, b"mine\r\n")
    refused(proj, run, "a.txt")


def test_two_rounds_go_from_the_lines_of_others(proj):  # noqa: F811
    """Both changed the same file, and the later one its line ends: how it was after the last one counts."""
    proj.git("config", "core.autocrlf", "true")
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    first = write(proj, sets("a.txt", 10, b"two\n"))
    run = write(proj, sets("a.txt", 40, b"four\n") + "; f.write_bytes(f.read_bytes().replace(b'\\n', b'\\r\\n'))", "resume", first, "--review", "off", "again")
    person(proj.work, "a.txt", 25, b"mine\r\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["joined"] == ["a.txt"] and (proj.work / "a.txt").read_bytes() == LINES.replace(b"line 25\n", b"mine\n"), out


def test_a_file_that_somebody_deleted_since_is_in_the_way(proj):  # noqa: F811
    proj.put({"a.txt": LINES, "b.txt": LINES})
    proj.git("add", "b.txt")
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n") + "\n" + sets("b.txt", 10, b"two\n"))
    (proj.work / "a.txt").unlink()
    refused(proj, run, "a.txt")


def test_the_right_to_run_goes_back_and_from_the_index_too(proj):  # noqa: F811
    if os.name == "nt":
        pytest.skip("no such right")
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; import os; os.chmod('a.txt', 0o755)")
    proj.git("commit", "-qam", "all of it")
    person(proj.work, "a.txt", 30, b"mine\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and not os.access(proj.work / "a.txt", os.X_OK) and proj.git("ls-files", "-s", "a.txt").startswith("100644 "), out


def test_a_text_that_a_filter_keeps_out_of_git_is_not_kept_in_it(proj):  # noqa: F811
    """And one whose text was not kept at the right moment is not guessed at."""
    proj.commit({".gitattributes": "conf.yml filter=secret\n"})
    proj.put({"conf.yml": b"in the clear\n", "notes.md": LINES})
    run = write(proj, "open('conf.yml','a').write('more in the clear\\n'); " + sets("notes.md", 10, b"two\n"))
    note = proj.runs / run / "undo.json"
    snap = json.loads(note.read_text("utf-8"))
    assert list(snap["end_texts"]) == ["notes.md"]
    said = proj.git("cat-file", "--batch-check=%(objectname)", "--batch-all-objects").split()
    assert not [x for x in said if "more in the clear" in subprocess.run(["git", "cat-file", "-p", x], cwd=proj.work, capture_output=True, text=True, errors="replace").stdout]
    person(proj.work, "notes.md", 30, b"mine\n")
    snap["end_marks"]["notes.md"] = "sha256 " + "0" * 64
    note.write_text(json.dumps(snap), encoding="utf-8")
    refused(proj, run, "notes.md")


def test_what_was_staged_goes_from_the_index_too(proj):  # noqa: F811
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n"))
    proj.git("add", "a.txt")
    person(proj.work, "a.txt", 30, b"mine\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and proj.git("diff", "--cached", "--name-only") == "", out
    assert (proj.work / "a.txt").read_bytes() == LINES.replace(b"line 30\n", b"mine\n")


def test_it_was_taken_out_by_hand_already(proj):  # noqa: F811
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n") + "; open('new.txt','w').write('n')")
    person(proj.work, "a.txt", 10, b"line 10\n")
    person(proj.work, "a.txt", 30, b"mine\n")
    now = (proj.work / "a.txt").read_bytes()
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"] and not (proj.work / "new.txt").exists() and (proj.work / "a.txt").read_bytes() == now, out


@pytest.mark.skipif(os.name == "nt", reason="no exec bit")
@pytest.mark.parametrize("who", ["run", "person"])
def test_who_made_it_a_program(proj, who):  # noqa: F811
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n") + ("; import os; os.chmod('a.txt', 0o755)" if who == "run" else ""))
    person(proj.work, "a.txt", 30, b"mine\n")
    if who == "person":
        (proj.work / "a.txt").chmod(0o755)
    code, out = undo(proj, run, "--apply")
    assert code == 0 and bool((proj.work / "a.txt").stat().st_mode & 0o100) is (who == "person"), out


def test_git_cleaned_up_in_between(proj):  # noqa: F811
    """What a run left in a file that git does not track is kept from `git gc` like the copy from its start."""
    proj.put({"notes.txt": LINES})
    run = write(proj, sets("notes.txt", 5, b"by the run\n"))
    proj.git("gc", "-q", "--prune=now")
    person(proj.work, "notes.txt", 40, b"mine\n")
    code, out = undo(proj, run, "--apply")
    assert code == 0 and out["applied"], out
    rows = LINES.splitlines(True)
    assert (proj.work / "notes.txt").read_bytes() == b"".join([*rows[:40], b"mine\n", *rows[41:]])


def test_a_picture_is_not_guessed_at(proj):  # noqa: F811
    proj.put({"p.bin": bytes(range(256)) * 9})
    proj.git("add", "p.bin"), proj.git("commit", "-qm", "start")
    run = write(proj, "d = open('p.bin','rb').read(); open('p.bin','wb').write(b'x' + d)")
    (proj.work / "p.bin").write_bytes((proj.work / "p.bin").read_bytes() + b"y")
    refused(proj, run, "p.bin")


def test_a_file_with_a_program_of_its_own_is_not_guessed_at(proj):  # noqa: F811
    proj.put({"a.txt": LINES, ".gitattributes": b"a.txt merge=ours\n"})
    proj.git("add", ".gitattributes", "a.txt"), proj.git("commit", "-qm", "start")
    run = write(proj, sets("a.txt", 10, b"two\n"))
    person(proj.work, "a.txt", 30, b"mine\n")
    refused(proj, run, "a.txt")


def test_the_page_says_what_stays_and_undoes_it(proj):  # noqa: F811
    proj.put({"a.txt": LINES})
    proj.git("commit", "-qam", "start")
    run = write(proj, sets("a.txt", 10, b"two\n"))
    write(proj, sets("a.txt", 30, b"three\n"))
    look = ui.undo_preview(Paths(proj.hub), run)
    assert look["restore"] == ["a.txt"] and "a.txt" in look["joined_note"]


# ---- what the chat page brought in from the copies of several jobs ----

class Jobs(Copy):
    """More jobs in the same project, each in a copy of its own."""

    def next(self, job):
        n = len(list((self.work / ".ccx/worktrees").iterdir())) + 1
        other = object.__new__(Jobs)
        other.p, other.work, other.copy = self.p, self.work, self.work / f".ccx/worktrees/r{n}"
        other.runs = [{"run_id": "no-run"}] * n            # names of its own among the records
        git(self.work, "worktree", "add", "-q", "--detach", str(other.copy))
        other.round(job)
        return other

    def all_out(self):
        return filemoves.move_taken(self.p, self.runs[-1], False, (filemoves.in_project(self.p, self.runs) or [])[1:])


def edits(i, to, name="a.txt"):
    return lambda copy: person(copy, name, i, to)


def test_the_page_takes_the_middle_one_out_and_in_again(tmp_path):
    a = Jobs(tmp_path, edits(3, b"one\n"))
    b, c = a.next(lambda d: (edits(10, b"two\n")(d), (d / "b.txt").write_text("b"))), a.next(edits(20, b"three\n"))
    assert [x.take() for x in (a, b, c)] == [1, 2, 1]
    person(a.work, "a.txt", 28, b"mine\n")
    all_in = a.files()
    assert b.move(False) == 2
    assert a.files() == {"a.txt": all_in["a.txt"].replace(b"two\n", b"line 10\n")}
    assert filemoves.taken(b.p, b.runs[-1])["joined"] == ["a.txt"]
    assert b.move(True) == 2 and a.files() == all_in
    person(a.work, "a.txt", 11, b"right below\n")
    now = a.files()
    with pytest.raises(swap.Cannot, match="a.txt"):
        b.move(False)
    assert a.files() == now and filemoves.taken(b.p, b.runs[-1])["in"] and "to" not in filemoves.taken(b.p, b.runs[-1])
    assert c.move(False) == 1 and a.files() == {**now, "a.txt": now["a.txt"].replace(b"three\n", b"line 20\n")}


@pytest.mark.parametrize("person_too", [False, True])
def test_accepted_changed_and_accepted_once_more(tmp_path, person_too):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    before = x.files()
    x.take()
    x.round(lambda d: (edits(3, b"one and more\n")(d), edits(12, b"two\n")(d), (d / "b.txt").unlink(), (d / "c.txt").write_text("c")))
    x.take()
    if person_too:
        person(x.work, "a.txt", 25, b"mine\n")
    both, theirs = x.files(), (lambda f: {**f, "a.txt": f["a.txt"].replace(b"line 25\n", b"mine\n")}) if person_too else dict
    assert x.all_out() == 3 and x.files() == theirs(before)
    assert [filemoves.taken(x.p, r)["in"] for r in x.runs] == [False, False]
    assert x.move(True) == 3 and x.files() == both
    assert [filemoves.taken(x.p, r)["in"] for r in x.runs] == [True, True]
    person(x.work, "a.txt", 4, b"right below\n")
    now = x.files()
    with pytest.raises(swap.Cannot, match="a.txt"):
        x.all_out()
    assert x.files() == now and [filemoves.taken(x.p, r)["in"] for r in x.runs] == [True, True]


@pytest.mark.parametrize("at", [1, 2, 3])
@pytest.mark.parametrize("then", ["out", "in"])
def test_a_kill_while_both_go_can_be_finished_or_turned_round(tmp_path, at, then, monkeypatch):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    before = x.files()
    x.take()
    x.round(lambda d: (edits(12, b"two\n")(d), (d / "c.txt").write_text("c")))
    x.take()
    person(x.work, "a.txt", 25, b"mine\n")
    both = x.files()
    code = ("import os, sys; sys.path[:0] = [{root!r}]\nfrom ccx import filemoves, swap\nfrom ccx.config import Paths\nfrom pathlib import Path\n"
            "n, place, remove = [], swap.place, swap.remove\n"
            "def dies(f):\n    def g(*a):\n        n.append(1)\n        if len(n) == {at}: os._exit(9)\n        return f(*a)\n    return g\n"
            "swap.place, swap.remove = dies(place), dies(remove)\np = Paths(Path({hub!r}))\nruns = {runs!r}\n"
            "filemoves.move_taken(p, runs[-1], False, filemoves.in_project(p, runs)[1:])\n")
    r = subprocess.run([sys.executable, "-c", code.format(root=str(Path(filemoves.__file__).parents[1]), at=at, hub=str(x.p.hub), runs=x.runs)], capture_output=True, text=True)
    assert r.returncode == 9, r.stderr
    assert filemoves.taken(x.p, x.runs[-1])["to"] is False
    assert x.move(then == "in") == 3
    assert x.files() == (both if then == "in" else {**before, "a.txt": before["a.txt"].replace(b"line 25\n", b"mine\n")})
    assert [filemoves.taken(x.p, r)["in"] for r in x.runs] == [then == "in"] * 2


@pytest.mark.parametrize("only_ends", [False, True])
def test_the_page_gives_the_line_ends_back_too(tmp_path, only_ends):
    def job(d):
        (d / "a.txt").write_bytes((d / "a.txt").read_bytes().replace(b"\n", b"\r\n"))
        if not only_ends:
            person(d, "a.txt", 10, b"two\r\n")
    x = Jobs(tmp_path, job)
    before = x.files()
    x.take()
    person(x.work, "a.txt", 25, b"mine\r\n")
    assert filemoves.also_changed(x.p, x.runs[-1], []) == ["a.txt"]
    assert x.move(False) == 1 and x.files() == {**before, "a.txt": before["a.txt"].replace(b"line 25\n", b"mine\n")}
    assert not (x.p.runs / x.runs[-1]["run_id"] / filemoves.MOVING).exists()


def test_the_page_does_not_guess_at_both_line_ends(tmp_path):
    def job(d):
        (d / "a.txt").write_bytes((d / "a.txt").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    x = Jobs(tmp_path, job, lambda d: person(d, "a.txt", 5, b"line 5\r\n"))
    x.take()
    person(x.work, "a.txt", 25, b"mine\r\n")
    now = x.files()
    with pytest.raises(swap.Cannot, match="a.txt"):
        x.move(False)
    assert x.files() == now


def killed(monkeypatch, do):
    """It dies when the files are in place and that is to be written down."""
    real = filemoves.atomic_json

    def note(f, what, **more):
        if f.name == filemoves.TAKEN and "to" not in what:
            raise KeyboardInterrupt
        real(f, what, **more)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(filemoves, "atomic_json", note)
        do()


def test_a_second_round_that_was_cut_off_on_its_way_in_does_not_go_out_alone(tmp_path, monkeypatch):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    before = x.files()
    x.take()
    person(x.work, "a.txt", 4, b"right below\n")
    x.round(lambda d: (edits(12, b"two\n")(d), (d / "b.txt").unlink(), (d / "c.txt").write_text("c")))
    killed(monkeypatch, x.take)
    (x.work / "c.txt").unlink()                            # as if it had not come so far
    now, note = x.files(), filemoves.taken(x.p, x.runs[-1])
    with pytest.raises(swap.Cannot, match="cut off"):
        filemoves.move_taken(x.p, x.runs[-1], False, filemoves.in_project(x.p, x.runs[:-1]))
    assert x.files() == now and filemoves.taken(x.p, x.runs[-1]) == note
    git(x.work, "worktree", "remove", "--force", str(x.copy))           # what it takes to finish is with the run
    x.take()
    person(x.work, "a.txt", 4, b"line 4\n")
    assert x.all_out() == 3 and x.files() == before


@pytest.mark.parametrize("saved", ["a.txt", "b.txt", "c.txt", "gone.txt"])       # by others too, the first round's, both rounds', deleted
@pytest.mark.parametrize("which", ["without", "with"])
def test_what_it_says_of_a_file_saved_since_is_enough_to_go_on(tmp_path, monkeypatch, saved, which):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b"), (d / "c.txt").write_text("c"), (d / "gone.txt").unlink()),
             lambda d: (d / "gone.txt").write_text("gone"))
    x.take()
    x.round(lambda d: (edits(12, b"two\n")(d), (d / "c.txt").write_text("c2")))
    x.take()
    person(x.work, "a.txt", 25, b"mine\n")
    both = x.files()
    assert x.all_out() == 4
    killed(monkeypatch, lambda: x.move(True))
    (x.work / saved).write_text("saved")
    now, note = x.files(), filemoves.taken(x.p, x.runs[-1])
    with pytest.raises(swap.Cannot, match="saved since it was cut off: " + saved) as said:
        x.take()
    assert x.files() == now and filemoves.taken(x.p, x.runs[-1]) == note
    without, there = re.search(r"without the job \([^)]*\): (.*); with it \([^)]*\): (.*)$", str(said.value)).groups()
    at = without if which == "without" else there
    if at == filemoves.NO_FILE:
        (x.work / saved).unlink()
    else:
        (x.work / saved).write_bytes(Path(at).read_bytes())
    x.take()
    assert x.files() == both and [filemoves.taken(x.p, r)["in"] for r in x.runs] == [True, True]


def test_a_record_of_before_that_left_a_file_out_can_be_undone(tmp_path, monkeypatch):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    x.take()
    x.round(edits(12, b"two\n"))
    x.take()
    x.all_out()
    killed(monkeypatch, lambda: x.move(True))
    at = x.p.runs / x.runs[-1]["run_id"] / filemoves.TAKEN                 # as ccx wrote it before: b.txt was the person's
    note = json.loads(at.read_text(encoding="utf-8"))
    at.write_text(json.dumps({**note, "left": ["b.txt"], "moves": [m for m in note["moves"] if m[0] != "b.txt"]}), encoding="utf-8")
    (x.work / "b.txt").write_text("mine")
    now = x.files()
    with pytest.raises(swap.Cannot, match="undo the job first.*b.txt"):
        x.take()
    assert x.files() == now
    x.move(False)
    assert (x.files()["b.txt"], x.files()["a.txt"]) == (b"mine", (x.copy / "a.txt").read_bytes().replace(b"one\n", b"line 3\n").replace(b"two\n", b"line 12\n"))


def test_turned_round_with_something_saved_it_stays_where_it_was_going(tmp_path, monkeypatch):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    x.take()
    person(x.work, "a.txt", 25, b"mine\n")
    killed(monkeypatch, lambda: x.move(False))
    assert filemoves.also_changed(x.p, x.runs[-1], []) == ["a.txt"]
    person(x.work, "a.txt", 28, b"mine\n")                # so that nothing of others' is moved with it any more
    now = x.files()
    with pytest.raises(swap.Cannot, match="saved since.*: a.txt"):      # in comes all of it or nothing
        x.move(True)
    assert x.files() == now
    x.move(False)
    said = filemoves.taken(x.p, x.runs[-1])
    assert (said["in"], said["left"], (x.work / "b.txt").exists()) == (False, ["a.txt"], False)


def test_what_stayed_is_still_known_after_a_second_kill(tmp_path, monkeypatch):
    x = Jobs(tmp_path, lambda d: (edits(3, b"one\n")(d), (d / "b.txt").write_text("b")))
    x.take()
    person(x.work, "a.txt", 25, b"mine\n")
    for i in range(2):
        killed(monkeypatch, lambda: x.move(False))
        person(x.work, "a.txt", 28, b"mine\n")
    x.move(False)
    said = filemoves.taken(x.p, x.runs[-1])
    assert (said["in"], said["left"], said.get("joined")) == (False, ["a.txt"], None) and not (x.work / "b.txt").exists()


def test_the_page_does_not_guess_either_where_the_project_merges_in_its_own_way(tmp_path):
    x = Jobs(tmp_path, edits(3, b"one\n"))
    x.take()
    (x.work / ".git/info").mkdir(exist_ok=True)
    (x.work / ".git/info/attributes").write_text("a.txt -merge\n", encoding="utf-8")
    person(x.work, "a.txt", 25, b"mine\n")
    now = x.files()
    for ask in (lambda: filemoves.also_changed(x.p, x.runs[-1], []), lambda: x.move(False)):
        with pytest.raises(swap.Cannot, match="a.txt"):
            ask()
    assert x.files() == now


def test_git_merged_the_first_round(tmp_path):
    x = Jobs(tmp_path, edits(3, b"one\n"))
    x.take()
    (x.p.runs / x.runs[0]["run_id"] / "merge.json").write_text("{}", encoding="utf-8")
    (x.p.runs / x.runs[0]["run_id"] / "taken.json").unlink()
    x.round(edits(12, b"two\n"))
    assert filemoves.in_project(x.p, x.runs) is None


# ---- the merge itself ----

@pytest.mark.parametrize("left, now, before, want", [
    (b"a\nB\nc\nd\n", b"a\nB\nc\nD\n", b"a\nb\nc\nd\n", b"a\nb\nc\nD\n"),
    (b"a\nB\nc\n", b"a\nB\nC\n", b"a\nb\nc\n", None),
    (b"a\nb\n", b"a\nb\nmine\n", b"a\n", None),                                          # both at the end
    (b"a\nB\nc\nd", b"a\nB\nc\nD", b"a\nb\nc\nd", b"a\nb\nc\nD"),                        # no line end at the end
    (b"a\r\nB\r\nc\r\nd\r\n", b"a\r\nB\r\nc\r\nD\r\n", b"a\nb\nc\nd\n", b"a\nb\nc\nD\n"),    # it gave all of them other ends
    (b"a\nB\nc\nd\n", b"a\r\nB\r\nc\r\nD\r\n", b"a\nb\nc\nd\n", b"a\r\nb\r\nc\r\nD\r\n"),    # somebody else did
    (b"a\nB\nc\nd\n", b"a\nB\nc\nD\r\n", b"a\r\nb\r\nc\r\nd\r\n", None),                     # both did, not the same
    (b"a\r\nB\r\nc\r\nd\r\n", b"a\r\nB\r\nc\r\nD\r\n", b"a\nb\nc\r\nd\n", None),                 # it gave all of them one, that had both
    (b"a\r\nb\r\nc\r\nd\r\n", b"a\r\nb\r\nc\r\nD\r\n", b"a\nb\nc\r\nd\n", None),                 # and did nothing else
    (b"a\nB\nc\r\nd\n", b"a\r\nB\r\nc\r\nD\r\n", b"a\nb\nc\r\nd\n", None),                   # somebody else did
    (b"a\r\nB\r\nc\nd\r\n", b"a\r\nB\r\nD\r\n", b"a\nb\nc\nd\n", None),                        # it gave most of them other ends
    (b"a\r\nB\nc\nd\n", b"a\r\nB\nc\nD\n", b"a\r\nb\nc\nd\n", b"a\r\nb\nc\nD\n"),
    (b"a\nB\n", b"a\nb\n", b"a\nb\n", b"a\nb\n"),                                        # out already
    (b"a\0B\n", b"a\0B\nc\n", b"a\0b\n", None)])
def test_the_join(left, now, before, want):
    assert without.join(left, now, before) == want


def test_nobody_knows_who_gave_the_lines_other_ends():
    left, now, before = b"a\nB\nc\nd\n", b"a\r\nB\r\nc\r\nD\r\n", b"a\nb\nc\nd\n"
    assert without.join(left, now, before, None) is None
    assert without.join(left, now, before, len(left)) == b"a\r\nb\r\nc\r\nD\r\n"
    assert without.join(left, now, before, len(left) + 4) == b"a\nb\nc\nD\n"
