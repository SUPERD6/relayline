"""#1670: text given where a file belongs (`ccx run --brief "do it"`: argparse takes --brief for --brief-file) ends in one
sentence that says what to write instead, not in a traceback. No agent is started."""
import json
import os

import pytest

from ccx import cli

LONG = "fix the parser and run the tests. " * 60


@pytest.fixture(autouse=True)
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize("argv", [["run", "--to", "codex", "--brief"], ["way", "--brief"],
                                  ["run", "--to", "codex", "--user-task-file"]], ids=["run", "way", "the person's words"])
@pytest.mark.parametrize("text", ["fix the parser", LONG, "first line\nsecond line?"], ids=["short", "long", "two lines"])
def test_text_where_a_file_belongs_is_said_in_one_sentence(capsys, argv, text):
    extra = ["the task"] if argv[-1] == "--user-task-file" else []
    assert cli.main([*argv, text, *extra]) == 3
    out = json.loads(capsys.readouterr().out)["error"]
    assert "cannot read a file named" in out and 'ccx run --to codex "the task"' in out
    assert "\n" not in out and len(out) < 300 and "fix the parser and run the tests. " * 3 not in out


def test_a_grant_that_binds_the_file_says_the_same():
    from ccx import grant_dispatch
    from ccx.config import paths
    with pytest.raises(ValueError, match="cannot read a file named") as e:
        grant_dispatch.operation(paths(), cli.parse(["run", "--to", "codex", "--grant", "g1", "--brief", LONG]))
    assert len(str(e.value)) < 300


def test_a_folder_is_not_a_file(tmp_path, capsys):
    assert cli.main(["run", "--to", "codex", "--brief-file", str(tmp_path)]) == 3
    assert json.loads(capsys.readouterr().out)["error"]


def test_the_short_form_still_takes_a_file(tmp_path):
    from ccx.commands.common import _brief
    f = tmp_path / "task.md"
    f.write_text("do it\n", encoding="utf-8")
    a = cli.parse(["run", "--to", "codex", "--brief", os.fspath(f)])
    assert _brief(a) == "do it\n"
