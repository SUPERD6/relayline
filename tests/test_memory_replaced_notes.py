"""#2089: a note that was replaced is handed to nobody, and an earlier wish can come back."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccx import memory, project  # noqa: E402


@pytest.fixture
def notes(tmp_path):
    (tmp_path / ".ccx").mkdir()
    return project.ProjectPaths(tmp_path)


def test_the_one_who_replaced_a_note_does_not_get_the_old_one(notes):
    memory.add(notes, "prefer alpha", by="claude")
    memory.add(notes, "prefer beta", by="codex", supersedes=1)
    assert memory.delta(notes, "codex") == []


def test_project_notes_show_only_the_new_one(notes, tmp_path):
    memory.add(notes, "prefer alpha", by="claude")
    memory.add(notes, "prefer beta", by="claude", supersedes=1)
    text = project.delta_text(tmp_path, "codex")
    assert "prefer beta" in text and "prefer alpha" not in text


def test_an_earlier_wish_comes_back(notes):
    memory.add(notes, "prefer A", by="claude")
    memory.add(notes, "prefer B", by="claude", supersedes=1)
    back = memory.add(notes, "prefer A", by="claude", supersedes=2)
    assert back.get("seq") == 3 and not back.get("duplicate")
    assert [e["text"] for e in memory.live_entries(notes)] == ["prefer A"]
    assert memory.add(notes, "prefer A", by="codex").get("duplicate")
