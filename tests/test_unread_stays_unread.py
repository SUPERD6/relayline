"""#2090: what a turn did not show stays unread, and a synced reply answers only the message it answers."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccx import board, memory, project  # noqa: E402
from test_ccx import Env, FAKES  # noqa: E402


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


def test_session_catches_up_on_its_own_mail_in_order(tmp_path):
    root = folder(tmp_path)
    for i in range(3):
        board.post(root, "claude", "codex:b", f"private-{i} " + "x" * 300)
        board.post(root, "claude", "all", "already seen")
    assert len(board.read(root, "codex:a")) == 3
    board.post(root, "claude", "codex", "new public")
    turns = [board.turn_text(root, "codex:b", budget=520) for _ in range(4)]
    assert all("already seen" not in t for t in turns)
    assert [word for t in turns for word in t.split() if word.startswith("private-")] == [
        "private-0", "private-1", "private-2"]
    assert sum("new public" in t for t in turns) == 1
    assert not board.read(root, "codex")


def test_handoff_first_and_notes_whole_even_when_messages_take_space(tmp_path):
    root = folder(tmp_path)
    notes = project.ProjectPaths(root)
    for i in range(3):
        memory.add(notes, f"begin-{i} " + "z" * 480 + f" end-{i}", "claude")
    project.handoff(root, "claude", "codex", "read the plan")
    board.post(root, "claude", "codex", "m" * 390)
    board.post(root, "claude", "codex", "n" * 365)
    turns = [board.turn_text(root, "codex") for _ in range(5)]
    assert "A handoff to you" in turns[0].split("[ccx project")[1].splitlines()[1]
    assert [word for t in turns for word in t.split() if word.startswith("begin-")] == [
        "begin-0", "begin-1", "begin-2"]
    for i in range(3):
        assert [t for t in turns if f"begin-{i}" in t] == [t for t in turns if f"end-{i}" in t]
    assert sum("read the plan" in t for t in turns) == 1
    assert not turns[-1]


def test_oversize_note_points_to_its_full_text_and_does_not_block(tmp_path):
    notes = project.ProjectPaths(folder(tmp_path))
    memory.add(notes, "start-here " + "x" * 3000 + " the-tail", "claude")
    memory.add(notes, "next-note", "claude")
    first = board.turn_text(tmp_path, "codex")
    assert "start-here" in first and "the-tail" not in first and ".ccx/journal.jsonl" in first
    journal = tmp_path / ".ccx/journal.jsonl"
    assert "#1" in first and journal.as_posix() in first.replace("\\", "/")
    assert "the-tail" in journal.read_text(encoding="utf-8")
    both = first + board.turn_text(tmp_path, "codex")
    assert both.count("start-here") == both.count("next-note") == 1
    assert not board.turn_text(tmp_path, "codex")


def test_cut_before_mark_repeats_the_prefix_and_damage_does_not_block(tmp_path):
    root = folder(tmp_path)
    board.post(root, "claude", "codex", "front " + "x" * 550 + " end")
    with board.journal(root).open("a", encoding="utf-8", newline="") as f:
        f.write('{"id": 2, "to": "codex"}\n')
    board.post(root, "claude", "codex", "second " + "x" * 300)
    board.post(root, "claude", "codex", "final-item")
    memory.add(project.ProjectPaths(root), "first note", "claude")
    memory.add(project.ProjectPaths(root), "later note " + "z" * 700, "claude")
    pending = board.turn_text(root, "codex", save=lambda text, then: None)
    assert " end" in pending and "first note" in pending
    assert "second" not in pending and "final-item" not in pending and "later note" not in pending
    assert board.turn_text(root, "codex") == pending
    rest = board.turn_text(root, "codex")
    assert rest.index("second") < rest.index("final-item") and "later note" in rest
    assert "front " not in rest and "first note" not in rest
    assert not board.turn_text(root, "codex")


class TestCommands(Env):
    def test_turn_from_a_subfolder_names_the_root_journal(self):
        project.init(self.work)
        journal = (self.work / ".ccx/journal.jsonl").resolve()
        memory.add(project.ProjectPaths(self.work), "start " + "z" * 2000, "claude")
        self.work = self.work / "nested folder"
        self.work.mkdir()
        turn = self.ccx("turn", "--as", "codex", stdin=json.dumps({"cwd": str(self.work)}))
        self.assertEqual(turn.returncode, 0, turn.stderr)
        self.assertIn(journal.as_posix(), turn.stdout)
        self.assertIn("#1", turn.stdout)

    def test_turn_then_read_the_rest(self):
        project.init(self.work)
        for i in range(3):
            board.post(self.work, "claude", "codex", f"item-{i} " + "x" * 310)
        turn = self.ccx("turn", "--as", "codex", stdin=json.dumps({"cwd": str(self.work)}))
        self.assertEqual(turn.returncode, 0, turn.stderr)
        self.assertIn("more unread", turn.stdout)
        rest = self.ccx("board", "--as", "codex")
        self.assertEqual(rest.returncode, 0, rest.stderr)
        self.assertIn("item-2", rest.stdout)
        self.assertNotIn("item-0", rest.stdout)
        self.assertIn("nothing new", self.ccx("board", "--as", "codex").stdout)

    def test_long_message_has_a_working_command(self):
        project.init(self.work)
        board.post(self.work, "claude", "codex", "head " + "x" * 2000 + " tail", thread="plan")
        board.post(self.work, "claude", "codex", "after")
        first = board.turn_text(self.work, "codex", budget=220)
        self.assertIn("head ", first)
        self.assertIn("ccx board --thread plan", first)
        self.assertIn(" tail", self.ccx("board", "--thread", "plan").stdout)
        both = first + board.turn_text(self.work, "codex", budget=220)
        self.assertEqual(both.count("after"), 1)
        self.assertEqual(board.read(self.work, "codex"), [])
        board.post(self.work, "claude", "codex", "start " + "z" * 2000 + " finish", thread="x" * 2000)
        preview = board.turn_text(self.work, "codex")
        self.assertIn("start ", preview)
        self.assertLess(len(preview), board.TURN_CHARS + 400)
        self.assertIn("ccx board --all --limit 0", preview)
        self.assertIn(" finish", self.ccx("board", "--all", "--limit", "0").stdout)

    def test_reply_to_a_pulled_copy_keeps_the_original_id_on_a_third_computer(self):
        project.init(self.work)
        state = self.work.parent / "gh.json"
        self.env.update(CCX_GH_BIN=str(FAKES / "fake_gh.py"), FAKE_GH_STATE=str(state), CCX_BOARD_AS="user")
        self.assertEqual(self.ccx("config", "set", "board.github", "o/board").returncode, 0)
        board.post(self.work, "claude", "codex", "local")
        self.assertEqual(self.ccx("board", "--sync").returncode, 0)
        st = json.loads(state.read_text(encoding="utf-8"))
        st["issues"]["1"]["comments"].append(comment("origin", 7, text="@person choose?", **{"from": "claude"}))
        state.write_text(json.dumps(st), encoding="utf-8", newline="")
        self.assertEqual(self.ccx("board", "--sync", "--force").returncode, 0)
        self.assertEqual(self.ccx("reply", "2", "yes").returncode, 0)
        self.assertEqual(self.ccx("board", "--sync", "--force").returncode, 0)
        posted = json.loads(state.read_text(encoding="utf-8"))["issues"]["1"]["comments"][-1]
        assert json.loads(posted.split("\n", 1)[1])["reply_to"] == 2  # old clients still get the sender's id
        third = folder(self.work.parent / "third" / self.work.name)
        board.post(third, "claude", "codex", "@person other?", thread="t")
        with patch.dict("os.environ", self.env):
            board.sync(third, "o/board", "third", force=True)
        es = board.entries(third)
        assert es[-1]["reply_to"] == 3 and es[2]["text"] == "@person choose?"
        assert [w["id"] for w in board.waiting_on_person(es, {})] == [1]


def comment(host, rid, **fields):
    src = {"from": "user", "to": "all", "thread": "t", "text": "yes", **fields}
    return f"<!-- ccx:board host={host} id={rid} -->\n" + json.dumps(src)


def test_old_comments_and_bad_or_missing_parents(tmp_path, monkeypatch):
    root = folder(tmp_path)
    board.post(root, "claude", "codex", "@person still open?", thread="t")
    comments = [comment("b", 1, text="@person old?", **{"from": "claude"}), comment("b", 2, reply_to=1),
                comment("c", 3, reply_to=1), comment("b", 4, reply_to=True), comment("b", 5, reply_to=[]),
                comment("b", 6, reply_to=1, reply_origin={"host": [], "id": 1}),
                comment("b", 7, reply_to=1, reply_origin={"host": "a", "id": True}),
                "<!-- ccx:board host=b id=8 -->\n[]"]

    def gh(argv, **kw):
        out = "https://github.com/o/board/issues/1" if argv[1] == "create" else \
            "[]" if argv[1] == "list" else "\n".join(comments)
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(board.ghpriv, "gh", gh)
    monkeypatch.setattr(board.ghpriv, "comment", lambda *args: None)
    monkeypatch.setattr(board, "check_repo", lambda *args: None)
    board.sync(root, "o/board", "a", force=True)
    es = board.entries(root)
    assert es[2]["reply_to"] == 2
    assert len(es) == 8 and all(e["reply_to"] not in (None, 1, 2) for e in es[3:])
    assert [w["id"] for w in board.waiting_on_person(es, {})] == [1]
    comments.append(comment("b", 9))  # a plain message from an old client still answers the thread
    assert board.sync(root, "o/board", "a", force=True)["pulled"] == 1
    assert board.waiting_on_person(board.entries(root), {}) == []


def test_the_full_note_is_named_so_that_it_is_found_from_a_subfolder(tmp_path):
    root = folder(tmp_path / "a project")
    memory.add(project.ProjectPaths(root), "start-here " + "x" * 3000 + " the-tail", "claude")
    text = board.turn_text(root, "codex")
    assert "#1" in text and (root / ".ccx" / "journal.jsonl").as_posix() in text.replace("\\", "/")


def test_a_note_gets_its_turn_when_every_turn_brings_a_long_message(tmp_path):
    root = folder(tmp_path)
    memory.add(project.ProjectPaths(root), "the-note " + "x" * 300, "claude")
    seen = ""
    for i in range(4):
        board.post(root, "user", "codex", f"message-{i} " + "y" * 1130)
        seen += board.turn_text(root, "codex")
    assert "the-note" in seen


def test_a_newer_place_of_an_older_ccx_wins_over_the_remembered_start(tmp_path):
    root = folder(tmp_path)
    for i in range(1, 11):
        board.post(root, "user", "all", f"broadcast-{i}")
    (root / ".ccx" / "board.cursors.json").write_text(
        json.dumps({"codex": 10, "codex:b": 10, "start:codex:b": 6}), encoding="utf-8")
    assert board.read(root, "codex:b") == []


def test_half_a_character_from_another_computer_does_not_cost_a_turn(tmp_path, monkeypatch):
    root = folder(tmp_path)
    board.post(root, "user", "codex", "here")
    bad = '<!-- ccx:board host=b id=1 -->\n{"from": "claude", "to": "codex", "thread": "t", "text": "half \\ud800 end"}'

    def gh(argv, **kw):
        out = "https://github.com/o/board/issues/1" if argv[1] == "create" else "[]" if argv[1] == "list" else bad
        return SimpleNamespace(returncode=0, stdout=out, stderr="")
    monkeypatch.setattr(board.ghpriv, "gh", gh)
    monkeypatch.setattr(board.ghpriv, "comment", lambda *args: None)
    monkeypatch.setattr(board, "check_repo", lambda *args: None)
    board.sync(root, "o/board", "a", force=True)
    assert "half" in board.turn_text(root, "codex").encode("utf-8").decode("utf-8")


def test_a_turn_cannot_split_messages_with_the_same_number(tmp_path):
    root = folder(tmp_path)
    first = board.post(root, "user", "codex", "first-copy " + "x" * 330)
    with board.journal(root).open("a", encoding="utf-8", newline="") as f:
        f.write(json.dumps({**first, "text": "other-copy " + "y" * 330}) + "\n")
    board.post(root, "user", "codex", "following " + "z" * 300)
    turns = [board.turn_text(root, "codex", budget=600) for _ in range(3)]
    assert "first-copy" in turns[0] and "other-copy" in turns[0]
    assert "following" in turns[1] and "copy" not in turns[1]
    assert not turns[2]


def test_changed_document_and_more_notes_have_useful_pointers(tmp_path):
    root = folder(tmp_path)
    ctx = root / ".ccx/context.md"
    ctx.write_text("original", encoding="utf-8")
    board.context_changes(root, "codex")
    ctx.write_text("new line", encoding="utf-8")
    for i in range(2):
        memory.add(project.ProjectPaths(root), f"note-{i} " + "z" * 1700, "claude")
    board.post(root, "user", "codex", "incoming " + "x" * 1130)
    text = board.turn_text(root, "codex")
    more = next(line for line in text.splitlines() if "more unread project notes" in line)
    assert "#2" in more and (root / ".ccx/journal.jsonl").as_posix() in more.replace("\\", "/")
    assert "context.md changed" in text or "new line" in board.turn_text(root, "codex")


def test_changed_document_with_no_space_still_says_it_changed(tmp_path):
    root = folder(tmp_path)
    ctx = root / ".ccx/context.md"
    ctx.write_text("old", encoding="utf-8")
    board.context_changes(root, "codex")
    ctx.write_text("new", encoding="utf-8")
    memory.add(project.ProjectPaths(root), "large " + "z" * 1500, "claude")
    text = board.turn_text(root, "codex", budget=100)
    assert "context.md changed" in text or "new" in board.context_changes(root, "codex")


def test_a_late_duplicate_id_is_grouped_before_the_cursor_advances(tmp_path):
    root = folder(tmp_path)
    first = board.post(root, "user", "codex", "earlier " + "x" * 300)
    board.post(root, "user", "codex", "middle " + "y" * 300)
    with board.journal(root).open("a", encoding="utf-8", newline="") as f:
        f.write(json.dumps({**first, "text": "late-copy"}) + "\n")
    turn = board.turn_text(root, "codex", budget=500)
    assert "earlier" in turn and "late-copy" in turn
    assert "middle" in board.turn_text(root, "codex", budget=500)
    assert not board.turn_text(root, "codex")


def test_notes_with_mixed_up_numbers_are_each_shown_once(tmp_path):
    """Two branches with their own journal lines were merged."""
    for name, numbers in (("order", (2, 3, 2)), ("equal", (2, 2))):
        root = folder(tmp_path / name)
        with (root / ".ccx" / "journal.jsonl").open("w", encoding="utf-8", newline="") as f:
            for i, seq in enumerate(numbers):
                f.write(json.dumps({"seq": seq, "by": "claude", "topic": "t", "text": f"note-{i} " + "x" * 480}) + "\n")
        seen = "".join(board.turn_text(root, "codex", budget=900) for _ in range(5))
        assert [seen.count(f"note-{i} ") for i in range(len(numbers))] == [1] * len(numbers), name
