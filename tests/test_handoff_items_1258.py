"""#1258: handoff requirements item by item: stable ids, what changed since the earlier handoff, and which items are
not in the text the incoming assistant was given at session start. ccx can show "in the start text", never "read"."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_ccx import Env  # noqa: E402
from ccx import handoff_items as hi, project  # noqa: E402


def short(extra_next=()):
    nxt = "\n".join(f"- {x}" for x in ("wire the cache", *extra_next))
    return f"## Decisions (and why)\n- money is integer cents\n## Next\n{nxt}\n## Open questions\n- who owns the cache?\n"


def long_doc():
    nxt = "\n".join(f"- next step {i} " + "y" * 90 for i in range(30))
    return f"## Decisions (and why)\n- money is integer cents\n## Next\n{nxt}\n## Open questions\n- who owns the cache?\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def no_hurry():
        """Pairing gives up after PAIR_SECONDS of real time, which a busy machine can use up."""
        return mock.patch.object(hi, "PAIR_SECONDS", 3600)

    clock = 0

    def write(self, by, to, text):
        """Each handoff one minute after the last: two in the same second sort by their names, not by when."""
        Base.clock += 1
        stamp = f"2026-12-16T10:{Base.clock % 60:02d}:00"
        with mock.patch.object(project.time, "strftime", return_value=stamp):
            r = project.handoff(self.root, by, to, text)
        return Path(r["handoff"])

    def rows(self):
        return hi.report(self.root)


class TestItems(Base):
    def test_ids_are_stable_and_ignore_case_spacing_and_end_punctuation(self):
        self.assertEqual(hi.item_id("Wire the cache."), hi.item_id("  wire  the CACHE"))
        self.assertNotEqual(hi.item_id("wire the cache"), hi.item_id("wire the queue"))

    def test_items_skip_finished_empty_and_other_sections(self):
        text = "## Done\n- shipped\n## Next\n- [x] old\n- [ ] new one\n- \n## Key files\n- a.py\n## Decisions\n- d1\n"
        got = hi.items(text)
        self.assertEqual([(i["kind"], i["text"]) for i in got], [("next", "new one"), ("decision", "d1")])

    def test_free_form_handoff_has_no_items(self):
        self.assertEqual(hi.items("Just a paragraph about what happened.\n\n- a bullet outside any section\n"), [])


class TestDiff(Base):
    def test_added_removed_and_reworded(self):
        a = hi.items(short())
        b = hi.items(short(("add a retry",)))
        self.assertEqual([i["text"] for i in hi.diff(a, b)["added"]], ["add a retry"])
        c = hi.items(short().replace("wire the cache", "wire the caches").replace("- money is integer cents\n", ""))
        with self.no_hurry():
            d = hi.diff(a, c)
        self.assertEqual([i["text"] for i in d["removed"]], ["money is integer cents"])
        self.assertEqual((d["changed"][0]["before"], d["changed"][0]["after"]), ("wire the cache", "wire the caches"))
        self.assertEqual(d["added"], [])

    def test_unsure_rewrite_is_one_gone_plus_one_new(self):
        d = hi.diff(hi.items("## Next\n- wire the cache\n"), hi.items("## Next\n- publish the docs site\n"))
        self.assertEqual((len(d["added"]), len(d["removed"]), len(d["changed"])), (1, 1, 0))

    def test_report_compares_with_the_earlier_handoff(self):
        self.write("codex", "claude", short())
        self.write("claude", "codex", short(("add a retry",)).replace("- money is integer cents\n", ""))
        rows = self.rows()
        self.assertIn("no earlier handoff", rows[0]["diff_note"])
        d = rows[1]["diff"]
        self.assertEqual([i["text"] for i in d["added"]], ["add a retry"])
        self.assertEqual([i["text"] for i in d["removed"]], ["money is integer cents"])

    def test_earlier_handoff_without_items_is_said(self):
        self.write("codex", "claude", "free text only")
        self.write("claude", "codex", short())
        self.assertIn("nothing to compare", self.rows()[1]["diff_note"])


class TestStartText(Base):
    def test_short_handoff_start_text_is_unchanged(self):
        self.write("codex", "claude", short())
        out = project.pending_handoff(self.root, "claude")
        self.assertNotIn("not in the text above", out)
        self.assertTrue(out.endswith(short().strip()))

    def test_long_handoff_names_the_items_that_were_cut(self):
        self.write("codex", "claude", long_doc())
        out = project.pending_handoff(self.root, "claude")
        self.assertIn("money is integer cents", out)
        tail = out[out.index("[ccx: "):]
        self.assertIn("not in the text above", tail)
        self.assertIn("next step 29", tail)                 # the last item was cut from the summary
        self.assertNotIn("next step 0 ", tail)              # an item that is in the summary is not listed

    def test_older_pending_handoff_items_are_checked_too(self):
        self.write("codex", "claude", "## Decisions\n- older item\n- never touch the billing table\n")
        self.write("codex", "claude", short())
        out = project.pending_handoff(self.root, "claude")
        self.assertIn("older item", out[out.index("[older handoffs not seen yet]"):])   # only the first line is shown there
        self.assertIn("older item", out[out.rindex("[ccx: "):])        # and that is not the item itself: listed too
        self.assertIn("never touch the billing table", out[out.rindex("[ccx: "):])

    def test_free_form_handoff_adds_nothing(self):
        self.write("codex", "claude", "I did things.\n- one\n- two\n")
        out = project.pending_handoff(self.root, "claude")
        self.assertNotIn("not in the text above", out)
        self.assertIn("no item-by-item check was made", self.rows()[0]["items_note"])
        self.assertEqual(self.rows()[0]["start_text"], [])

    def test_peek_writes_nothing(self):
        self.write("codex", "claude", long_doc())
        project.pending_handoff(self.root, "claude", advance=False)
        self.assertFalse((self.root / ".ccx" / "handoff.shown.json").exists())


class TestStatus(Base):
    def test_status_numbers_match_what_start_showed(self):
        self.write("codex", "claude", long_doc())
        out = project.pending_handoff(self.root, "claude")
        listed = out[out.index("[ccx: "):].count("\n- (")
        st = self.rows()[0]["start_text"][0]
        self.assertEqual(st["to"], "claude")
        self.assertEqual(st["status"], "partly in the start text")
        self.assertEqual(len(st["not_in_start_text"]), listed)
        self.assertEqual(st["in_start_text"] + len(st["not_in_start_text"]), self.rows()[0]["items"])

    def test_all_in_start_text(self):
        self.write("codex", "claude", short())
        project.pending_handoff(self.root, "claude")
        self.assertEqual(self.rows()[0]["start_text"][0]["status"], "all in the start text")

    def test_never_shown_is_not_called_shown(self):
        self.write("codex", "any", short())          # a tool without a start hook never gets it shown
        st = self.rows()[0]["start_text"][0]
        self.assertEqual((st["to"], st["status"]), ("any", "not in any start text yet"))
        self.assertEqual(len(st["not_in_start_text"]), 3)

    def test_shown_before_tracking_is_unknown(self):
        p = self.write("codex", "claude", short())
        (self.root / ".ccx" / "handoff.seen.json").write_text(json.dumps({"claude": [p.name]}), encoding="utf-8")
        self.assertTrue(self.rows()[0]["start_text"][0]["status"].startswith("unknown"))

    def test_missing_or_broken_item_file_is_read_again_from_the_text(self):
        p = self.write("codex", "claude", short())
        side = p.parent / (p.stem + ".items.json")
        self.assertTrue(side.exists())
        for content in (None, "{not json", json.dumps({"v": 1, "sha": "stale", "items": []})):
            if content is None:
                side.unlink(missing_ok=True)
            else:
                side.write_text(content, encoding="utf-8")
            self.assertEqual(self.rows()[0]["items"], 3, content)

    def test_works_without_claude_in_the_project(self):
        self.write("codex", "deepseek", long_doc())
        self.write("deepseek", "gemini", short())
        project.pending_handoff(self.root, "deepseek")
        project.pending_handoff(self.root, "gemini")
        rows = self.rows()
        self.assertEqual([r["start_text"][0]["to"] for r in rows], ["deepseek", "gemini"])
        self.assertEqual([r["start_text"][0]["status"] for r in rows], ["partly in the start text", "all in the start text"])

    def test_no_handoff_no_field(self):
        self.assertEqual(self.rows(), [])


class TestReview(Base):
    """The review of #1263: what the previous handoff had and this one dropped, whole-line checks, and the rest."""

    def start(self, me):
        return project.pending_handoff(self.root, me)

    def decisions(self, *ds, extra=""):
        return "## Decisions (and why)\n" + "".join(f"- {d}\n" for d in ds) + extra

    # -- 0. the decision the previous handoff had and this one does not mention
    def test_dropped_decision_is_named_at_session_start(self):
        self.write("codex", "claude", self.decisions("money is integer cents", "never touch the billing table"))
        self.write("claude", "codex", self.decisions("money is integer cents") + "## Next\n- ship\n")
        out = self.start("codex")
        self.assertIn("never touch the billing table", out[out.rindex("[ccx: "):])
        self.assertIn("may have been dropped on purpose", out)
        self.assertIn("confirm before you act", out)
        self.assertNotIn("money is integer cents", out[out.rindex("[ccx: "):])

    def test_nothing_dropped_adds_nothing(self):
        self.write("codex", "claude", self.decisions("a", "b"))
        self.write("claude", "codex", self.decisions("b", "a", "c"))
        out = self.start("codex")
        self.assertNotIn("[ccx: ", out)

    def test_done_or_reworded_or_in_prose_is_not_dropped(self):
        first = self.decisions("never touch the billing table", "use integer cents for money")
        for name, second in (
                ("ticked", self.decisions("use integer cents for money", extra="") + "- [x] never touch the billing table\n"),
                ("done section", self.decisions("use integer cents for money") + "## Done\n- never touch the billing table\n"),
                ("reworded", self.decisions("use integer cents for money", "never touch the billing tables")),
                ("moved", self.decisions("use integer cents for money") + "## Next\n- never touch the billing table\n"),
                ("prose", "## Decisions\n- use integer cents for money\n\nAlso: never touch the billing table, as agreed.\n")):
            with self.subTest(name):
                self.setUp()
                self.write("codex", "claude", first)
                self.write("claude", "codex", second)
                self.assertNotIn("dropped on purpose", self.start("codex"))

    def test_at_most_five_are_named_with_a_count(self):
        self.write("codex", "claude", self.decisions(*[f"rule number {i} must stay" for i in range(8)]))
        self.write("claude", "codex", self.decisions("something else entirely") + "## Next\n- go\n")
        tail = self.start("codex")
        tail = tail[tail.rindex("[ccx: "):]
        self.assertEqual(tail.count("\n- ("), 5)                        # five items; the count line has no id
        self.assertIn("and 3 more", tail)

    def test_other_sections_are_not_named_at_start(self):
        self.write("codex", "claude", "## Next\n- old next step\n## Decisions\n- d\n")
        self.write("claude", "codex", "## Decisions\n- d\n")
        self.assertNotIn("old next step", self.start("codex"))

    def test_no_decision_list_in_this_handoff_says_nothing(self):
        self.write("codex", "claude", self.decisions("a", "b"))
        self.write("claude", "codex", "I did a lot of things, nothing was written as a list.")
        self.assertNotIn("dropped on purpose", self.start("codex"))

    # -- 4. which handoff is "the previous one"
    def test_previous_is_the_one_the_writer_received_first(self):
        hist = self.root / ".ccx" / "handoffs"
        a = self.write("codex", "claude", short())            # codex -> claude
        b = self.write("claude", "codex", short())            # claude -> codex
        c = self.write("codex", "claude", short())            # codex -> claude again
        self.assertEqual(hi.previous(hist, c.name).name, b.name)     # what codex was handed, not its own earlier one
        self.assertEqual(hi.previous(hist, b.name).name, a.name)
        self.assertIsNone(hi.previous(hist, a.name))

    def test_previous_is_the_nearest_of_both_kinds(self):
        hist = self.root / ".ccx" / "handoffs"
        self.write("a", "b", short())                                  # 1
        h2 = self.write("b", "a", short())                             # 2
        h3 = self.write("a", "b", self.decisions("kept", extra="## Next\n- go\n"))   # 3
        h4 = self.write("a", "b", short())                             # 4: compare with 3, not with the older 2
        self.assertEqual(hi.previous(hist, h4.name).name, h3.name)
        self.assertEqual(hi.previous(hist, h3.name).name, h2.name)

    def test_a_decision_dropped_in_the_third_is_not_named_again_in_the_fourth(self):
        self.write("a", "b", self.decisions("old rule", "kept rule"))
        self.write("b", "a", self.decisions("old rule", "kept rule"))
        self.write("a", "b", self.decisions("kept rule", "new rule"))        # dropped "old rule" on purpose
        self.start("b")                                                       # b has seen 1 and 3
        self.write("a", "b", self.decisions("kept rule", "new rule", "newer rule"))
        out = self.start("b")
        self.assertNotIn("[ccx: ", out)                                       # 4 drops nothing that 3 had

    def test_previous_falls_back_to_the_same_writer_and_reader(self):
        hist = self.root / ".ccx" / "handoffs"
        a = self.write("codex", "claude", short())
        b = self.write("codex", "claude", short())
        self.assertEqual(hi.previous(hist, b.name).name, a.name)

    def test_unrelated_handoffs_are_not_compared(self):
        hist = self.root / ".ccx" / "handoffs"
        self.write("gemini", "deepseek", self.decisions("an old rule"))
        b = self.write("codex", "claude", self.decisions("another"))
        self.assertIsNone(hi.previous(hist, b.name))
        self.assertNotIn("dropped on purpose", self.start("claude"))
        self.assertIn("no earlier handoff", self.rows()[1]["diff_note"])

    # -- cost at session start (counted, not timed, so a slow machine cannot make it flaky)
    def reworded(self, gen, n=60):
        words = "alpha beta gamma delta epsilon zeta eta theta iota kappa".split()
        return "## Decisions\n" + "".join(
            f"- rule {k} " + " ".join(words[(k + j) % 10] if j != gen % 7 else f"w{gen}" for j in range(70)) + "\n"
            for k in range(n))

    def test_out_of_time_every_item_is_still_reported(self):
        prev, cur = self.reworded(1), self.reworded(2)
        with mock.patch.object(hi, "PAIR_SECONDS", -1):
            d = hi.diff(hi.parse(prev)["items"], hi.parse(cur)["items"])
            gone = hi.dropped(prev, cur)
        self.assertEqual((d["changed"], len(d["removed"]), len(d["added"])), ([], 60, 60))
        self.assertEqual(gone, d["removed"])

    def test_rewording_many_long_decisions_does_few_full_comparisons(self):
        a = hi.parse(self.reworded(1))["items"]
        b = hi.parse(self.reworded(2))["items"]
        calls = []
        real = hi.difflib.SequenceMatcher.ratio

        def counting(sm):
            calls.append(1)
            return real(sm)
        with mock.patch.object(hi.difflib.SequenceMatcher, "ratio", counting), self.no_hurry():
            d = hi.diff(a, b)
        self.assertLessEqual(len(calls), 60 * 4)            # not 60 x 60
        self.assertEqual((len(d["changed"]), d["removed"], d["added"]), (60, [], []))

    def test_dropped_looks_only_at_decisions(self):
        prev = self.reworded(1) + "## Next\n" + "".join(f"- step {i} " + "z" * 300 + "\n" for i in range(60))
        cur = self.reworded(2) + "## Next\n" + "".join(f"- other {i} " + "y" * 300 + "\n" for i in range(60))
        calls = []
        real = hi.difflib.SequenceMatcher.ratio
        with mock.patch.object(hi.difflib.SequenceMatcher, "ratio",
                               lambda sm: (calls.append((sm.a[:1], sm.b[:1])), real(sm))[1]), self.no_hurry():
            self.assertEqual(hi.dropped(prev, cur), [])
        self.assertTrue(calls)
        self.assertTrue(all(a == ["rule"] for a, _ in calls))        # no comparison of the "step" / "other" items

    def test_session_start_looks_for_the_previous_handoff_of_the_newest_three_only(self):
        self.write("b", "a", short())
        for _ in range(6):
            self.write("a", "b", short())
        with mock.patch.object(hi, "previous", wraps=hi.previous) as w:
            self.start("b")
        self.assertEqual(w.call_count, 3)

    # -- 1. whole lines, not substrings
    def test_a_short_item_inside_a_longer_one_is_not_counted_as_shown(self):
        its = hi.items("## Next\n- ship\n- ship it to production on friday\n")
        gone = hi.missing(its, "- ship it to production on friday\n")
        self.assertEqual([i["text"] for i in gone], ["ship"])

    def test_numbering_and_boxes_do_not_matter_for_the_line_check(self):
        its = hi.items("## Next\n- [ ] ship\n- second thing\n")
        self.assertEqual(hi.missing(its, "1. ship\n2) second thing\n"), [])

    # -- 2. edited after it was shown
    def test_a_handoff_edited_after_it_was_shown_is_unknown(self):
        p = self.write("codex", "claude", short())
        self.start("claude")
        p.write_text(p.read_text(encoding="utf-8") + "\n- an extra line\n", encoding="utf-8")
        self.assertTrue(self.rows()[0]["start_text"][0]["status"].startswith("unknown: edited"))

    # -- 3. ignore list
    def test_the_new_files_are_in_the_git_ignore_list(self):
        self.assertIn(".ccx/handoff.shown.json", project.IGNORES)
        self.assertIn(".ccx/handoffs/*.items.json", project.IGNORES)

    # -- 6. atomic, and 9. bounded record
    def test_the_record_is_written_atomically_and_keeps_only_recent_files(self):
        with mock.patch("ccx.relay_state.atomic_json", wraps=__import__("ccx.relay_state", fromlist=["x"]).atomic_json) as w:
            hi.record(self.root, "claude", [(f"2026-12-16T10{i:02d}00-codex-to-claude.md", 1, [], "s") for i in range(30)])
        self.assertTrue(w.called)
        kept = hi.shown_record(self.root)["claude"]
        self.assertEqual(len(kept), hi.KEEP_RECORDS)
        self.assertIn("2026-12-16T102900-codex-to-claude.md", kept)
        self.assertNotIn("2026-12-16T100000-codex-to-claude.md", kept)

    # -- 7. done is not "deleted"
    def test_ticked_or_done_items_are_not_reported_as_removed(self):
        self.write("codex", "claude", "## Next\n- wire the cache\n- write the docs\n")
        self.write("claude", "codex", "## Done\n- wire the cache\n## Next\n- [x] write the docs\n- publish\n")
        d = self.rows()[1]["diff"]
        self.assertEqual(d["removed"], [])
        self.assertEqual(sorted(i["text"] for i in d["done"]), ["wire the cache", "write the docs"])
        self.assertEqual([i["text"] for i in d["added"]], ["publish"])

    # -- 8. sub-items of a ticked item
    def test_sub_items_of_a_ticked_item_are_skipped(self):
        its = hi.items("## Next\n- [x] big step\n  - small part a\n  - small part b\n- real next\n")
        self.assertEqual([i["text"] for i in its], ["real next"])

    # -- 9. why, and the old seen format
    def test_old_format_seen_only_covers_what_it_covers(self):
        a = self.write("codex", "claude", short())
        b = self.write("codex", "claude", short(("later",)))
        ts = project._HEAD.match(a.read_text(encoding="utf-8")).group(3)
        (self.root / ".ccx" / "handoff.seen.json").write_text(
            json.dumps({"claude": ts}), encoding="utf-8")        # the old format: the last timestamp shown
        rows = self.rows()
        self.assertTrue(rows[0]["start_text"][0]["status"].startswith("unknown"))
        self.assertEqual(rows[1]["start_text"][0]["status"], "not in any start text yet")

    def test_slim_start_is_named_as_the_reason(self):
        self.write("codex", "claude", short())
        with mock.patch("ccx.lead_slim.minimal_context_on", return_value=True):
            why = self.rows()[0]["start_text"][0]["why"]
        self.assertIn("slim", why)


