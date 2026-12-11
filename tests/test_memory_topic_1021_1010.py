"""#1021 / #1010: a topic is written into the snapshot as a `### <topic>` heading, so it gets the checks that keep a
heading one line inside the managed section. A ccx marker in it is refused (and defanged when an old journal line has
one); line-break characters in it become spaces, in new notes and in what `compact` writes from old ones.
Fake data in temporary directories only."""
import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from ccx import memory, memsuggest
from ccx.config import Paths

# everything `str.splitlines()` ends a line at
BREAKS = {"LF": "\n", "CR": "\r", "CRLF": "\r\n", "VT": "\x0b", "FF": "\x0c", "FS": "\x1c", "GS": "\x1d",
          "RS": "\x1e", "U+0085": "\u0085", "U+2028": "\u2028", "U+2029": "\u2029"}
MARKED = ["x <!-- ccx:notes end -->", "<!--ccx:notes begin seq=9 -->", "y <!--\u2028CCX:other -->"]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Paths(Path(tmp.name).resolve())
        memory.ensure(self.p)

    def snapshot(self) -> str:
        return self.p.memory_index.read_text(encoding="utf-8")

    def journal(self) -> bytes:
        return (self.p.memory / "journal.jsonl").read_bytes()

    def old_record(self, seq: int, topic: str, text: str) -> None:
        """A journal line as written before the topic was checked."""
        e = {"seq": seq, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": topic, "text": text}
        with open(self.p.memory / "journal.jsonl", "a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def blocks(self) -> dict:
        return memory._split_notes(self.snapshot())[1]

    def compact_again(self) -> None:
        """A later compact reads the section back and rewrites it: one more note, nothing else may move."""
        memory.add(self.p, "a later note", by="claude", topic="later")
        memory.compact(self.p)
        self.assertEqual(self.blocks().pop("later"), ["a later note"])

    def assert_section_whole(self, texts: list[str]) -> None:
        snap = self.snapshot()
        self.assertEqual(len(memory.NOTES_BEGIN.findall(snap)), 1)
        self.assertEqual(snap.count(memory.NOTES_END), 1)
        section = snap[memory.NOTES_BEGIN.search(snap).start():snap.index(memory.NOTES_END)]
        for t in texts:
            self.assertEqual(snap.count(f"- {t}\n"), 1, t)
            self.assertIn(f"- {t}\n", section)


class TestMarkerInTopic(Base):
    def test_add_refuses_and_writes_nothing(self):
        before = self.journal()
        for topic in MARKED:
            with self.subTest(topic), self.assertRaisesRegex(ValueError, "topic cannot contain a ccx marker"):
                memory.add(self.p, "some fact", by="claude", topic=topic)
        self.assertEqual(self.journal(), before)

    def test_accept_refuses_and_the_suggestion_stays_pending(self):
        sid = memsuggest.add(self.p, [{"kind": "pitfall", "text": "the lock may be stale", "by": "claude",
                                       "source": "test"}])[0]["id"]
        before = self.journal()
        with self.assertRaisesRegex(ValueError, "topic cannot contain a ccx marker"):
            memsuggest.decide(self.p, sid, True, topic=MARKED[0])
        self.assertEqual(self.journal(), before)
        self.assertEqual([i["id"] for i in memsuggest.pending(self.p)], [sid])

    def test_an_old_record_does_not_end_the_section(self):
        self.old_record(1, "api", "first fact")
        self.old_record(2, MARKED[0], "second fact")
        self.old_record(3, "zeta", "third fact")
        self.assertEqual(memory.compact(self.p)["folded"], 3)
        self.assert_section_whole(["first fact", "second fact", "third fact"])
        first = self.blocks()
        self.assertEqual(first["x &lt;!-- ccx:notes end -->"], ["second fact"])
        self.compact_again()
        self.assert_section_whole(["first fact", "second fact", "third fact"])
        after = self.blocks()
        after.pop("later")
        self.assertEqual(after, first)


class TestLineBreaksInTopic(Base):
    def test_add_stores_one_line(self):
        for i, (name, ch) in enumerate(BREAKS.items()):
            with self.subTest(name):
                e = memory.add(self.p, f"fact {i}", by="claude", topic=f"alpha{ch}beta")
                self.assertEqual(e["topic"], "alpha beta")
                memory.compact(self.p)
        self.assertEqual(self.blocks(), {"alpha beta": [f"fact {i}" for i in range(len(BREAKS))]})

    def test_an_old_record_keeps_its_whole_topic(self):
        for name, ch in BREAKS.items():
            with self.subTest(name):
                self.setUp()
                self.old_record(1, f"alpha{ch}beta", "first fact")
                memory.compact(self.p)
                self.assertEqual(self.blocks(), {"alpha beta": ["first fact"]})
                self.compact_again()
                self.assert_section_whole(["first fact"])
                self.assertEqual(self.blocks()["alpha beta"], ["first fact"])

    def test_a_heading_an_older_compact_wrote_is_not_cut(self):
        """The old writer put U+2028 and friends into the heading as they were."""
        for name in ("U+2028", "U+2029", "U+0085"):
            with self.subTest(name):
                self.setUp()
                head = memory.SNAPSHOT_TEMPLATE
                section = (f"<!-- ccx:notes begin seq=1 -->\n{memory.NOTES_TITLE}\n\n"
                           f"### alpha{BREAKS[name]}beta\n- first fact\n{memory.NOTES_END}\n")
                self.p.memory_index.write_text(head + "\n" + section, encoding="utf-8")
                self.assertEqual(self.blocks(), {f"alpha{BREAKS[name]}beta": ["first fact"]})
                memory.add(self.p, "second fact", by="claude", topic=f"alpha{BREAKS[name]}beta")
                memory.compact(self.p)
                self.assertEqual(self.blocks(), {"alpha beta": ["first fact", "second fact"]})

    def test_a_topic_with_nothing_but_breaks_does_not_lose_the_note(self):
        for i, topic in enumerate(("", "\n", "\u2028 \u2029")):
            with self.subTest(repr(topic)):
                self.assertEqual(memory.add(self.p, f"fact {i}", by="claude", topic=topic)["topic"], "general")
        self.old_record(10, "\n", "old fact")
        memory.compact(self.p)
        self.compact_again()
        self.assertEqual(self.blocks()["general"], ["fact 0", "fact 1", "fact 2", "old fact"])
        self.assert_section_whole(["fact 0", "fact 1", "fact 2", "old fact"])

    def test_an_empty_heading_an_older_compact_wrote_keeps_its_notes(self):
        """A topic that started with a line break was written as `### ` and the rest on the next line."""
        section = (f"<!-- ccx:notes begin seq=1 -->\n{memory.NOTES_TITLE}\n\n### \nbeta\n- first fact\n"
                   f"{memory.NOTES_END}\n")
        self.p.memory_index.write_text(memory.SNAPSHOT_TEMPLATE + "\n" + section, encoding="utf-8")
        memory.add(self.p, "second fact", by="claude", topic="api")
        memory.compact(self.p)
        self.assertEqual(self.blocks(), {"general": ["first fact"], "api": ["second fact"]})

    def test_show_and_read_survive_the_old_records(self):
        self.old_record(1, MARKED[0], "first fact")
        self.old_record(2, "alpha\u2028beta", "second fact")
        self.assertEqual([e["seq"] for e in memory.readable(memory.entries(self.p))], [1, 2])
        self.assertTrue(memory.search(self.p, ["fact"]))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(memory.compact(self.p)["folded"], 2)
        self.assertEqual(err.getvalue(), "")


class TestTopicEdges(Base):
    def test_surrounding_spaces_are_stripped(self):
        """The log now holds the stripped topic. The old writer logged " api " and wrote `###  api `, which reads
        back as "api": the section reads the same, the heading itself no longer carries the spaces."""
        for i, topic in enumerate((" api ", "\tapi", "api　")):
            self.assertEqual(memory.add(self.p, f"fact {i}", by="claude", topic=topic)["topic"], "api")
        self.assertEqual([e["topic"] for e in memory.entries(self.p)], ["api"] * 3)
        memory.compact(self.p)
        self.assertEqual(self.blocks(), {"api": ["fact 0", "fact 1", "fact 2"]})
        self.assertIn("### api\n", self.snapshot())

    def test_none_is_general(self):
        self.assertEqual(memory.add(self.p, "some fact", by="claude", topic=None)["topic"], "general")

    def test_accept_with_a_blank_topic_uses_the_suggestions_kind(self):
        for i, topic in enumerate(("", "   ", "\u2028")):
            with self.subTest(repr(topic)):
                sid = memsuggest.add(self.p, [{"kind": "pitfall", "text": f"pitfall number {i}", "by": "claude",
                                               "source": "test"}])[0]["id"]
                self.assertEqual(memsuggest.decide(self.p, sid, True, topic=topic)["note"]["topic"], "pitfall")


class TestOrdinaryTopicsUnchanged(Base):
    """Topics without a marker or a line break are written as before, byte for byte (also with a tab, a double or a
    full-width space, which are one line already)."""

    TOPICS = ["general", "api", "发布 流程", "release steps", "a  b", "c\td", "发　布", "### x", "- y"]

    def test_section_is_verbatim(self):
        for i, topic in enumerate(self.TOPICS):
            self.assertEqual(memory.add(self.p, f"fact {i}", by="claude", topic=topic)["topic"], topic)
        memory.compact(self.p)
        body = "\n".join(f"### {t}\n- fact {i}" for i, t in enumerate(self.TOPICS))
        want = (memory.SNAPSHOT_TEMPLATE.rstrip() + f"\n\n<!-- ccx:notes begin seq={len(self.TOPICS)} -->\n"
                f"{memory.NOTES_TITLE}\n\n{body}\n{memory.NOTES_END}\n")
        self.assertEqual(self.snapshot().replace("\r\n", "\n"), want)
        memory.add(self.p, "fact more", by="claude", topic="general")
        memory.compact(self.p)
        want = re.sub(r"seq=\d+", f"seq={len(self.TOPICS) + 1}", want).replace("- fact 0\n", "- fact 0\n- fact more\n")
        self.assertEqual(self.snapshot().replace("\r\n", "\n"), want)


if __name__ == "__main__":
    unittest.main()
