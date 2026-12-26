"""#977: a record in the board or memory log with a field missing (damaged or edited by hand) must not make the
commands that write to or show that log fail until somebody repairs the file. The damaged record is skipped or shown
with a placeholder, and it stays in the log as it was."""
import json
import time
import unittest

from test_ccx import Env
from ccx import board, memory, memsuggest, projects
from ccx.config import paths

MSG = {"id": 1, "ts": "2026-01-01T00:00:00", "from": "codex", "to": "claude", "thread": "t1", "text": "good"}
OTHER = {**MSG, "id": 3, "text": "other"}
NOTE = {"seq": 1, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "api", "text": "good"}
NO_SEQ = {k: v for k, v in NOTE.items() if k != "seq"}
NO_TEXT = {"seq": 2, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": "api"}
DAMAGED_NOTES = (NO_SEQ, NO_TEXT, ["a list"], {**NOTE, "seq": "2"}, None)


def without(rec, key, **new):
    return {**{k: v for k, v in rec.items() if k != key}, **new}


def write(f, recs):
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in recs), encoding="utf-8")


def lines(f):
    return f.read_text(encoding="utf-8").splitlines()


class TestBoardCommands(Env):
    def board(self, *recs):
        f = self.work / ".ccx" / "board.jsonl"
        write(f, recs)
        return f

    def ok(self, *args):
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r

    def test_post_into_a_thread_with_a_damaged_record(self):
        for bad in (without(MSG, "from"), without(MSG, "to"), {**MSG, "from": None}, {**MSG, "to": 5}):
            with self.subTest(bad=bad):
                f = self.board(bad)
                e = board.post(self.work, "claude", "codex", "hi", thread="t1")
                self.assertEqual(e["id"], 2)
                self.assertEqual(json.loads(lines(f)[0]), bad)          # left as it was

    def test_the_machine_limit_still_counts_the_good_messages(self):
        self.board(without(MSG, "from"), {**MSG, "id": 2}, {**MSG, "id": 3})
        with self.assertRaises(board.LoopLimit):
            board.post(self.work, "claude", "codex", "hi", thread="t1", max_machine=2)

    def test_reply_to_a_record_without_a_sender_says_so(self):
        for bad in (without(MSG, "from"), {**MSG, "from": 5}, {**MSG, "from": " "}):
            with self.subTest(bad=bad):
                f = self.board(bad)
                r = self.ccx("reply", "1", "SECRET", "--from", "claude")
                self.assertEqual(r.returncode, 3, r.stderr + r.stdout)
                self.assertIn("#1 has no sender", json.loads(r.stdout)["error"])
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(len(lines(f)), 1)                      # nothing was sent to a guessed reader

    def test_reply_to_a_record_without_a_recipient_is_posted(self):
        self.board(without(MSG, "to"))
        out = json.loads(self.ok("reply", "1", "yes", "--from", "claude").stdout)
        self.assertEqual((out["posted"]["to"], out["posted"]["thread"]), ("codex", "t1"))

    def test_normal_records_print_as_before(self):
        self.board(MSG, {**OTHER, "reply_to": 1})
        body = ("#1 2026-01-01T00:00:00 codex -> claude [t1]:\ngood\n\n"
                "#3 2026-01-01T00:00:00 codex -> claude [t1] re #1:\nother\n\n")
        for args, head in ((("--thread", "t1"), "[ccx board, thread t1: 2 message(s)]\n"),
                           (("--all",), "[ccx board: the last 2 message(s)]\n"),
                           (("--as", "user"), "[ccx board: the last 2 message(s)]\n")):
            with self.subTest(args=args):
                r = self.ok("board", *args)
                self.assertEqual((r.stdout, r.stderr), (head + body, ""))

    def test_views_show_a_missing_sender_or_time_with_a_placeholder(self):
        self.board(without(without(MSG, "from"), "ts"))
        for args in (("--thread", "t1"), ("--all",), ("--as", "user")):
            with self.subTest(args=args):
                r = self.ok("board", *args)
                self.assertIn("#1 ? ? -> claude [t1]:\ngood\n", r.stdout)
                self.assertEqual(r.stderr, "")

    def test_views_skip_a_record_without_words_or_recipient_and_say_so(self):
        for bad in (without(MSG, "text", note="SECRET"), without(MSG, "to", text="SECRET")):
            for args in (("--thread", "t1"), ("--all",), ("--as", "user")):
                with self.subTest(bad=bad, args=args):
                    self.board(bad, OTHER)
                    r = self.ok("board", *args)
                    self.assertIn("1 message(s)]\n#3 ", r.stdout)
                    self.assertEqual(r.stderr, "ccx: a damaged board message was skipped (KeyError)\n")
                    self.assertNotIn("SECRET", r.stdout + r.stderr)

    def test_a_view_of_a_record_without_a_thread(self):
        self.board(without(MSG, "thread"))
        self.assertIn("#1 2026-01-01T00:00:00 codex -> claude [?]:\ngood\n", self.ok("board", "--all").stdout)


