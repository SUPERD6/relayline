"""#1670: text given where a file belongs (`ccx run --brief "do it"`: argparse takes --brief for --brief-file) ends in one
sentence that says what to write instead, not in a traceback. No agent is started."""
import json
import os
from pathlib import Path

import pytest

from ccx import cli

LONG = "fix the parser and run the tests. " * 60


@pytest.fixture(autouse=True)
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".ccx").mkdir()
    (tmp_path / ".ccx" / "context.md").write_text("", encoding="utf-8")
    run = tmp_path / "hub" / "ccx" / "runs" / "r1"
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"run_id": "r1", "to": "codex", "cwd": str(tmp_path), "ok": True}), encoding="utf-8")


WITHOUT = "write it in quotes without "


@pytest.mark.parametrize("argv, option, has_text", [
    (["run", "--to", "codex", "--brief"], "--brief-file", True), (["way", "--brief"], "--brief-file", True),
    (["run", "--to", "codex", "--bg", "--brief"], "--brief-file", True),
    (["resume", "r1", "--bg", "--brief"], "--brief-file", True),
    (["discuss", "--question"], "--question-file", True), (["discuss", "a question", "--context"], "--context-file", False),
    (["run", "--to", "codex", "the task", "--user-task-file"], "--user-task-file", False),
    (["run", "--to", "codex", "--bg", "the task", "--user-task-file"], "--user-task-file", False),
    (["resume", "r1", "--bg", "more", "--user-task-file"], "--user-task-file", False),
    (["q", "add", "--plan"], "--plan", False), (["batch"], "ccx batch", False),
    (["inbox", "a note", "--file"], "--file", False)], ids=lambda v: " ".join(v) if isinstance(v, list) else "")
@pytest.mark.parametrize("text", ["fix the parser", LONG, "first line\nsecond line?"], ids=["short", "long", "two lines"])
def test_text_where_a_file_belongs_is_said_in_one_sentence(capsys, argv, option, has_text, text):
    assert cli.main([*argv, text]) == 3
    out = json.loads(capsys.readouterr().out)["error"]
    assert "cannot read a file named" in out and f"{option} takes the path of a file" in out
    assert (WITHOUT + option in out) is has_text
    assert "\n" not in out and len(out) < 300 and "fix the parser and run the tests. " * 3 not in out


@pytest.mark.parametrize("text", ["make it blue", LONG])
def test_the_persons_words_given_as_text_are_missed_aloud(tmp_path, capsys, text):
    """The run goes on without them, as documented; it said nothing."""
    from ccx import user_words
    from ccx.delegate import Request
    req = Request(to="codex", brief="x", user_words_file=str(tmp_path / text))
    assert user_words.capture(req, {}, None, tmp_path, None)[0] == ""
    err = capsys.readouterr().err
    assert "goes on without the person's own words" in err and len(err) < 500


@pytest.mark.parametrize("how", [[], ["--autonomy", "L1", "--force", "--mode", "read"]], ids=["plain", "with a level"])
@pytest.mark.parametrize("name, said", [("make it blue", True), ("words.txt", False)])
def test_a_run_in_the_background_says_it_before_it_detaches(tmp_path, capsys, monkeypatch, name, said, how):
    """The detached run tells only its log."""
    from ccx.commands import delegation
    (tmp_path / "words.txt").write_text("make it blue", encoding="utf-8")
    monkeypatch.setenv("CCX_CODEX_BIN", str(Path(__file__).parent / "fakes" / "fake_codex.py"))      # CI has no codex
    monkeypatch.setattr(delegation, "_bg_maybe_wait", lambda *a, **kw: print("detached") or 0)
    assert cli.main(["run", "--to", "codex", "--bg", "the task", *how, "--user-words-file", name]) == 0
    got = capsys.readouterr()
    assert "detached" in got.out and got.err.count("goes on without the person's own words") == said


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes")
def test_a_pipe_is_left_for_the_detached_run(tmp_path, capsys):
    from ccx import user_words
    os.mkfifo(tmp_path / "words")
    user_words.look(str(tmp_path / "words"))         # would wait for a writer for ever
    assert capsys.readouterr().err == ""


def test_a_grant_that_binds_the_file_says_the_same():
    from ccx import grant_dispatch
    from ccx.config import paths
    with pytest.raises(ValueError, match="cannot read a file named") as e:
        grant_dispatch.operation(paths(), cli.parse(["run", "--to", "codex", "--grant", "g1", "--brief", LONG]))
    assert len(str(e.value)) < 300


@pytest.mark.parametrize("windows", [False, True])
def test_a_folder_is_not_a_file(tmp_path, capsys, monkeypatch, windows):
    if windows:                                 # there, reading a folder is "permission denied"
        def read_text(self, *a, **k):
            raise PermissionError(13, "Permission denied", str(self))
        monkeypatch.setattr("ccx.commands.common.Path.read_text", read_text)
        from ccx.commands.common import read_user_text
        with pytest.raises(ValueError, match="it is a folder"):
            read_user_text(tmp_path)
        with pytest.raises(PermissionError):    # a file that is there keeps its own words
            read_user_text(tmp_path / "locked.md")
        return
    assert cli.main(["run", "--to", "codex", "--brief-file", str(tmp_path)]) == 3
    assert "it is a folder" in json.loads(capsys.readouterr().out)["error"]


def test_the_short_form_still_takes_a_file(tmp_path):
    from ccx.commands.common import _brief
    f = tmp_path / "task.md"
    f.write_text("do it\n", encoding="utf-8")
    a = cli.parse(["run", "--to", "codex", "--brief", os.fspath(f)])
    assert _brief(a) == "do it\n"