class TestBothDirections(Env):
    """Codex writes, Claude takes over; and the other way round; both through the real commands with fake tools."""

    def one_way(self, by, to, text):
        r = self.ccx("handoff", "--by", by, "--to", to, text)
        self.assertEqual(r.returncode, 0, r.stderr)
        start = self.ccx("mem", "delta", "--as", to, "--full")
        self.assertEqual(start.returncode, 0, start.stderr)
        st = self.ccx("project", "status")
        self.assertEqual(st.returncode, 0, st.stderr)
        return start.stdout, json.loads(st.stdout)

    def test_codex_to_claude_and_back(self):
        for by, to in (("codex", "claude"), ("claude", "codex")):
            with self.subTest(by=by, to=to):
                start, st = self.one_way(by, to, long_doc())
                self.assertIn("money is integer cents", start)
                self.assertIn("not in the text above", start)
                row = st["handoffs"][-1]
                self.assertEqual(row["from"], by)
                self.assertEqual(row["start_text"][0]["to"], to)
                self.assertEqual(row["start_text"][0]["status"], "partly in the start text")

    def test_status_keeps_its_old_fields_and_adds_none_without_handoffs(self):
        self.ccx("project", "init")
        st = json.loads(self.ccx("project", "status").stdout)
        self.assertEqual(set(st), {"project", "journal_entries", "cursors", "inbox"})


if __name__ == "__main__":
    unittest.main()