class TestMemoryCommands(Env):
    def journal(self, *recs):
        p = paths()
        f = p.memory / "journal.jsonl"
        write(f, recs)
        return p, f

    def ok(self, *args):
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r

    def test_add_ignores_damaged_records_and_keeps_them(self):
        for bad in DAMAGED_NOTES:
            with self.subTest(bad=bad):
                p, f = self.journal(bad, NOTE)
                before = lines(f)
                e = memory.add(p, "new note", by="claude")
                self.assertEqual(e["seq"], 3 if bad == NO_TEXT else 2)  # a number with no words is still taken
                self.assertEqual(lines(f)[:2], before)

    def test_add_supersedes_beside_a_damaged_record(self):
        for bad in DAMAGED_NOTES:
            with self.subTest(bad=bad):
                p, _ = self.journal(bad, NOTE)
                self.assertEqual(memory.add(p, "newer", by="claude", supersedes=1)["supersedes"], 1)

    def test_verify_looks_past_damaged_records(self):
        for bad in DAMAGED_NOTES:
            with self.subTest(bad=bad):
                p, _ = self.journal(bad, NOTE)
                self.assertEqual(memory.verify(p, 1)["seq"], 1)
                with self.assertRaisesRegex(ValueError, "no memory note #9"):
                    memory.verify(p, 9)

    def test_show_prints_normal_notes_as_before(self):
        self.journal(NOTE, {**NOTE, "seq": 2, "text": "second"})
        r = self.ok("mem", "show")
        self.assertTrue(r.stdout.endswith("\n# journal (not yet compacted)\n- #1 (codex, api): good\n"
                                          "- #2 (codex, api): second\n"), r.stdout)
        self.assertEqual(r.stderr, "")

    def test_show_skips_or_labels_damaged_records(self):
        self.journal(NOTE, NO_SEQ, ["a list"], {"seq": 2, "by": "codex", "secret": "SECRET"}, {"seq": 3, "text": "bare"})
        r = self.ok("mem", "show")
        self.assertTrue(r.stdout.endswith("- #1 (codex, api): good\n- #3 (?, ?): bare\n"), r.stdout)
        self.assertEqual(r.stderr, "ccx: a damaged memory note was skipped (KeyError)\n")
        self.assertNotIn("SECRET", r.stdout + r.stderr)

    def test_stale_and_report_with_a_time_that_is_not_text(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S")                # inside the report's window, whenever this runs
        p, _ = self.journal(NOTE, {**NOTE, "seq": 2, "ts": 5, "text": "second"}, ["a list"], {"seq": 3},
                            {**NOTE, "seq": 4, "ts": now, "text": "third"})
        write(p.memory / "journal.archive.jsonl", ["null", "5", '"a seq string"', json.dumps(NOTE)])
        write(p.memory / "journal-meta.jsonl", [["a list"], {"ev": "used", "ts": 5, "seq": 1}])
        self.assertEqual([e["seq"] for e in memory.unused(p)], [1, 2])
        self.assertEqual(memory.use_report(p, days=1)["written"], {"codex": 1})
        self.ok("mem", "stale")
        self.ok("mem", "report")

    def test_a_suggestion_is_added_beside_a_note_without_words(self):
        p, _ = self.journal(NOTE, NO_TEXT)
        got = memsuggest.add(p, [{"text": "a new suggestion", "kind": "preference", "source": "s"}])
        self.assertEqual(len(got), 1)

    def test_the_project_catalog_reads_past_a_line_that_is_not_a_note(self):
        write(self.work / ".ccx" / "journal.jsonl", [NOTE, ["a list"], "null"])
        self.assertEqual(projects._journal_tail(self.work), ["good"])

    def test_compact_leaves_damaged_lines_in_the_journal_as_written(self):
        half = '{"seq": 7, "text": "SECRET half'
        damaged = [json.dumps(NO_SEQ), json.dumps(NO_TEXT), '["a list"]', half]
        p, f = self.journal(damaged[0], NOTE, damaged[1], {"seq": 3, "text": "no topic"}, damaged[2], damaged[3])
        r = self.ok("mem", "compact")
        self.assertEqual(json.loads(r.stdout)["folded"], 2)
        self.assertEqual(lines(f), damaged)
        self.assertEqual(sorted(r.stderr.splitlines()),
                         sorted(["ccx: a damaged memory note was skipped (JSONDecodeError)",
                          "ccx: a damaged memory note was skipped (TypeError)",
                          "ccx: 2 damaged memory notes were skipped (KeyError)"]))
        self.assertNotIn("SECRET", r.stdout + r.stderr)
        snap = p.memory_index.read_text(encoding="utf-8")
        self.assertIn("### api\n- good\n### ?\n- no topic\n", snap)
        self.assertEqual([e["seq"] for e in memory.archived_entries(p)], [1, 3])
        again = self.ok("mem", "compact")                       # nothing left to fold: nothing changes
        self.assertEqual(json.loads(again.stdout), {"folded": 0, "seq": 3, "synced": json.loads(again.stdout)["synced"]})
        self.assertEqual(lines(f), damaged)
        self.assertEqual(memory.add(p, "after", by="claude")["seq"], 4)

    def test_compact_of_a_repaired_older_line_does_not_lower_the_numbering(self):
        p, f = self.journal({**NOTE, "seq": 5})
        memory.compact(p)
        write(f, [{**NOTE, "seq": 2, "text": "repaired"}])
        self.assertEqual(memory.compact(p)["seq"], 5)

    def test_compact_normal_notes_empties_the_journal_as_before(self):
        p, f = self.journal(NOTE)
        r = self.ok("mem", "compact")
        self.assertEqual((f.read_text(encoding="utf-8"), r.stderr), ("", ""))

    def test_project_commands_beside_a_damaged_record(self):
        (self.work / ".ccx").mkdir()
        (self.work / ".ccx" / "context.md").write_text("# ctx\n", encoding="utf-8")
        f = self.work / ".ccx" / "journal.jsonl"
        write(f, [NO_SEQ, NOTE])
        self.assertEqual(json.loads(self.ok("mem", "add", "--project", "new").stdout)["seq"], 2)
        self.assertEqual(json.loads(self.ok("project", "status").stdout)["journal_entries"], 2)
        self.assertEqual(json.loads(self.ok("project", "compact").stdout)["folded"], 2)
        self.assertEqual(lines(f), [json.dumps(NO_SEQ)])


if __name__ == "__main__":
    unittest.main()
