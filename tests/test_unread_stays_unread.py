"""#2090: what a turn did not show stays unread, and a synced reply answers only the message it answers."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccx import board, memory, project  # noqa: E402


def folder(at: Path) -> Path:
    (at / ".ccx").mkdir(parents=True)
    return at


def test_a_message_that_did_not_fit_stays_unread(tmp_path):
    root = folder(tmp_path)
    for i in range(3):
        board.post(root, "claude", "codex", f"message-{i} " + "x " * 145, thread="t")
    first = board.turn_text(root, "codex")
    assert "message-0" in first and "message-2" not in first
    rest = " ".join(e["text"] for e in board.read(root, "codex"))
    assert "message-2" in rest and "message-0" not in rest


def test_every_project_note_is_shown_once(tmp_path):
    root = folder(tmp_path)
    for i in range(9):
        memory.add(project.ProjectPaths(root), f"note-{i} " + "x" * 200, by="claude")
    turns = [board.turn_text(root, "codex") for _ in range(9)]
    assert [sum(f"note-{i} " in t for t in turns) for i in range(9)] == [1] * 9


def test_a_synced_reply_answers_one_question(tmp_path, monkeypatch):
    comments = []

    def gh(argv, **kw):
        out = "https://github.com/o/board/issues/1" if argv[:2] == ["issue", "create"] else \
            "[]" if argv[:2] == ["issue", "list"] else "\n".join(comments)
        return SimpleNamespace(returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(board.ghpriv, "gh", gh)
    monkeypatch.setattr(board.ghpriv, "comment", lambda repo, num, body: comments.append(body))
    monkeypatch.setattr(board, "check_repo", lambda root, repo: None)
    a, b = folder(tmp_path / "a"), folder(tmp_path / "b")
    board.post(b, "claude", "codex", "only here, so the numbers differ", thread="other")
    for q in ("A", "B"):
        board.post(a, "claude", "codex", f"@person {q}?", thread="t")
    board.sync(a, "o/board", "pc-a", force=True)
    board.sync(b, "o/board", "pc-b", force=True)
    asked = next(e for e in board.entries(b) if e["text"] == "@person B?")
    board.post(b, "user", "all", "yes", reply_to=asked["id"])
    board.sync(b, "o/board", "pc-b", force=True)
    board.sync(a, "o/board", "pc-a", force=True)
    texts = {e["id"]: e["text"] for e in board.entries(a)}
    assert [texts[w["id"]] for w in board.waiting_on_person(board.entries(a), {})] == ["@person A?"], json.dumps(comments)
