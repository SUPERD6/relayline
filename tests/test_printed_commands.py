"""Names and text from outside ccx inside the commands ccx prints for a person to copy: an ordinary value stays as it
was; a value a shell would read as more than one word, or as something other than itself, is quoted, shown with a
placeholder, or left to another command. The argv a page button runs is not changed."""
import json
import shlex
import subprocess
import time
from types import SimpleNamespace

import pytest

from ccx import autonomy, board, ledger, pagebuttons, workbench_actions
from ccx.commands import workqueue
from ccx.config import Paths
from ccx.workspace import mark_run_end, undo, undo_snapshot
from test_adapters import AdapterEnv

CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "c1"}
CURLY = (chr(0x201C), chr(0x201D), chr(0x201E))
SINGLE = tuple(map(chr, (0x2018, 0x2019, 0x201A, 0x201B)))


# ---------------------------------------------------------------- the board's thread name
def _pointer(thread):
    """What a long board message says about where to read the rest."""
    line = board.line({"id": 7, "from": "claude", "to": "codex", "thread": thread, "text": "word " * 300}, whole=False)
    return line[line.rindex(" chars; ") + len(" chars; "):-1]


@pytest.mark.parametrize("thread", ["t7", "fn", "run:r-1.2_3", "看板"])
def test_an_ordinary_thread_name_is_in_the_command_as_before(thread):
    assert _pointer(thread) == f"`ccx board --thread {thread}`"


def test_a_thread_name_with_spaces_stays_one_argument():
    assert _pointer("my thread #2") == '`ccx board --thread "my thread #2"`'


@pytest.mark.parametrize("thread", ["a;b", "a'b", 'a"b', "a(b)", "a$b", "a&b", "a b;", "-x", "?"])
def test_another_thread_name_is_not_written_into_a_command(thread):
    assert _pointer(thread) == ".ccx/board.jsonl id 7"


