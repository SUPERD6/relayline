"""#1034: the page's undo preview must not decode names from `workspace.undo` a second time.

`undo` returns real names (git `-z` output). `_unquote` would strip the quotes of a real name that starts and ends
with a double quote (a legal file name on Linux and macOS, not on Windows). So the fake `undo` / `judge` here hand
over such names directly: nothing touches the file system, so the tests run the same on every system."""
import json

import pytest

from ccx import ui, workspace
from ccx.config import Paths

QUOTED = '"x"'


@pytest.fixture
def preview(tmp_path, monkeypatch):
    p = Paths(tmp_path / "hub")
    (p.runs / "r1").mkdir(parents=True)
    (p.runs / "r1" / "run.json").write_text(json.dumps({"run_id": "r1", "state": "done", "mode": "write"}),
                                            encoding="utf-8")

    def setup(restore, move_aside, changed):
        monkeypatch.setattr(workspace, "undo", lambda *a, **k: {"restore": restore, "move_aside": move_aside})
        monkeypatch.setattr(ui, "judge", lambda *a, **k: {"changed": [{"path": c, "status": "M"} for c in changed]})
        return p
    return setup


def test_real_name_with_quotes_is_shown_as_it_is(preview):
    p = preview([QUOTED], [], [QUOTED])
    out = ui.undo_preview(p, "r1")
    assert out["restore"] == [QUOTED]


def test_real_quoted_name_is_not_taken_for_the_unquoted_one(preview):
    """`"x"` was put back by undo, the run only changed `x`: the page must say so instead of passing the check."""
    p = preview([QUOTED], [], ["x"])
    with pytest.raises(LookupError, match="did not leave changed") as e:
        ui.undo_preview(p, "r1")
    assert QUOTED in str(e.value)


def test_move_aside_keeps_real_name(preview):
    p = preview([], [QUOTED], [QUOTED])
    assert ui.undo_preview(p, "r1")["move_aside"] == [QUOTED]
