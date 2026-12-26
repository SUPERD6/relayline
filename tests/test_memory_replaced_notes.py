"""#2089: a note that was replaced is handed to nobody, and an earlier wish can come back."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccx import hookbudget, memory, memsuggest, project  # noqa: E402
from ccx.config import paths  # noqa: E402
from test_ccx import Env  # noqa: E402


@pytest.fixture
def notes(tmp_path):
    (tmp_path / ".ccx").mkdir()
    (tmp_path / ".ccx" / "context.md").write_text("# context\n", encoding="utf-8")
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


@pytest.mark.parametrize("fold_after", [0, 1, 2])
def test_returned_wish_survives_compact(fold_after):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    if fold_after == 1:
        memory.compact(p)
    memory.add(p, "prefer beta", by="claude", supersedes=1)
    if fold_after == 2:
        memory.compact(p)
    assert memory.add(p, "prefer alpha", by="claude", supersedes=2)["seq"] == 3
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["prefer alpha"]
    delivered = memory.delta(p, "codex")
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["- prefer alpha"]
    assert [e["seq"] for e in delivered] == [3]
    assert memory.add(p, "prefer alpha", by="codex").get("duplicate")


def test_unknown_replacement_is_not_a_duplicate(notes):
    memory.add(notes, "prefer alpha", by="claude")
    with pytest.raises(ValueError, match="#999"):
        memory.add(notes, "prefer alpha", by="claude", supersedes=999)


def test_old_number_cannot_remove_newer_archived_copy():
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)
    memory.add(p, "prefer beta", by="claude", supersedes=1)
    memory.add(p, "prefer alpha", by="claude", supersedes=2)
    memory.compact(p)
    memory.add(p, "another note", by="claude", supersedes=1)
    assert "prefer alpha" in p.memory_index.read_text(encoding="utf-8")
    memory.compact(p)
    assert "prefer alpha" in p.memory_index.read_text(encoding="utf-8")


def test_returned_wish_after_failed_snapshot_removal(monkeypatch):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)

    def denied(*args):
        raise PermissionError("read-only")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "rewrite", denied)
        assert "not_replaced" in memory.add(p, "prefer beta", by="claude", supersedes=1)
    assert memory.add(p, "prefer alpha", by="claude", supersedes=2)["seq"] == 3
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["- prefer alpha"]


class TestMemoryCommands(Env):
    def mem(self, *args):
        r = self.ccx("mem", *args, stdin="")
        assert r.returncode == 0, (r.stdout, r.stderr)
        return r.stdout

    def test_show_only_lists_current_notes(self):
        self.mem("add", "prefer alpha", "--by", "claude")
        self.mem("add", "prefer beta", "--by", "codex", "--supersedes", "1")
        text = self.mem("show")
        assert "prefer alpha" not in text and text.count("prefer beta") == 1

    def test_setup_continues_after_busy_suggestions(self):
        # Drive the interactive path with fake sessions and decline plugins, wiring and selftest.
        entry = self.ccx_entrypoint
        self.ccx_entrypoint = self.work / "busy_setup.py"
        for stage in ("add", "decide"):
            self.ccx_entrypoint.write_text(
                "import sys, runpy\nfrom unittest.mock import patch\n"
                f"sys.path.insert(0, {str(entry.parents[2])!r})\n"
                "from ccx import memory, memsuggest, setup, sessions\n"
                "sys.stdin.isatty = lambda: True\n"
                "setup.Wizard.ask = lambda w, q, **kw: q.startswith(('Create/update', 'Look through'))\n"
                "setup.recent_sessions = lambda: [('codex', 'fake')]\n"
                "sessions.read = lambda *a: {}\n"
                "memsuggest.gather = lambda *a: [dict(text='example', kind='preference')]\n"
                f"with patch.object(memsuggest, {stage!r}, side_effect=memory.Busy('locked')):\n"
                f"    runpy.run_path({str(entry)!r}, run_name='__main__')\n",
                encoding="utf-8", newline="")
            r = self.ccx("setup", "--advanced", "--hub", str(self.hub), stdin="")
            assert r.returncode == 0, (r.stdout, r.stderr)
            assert "memory is busy" in r.stdout.lower() and "ccx mem suggestions --all" in r.stdout
            assert "Try it" in r.stdout
        assert [s["text"] for s in memsuggest.pending(paths())] == ["example"]

    def test_delta_hides_replaced_note_from_its_replacer(self):
        self.mem("add", "prefer alpha", "--by", "claude")
        self.mem("add", "prefer beta", "--by", "codex", "--supersedes", "1")
        own = self.mem("delta", "--as", "codex", "--peek")
        assert "prefer alpha" not in own and "prefer beta" not in own
        text = self.mem("delta", "--as", "claude", "--peek")
        assert "(replaces #1)" in text and "prefer beta" in text

    def test_replacement_refreshes_inline_copy(self):
        copy = self.home_codex / "AGENTS.md"
        self.mem("add", "prefer alpha", "--by", "claude")
        self.mem("compact")
        assert "prefer alpha" in copy.read_text(encoding="utf-8")
        self.mem("add", "prefer beta", "--by", "claude", "--supersedes", "1")
        assert "prefer alpha" not in paths().memory_index.read_text(encoding="utf-8")
        assert "prefer alpha" not in copy.read_text(encoding="utf-8")

    def test_failed_refresh_says_saved_and_how_to_retry(self):
        self.mem("add", "prefer alpha", "--by", "claude")
        self.mem("compact")
        copy = self.home_codex / "AGENTS.md"
        old = copy.read_bytes()
        copy.write_bytes(b"\xff")  # unreadable as UTF-8 even when running as administrator
        result = self.mem("add", "prefer beta", "--by", "claude", "--supersedes", "1")
        assert json.loads(result)["seq"] == 2
        assert [e["text"] for e in memory.entries(paths())] == ["prefer beta"]
        assert "saved" in result and "not refreshed" in result and "ccx mem compact" in result
        assert copy.read_bytes() == b"\xff"
        copy.write_bytes(old)
        self.mem("compact")
        refreshed = copy.read_text(encoding="utf-8")
        assert "prefer alpha" not in refreshed and refreshed.count("prefer beta") == 1

    def test_session_start_during_suggestion_write(self):
        from unittest.mock import patch

        p = paths()
        memory.add(p, "prefer alpha", by="claude")
        memsuggest.add(p, [dict(text="prefer beta", kind="preference", source="test")])
        save = memsuggest._save

        def during_write(p, items):
            text = self.mem("delta", "--as", "codex", "--peek")
            assert "prefer beta" in text and "prefer alpha" not in text
            save(p, items)

        with patch.object(memsuggest, "_save", during_write):
            memsuggest.add(p, [dict(text="prefer gamma", kind="preference", source="test")])
        assert json.loads(self.mem("reject", "1"))["status"] == "rejected"
        assert json.loads(self.mem("accept", "2"))["note"]["seq"] == 2


@pytest.mark.parametrize("competing", ["reject", "collect"])
def test_suggestion_writers_cannot_interleave(monkeypatch, competing):
    p = paths()
    memsuggest.add(p, [{"text": "first"}])
    save = memsuggest._save
    monkeypatch.setattr(hookbudget, "lock_wait", lambda wait: 0)

    def finish(p, items):
        # A second writer arrives after the collector loaded the list but before it saves.
        monkeypatch.setattr(memsuggest, "_save", save)
        with monkeypatch.context() as patch, pytest.raises(memory.Busy):
            patch.setattr(memsuggest, "load", lambda p: pytest.fail("read before taking the lock"))
            if competing == "reject":
                memsuggest.decide(p, 1, False)
            else:
                memsuggest.add(p, [{"text": "third"}])
        save(p, items)

    monkeypatch.setattr(memsuggest, "_save", finish)
    assert memsuggest.add(p, [{"text": "second"}])[0]["id"] == 2
    assert memsuggest.decide(p, 1, False)["status"] == "rejected"
    assert memsuggest.add(p, [{"text": "third"}])[0]["id"] == 3
    assert [i["id"] for i in memsuggest.pending(p)] == [2, 3]


@pytest.mark.parametrize("fold", [False, True])
def test_replacing_with_words_already_in_force_still_replaces(fold):
    """Both wishes were noted, then the person settles on the first: the second has to go."""
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.add(p, "prefer beta", by="claude")
    if fold:
        memory.compact(p)
    memory.add(p, "prefer alpha", by="claude", supersedes=2)
    memory.compact(p)
    text = p.memory_index.read_text(encoding="utf-8")
    assert "prefer beta" not in text and text.count("prefer alpha") == 1


@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize("fold_last", [False, True])
def test_replacing_one_of_two_equal_notes_ends_both(number, fold_last):
    """Older versions wrote the same words again once the first copy was folded in."""
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)
    first = memory.archived_entries(p)[0]
    with memory.open_append(memory._journal(p)) as f:
        f.write(json.dumps({**first, "seq": 2}) + "\n")
    if fold_last:
        memory.compact(p)
    memory.add(p, "prefer beta", by="claude", supersedes=number)
    assert [e["text"] for e in memory.delta(p, "codex")] == ["prefer beta"]
    memory.compact(p)
    text = p.memory_index.read_text(encoding="utf-8")
    assert "prefer beta" in text and "prefer alpha" not in text


class TestReplacingTouchesOnlyConnectedTools(Env):
    def test_a_file_without_the_block_stays_as_it_is(self):
        def mem(*args):
            r = self.ccx("mem", *args, stdin="")
            assert r.returncode == 0, (r.stdout, r.stderr)
        mem("add", "prefer alpha", "--by", "claude")
        mem("compact")
        copy = self.home_codex / "AGENTS.md"
        copy.write_text("my own rules\n", encoding="utf-8")      # as after `ccx uninstall`
        mem("add", "prefer beta", "--by", "claude", "--supersedes", "1")
        assert copy.read_text(encoding="utf-8") == "my own rules\n"


@pytest.mark.parametrize("fold", [False, True])
@pytest.mark.parametrize("number", [1, 3])
def test_reassertion_is_visible_once_and_either_number_can_retire_it(fold, number, monkeypatch):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    if fold:
        memory.compact(p)
    memory.add(p, "prefer beta", by="claude")
    assert memory.add(p, "prefer alpha", by="codex", supersedes=2)["seq"] == 3
    assert [e["seq"] for e in memory.search(p, ["alpha", "beta"])] == [3]
    assert memory.delta(p, "codex") == []
    assert [e["seq"] for e in memory.delta(p, "claude")] == [3]
    memory.add(p, "prefer gamma", by="claude", supersedes=number)
    with monkeypatch.context() as patch:
        patch.setattr(memory, "archived_entries", lambda p: pytest.fail("turn read the archive"))
        assert [e["seq"] for e in memory.delta(p, "codex")] == [4]
        assert [e["seq"] for e in memory.search(p, ["alpha", "beta", "gamma"])] == [4]
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta", "gamma"])] == ["- prefer gamma"]


def test_equal_notes_of_an_older_version_leave_together_on_compact():
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)
    with memory.open_append(memory._journal(p)) as f:       # as an older ccx wrote them, without `also_supersedes`
        for e in ({"seq": 2, "text": "prefer alpha"}, {"seq": 3, "text": "prefer beta", "supersedes": 1}):
            f.write(json.dumps({"ts": "2026-12-01T00:00:00", "by": "claude", "topic": "general", **e}) + "\n")
    memory.compact(p)
    text = p.memory_index.read_text(encoding="utf-8")
    assert "prefer beta" in text and "prefer alpha" not in text


@pytest.mark.parametrize("fold", [False, True])
@pytest.mark.parametrize("returned", [False, True])
def test_legacy_equal_copies_agree_before_and_after_compact(fold, returned):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    if fold:
        memory.compact(p)
    old = [{"seq": 2, "text": "prefer alpha"}, {"seq": 3, "text": "prefer beta", "supersedes": 1}]
    if returned:
        old.append({"seq": 4, "text": "prefer alpha", "supersedes": 3})
    with memory.open_append(memory._journal(p)) as f:
        for e in old:
            f.write(json.dumps({"by": "claude", "topic": "general", **e}) + "\n")
    expected = "prefer alpha" if returned else "prefer beta"
    for view in (memory.live_entries(p), memory.delta(p, "codex"), memory.search(p, ["alpha", "beta"])):
        assert [e["text"] for e in view] == [expected]
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["- " + expected]


def test_legacy_replacement_of_two_archived_copies_is_visible_before_compact(monkeypatch):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    with memory.open_append(memory._journal(p)) as f:
        f.write('{"seq": 2, "text": "prefer alpha", "by": "claude"}\n')
    memory.compact(p)
    with memory.open_append(memory._journal(p)) as f:
        f.write('{"seq": 3, "text": "prefer beta", "by": "claude", "supersedes": 1}\n')
    with monkeypatch.context() as patch:
        patch.setattr(memory, "archived_entries", lambda p: pytest.fail("no earlier journal candidate"))
        assert [e["seq"] for e in memory.delta(p, "codex")] == [3]
        assert memory.delta(p, "codex") == []
    assert [e["seq"] for e in memory.search(p, ["alpha", "beta"])] == [3]
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["- prefer beta"]


def lose_the_notes_section(p):
    p.memory_index.write_text("# my own context\n", encoding="utf-8")


def test_numbers_that_started_again_do_not_end_the_new_notes(notes):
    """As an older ccx left it: the notes section was rewritten by hand and the numbers began at 1 again."""
    memory.add(notes, "old one", by="claude")
    memory.add(notes, "old two", by="claude", supersedes=1)
    memory.compact(notes)
    lose_the_notes_section(notes)
    with memory.open_append(memory._journal(notes)) as f:
        for e in ({"seq": 1, "text": "keep me"}, {"seq": 2, "text": "drop me"},
                  {"seq": 3, "text": "new two", "supersedes": 2}):
            f.write(json.dumps({"by": "claude", "topic": "general", **e}) + "\n")
    assert [e["text"] for e in memory.live_entries(notes)] == ["keep me", "new two"]
    memory.compact(notes)
    text = notes.memory_index.read_text(encoding="utf-8")
    assert "keep me" in text and "new two" in text and "drop me" not in text


def test_a_lost_notes_section_does_not_start_the_numbers_again(notes):
    for text in ("a", "b", "beta"):
        memory.add(notes, text, by="claude")
    memory.delta(notes, "codex")
    memory.compact(notes)
    lose_the_notes_section(notes)
    first = memory.add(notes, "beta", by="claude")["seq"]
    assert first == 4
    second = memory.add(notes, "gamma", by="claude", supersedes=first)["seq"]
    memory.add(notes, "important", by="claude")
    assert [e["text"] for e in memory.delta(notes, "codex")] == ["gamma", "important"]
    memory.compact(notes)
    lose_the_notes_section(notes)                            # and once more, with a replacement in between
    again = memory.add(notes, "delta", by="claude", supersedes=second)["seq"]
    back = memory.add(notes, "gamma", by="claude", supersedes=again)["seq"]
    memory.add(notes, "final", by="claude", supersedes=back)
    memory.compact(notes)
    text = notes.memory_index.read_text(encoding="utf-8")
    assert "- final" in text and "- gamma" not in text and "- delta" not in text


def test_a_shared_number_does_not_end_an_unrelated_note():
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)
    with memory.open_append(memory._journal(p)) as f:
        for text in ("prefer alpha", "unrelated"):
            f.write(json.dumps({"seq": 5, "by": "claude", "topic": "general", "text": text}) + "\n")
    memory.add(p, "prefer beta", by="claude", supersedes=1)
    assert "unrelated" in [e["text"] for e in memory.live_entries(p)]


def test_interrupted_legacy_compact_does_not_bring_back_a_copy(monkeypatch):
    p = paths()
    memory.add(p, "prefer alpha", by="claude")
    memory.compact(p)
    with memory.open_append(memory._journal(p)) as f:
        f.write('{"seq": 2, "text": "prefer alpha", "by": "claude"}\n')
        f.write('{"seq": 3, "text": "prefer beta", "by": "claude", "supersedes": 1}\n')
    def interrupt(*args):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "replace", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            memory.compact(p)
    assert [e["seq"] for e in memory.live_entries(p)] == [3]
    memory.compact(p)
    assert [e["text"] for e in memory.search(p, ["alpha", "beta"])] == ["- prefer beta"]


def test_legacy_equal_copy_with_shared_number_is_not_inferred(notes):
    memory.add(notes, "alpha", by="claude")
    with memory.open_append(memory._journal(notes)) as f:
        f.write('{"seq": 2, "text": "unrelated"}\n{"seq": 2, "text": "alpha"}\n')
        f.write('{"seq": 3, "text": "beta", "supersedes": 1}\n')
    assert "unrelated" in [e["text"] for e in memory.live_entries(notes)]


def test_reused_replacement_number_does_not_revive_an_archived_target(notes):
    memory.add(notes, "alpha", by="claude")
    memory.add(notes, "beta", by="claude", supersedes=1)
    memory.compact(notes)
    with memory.open_append(memory._journal(notes)) as f:
        f.write('{"seq": 2, "text": "different"}\n{"seq": 3, "text": "alpha"}\n')
    memory.add(notes, "gamma", by="claude", supersedes=1)
    assert "alpha" in [e["text"] for e in memory.live_entries(notes)]


def test_an_older_copy_of_a_note_in_force_is_not_offered_for_cleanup(notes):
    """`ccx mem stale` says to replace what is listed, and replacing one copy ends them all, the fresh one too.
    `compact` is what folds the copies into one line."""
    today = memory.time.strftime("%Y-%m-%dT%H:%M:%S")
    with memory.open_append(memory._journal(notes)) as f:
        for seq, ts, text in ((1, "2026-01-01T00:00:00", "same words"), (2, "2026-01-01T00:00:00", "nobody uses me"),
                              (3, today, "same words")):
            f.write(json.dumps({"seq": seq, "ts": ts, "by": "claude", "topic": "general", "text": text}) + "\n")
    assert [e["seq"] for e in memory.unused(notes)] == [2]
    assert [e["seq"] for e in memory.stale(notes)] == [2]
    memory.compact(notes)
    assert notes.memory_index.read_text(encoding="utf-8").count("- same words\n") == 1
    assert memory.entries(notes) == []