class TestSay(AdapterEnv):
    def next_step(self, thread):
        return self.j("say", "--to", "codex", "--thread", thread, "hello", env=CLAUDE)

    def test_say_names_an_ordinary_thread(self):
        self.assertIn("`ccx board --thread fn`", self.next_step("fn")["next"])

    def test_say_leaves_a_placeholder_for_another_name(self):
        out = self.next_step("a;b")
        self.assertIn("`ccx board --thread <thread>`", out["next"])
        self.assertIn("posted.thread", out["next"])
        self.assertNotIn("a;b", out["next"])
        self.assertEqual(out["posted"]["thread"], "a;b")                  # the record keeps the name

    def printed_next(self, thread):
        """The `next` line exactly as the terminal shows it: the JSON text, not decoded."""
        r = self.ccx("say", "--to", "codex", "--thread", thread, "hello", env=CLAUDE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return next(x for x in r.stdout.splitlines() if x.lstrip().startswith('"next":'))

    def test_the_terminal_shows_a_command_that_can_be_copied(self):
        self.assertIn("`ccx board --thread=#1`", self.printed_next("#1"))
        self.assertIn("`ccx board --thread a#2`", self.printed_next("a#2"))
        line = self.printed_next("my thread")
        self.assertIn("`ccx board --thread <thread>` (the name is `posted.thread`)", line)
        self.assertNotIn(chr(92), line)
        self.assertIn("hello", self.ccx("board", "--thread=#1", env=CLAUDE).stdout)


# ---------------------------------------------------------------- the page's copied commands
def _copied(*argv):
    button = pagebuttons._btn("b_see", ["ccx", *argv])
    assert button["argv"] == ["ccx", *argv]                               # what a button runs is as given
    return button["cmd"]


def test_ordinary_arguments_are_copied_as_before():
    assert _copied("verify", "r1", "--ok", "1") == "ccx verify r1 --ok 1"
    assert _copied("resume", "r1", "nothing was changed: make the change") == \
        'ccx resume r1 "nothing was changed: make the change"'
    assert _copied("run", "--cwd", "C:/Users/RUNNER~1/a#b", "80% done") == \
        'ccx run --cwd C:/Users/RUNNER~1/a#b "80% done"'
    assert _copied("run", 'say "x"') == "ccx run \"say 'x'\""


@pytest.mark.parametrize("value", ["a(b)", "a{b}", "a,b", "it's", "[a]", "a*", "a?", "@a", "#1", "~a"])
def test_a_value_a_shell_would_not_keep_whole_is_quoted(value):
    assert _copied("run", value) == f'ccx run "{value}"'


@pytest.mark.parametrize("quote", SINGLE)
def test_a_value_with_another_single_quotation_mark_is_quoted(quote):
    for value in (f"it{quote}s", f"{quote}a{quote}"):
        assert _copied("run", value) == f'ccx run "{value}"'


@pytest.mark.parametrize("value", ["C:" + chr(92) + "a" + chr(92) + "b", "=a", "-a.b"])
def test_a_path_with_backslashes_and_a_leading_sign_are_quoted(value):
    assert _copied("run", value) == f'ccx run "{value}"'


@pytest.mark.parametrize("c", "&|<>^")
def test_a_few_more_have_a_look_alike_in_a_value_without_a_space(c):
    assert _copied("run", f"a{c}b") == f"ccx run a{chr(ord(c) + 0xFEE0)}b"
    assert _copied("run", f"a {c} b") == f'ccx run "a {c} b"'


@pytest.mark.parametrize("name", ["a&b", "a$b", "a b;c"])
def test_a_folder_is_never_written_as_another_one(name):
    assert _copied("q", "--cwd", f"/w/{name}", "run") == "ccx q --cwd FOLDER run"
    entry = SimpleNamespace(row={"message_id": "m1"}, root=f"/w/{name}")
    assert workbench_actions._command(entry, "reply", "") == "ccx reply m1 --cwd FOLDER"


def test_free_text_in_a_copied_command_has_no_character_a_shell_acts_on_inside_quotes():
    text = "one `two` $three four! %five% " + "".join(CURLY) + "\nsix\r\n\tseven \\"
    cmd = _copied("resume", "r1", text)
    want = ("one 'two' " + chr(0xFF04) + "three four" + chr(0xFF01) + " " + chr(0xFF05) + "five" + chr(0xFF05)
            + " ''' six   seven \\")
    assert not any(c in cmd for c in ("`", "$", "!", "%", "\n", "\r", "\t", *CURLY))
    assert shlex.split(cmd) == ["ccx", "resume", "r1", want]


def test_ordinary_changed_files_are_in_the_diff_command_as_before():
    rec = {"run_id": "r1", "cwd": ".", "result": {"files_changed": ["ccx/ui.py", "my file.txt"]}}
    assert pagebuttons._diff_cmd(rec) == 'git -C . diff -- ccx/ui.py "my file.txt"'


@pytest.mark.parametrize("name", ["a$b.py", "a`b.py", 'a"b.py', "a!b.py", "%a%.py", "a\nb.py", "a&b.py",
                                  "a" + CURLY[1] + "b.py"])
def test_a_name_that_cannot_be_written_as_it_is_leaves_the_whole_record_command(name):
    files = {"run_id": "r1", "cwd": ".", "result": {"files_changed": ["ok.py", name]}}
    folder = {"run_id": "r1", "cwd": name, "result": {"files_changed": ["ok.py"]}}
    assert pagebuttons._diff_cmd(files) == pagebuttons._diff_cmd(folder) == "ccx show r1 --full"


def test_a_folder_with_two_backslashes_or_two_percent_signs_across_names_leaves_the_whole_record_command():
    share = {"run_id": "r1", "cwd": chr(92) * 2 + "host" + chr(92) + "x", "result": {"files_changed": ["ok.py"]}}
    both = {"run_id": "r1", "cwd": "a%", "result": {"files_changed": ["b%.py"]}}
    one = {"run_id": "r1", "cwd": ".", "result": {"files_changed": ["b%.py"]}}
    assert pagebuttons._diff_cmd(share) == pagebuttons._diff_cmd(both) == "ccx show r1 --full"
    assert pagebuttons._diff_cmd(one) == "git -C . diff -- b%.py"


# ---------------------------------------------------------------- `ccx undo --piece`
def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _moved_folder(repo, p, piece):
    """A finished run with one piece, whose file's folder is now a file: `undo` asks to move it and run again."""
    rid = "r1"
    (repo / "d").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "d" / "x.txt").write_text("orig\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    run_dir = p.runs / rid
    run_dir.mkdir(parents=True)
    (run_dir / "undo.json").write_text(json.dumps(undo_snapshot(repo)), encoding="utf-8")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    (repo / "d").write_text("a file now\n", encoding="utf-8")
    mark_run_end(run_dir, repo)
    ledger.write_record(run_dir, {"run_id": rid, "to": "codex", "attempts": [], "ts": time.time(), "state": "finished",
                                  "result": {"status": "done", "files_changed": []},
                                  "pieces": [{"id": piece, "paths": ["d/x.txt"]}]})
    return rid


def _refused(tmp_path, piece):
    p = Paths(hub=tmp_path / "hub")
    return undo(p, _moved_folder(tmp_path / "repo", p, piece), apply=True, piece=piece)["refused"]


@pytest.mark.parametrize("piece,option", [("one", "--piece one"), ("#1", "--piece=#1"), ("p#2", "--piece p#2")])
def test_undo_piece_prints_a_command_that_keeps_the_piece_whole(tmp_path, piece, option):
    assert f"`ccx undo r1 --apply {option}` again" in _refused(tmp_path, piece)


@pytest.mark.parametrize("piece", ["a;b", "fix the docs"])
def test_undo_piece_leaves_a_placeholder_for_another_id(tmp_path, piece):
    words = _refused(tmp_path, piece)
    assert "`ccx undo r1 --apply --piece <id>` again" in words
    assert "the value you gave --piece" in words and piece not in words


class TestUndoPiece(AdapterEnv):
    def test_the_command_the_terminal_shows_can_be_run_again(self):
        _moved_folder(self.work / "moved", Paths(hub=self.hub), "#1")
        shown = self.ccx("undo", "r1", "--apply", "--piece", "#1").stdout         # the JSON text, not decoded
        self.assertIn("`ccx undo r1 --apply --piece=#1` again", shown)
        self.assertIn("`ccx undo r1 --apply --piece=#1` again", self.ccx("undo", "r1", "--apply", "--piece=#1").stdout)


# ---------------------------------------------------------------- the queue's unfinished pieces
def _unfinished(branch, why="failed"):
    return workqueue._unfinished_next({"why": why, "worktree": "/w/x", "branch": branch, "run": "r1"})


def test_an_ordinary_branch_reads_as_before():
    assert _unfinished("ccx/r1").startswith("unfinished: its work is on branch ccx/r1 (worktree /w/x); look with ")


@pytest.mark.parametrize("why", ["failed", workqueue.PARTIAL])
def test_another_branch_name_is_masked_beside_the_commands(why):
    words = _unfinished("ccx/a;b", why)
    assert "a;b" not in words
    assert "its work is on branch ccx/a?b (other characters show as ?, the worktree has the exact name)" in words


def test_an_option_of_a_command_shown_inside_json():
    from ccx import printed
    assert [printed.option("--x", v) for v in ("t7", "#1", "a#2", "a:b")] == ["--x t7", "--x=#1", "--x a#2", "--x a:b"]
    assert [printed.option("--x", v) for v in ("", "-a", "a b", "a;b", 'a"b', "a" + SINGLE[0])] == [None] * 6


# ---------------------------------------------------------------- the one set of rules
def test_branch_rules_are_those_of_the_merge_notes():
    from ccx import printed
    for name in ("main", "ccx/a.b_c-d", "-x", "", "a b", "a;b", "a:b", "看板", "a$b", "'", "#1"):
        assert printed.plain_name(name) == autonomy.plain_name(name), name
        assert printed.shown(name) == autonomy.shown(name), name


def test_a_word_of_a_command():
    from ccx import printed
    assert [printed.word(x) for x in ("t7", "run:r1", "看板", "a b", "#1")] == ["t7", "run:r1", "看板", '"a b"', '"#1"']
    assert [printed.word(x) for x in ("", "-x", "-a b", "a;b", "a$b", "a\nb", "a" + CURLY[0])] == [None] * 7
