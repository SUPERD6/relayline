"""#972: the hooks move a read cursor (or remove a notice) before they build the lines, so one damaged record must not
take the rest of its batch with it. The good ones are shown, once; the damaged one is skipped with one stderr line."""
import contextlib
import io
import json
import time
import unittest

from test_ccx import Env
from ccx import board, memory, project, wake
from ccx.config import paths

GOOD_MSG = {"id": 1, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": "good one"}
LAST_MSG = {**GOOD_MSG, "id": 99, "text": "last one"}


def write(f, recs):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")


def quietly(fn):
    """(what fn returned, what it wrote to stderr); nothing may go to stdout, which is the agent's context."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        got = fn()
    assert out.getvalue() == "", out.getvalue()
    return got, err.getvalue()


class TestProjectNotes(Env):
    GOOD = {"seq": 1, "by": "codex", "topic": "api", "text": "good one"}
    LAST = {"seq": 99, "by": "codex", "topic": "api", "text": "last one"}

    def delta(self, *middle):
        write(project.ProjectPaths(self.work).memory / "journal.jsonl", [self.GOOD, *middle, self.LAST])
        first, err = quietly(lambda: project.delta_text(self.work, "claude"))
        self.assertEqual(quietly(lambda: project.delta_text(self.work, "claude")), ("", ""))
        return first, err

    def test_normal_notes_read_as_before(self):
        first, err = self.delta()
        self.assertEqual(first, f"[ccx project {self.work.name}: new since your last session]\n"
                                "- #1 (codex, api): good one\n- #99 (codex, api): last one")
        self.assertEqual(err, "")

    def test_a_note_without_a_label_is_shown_with_a_placeholder(self):
        first, err = self.delta({"seq": 2, "text": "no labels"})
        self.assertEqual(first.splitlines()[1:], ["- #1 (codex, api): good one", "- #2 (?, ?): no labels",
                                                  "- #99 (codex, api): last one"])
        self.assertEqual(err, "")

    def test_a_note_without_words_is_skipped_and_the_rest_are_shown(self):
        for bad in ({"seq": 2, "by": "codex", "topic": "api"}, {"seq": 2, "by": "codex", "text": ["SECRET"]}):
            with self.subTest(bad=bad):
                (self.work / ".ccx" / "cursors.json").unlink(missing_ok=True)
                first, err = self.delta(bad)
                self.assertEqual(first.splitlines()[1:], ["- #1 (codex, api): good one",
                                                          "- #99 (codex, api): last one"])
                self.assertEqual(err.splitlines(), ["ccx: a damaged memory note was skipped (KeyError)"
                                                    if "text" not in bad else
                                                    "ccx: a damaged memory note was skipped (TypeError)"])
                self.assertNotIn("SECRET", err)

    def test_a_record_with_no_place_in_the_order_does_not_block_the_notes(self):
        for bad in (["a list"], "a string", None, {"by": "codex", "text": "no seq"}, {"seq": "2", "text": "x"}):
            with self.subTest(bad=bad):
                (self.work / ".ccx" / "cursors.json").unlink(missing_ok=True)
                first, _ = self.delta(bad)
                self.assertEqual(len(first.splitlines()), 3, first)

    def test_session_start_survives_the_same_damage(self):
        """`ccx mem delta` (SessionStart): format_delta and the stale count run after the cursor has moved."""
        p = paths()
        write(p.memory / "journal.jsonl", [self.GOOD, ["a list"], {"seq": 2, "by": "codex"}, {"text": "no seq"},
                                          {"seq": 3, "by": "codex", "text": "bare", "ts": 5, "supersedes": [1]},
                                          self.LAST])
        r = self.ccx("mem", "delta", "--as", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        for want in ("good one", "bare", "last one"):
            self.assertIn(want, r.stdout)
        self.assertNotIn("good one", self.ccx("mem", "delta", "--as", "claude").stdout)

    def test_the_stale_count_skips_damaged_records(self):
        p = paths()
        write(p.memory / "journal.jsonl", [self.GOOD, ["a list"], {"text": "no seq"}, {"seq": 3, "ts": 5, "text": "x"}])
        self.assertEqual([e["seq"] for e in memory.stale(p)], [1, 3])


class TestBoardMessages(Env):
    def turn(self, *middle, reader="claude"):
        write(self.work / ".ccx" / "board.jsonl", [GOOD_MSG, *middle, LAST_MSG])
        (self.work / ".ccx" / "board.cursors.json").unlink(missing_ok=True)
        first, err = quietly(lambda: board.turn_text(self.work, reader))
        self.assertEqual(quietly(lambda: board.turn_text(self.work, reader)), ("", ""))
        return first.splitlines()[1:], err

    def test_normal_messages_read_as_before(self):
        self.assertEqual(self.turn(), (["#1 codex -> claude [t1]: good one", "#99 codex -> claude [t1]: last one"], ""))

    def test_a_message_without_words_or_recipient_is_skipped(self):
        bad = {"id": 2, "from": "codex", "to": "claude", "thread": "t2", "text": "SECRET"}
        for drop in ("text", "to"):
            with self.subTest(drop=drop):
                lines, err = self.turn({k: v for k, v in bad.items() if k != drop})
                self.assertEqual(lines, ["#1 codex -> claude [t1]: good one", "#99 codex -> claude [t1]: last one"])
                self.assertEqual(err, "ccx: a damaged board message was skipped (KeyError)\n")
        lines, err = self.turn({**bad, "text": 7})
        self.assertEqual((len(lines), err), (2, "ccx: a damaged board message was skipped (TypeError)\n"))

    def test_a_message_without_a_thread_or_sender_is_shown_with_a_placeholder(self):
        lines, err = self.turn({"id": 2, "to": "claude", "text": "still said"})
        self.assertEqual(lines[1], "#2 ? -> claude [?]: still said")
        self.assertEqual(err, "")

    def test_a_long_message_without_a_thread_says_where_it_is(self):
        lines, _ = self.turn({"id": 2, "from": "codex", "to": "claude", "text": "y" * 500})
        self.assertIn("(500 chars; .ccx/board.jsonl id 2)", lines[1])

    def test_a_record_with_no_place_in_the_order_does_not_block_the_board(self):
        for bad in (["a list"], "a string", None, {"to": "claude", "text": "no id"}, {**GOOD_MSG, "id": "2"}):
            with self.subTest(bad=bad):
                lines, _ = self.turn(bad)
                self.assertEqual(len(lines), 2, lines)
                board.human_turn(self.work, "claude")           # the hook calls this before reading

    def test_ccx_board_prints_a_message_with_missing_labels(self):
        write(self.work / ".ccx" / "board.jsonl", [{"id": 2, "to": "claude", "text": "still said"}])
        r = self.ccx("board", "--as", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("#2 ? ? -> claude [?]:\nstill said", r.stdout)


class TestWakeNotices(Env):
    def test_a_notice_with_a_damaged_folder_does_not_eat_the_others(self):
        p = paths()
        d = p.state / "wake"
        d.mkdir(parents=True)
        note = {"ts": time.time(), "lead": "claude", "line": "run a finished"}
        (d / "a.json").write_text(json.dumps(note), encoding="utf-8")
        (d / "b.json").write_text(json.dumps({**note, "line": "run b finished", "cwd": 5}), encoding="utf-8")
        self.assertEqual(wake.take(p, "claude", None, self.work), ["run a finished"])


if __name__ == "__main__":
    unittest.main()
