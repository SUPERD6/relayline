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
        self.assertEqual(rows[0]["diff_note"], "no earlier handoff to compare with")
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
